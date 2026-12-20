//! A writable in-memory filesystem for the live session.
//!
//! The live discs are read-only, so a boot had no place to keep a file.
//! This module is the smallest real filesystem the shell needs: named
//! files held on the kernel heap, bounded in count, name length, file
//! size and total bytes. Files last for the boot (the memory is not
//! persisted) and survive closing the shell's file console.
//!
//! Operations are whole-file: `write` creates or replaces a file, `read`
//! copies one out, `remove` deletes one, `list` names them with sizes.
//! Every refusal is typed (`FsError`) and reported by name, never a
//! silent drop or a panic.

use alloc::vec::Vec;
use spin::Mutex;

/// Longest file name, in bytes.
pub const MAX_NAME_BYTES: usize = 32;
/// Longest file content, in bytes.
pub const MAX_FILE_BYTES: usize = 4096;
/// Most files the filesystem holds at once.
pub const MAX_FILES: usize = 16;
/// Most bytes across all files at once.
pub const MAX_TOTAL_BYTES: usize = 32 * 1024;

pub struct File {
    pub name: Vec<u8>,
    pub data: Vec<u8>,
}

pub struct Entry {
    pub name: Vec<u8>,
    pub len: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FsError {
    NameEmpty,
    NameTooLong,
    NameByte,
    TooManyFiles,
    FileTooLarge,
    NoSpace,
    NotFound,
}

impl FsError {
    pub fn as_str(self) -> &'static str {
        match self {
            FsError::NameEmpty => "file name is empty",
            FsError::NameTooLong => "file name is too long",
            FsError::NameByte => "file name has a control byte",
            FsError::TooManyFiles => "file table is full",
            FsError::FileTooLarge => "file is too large",
            FsError::NoSpace => "filesystem has no space",
            FsError::NotFound => "not found",
        }
    }
}

static FILES: Mutex<Vec<File>> = Mutex::new(Vec::new());

fn check_name(name: &[u8]) -> Result<(), FsError> {
    if name.is_empty() {
        return Err(FsError::NameEmpty);
    }
    if name.len() > MAX_NAME_BYTES {
        return Err(FsError::NameTooLong);
    }
    if name.iter().any(|&byte| byte < 0x21 || byte > 0x7e) {
        return Err(FsError::NameByte);
    }
    Ok(())
}

/// Writes `data` to `name`, replacing an existing file of that name.
/// Returns the number of bytes stored.
pub fn write(name: &[u8], data: &[u8]) -> Result<usize, FsError> {
    check_name(name)?;
    if data.len() > MAX_FILE_BYTES {
        return Err(FsError::FileTooLarge);
    }
    let mut files = FILES.lock();
    let existing = files.iter().position(|file| file.name.as_slice() == name);
    let used: usize = files
        .iter()
        .filter(|file| file.name.as_slice() != name)
        .map(|file| file.data.len())
        .sum();
    if used.saturating_add(data.len()) > MAX_TOTAL_BYTES {
        return Err(FsError::NoSpace);
    }
    if let Some(index) = existing {
        if let Some(file) = files.get_mut(index) {
            file.data.clear();
            file.data.extend_from_slice(data);
            return Ok(data.len());
        }
        return Err(FsError::NotFound);
    }
    if files.len() >= MAX_FILES {
        return Err(FsError::TooManyFiles);
    }
    files.push(File {
        name: name.to_vec(),
        data: data.to_vec(),
    });
    Ok(data.len())
}

/// Reads a file's content. Missing files are `NotFound`.
pub fn read(name: &[u8]) -> Result<Vec<u8>, FsError> {
    check_name(name)?;
    let files = FILES.lock();
    match files.iter().find(|file| file.name.as_slice() == name) {
        Some(file) => Ok(file.data.clone()),
        None => Err(FsError::NotFound),
    }
}

/// Deletes a file. Missing files are `NotFound`.
pub fn remove(name: &[u8]) -> Result<(), FsError> {
    check_name(name)?;
    let mut files = FILES.lock();
    let before = files.len();
    files.retain(|file| file.name.as_slice() != name);
    if files.len() == before {
        Err(FsError::NotFound)
    } else {
        Ok(())
    }
}

/// Lists every file with its size, in insertion order.
pub fn list() -> Vec<Entry> {
    let files = FILES.lock();
    files
        .iter()
        .map(|file| Entry {
            name: file.name.clone(),
            len: file.data.len(),
        })
        .collect()
}

/// Total bytes held across all files.
pub fn total_bytes() -> usize {
    let files = FILES.lock();
    files.iter().map(|file| file.data.len()).sum()
}
