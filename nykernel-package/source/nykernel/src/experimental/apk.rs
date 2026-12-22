//! Real ZIP/APK container reader, raw DEFLATE decoder and binary
//! `AndroidManifest.xml` parser for the Android track.
//!
//! What this is: the container half of loading an Android app. An APK is a
//! ZIP archive; this module reads the End of Central Directory, walks the
//! central directory, locates each entry's local header, decompresses stored
//! and DEFLATE entries, and checks the declared size and CRC-32 of every
//! extracted entry. `parse_manifest` reads the compiled binary-XML chunk
//! format into an element tree with typed attributes through the file's own
//! UTF-8/UTF-16 string pool, and answers the root element, `package`, and the
//! first launchable activity (an `<activity>` with a MAIN/LAUNCHER
//! `<intent-filter>`, with relative names expanded by `package`).
//!
//! What this is NOT: an Android runtime. There is no ART, no framework, no
//! APK signature verification, no ZIP64, no encryption, and no multi-disk
//! archive. Those come back as typed errors, not as pretend success. The
//! Dalvik core in [`crate::experimental::dalvik`] executes DEX bytecode that
//! `classes.dex` provides, but that is still not a complete Android app
//! runtime.

use alloc::string::String;
use alloc::vec;
use alloc::vec::Vec;

use crate::experimental::crypto;

const EOCD_SIGNATURE: u32 = 0x0605_4b50;
const CENTRAL_SIGNATURE: u32 = 0x0201_4b50;
const LOCAL_SIGNATURE: u32 = 0x0403_4b50;

const METHOD_STORED: u16 = 0;
const METHOD_DEFLATE: u16 = 8;

const CHUNK_XML: u16 = 0x0003;
const CHUNK_STRING_POOL: u16 = 0x0001;
const CHUNK_START_ELEMENT: u16 = 0x0102;
const CHUNK_END_ELEMENT: u16 = 0x0103;

const TYPE_STRING: u8 = 0x03;

#[derive(Debug, PartialEq, Eq)]
pub enum ApkError {
    /// The input is shorter than the smallest ZIP archive.
    TooShort,
    /// No valid End of Central Directory record was found.
    NoEndOfCentralDirectory,
    /// ZIP64 archives are not supported.
    Zip64Unsupported,
    /// Multi-disk ZIP archives are not supported.
    MultiDiskUnsupported,
    /// The central directory is malformed or does not match the EOCD record.
    BadCentralDirectory,
    /// An entry's name or metadata is malformed.
    BadEntry,
    /// Two central-directory entries have the same name.
    DuplicateEntry,
    /// The entry uses a compression method this reader does not implement.
    UnsupportedMethod(u16),
    /// The entry is encrypted.
    Encrypted,
    /// The local file header is missing, truncated, or disagrees with the
    /// central directory entry.
    BadLocalHeader,
    /// The compressed data is outside the file or malformed.
    BadCompressedData,
    /// A decompressed or stored entry does not have its declared size.
    LengthMismatch,
    /// An extracted entry failed its CRC-32 check (expected, computed).
    CrcMismatch(u32, u32),
    /// The named entry does not exist in the archive.
    MissingEntry,
    /// The DEFLATE stream is malformed (the message names the rule broken).
    BadDeflate(&'static str),
    /// The binary manifest is not a well-formed Android XML document.
    BadManifest,
    /// The manifest has no `package` attribute.
    ManifestMissingPackage,
}

#[derive(Debug)]
pub struct Entry {
    /// Entry name bytes (ZIP stores the name as bytes; Android uses UTF-8).
    pub name: Vec<u8>,
    /// General-purpose flag bits from the central directory.
    pub flags: u16,
    /// Compression method: 0 (stored) or 8 (DEFLATE) when supported.
    pub method: u16,
    /// Declared CRC-32 of the uncompressed bytes.
    pub crc32: u32,
    /// Size of the compressed bytes.
    pub compressed_size: u32,
    /// Size of the uncompressed bytes.
    pub uncompressed_size: u32,
    /// Offset of this entry's local file header from the start of the archive.
    pub local_header_offset: u32,
}

/// A parsed ZIP central directory; extraction reads the borrowed archive bytes.
pub struct Archive<'a> {
    data: &'a [u8],
    entries: Vec<Entry>,
}

fn u16_at(data: &[u8], at: usize) -> Option<u16> {
    data.get(at..at + 2)
        .map(|bytes| u16::from_le_bytes([bytes[0], bytes[1]]))
}

fn u32_at(data: &[u8], at: usize) -> Option<u32> {
    data.get(at..at + 4).map(|bytes| {
        u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]])
    })
}

impl<'a> Archive<'a> {
    /// Parses the End of Central Directory and every central-directory entry.
    pub fn new(data: &'a [u8]) -> Result<Self, ApkError> {
        if data.len() < 22 {
            return Err(ApkError::TooShort);
        }
        let mut eocd: Option<usize> = None;
        let mut pos = data.len() - 22;
        let lowest = data.len().saturating_sub(22 + 65535);
        loop {
            if u32_at(data, pos) == Some(EOCD_SIGNATURE) {
                let comment_len = u16_at(data, pos + 20).ok_or(ApkError::TooShort)? as usize;
                if pos
                    .checked_add(22)
                    .and_then(|end| end.checked_add(comment_len))
                    == Some(data.len())
                {
                    eocd = Some(pos);
                    break;
                }
            }
            if pos == lowest {
                break;
            }
            pos -= 1;
        }
        let eocd = eocd.ok_or(ApkError::NoEndOfCentralDirectory)?;

        let disk_number = u16_at(data, eocd + 4).ok_or(ApkError::TooShort)?;
        let cd_disk = u16_at(data, eocd + 6).ok_or(ApkError::TooShort)?;
        let entries_on_disk = u16_at(data, eocd + 8).ok_or(ApkError::TooShort)?;
        let total_entries = u16_at(data, eocd + 10).ok_or(ApkError::TooShort)?;
        let cd_size = u32_at(data, eocd + 12).ok_or(ApkError::TooShort)?;
        let cd_offset = u32_at(data, eocd + 16).ok_or(ApkError::TooShort)?;

        if total_entries == 0xFFFF || cd_size == 0xFFFF_FFFF || cd_offset == 0xFFFF_FFFF {
            return Err(ApkError::Zip64Unsupported);
        }
        if disk_number != 0 || cd_disk != 0 || entries_on_disk != total_entries {
            return Err(ApkError::MultiDiskUnsupported);
        }
        let cd_start = cd_offset as usize;
        let cd_end = cd_start
            .checked_add(cd_size as usize)
            .ok_or(ApkError::BadCentralDirectory)?;
        if cd_end > data.len() || cd_end > eocd || cd_start > cd_end {
            return Err(ApkError::BadCentralDirectory);
        }

        let mut entries = Vec::new();
        let mut at = cd_start;
        for _ in 0..total_entries {
            if u32_at(data, at) != Some(CENTRAL_SIGNATURE) {
                return Err(ApkError::BadCentralDirectory);
            }
            let flags = u16_at(data, at + 8).ok_or(ApkError::BadCentralDirectory)?;
            let method = u16_at(data, at + 10).ok_or(ApkError::BadCentralDirectory)?;
            let crc32 = u32_at(data, at + 16).ok_or(ApkError::BadCentralDirectory)?;
            let compressed_size = u32_at(data, at + 20).ok_or(ApkError::BadCentralDirectory)?;
            let uncompressed_size = u32_at(data, at + 24).ok_or(ApkError::BadCentralDirectory)?;
            let name_len = u16_at(data, at + 28).ok_or(ApkError::BadCentralDirectory)? as usize;
            let extra_len = u16_at(data, at + 30).ok_or(ApkError::BadCentralDirectory)? as usize;
            let comment_len = u16_at(data, at + 32).ok_or(ApkError::BadCentralDirectory)? as usize;
            let disk_start = u16_at(data, at + 34).ok_or(ApkError::BadCentralDirectory)?;
            let local_header_offset =
                u32_at(data, at + 42).ok_or(ApkError::BadCentralDirectory)?;

            if compressed_size == 0xFFFF_FFFF
                || uncompressed_size == 0xFFFF_FFFF
                || local_header_offset == 0xFFFF_FFFF
            {
                return Err(ApkError::Zip64Unsupported);
            }
            if disk_start != 0 {
                return Err(ApkError::MultiDiskUnsupported);
            }
            let name_start = at
                .checked_add(46)
                .ok_or(ApkError::BadCentralDirectory)?;
            let name_end = name_start
                .checked_add(name_len)
                .ok_or(ApkError::BadCentralDirectory)?;
            let next = name_end
                .checked_add(extra_len)
                .and_then(|value| value.checked_add(comment_len))
                .ok_or(ApkError::BadCentralDirectory)?;
            if name_end > cd_end || next > cd_end || name_len == 0 {
                return Err(ApkError::BadEntry);
            }
            let name = data
                .get(name_start..name_end)
                .ok_or(ApkError::BadEntry)?
                .to_vec();
            if entries.iter().any(|entry: &Entry| entry.name == name) {
                return Err(ApkError::DuplicateEntry);
            }
            entries.push(Entry {
                name,
                flags,
                method,
                crc32,
                compressed_size,
                uncompressed_size,
                local_header_offset,
            });
            at = next;
        }
        if at != cd_end {
            return Err(ApkError::BadCentralDirectory);
        }

        Ok(Archive { data, entries })
    }

    /// All central-directory entries, in archive order.
    pub fn entries(&self) -> &[Entry] {
        &self.entries
    }

    /// Finds an entry by its exact name bytes.
    pub fn entry(&self, name: &[u8]) -> Option<&Entry> {
        self.entries.iter().find(|entry| entry.name == name)
    }

    /// Extracts one entry, verifying its declared size and CRC-32.
    pub fn extract(&self, name: &[u8]) -> Result<Vec<u8>, ApkError> {
        let entry = self.entry(name).ok_or(ApkError::MissingEntry)?;
        self.extract_entry(entry)
    }

    fn extract_entry(&self, entry: &Entry) -> Result<Vec<u8>, ApkError> {
        if entry.flags & 0x0001 != 0 {
            return Err(ApkError::Encrypted);
        }
        let local = entry.local_header_offset as usize;
        if u32_at(self.data, local) != Some(LOCAL_SIGNATURE) {
            return Err(ApkError::BadLocalHeader);
        }
        let flags = u16_at(self.data, local + 6).ok_or(ApkError::BadLocalHeader)?;
        let method = u16_at(self.data, local + 8).ok_or(ApkError::BadLocalHeader)?;
        let name_len = u16_at(self.data, local + 26).ok_or(ApkError::BadLocalHeader)? as usize;
        let extra_len = u16_at(self.data, local + 28).ok_or(ApkError::BadLocalHeader)? as usize;
        if flags & 0x0001 != 0 {
            return Err(ApkError::Encrypted);
        }
        if method != entry.method {
            return Err(ApkError::BadLocalHeader);
        }
        let name_start = local.checked_add(30).ok_or(ApkError::BadLocalHeader)?;
        let name_end = name_start
            .checked_add(name_len)
            .ok_or(ApkError::BadLocalHeader)?;
        if self.data.get(name_start..name_end) != Some(entry.name.as_slice()) {
            return Err(ApkError::BadLocalHeader);
        }
        let data_start = name_end
            .checked_add(extra_len)
            .ok_or(ApkError::BadLocalHeader)?;
        let data_end = data_start
            .checked_add(entry.compressed_size as usize)
            .ok_or(ApkError::BadCompressedData)?;
        let compressed = self
            .data
            .get(data_start..data_end)
            .ok_or(ApkError::BadCompressedData)?;

        let out = match entry.method {
            METHOD_STORED => {
                if entry.compressed_size != entry.uncompressed_size {
                    return Err(ApkError::LengthMismatch);
                }
                compressed.to_vec()
            }
            METHOD_DEFLATE => inflate(compressed, entry.uncompressed_size as usize)?,
            other => return Err(ApkError::UnsupportedMethod(other)),
        };
        if out.len() != entry.uncompressed_size as usize {
            return Err(ApkError::LengthMismatch);
        }
        let actual = crypto::crc32(&out);
        if actual != entry.crc32 {
            return Err(ApkError::CrcMismatch(entry.crc32, actual));
        }
        Ok(out)
    }
}

// ---- raw DEFLATE (RFC 1951) ------------------------------------------------

struct Bits<'a> {
    data: &'a [u8],
    pos: usize,
    buffer: u32,
    count: u32,
}

impl<'a> Bits<'a> {
    fn need(&mut self, n: u32) -> Option<()> {
        while self.count < n {
            let byte = *self.data.get(self.pos)?;
            self.pos += 1;
            self.buffer |= (byte as u32) << self.count;
            self.count += 8;
        }
        Some(())
    }

    fn bits(&mut self, n: u32) -> Option<u32> {
        if n == 0 {
            return Some(0);
        }
        self.need(n)?;
        let value = self.buffer & ((1u32 << n) - 1);
        self.buffer >>= n;
        self.count -= n;
        Some(value)
    }

    fn bit(&mut self) -> Option<u32> {
        self.bits(1)
    }

    /// Drops partial bits so the next read starts on a byte boundary.
    fn align(&mut self) {
        let drop = self.count % 8;
        self.buffer >>= drop;
        self.count -= drop;
    }
}

struct Huffman {
    counts: [u16; 16],
    symbols: Vec<u16>,
}

impl Huffman {
    fn build(lengths: &[u8]) -> Option<Self> {
        let mut counts = [0u16; 16];
        for &length in lengths {
            if length > 15 {
                return None;
            }
            if length > 0 {
                counts[length as usize] = counts[length as usize].checked_add(1)?;
            }
        }
        let mut left: i32 = 1;
        for len in 1..=15usize {
            left <<= 1;
            left -= counts[len] as i32;
            if left < 0 {
                return None;
            }
        }
        let total: usize = counts.iter().map(|&count| count as usize).sum();
        let mut symbols = vec![0u16; total];
        let mut offsets = [0usize; 16];
        let mut next = 0usize;
        for len in 1..=15usize {
            offsets[len] = next;
            next += counts[len] as usize;
        }
        for (symbol, &length) in lengths.iter().enumerate() {
            if length > 0 {
                let slot = offsets
                    .get_mut(length as usize)
                    .ok_or(())
                    .ok()?;
                let index = *slot;
                let target = symbols.get_mut(index)?;
                *target = symbol as u16;
                *slot = index.checked_add(1)?;
            }
        }
        Some(Huffman { counts, symbols })
    }

    fn decode(&self, bits: &mut Bits) -> Option<u16> {
        let mut code: i32 = 0;
        let mut first: i32 = 0;
        let mut index: usize = 0;
        for len in 1..=15usize {
            code |= bits.bit()? as i32;
            let count = *self.counts.get(len)? as i32;
            if code >= first {
                let delta = code - first;
                if delta < count {
                    return self.symbols.get(index + delta as usize).copied();
                }
            }
            index += count as usize;
            first = (first + count) << 1;
            code <<= 1;
        }
        None
    }
}

const LEN_BASE: [u16; 29] = [
    3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67,
    83, 99, 115, 131, 163, 195, 227, 258,
];
const LEN_EXTRA: [u32; 29] = [
    0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5,
    5, 5, 5, 0,
];
const DIST_BASE: [u16; 30] = [
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769,
    1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577,
];
const DIST_EXTRA: [u32; 30] = [
    0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10,
    11, 11, 12, 12, 13, 13,
];
const CODE_LENGTH_ORDER: [usize; 19] = [
    16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15,
];

fn fixed_trees() -> Result<(Huffman, Huffman), ApkError> {
    let mut lit_lengths = [0u8; 288];
    for (symbol, slot) in lit_lengths.iter_mut().enumerate() {
        *slot = match symbol {
            0..=143 => 8,
            144..=255 => 9,
            256..=279 => 7,
            _ => 8,
        };
    }
    let dist_lengths = [5u8; 32];
    let lit = Huffman::build(&lit_lengths).ok_or(ApkError::BadDeflate("bad fixed literal tree"))?;
    let dist = Huffman::build(&dist_lengths).ok_or(ApkError::BadDeflate("bad fixed distance tree"))?;
    Ok((lit, dist))
}

fn dynamic_trees(bits: &mut Bits) -> Result<(Huffman, Huffman), ApkError> {
    let hlit = bits.bits(5).ok_or(ApkError::BadDeflate("truncated HLIT"))? as usize + 257;
    let hdist = bits.bits(5).ok_or(ApkError::BadDeflate("truncated HDIST"))? as usize + 1;
    let hclen = bits.bits(4).ok_or(ApkError::BadDeflate("truncated HCLEN"))? as usize + 4;
    if hlit > 286 || hdist > 30 || hclen > 19 {
        return Err(ApkError::BadDeflate("dynamic header count out of range"));
    }
    let mut code_lengths = [0u8; 19];
    for &order_index in CODE_LENGTH_ORDER.iter().take(hclen) {
        let length = bits.bits(3).ok_or(ApkError::BadDeflate("truncated code lengths"))?;
        let slot = code_lengths
            .get_mut(order_index)
            .ok_or(ApkError::BadDeflate("code-length index out of range"))?;
        *slot = length as u8;
    }
    let code_length_tree =
        Huffman::build(&code_lengths).ok_or(ApkError::BadDeflate("bad code-length tree"))?;
    let total = hlit + hdist;
    let mut lengths = vec![0u8; total];
    let mut index = 0usize;
    while index < total {
        let symbol = code_length_tree
            .decode(bits)
            .ok_or(ApkError::BadDeflate("bad code-length symbol"))?;
        match symbol {
            0..=15 => {
                let slot = lengths
                    .get_mut(index)
                    .ok_or(ApkError::BadDeflate("code-length overflow"))?;
                *slot = symbol as u8;
                index += 1;
            }
            16 => {
                if index == 0 {
                    return Err(ApkError::BadDeflate("repeat with no previous length"));
                }
                let previous = *lengths
                    .get(index - 1)
                    .ok_or(ApkError::BadDeflate("repeat with no previous length"))?;
                let repeat =
                    bits.bits(2).ok_or(ApkError::BadDeflate("truncated repeat"))? as usize + 3;
                if index + repeat > total {
                    return Err(ApkError::BadDeflate("repeat past code table"));
                }
                for slot in lengths
                    .get_mut(index..index + repeat)
                    .ok_or(ApkError::BadDeflate("repeat past code table"))?
                {
                    *slot = previous;
                }
                index += repeat;
            }
            17 | 18 => {
                let (extra_bits, base) = if symbol == 17 { (3u32, 3usize) } else { (7u32, 11usize) };
                let repeat = bits
                    .bits(extra_bits)
                    .ok_or(ApkError::BadDeflate("truncated zero repeat"))? as usize
                    + base;
                if index + repeat > total {
                    return Err(ApkError::BadDeflate("zero repeat past code table"));
                }
                for slot in lengths
                    .get_mut(index..index + repeat)
                    .ok_or(ApkError::BadDeflate("zero repeat past code table"))?
                {
                    *slot = 0;
                }
                index += repeat;
            }
            _ => return Err(ApkError::BadDeflate("invalid code-length symbol")),
        }
    }
    if lengths.get(256).copied().unwrap_or(0) == 0 {
        return Err(ApkError::BadDeflate("missing end-of-block code"));
    }
    let lit_lengths = lengths
        .get(..hlit)
        .ok_or(ApkError::BadDeflate("literal table out of range"))?;
    let dist_lengths = lengths
        .get(hlit..)
        .ok_or(ApkError::BadDeflate("distance table out of range"))?;
    let lit = Huffman::build(lit_lengths).ok_or(ApkError::BadDeflate("bad dynamic literal tree"))?;
    let dist =
        Huffman::build(dist_lengths).ok_or(ApkError::BadDeflate("bad dynamic distance tree"))?;
    Ok((lit, dist))
}

fn push_output(out: &mut Vec<u8>, byte: u8, limit: usize) -> Result<(), ApkError> {
    if out.len() >= limit {
        return Err(ApkError::BadDeflate("output exceeds declared size"));
    }
    out.push(byte);
    Ok(())
}

fn decode_block(
    bits: &mut Bits,
    lit: &Huffman,
    dist: &Huffman,
    out: &mut Vec<u8>,
    limit: usize,
) -> Result<(), ApkError> {
    loop {
        let symbol = lit
            .decode(bits)
            .ok_or(ApkError::BadDeflate("bad literal/length code"))?;
        if symbol < 256 {
            push_output(out, symbol as u8, limit)?;
            continue;
        }
        if symbol == 256 {
            return Ok(());
        }
        let length_index = (symbol as usize)
            .checked_sub(257)
            .ok_or(ApkError::BadDeflate("invalid length symbol"))?;
        let length = *LEN_BASE
            .get(length_index)
            .ok_or(ApkError::BadDeflate("invalid length symbol"))? as usize
            + bits
                .bits(
                    *LEN_EXTRA
                        .get(length_index)
                        .ok_or(ApkError::BadDeflate("invalid length symbol"))?,
                )
                .ok_or(ApkError::BadDeflate("truncated length extra bits"))?
                as usize;
        let dist_symbol = dist
            .decode(bits)
            .ok_or(ApkError::BadDeflate("bad distance code"))? as usize;
        let distance = *DIST_BASE
            .get(dist_symbol)
            .ok_or(ApkError::BadDeflate("invalid distance symbol"))? as usize
            + bits
                .bits(
                    *DIST_EXTRA
                        .get(dist_symbol)
                        .ok_or(ApkError::BadDeflate("invalid distance symbol"))?,
                )
                .ok_or(ApkError::BadDeflate("truncated distance extra bits"))?
                as usize;
        if distance == 0 || distance > out.len() {
            return Err(ApkError::BadDeflate("distance past start of output"));
        }
        if out.len().saturating_add(length) > limit {
            return Err(ApkError::BadDeflate("output exceeds declared size"));
        }
        for _ in 0..length {
            let source = out
                .len()
                .checked_sub(distance)
                .ok_or(ApkError::BadDeflate("distance past start of output"))?;
            let byte = *out
                .get(source)
                .ok_or(ApkError::BadDeflate("distance past start of output"))?;
            out.push(byte);
        }
    }
}

/// Inflates one raw DEFLATE stream, refusing to exceed `limit` bytes.
pub fn inflate(input: &[u8], limit: usize) -> Result<Vec<u8>, ApkError> {
    let mut bits = Bits {
        data: input,
        pos: 0,
        buffer: 0,
        count: 0,
    };
    let mut out = Vec::new();
    loop {
        let final_block = bits.bit().ok_or(ApkError::BadDeflate("truncated block header"))?;
        let block_type = bits.bits(2).ok_or(ApkError::BadDeflate("truncated block header"))?;
        match block_type {
            0 => {
                bits.align();
                let len = bits.bits(16).ok_or(ApkError::BadDeflate("truncated stored header"))?;
                let nlen =
                    bits.bits(16).ok_or(ApkError::BadDeflate("truncated stored header"))?;
                if (len ^ 0xFFFF) != nlen {
                    return Err(ApkError::BadDeflate("stored length check failed"));
                }
                for _ in 0..len {
                    let byte = bits
                        .bits(8)
                        .ok_or(ApkError::BadDeflate("truncated stored block"))?;
                    push_output(&mut out, byte as u8, limit)?;
                }
            }
            1 => {
                let (lit, dist) = fixed_trees()?;
                decode_block(&mut bits, &lit, &dist, &mut out, limit)?;
            }
            2 => {
                let (lit, dist) = dynamic_trees(&mut bits)?;
                decode_block(&mut bits, &lit, &dist, &mut out, limit)?;
            }
            _ => return Err(ApkError::BadDeflate("reserved block type")),
        }
        if final_block == 1 {
            break;
        }
    }
    Ok(out)
}

// ---- binary AndroidManifest.xml (AXML) -------------------------------------

struct StringPool<'a> {
    chunk: &'a [u8],
    header_size: usize,
    strings_start: usize,
    count: u32,
    utf8: bool,
}

impl<'a> StringPool<'a> {
    fn new(chunk: &'a [u8]) -> Result<Self, ApkError> {
        if u16_at(chunk, 0) != Some(CHUNK_STRING_POOL) {
            return Err(ApkError::BadManifest);
        }
        let header_size = u16_at(chunk, 2).ok_or(ApkError::BadManifest)? as usize;
        let size = u32_at(chunk, 4).ok_or(ApkError::BadManifest)? as usize;
        if header_size < 28 || size < header_size || size > chunk.len() {
            return Err(ApkError::BadManifest);
        }
        let count = u32_at(chunk, 8).ok_or(ApkError::BadManifest)?;
        let flags = u32_at(chunk, 16).ok_or(ApkError::BadManifest)?;
        let strings_start = u32_at(chunk, 20).ok_or(ApkError::BadManifest)? as usize;
        if strings_start > size || header_size + (count as usize) * 4 > size {
            return Err(ApkError::BadManifest);
        }
        Ok(StringPool {
            chunk,
            header_size,
            strings_start,
            count,
            utf8: flags & 0x0100 != 0,
        })
    }

    fn string(&self, index: u32) -> Result<Vec<u8>, ApkError> {
        if index >= self.count {
            return Err(ApkError::BadManifest);
        }
        let offset_at = self
            .header_size
            .checked_add((index as usize) * 4)
            .ok_or(ApkError::BadManifest)?;
        let offset = u32_at(self.chunk, offset_at).ok_or(ApkError::BadManifest)? as usize;
        let start = self
            .strings_start
            .checked_add(offset)
            .ok_or(ApkError::BadManifest)?;
        if self.utf8 {
            let (_, after_len) = read_utf8_length(self.chunk, start)?;
            let (byte_len, after_byte_len) = read_utf8_length(self.chunk, after_len)?;
            let end = after_byte_len
                .checked_add(byte_len)
                .ok_or(ApkError::BadManifest)?;
            let bytes = self.chunk.get(after_byte_len..end).ok_or(ApkError::BadManifest)?;
            if self.chunk.get(end) != Some(&0) {
                return Err(ApkError::BadManifest);
            }
            if core::str::from_utf8(bytes).is_err() {
                return Err(ApkError::BadManifest);
            }
            Ok(bytes.to_vec())
        } else {
            let mut at = start;
            let mut units = u16_at(self.chunk, at).ok_or(ApkError::BadManifest)? as usize;
            at += 2;
            if units & 0x8000 != 0 {
                let low = units & 0x7FFF;
                let high = u16_at(self.chunk, at).ok_or(ApkError::BadManifest)? as usize;
                at += 2;
                units = (low << 16) | high;
            }
            let bytes_needed = units.checked_mul(2).ok_or(ApkError::BadManifest)?;
            let end = at.checked_add(bytes_needed).ok_or(ApkError::BadManifest)?;
            let raw = self.chunk.get(at..end).ok_or(ApkError::BadManifest)?;
            if self.chunk.get(end) != Some(&0) || self.chunk.get(end + 1) != Some(&0) {
                return Err(ApkError::BadManifest);
            }
            let mut decoded: Vec<u16> = Vec::with_capacity(units);
            for pair in raw.chunks_exact(2) {
                decoded.push(u16::from_le_bytes([pair[0], pair[1]]));
            }
            let mut out = String::new();
            for item in core::char::decode_utf16(decoded.into_iter()) {
                let ch = item.map_err(|_| ApkError::BadManifest)?;
                out.push(ch);
            }
            Ok(out.into_bytes())
        }
    }
}

fn read_utf8_length(data: &[u8], at: usize) -> Result<(usize, usize), ApkError> {
    let first = *data.get(at).ok_or(ApkError::BadManifest)?;
    if first & 0x80 == 0 {
        Ok((first as usize, at + 1))
    } else {
        let second = *data.get(at + 1).ok_or(ApkError::BadManifest)?;
        Ok(((((first & 0x7F) as usize) << 8) | second as usize, at + 2))
    }
}

/// One typed attribute of a compiled manifest element.
#[derive(Debug, PartialEq, Eq)]
pub enum ManifestValue {
    String(Vec<u8>),
    Integer(i64),
    Boolean(bool),
    /// Any other AXML data type, kept as its type byte and raw data word.
    Other(u8, u32),
}

#[derive(Debug, PartialEq, Eq)]
pub struct ManifestAttribute {
    /// Namespace URI, or `None` when the attribute has no namespace.
    pub namespace: Option<Vec<u8>>,
    pub name: Vec<u8>,
    pub value: ManifestValue,
}

#[derive(Debug, PartialEq, Eq)]
pub struct ManifestElement {
    pub name: Vec<u8>,
    pub attributes: Vec<ManifestAttribute>,
    pub children: Vec<ManifestElement>,
}

impl ManifestElement {
    fn string_attribute(&self, namespace: Option<&[u8]>, name: &[u8]) -> Option<&[u8]> {
        for attribute in &self.attributes {
            if attribute.name == name && attribute.namespace.as_deref() == namespace {
                if let ManifestValue::String(value) = &attribute.value {
                    return Some(value);
                }
            }
        }
        None
    }
}

/// The root element of a compiled manifest, its `package` attribute and the
/// element tree parsed from the binary XML document.
#[derive(Debug, PartialEq, Eq)]
pub struct Manifest {
    pub element: Vec<u8>,
    pub package: Vec<u8>,
    pub root: ManifestElement,
}

impl Manifest {
    /// Returns the fully qualified class name of the first `<activity>` under
    /// `<application>` whose `<intent-filter>` has both a MAIN `<action>` and
    /// a LAUNCHER `<category>`. A name starting with `.` is prefixed with the
    /// package; a name with no `.` also gets a package prefix.
    pub fn launchable_activity(&self) -> Option<Vec<u8>> {
        let android = b"http://schemas.android.com/apk/res/android";
        let action_name = b"android.intent.action.MAIN";
        let category_name = b"android.intent.category.LAUNCHER";
        let application = self
            .root
            .children
            .iter()
            .find(|child| child.name == b"application")?;
        for activity in application
            .children
            .iter()
            .filter(|child| child.name == b"activity")
        {
            let is_launcher = activity.children.iter().any(|filter| {
                filter.name == b"intent-filter"
                    && filter.children.iter().any(|action| {
                        action.name == b"action"
                            && action.string_attribute(Some(android), b"name")
                                == Some(action_name.as_slice())
                    })
                    && filter.children.iter().any(|category| {
                        category.name == b"category"
                            && category.string_attribute(Some(android), b"name")
                                == Some(category_name.as_slice())
                    })
            });
            if !is_launcher {
                continue;
            }
            if let Some(name) = activity.string_attribute(Some(android), b"name") {
                return Some(expand_activity_name(&self.package, name));
            }
        }
        None
    }
}

fn expand_activity_name(package: &[u8], name: &[u8]) -> Vec<u8> {
    if name.first() == Some(&b'.') {
        let mut out = Vec::with_capacity(package.len() + name.len());
        out.extend_from_slice(package);
        out.extend_from_slice(name);
        out
    } else if !name.contains(&b'.') {
        let mut out = Vec::with_capacity(package.len() + 1 + name.len());
        out.extend_from_slice(package);
        out.push(b'.');
        out.extend_from_slice(name);
        out
    } else {
        name.to_vec()
    }
}

/// Builds the DEX class descriptor (`Lname;`) for a dotted class name.
pub fn class_descriptor(dotted_name: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(dotted_name.len() + 2);
    out.push(b'L');
    for byte in dotted_name {
        out.push(if *byte == b'.' { b'/' } else { *byte });
    }
    out.push(b';');
    out
}

fn parse_manifest_attributes(
    pool: &StringPool,
    chunk: &[u8],
) -> Result<Vec<ManifestAttribute>, ApkError> {
    if u16_at(chunk, 2).ok_or(ApkError::BadManifest)? as usize > chunk.len() {
        return Err(ApkError::BadManifest);
    }
    let attribute_start = u16_at(chunk, 24).ok_or(ApkError::BadManifest)? as usize;
    let attribute_size = u16_at(chunk, 26).ok_or(ApkError::BadManifest)? as usize;
    let attribute_count = u16_at(chunk, 28).ok_or(ApkError::BadManifest)? as usize;
    if attribute_size < 20 {
        return Err(ApkError::BadManifest);
    }
    let attribute_base = 16usize
        .checked_add(attribute_start)
        .ok_or(ApkError::BadManifest)?;
    let attribute_end = attribute_base
        .checked_add(
            attribute_size
                .checked_mul(attribute_count)
                .ok_or(ApkError::BadManifest)?,
        )
        .ok_or(ApkError::BadManifest)?;
    if attribute_end > chunk.len() {
        return Err(ApkError::BadManifest);
    }
    let mut attributes = Vec::with_capacity(attribute_count);
    for index in 0..attribute_count {
        let base = attribute_base + index * attribute_size;
        let namespace_index = u32_at(chunk, base).ok_or(ApkError::BadManifest)?;
        let name_index = u32_at(chunk, base + 4).ok_or(ApkError::BadManifest)?;
        let raw_value = u32_at(chunk, base + 8).ok_or(ApkError::BadManifest)?;
        let data_type = *chunk.get(base + 15).ok_or(ApkError::BadManifest)?;
        let data = u32_at(chunk, base + 16).ok_or(ApkError::BadManifest)?;
        let namespace = if namespace_index == 0xFFFF_FFFF {
            None
        } else {
            Some(pool.string(namespace_index)?)
        };
        let name = pool.string(name_index)?;
        let value = if data_type == TYPE_STRING {
            ManifestValue::String(pool.string(data)?)
        } else if raw_value != 0xFFFF_FFFF {
            ManifestValue::String(pool.string(raw_value)?)
        } else {
            match data_type {
                0x10 => ManifestValue::Integer(data as i32 as i64),
                0x11 => ManifestValue::Integer(data as i64),
                0x12 => ManifestValue::Boolean(data != 0),
                other => ManifestValue::Other(other, data),
            }
        };
        attributes.push(ManifestAttribute {
            namespace,
            name,
            value,
        });
    }
    Ok(attributes)
}

fn parse_manifest_element(
    pool: &StringPool,
    chunks: &[&[u8]],
    at: &mut usize,
    depth: u32,
) -> Result<ManifestElement, ApkError> {
    if depth > 64 {
        return Err(ApkError::BadManifest);
    }
    let chunk = *chunks.get(*at).ok_or(ApkError::BadManifest)?;
    *at += 1;
    if u16_at(chunk, 0) != Some(CHUNK_START_ELEMENT) {
        return Err(ApkError::BadManifest);
    }
    let name = pool.string(u32_at(chunk, 20).ok_or(ApkError::BadManifest)?)?;
    let attributes = parse_manifest_attributes(pool, chunk)?;
    let mut children = Vec::new();
    loop {
        let next = *chunks.get(*at).ok_or(ApkError::BadManifest)?;
        match u16_at(next, 0).ok_or(ApkError::BadManifest)? {
            CHUNK_START_ELEMENT => {
                children.push(parse_manifest_element(pool, chunks, at, depth + 1)?);
            }
            CHUNK_END_ELEMENT => {
                let end_name = pool.string(u32_at(next, 20).ok_or(ApkError::BadManifest)?)?;
                *at += 1;
                if end_name != name {
                    return Err(ApkError::BadManifest);
                }
                return Ok(ManifestElement {
                    name,
                    attributes,
                    children,
                });
            }
            _ => return Err(ApkError::BadManifest),
        }
    }
}

/// Parses a compiled (binary) `AndroidManifest.xml` into its root element tree
/// and answers the root element and `package` attribute.
pub fn parse_manifest(data: &[u8]) -> Result<Manifest, ApkError> {
    if u16_at(data, 0) != Some(CHUNK_XML) {
        return Err(ApkError::BadManifest);
    }
    let root_header = u16_at(data, 2).ok_or(ApkError::BadManifest)? as usize;
    let root_size = u32_at(data, 4).ok_or(ApkError::BadManifest)? as usize;
    if root_header < 8 || root_size < root_header || root_size > data.len() {
        return Err(ApkError::BadManifest);
    }
    let root = data.get(..root_size).ok_or(ApkError::BadManifest)?;

    let mut pool: Option<StringPool> = None;
    let mut element_chunks: Vec<&[u8]> = Vec::new();
    let mut at = root_header;
    while at + 8 <= root.len() {
        let chunk_type = u16_at(root, at).ok_or(ApkError::BadManifest)?;
        let header_size = u16_at(root, at + 2).ok_or(ApkError::BadManifest)? as usize;
        let chunk_size = u32_at(root, at + 4).ok_or(ApkError::BadManifest)? as usize;
        if header_size < 8 || chunk_size < header_size {
            return Err(ApkError::BadManifest);
        }
        let end = at.checked_add(chunk_size).ok_or(ApkError::BadManifest)?;
        let chunk = root.get(at..end).ok_or(ApkError::BadManifest)?;
        if chunk_type == CHUNK_STRING_POOL && pool.is_none() {
            pool = Some(StringPool::new(chunk)?);
        } else if chunk_type == CHUNK_START_ELEMENT || chunk_type == CHUNK_END_ELEMENT {
            if pool.is_none() {
                return Err(ApkError::BadManifest);
            }
            element_chunks.push(chunk);
        }
        at = end;
    }
    if at != root.len() {
        return Err(ApkError::BadManifest);
    }
    let pool = pool.ok_or(ApkError::BadManifest)?;
    if element_chunks.is_empty() {
        return Err(ApkError::BadManifest);
    }
    let mut cursor = 0usize;
    let root_element = parse_manifest_element(&pool, &element_chunks, &mut cursor, 0)?;
    if cursor != element_chunks.len() || root_element.name != b"manifest" {
        return Err(ApkError::BadManifest);
    }
    let package = root_element
        .string_attribute(None, b"package")
        .map(|value| value.to_vec())
        .ok_or(ApkError::ManifestMissingPackage)?;
    if package.is_empty() {
        return Err(ApkError::ManifestMissingPackage);
    }
    Ok(Manifest {
        element: root_element.name.clone(),
        package,
        root: root_element,
    })
}

/// APK-level helpers over [`Archive`].
pub struct Apk<'a> {
    archive: Archive<'a>,
}

impl<'a> Apk<'a> {
    pub fn new(data: &'a [u8]) -> Result<Self, ApkError> {
        Ok(Apk {
            archive: Archive::new(data)?,
        })
    }

    pub fn archive(&self) -> &Archive<'a> {
        &self.archive
    }

    /// Extracts and parses `AndroidManifest.xml`.
    pub fn manifest(&self) -> Result<Manifest, ApkError> {
        let bytes = self.archive.extract(b"AndroidManifest.xml")?;
        parse_manifest(&bytes)
    }

    /// Extracts the APK's primary `classes.dex`.
    pub fn primary_dex(&self) -> Result<Vec<u8>, ApkError> {
        self.archive.extract(b"classes.dex")
    }
}
