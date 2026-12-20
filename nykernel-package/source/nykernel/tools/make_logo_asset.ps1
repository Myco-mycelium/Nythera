# make_logo_asset.ps1 -- produce assets/boot-logo.rgba, the boot screen's mark.
#
# The boot screen (src/boot_splash.rs) carries the brand mark, not the brand
# sheet: the wordmark under the mark is removed by CONSTRUCTION, at this step,
# so the kernel ships no text it would have to hide.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools/make_logo_asset.ps1 `
#       -Src brand-sheet.webp -Out assets/boot-logo.rgba
#
# Where each pixel comes from, and why:
#   decode   WIC (Windows Imaging Component) reads the sheet's real pixels,
#            WebP or PNG alike -- no image library is added to the build;
#   crop     the box of SATURATED pixels. The mark's facets are blue (B far
#            above R); the wordmark is grey (B == R), so it cannot land in
#            the box. A 16 px margin keeps the glow's outer edge;
#   alpha    from brightness, so the glow fades into the boot screen's
#            backdrop instead of sitting in a visible rectangle;
#   scale    bicubic to 256 px wide, aspect kept;
#   output   R,G,B,A rows, 8 bits each, no header. The dimensions are the
#            two constants beside include_bytes! in src/boot_splash.rs.
#
# Run it only when the brand sheet changes: the asset is committed, and the
# boot screen's frame (and the ISO digests the boot receipt pins) change with
# it.
param(
    [Parameter(Mandatory=$true)][string]$Src,
    [Parameter(Mandatory=$true)][string]$Out,
    [int]$Target = 256
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName System.Drawing

# WIC decodes the source into a PNG the drawing code below can open.
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("nyrqis-logo-" + [System.Guid]::NewGuid().ToString('N') + ".png")
$stream = [System.IO.File]::OpenRead((Resolve-Path $Src).Path)
$decoder = [System.Windows.Media.Imaging.BitmapDecoder]::Create(
    $stream,
    [System.Windows.Media.Imaging.BitmapCreateOptions]::PreservePixelFormat,
    [System.Windows.Media.Imaging.BitmapCacheOption]::OnLoad)
$frame = $decoder.Frames[0]
$enc = New-Object System.Windows.Media.Imaging.PngBitmapEncoder
$enc.Frames.Add([System.Windows.Media.Imaging.BitmapFrame]::Create($frame))
$fs = [System.IO.File]::Create($tmp)
$enc.Save($fs)
$fs.Close()
$stream.Close()
Write-Output ("decoded {0}x{1}" -f $frame.PixelWidth, $frame.PixelHeight)

Add-Type -ReferencedAssemblies System.Drawing -TypeDefinition @'
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;

public static class LogoCut
{
    public static string Run(string src, string outPath, int target)
    {
        using (var bmp = new Bitmap(src))
        {
            int w = bmp.Width, h = bmp.Height;
            var rect = new Rectangle(0, 0, w, h);
            var data = bmp.LockBits(rect, ImageLockMode.ReadOnly, PixelFormat.Format24bppRgb);
            var bytes = new byte[data.Stride * h];
            System.Runtime.InteropServices.Marshal.Copy(data.Scan0, bytes, 0, bytes.Length);
            bmp.UnlockBits(data);

            int minX = w, minY = h, maxX = -1, maxY = -1;
            for (int y = 0; y < h; y++)
            {
                for (int x = 0; x < w; x++)
                {
                    int i = y * data.Stride + x * 3;
                    int b = bytes[i], r = bytes[i + 2];
                    if (b - r > 40 && b > 90)
                    {
                        if (x < minX) minX = x;
                        if (x > maxX) maxX = x;
                        if (y < minY) minY = y;
                        if (y > maxY) maxY = y;
                    }
                }
            }
            if (maxX < 0) throw new Exception("no saturated pixels found: the mark could not be separated from the text");
            int margin = 16;
            minX = Math.Max(0, minX - margin); minY = Math.Max(0, minY - margin);
            maxX = Math.Min(w - 1, maxX + margin); maxY = Math.Min(h - 1, maxY + margin);
            int cw = maxX - minX + 1, ch = maxY - minY + 1;
            int tw = target, th = Math.Max(1, (int)Math.Round((double)ch * target / cw));
            int b0 = bytes[0 * data.Stride + 0 * 3], g0 = bytes[1], r0 = bytes[2];

            using (var crop = new Bitmap(cw, ch, PixelFormat.Format32bppArgb))
            using (var scaled = new Bitmap(tw, th, PixelFormat.Format32bppArgb))
            {
                for (int y = 0; y < ch; y++)
                {
                    for (int x = 0; x < cw; x++)
                    {
                        int i = (minY + y) * data.Stride + (minX + x) * 3;
                        int b = bytes[i], g = bytes[i + 1], r = bytes[i + 2];
                        int a = Math.Min(255, Math.Max(r, Math.Max(g, b)) * 12 / 10);
                        crop.SetPixel(x, y, Color.FromArgb(a, r, g, b));
                    }
                }
                using (var gfx = Graphics.FromImage(scaled))
                {
                    gfx.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                    gfx.PixelOffsetMode = System.Drawing.Drawing2D.PixelOffsetMode.HighQuality;
                    gfx.DrawImage(crop, new Rectangle(0, 0, tw, th));
                }
                using (var outp = new Bitmap(tw, th, PixelFormat.Format32bppArgb))
                using (var og = Graphics.FromImage(outp))
                {
                    og.DrawImageUnscaled(scaled, 0, 0);
                    var od = outp.LockBits(new Rectangle(0, 0, tw, th), ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
                    var rgba = new byte[tw * th * 4];
                    var row = new byte[od.Stride];
                    for (int y = 0; y < th; y++)
                    {
                        System.Runtime.InteropServices.Marshal.Copy(IntPtr.Add(od.Scan0, y * od.Stride), row, 0, od.Stride);
                        // GDI+ Format32bppArgb is B,G,R,A in memory; the file
                        // format the kernel reads is R,G,B,A.
                        for (int x = 0; x < tw; x++)
                        {
                            rgba[(y * tw + x) * 4 + 0] = row[x * 4 + 2];
                            rgba[(y * tw + x) * 4 + 1] = row[x * 4 + 1];
                            rgba[(y * tw + x) * 4 + 2] = row[x * 4 + 0];
                            rgba[(y * tw + x) * 4 + 3] = row[x * 4 + 3];
                        }
                    }
                    outp.UnlockBits(od);
                    File.WriteAllBytes(outPath, rgba);
                }
                return String.Format("box=({0},{1})-({2},{3}) size={4}x{5} corner=#{6:X2}{7:X2}{8:X2} bytes={9}",
                    minX, minY, maxX, maxY, tw, th, r0, g0, b0, new FileInfo(outPath).Length);
            }
        }
    }
}
'@

Write-Output ([LogoCut]::Run($tmp, (Join-Path (Get-Location) $Out), $Target))
Remove-Item $tmp -Force
