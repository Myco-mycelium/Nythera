# make_logo_asset.ps1 -- produce assets/boot-logo.rgba, the boot screen's mark.
#
# The boot screen (src/boot_splash.rs) carries the official Nyrqis lychee
# logo. The source image is a full square sheet with a dark backdrop; this
# script cuts the mark out of that backdrop by colour and writes R,G,B,A rows
# with a transparent background, so the mark sits on the boot screen directly
# instead of in a visible box.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File tools/make_logo_asset.ps1 `
#       -Src nyrqis-logo.jpg -Out assets/boot-logo.rgba
#
# Where each pixel comes from, and why:
#   decode   WIC (Windows Imaging Component) reads the source's real pixels,
#            JPEG, PNG or WebP alike -- no image library is added to the build;
#   crop     the box of pixels whose colour differs from the sheet's corner
#            backdrop. The official logo is the only foreground on that dark
#            backdrop. An 8 px margin keeps the anti-aliased edge;
#   alpha    from the same colour distance, so the backdrop becomes fully
#            transparent and the edges fade smoothly into the boot screen;
#   scale    bicubic to 256 px wide, aspect kept;
#   output   R,G,B,A rows, 8 bits each, no header. The dimensions are the
#            two constants beside include_bytes! in src/boot_splash.rs.
#
# Run it only when the logo changes: the asset is committed, and the boot
# screen's frame (and the ISO digests the boot receipt pins) change with it.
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
    static int ChannelDistance(int r, int g, int b, int bgR, int bgG, int bgB)
    {
        return Math.Max(Math.Abs(r - bgR), Math.Max(Math.Abs(g - bgG), Math.Abs(b - bgB)));
    }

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

            // The backdrop colour, averaged from the four 16x16 corners.
            long sumR = 0, sumG = 0, sumB = 0;
            int samples = 0;
            int patch = Math.Min(16, Math.Min(w, h) / 4);
            int[] xs = { 0, w - patch, 0, w - patch };
            int[] ys = { 0, 0, h - patch, h - patch };
            for (int c = 0; c < 4; c++)
            {
                for (int y = ys[c]; y < ys[c] + patch; y++)
                {
                    for (int x = xs[c]; x < xs[c] + patch; x++)
                    {
                        int i = y * data.Stride + x * 3;
                        sumB += bytes[i];
                        sumG += bytes[i + 1];
                        sumR += bytes[i + 2];
                        samples++;
                    }
                }
            }
            int bgR = (int)(sumR / samples);
            int bgG = (int)(sumG / samples);
            int bgB = (int)(sumB / samples);

            // The mark is every pixel that stands out from that backdrop.
            int minX = w, minY = h, maxX = -1, maxY = -1;
            for (int y = 0; y < h; y++)
            {
                for (int x = 0; x < w; x++)
                {
                    int i = y * data.Stride + x * 3;
                    int d = ChannelDistance(bytes[i + 2], bytes[i + 1], bytes[i], bgR, bgG, bgB);
                    if (d > 30)
                    {
                        if (x < minX) minX = x;
                        if (x > maxX) maxX = x;
                        if (y < minY) minY = y;
                        if (y > maxY) maxY = y;
                    }
                }
            }
            if (maxX < 0) throw new Exception("no foreground pixels found: the logo could not be separated from the backdrop");
            int margin = 8;
            minX = Math.Max(0, minX - margin); minY = Math.Max(0, minY - margin);
            maxX = Math.Min(w - 1, maxX + margin); maxY = Math.Min(h - 1, maxY + margin);
            int cw = maxX - minX + 1, ch = maxY - minY + 1;
            int tw = target, th = Math.Max(1, (int)Math.Round((double)ch * target / cw));

            using (var crop = new Bitmap(cw, ch, PixelFormat.Format32bppArgb))
            using (var scaled = new Bitmap(tw, th, PixelFormat.Format32bppArgb))
            {
                for (int y = 0; y < ch; y++)
                {
                    for (int x = 0; x < cw; x++)
                    {
                        int i = (minY + y) * data.Stride + (minX + x) * 3;
                        int b = bytes[i], g = bytes[i + 1], r = bytes[i + 2];
                        int d = ChannelDistance(r, g, b, bgR, bgG, bgB);
                        int a = Math.Min(255, Math.Max(0, (d - 8) * 255 / 32));
                        crop.SetPixel(x, y, Color.FromArgb(a, r, g, b));
                    }
                }
                using (var gfx = Graphics.FromImage(scaled))
                {
                    gfx.Clear(Color.FromArgb(0, bgR, bgG, bgB));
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
                return String.Format("box=({0},{1})-({2},{3}) size={4}x{5} backdrop=#{6:X2}{7:X2}{8:X2} bytes={9}",
                    minX, minY, maxX, maxY, tw, th, bgR, bgG, bgB, new FileInfo(outPath).Length);
            }
        }
    }
}
'@

Write-Output ([LogoCut]::Run($tmp, (Join-Path (Get-Location) $Out), $Target))
Remove-Item $tmp -Force
