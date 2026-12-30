//! What only some disks can do: copies that take no space, and links that lead to a folder.

use std::io;
use std::path::Path;

pub use system::{can_clone, clone_file, link_folder};

#[cfg(windows)]
mod system {
    use super::*;
    use std::ffi::c_void;
    use std::fs::{self, File, OpenOptions};
    use std::os::windows::fs::OpenOptionsExt;
    use std::os::windows::io::AsRawHandle;
    use windows::core::PCWSTR;
    use windows::Win32::Foundation::{GENERIC_WRITE, HANDLE};
    use windows::Win32::Storage::FileSystem::{GetVolumeInformationW, GetVolumePathNameW, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT};
    use windows::Win32::System::Ioctl::{DUPLICATE_EXTENTS_DATA, FSCTL_DUPLICATE_EXTENTS_TO_FILE, FSCTL_SET_REPARSE_POINT};
    use windows::Win32::System::IO::DeviceIoControl;

    const CLONES_BLOCKS: u32 = 0x0800_0000;
    /// Larger than the units of every disk, and what is copied at once is a multiple of it.
    const UNIT: u64 = 65536;
    const AT_ONCE: u64 = 1 << 30;

    fn wide(path: &Path) -> Vec<u16> {
        path.to_string_lossy().encode_utf16().chain([0]).collect()
    }

    fn volume(path: &Path) -> Option<Vec<u16>> {
        let mut name = vec![0u16; 1024];
        unsafe { GetVolumePathNameW(PCWSTR(wide(path).as_ptr()), &mut name).ok()? };
        Some(name)
    }

    /// Whether files of the first folder can be cloned into the second one.
    pub fn can_clone(from: &Path, to: &Path) -> bool {
        let (Some(first), Some(second)) = (volume(from), volume(to)) else { return false };
        let mut flags = 0;
        let is_known = unsafe { GetVolumeInformationW(PCWSTR(first.as_ptr()), None, None, None, Some(&mut flags), None) }.is_ok();
        first == second && is_known && flags & CLONES_BLOCKS != 0
    }

    fn control(file: &File, code: u32, input: *const c_void, length: usize) -> io::Result<()> {
        let mut count = 0;
        unsafe { DeviceIoControl(HANDLE(file.as_raw_handle()), code, Some(input), length as u32, None, 0, Some(&mut count), None) }.map_err(io::Error::from)
    }

    pub fn clone_file(from: &Path, to: &Path) -> io::Result<()> {
        if !can_clone(from.parent().unwrap_or(from), to.parent().unwrap_or(to)) {
            return Err(io::ErrorKind::Unsupported.into());
        }
        let source = File::open(from)?;
        let info = source.metadata()?;
        let target = OpenOptions::new().read(true).write(true).create_new(true).open(to)?;
        let clone = || {
            target.set_len(info.len())?;
            let mut done = 0;
            while done < info.len() {
                let count = (info.len() - done).div_ceil(UNIT).saturating_mul(UNIT).min(AT_ONCE);
                let part = DUPLICATE_EXTENTS_DATA {
                    FileHandle: HANDLE(source.as_raw_handle()),
                    SourceFileOffset: done as i64,
                    TargetFileOffset: done as i64,
                    ByteCount: count as i64,
                };
                control(&target, FSCTL_DUPLICATE_EXTENTS_TO_FILE, (&raw const part).cast(), std::mem::size_of_val(&part))?;
                done += count;
            }
            target.set_modified(info.modified()?)
        };
        let result = clone();
        if result.is_err() {
            drop(target);
            let _ = fs::remove_file(to);
        }
        result
    }

    /// A junction, because a link would need more rights than most people have.
    pub fn link_folder(target: &Path, link: &Path) -> io::Result<()> {
        const MOUNT_POINT: u32 = 0xA000_0003;
        let name = crate::path::plain(target);
        let (inner, shown): (Vec<u16>, Vec<u16>) = (format!(r"\??\{name}").encode_utf16().collect(), name.encode_utf16().collect());
        let sizes = [0, inner.len() * 2, inner.len() * 2 + 2, shown.len() * 2];
        let names: Vec<u16> = inner.iter().copied().chain([0]).chain(shown.iter().copied()).chain([0]).collect();
        let mut data = MOUNT_POINT.to_le_bytes().to_vec();
        data.extend(((8 + names.len() * 2) as u16).to_le_bytes());
        data.extend([0, 0]);
        data.extend(sizes.into_iter().flat_map(|size| (size as u16).to_le_bytes()));
        data.extend(names.into_iter().flat_map(u16::to_le_bytes));
        fs::create_dir(link)?;
        let place = || {
            let flags = FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS;
            let folder = OpenOptions::new().access_mode(GENERIC_WRITE.0).custom_flags(flags.0).open(link)?;
            control(&folder, FSCTL_SET_REPARSE_POINT, data.as_ptr().cast(), data.len())
        };
        let result = place();
        if result.is_err() {
            let _ = fs::remove_dir(link);
        }
        result
    }
}

#[cfg(unix)]
mod system {
    use super::*;
    use std::fs::{self, File};
    use std::os::fd::AsRawFd;
    use std::os::unix::fs::MetadataExt;

    /// `_IOW(0x94, 9, int)`, the same on every processor this runs on.
    const FICLONE: u32 = 0x4004_9409;

    /// Whether files of the first folder can be cloned into the second one.
    pub fn can_clone(from: &Path, to: &Path) -> bool {
        let disk = |path: &Path| path.metadata().ok().map(|info| info.dev());
        if disk(from).is_none() || disk(from) != disk(to) {
            return false;
        }
        let [first, second] = ["one", "two"].map(|name| to.join(format!(".clone-{}-{name}", uuid::Uuid::new_v4())));
        let works = fs::write(&first, b"x").and_then(|()| clone_file(&first, &second)).is_ok();
        for file in [first, second] {
            let _ = fs::remove_file(file);
        }
        works
    }

    pub fn clone_file(from: &Path, to: &Path) -> io::Result<()> {
        let source = File::open(from)?;
        let info = source.metadata()?;
        let target = File::options().write(true).create_new(true).open(to)?;
        let clone = || {
            if unsafe { libc::ioctl(target.as_raw_fd(), FICLONE as _, source.as_raw_fd()) } != 0 {
                return Err(io::Error::last_os_error());
            }
            target.set_permissions(info.permissions())?;
            target.set_modified(info.modified()?)
        };
        let result = clone();
        if result.is_err() {
            let _ = fs::remove_file(to);
        }
        result
    }

    pub fn link_folder(target: &Path, link: &Path) -> io::Result<()> {
        std::os::unix::fs::symlink(target, link)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::path::{remove_all, TemporaryFolder};
    use std::fs;

    #[test]
    fn a_link_leads_to_the_folder_and_removing_it_leaves_the_folder_alone() {
        let folder = TemporaryFolder::new("engine-link").unwrap();
        let (real, copy) = (folder.path().join("real"), folder.path().join("copy"));
        fs::create_dir_all(real.join("inner")).unwrap();
        fs::write(real.join("inner/a.txt"), "a").unwrap();
        fs::create_dir(&copy).unwrap();
        link_folder(&real, &copy.join("link")).unwrap();
        assert_eq!(fs::read_to_string(copy.join("link/inner/a.txt")).unwrap(), "a");
        assert!(crate::files::is_link(&copy.join("link")) && !crate::files::is_folder(&copy.join("link")));
        assert!(remove_all(&copy) && !copy.exists());
        assert!(real.join("inner/a.txt").is_file());
    }

    #[test]
    fn a_file_is_cloned_where_the_disk_can_do_it() {
        let folder = TemporaryFolder::new("engine-clone").unwrap();
        let (first, second) = (folder.path().join("a"), folder.path().join("b"));
        fs::write(&first, vec![7; 100_000]).unwrap();
        let result = clone_file(&first, &second);
        assert_eq!(result.is_ok(), can_clone(folder.path(), folder.path()));
        assert_eq!(second.exists(), result.is_ok());
        assert!(!second.exists() || fs::read(&second).unwrap() == fs::read(&first).unwrap());
    }
}
