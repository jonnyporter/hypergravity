//! Linux tells about the files of one folder. So every folder below is listened to on its own, apart from the skipped ones.

use super::{Change, SKIPPED};
use crate::files;
use std::collections::HashMap;
use std::ffi::CString;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::thread::JoinHandle;

type Sink = Arc<dyn Fn(&[Change]) + Send + Sync>;

const WHAT: u32 = libc::IN_CREATE | libc::IN_DELETE | libc::IN_MODIFY | libc::IN_ATTRIB | libc::IN_MOVED_FROM | libc::IN_MOVED_TO | libc::IN_ONLYDIR | libc::IN_DONT_FOLLOW;

pub struct Streams {
    stop: OwnedFd,
    thread: Option<JoinHandle<()>>,
}

struct Listener {
    events: OwnedFd,
    folders: HashMap<i32, PathBuf>,
    /// Where Git keeps its own files.
    git: Vec<PathBuf>,
    has_room: bool,
}

impl Streams {
    pub fn start(roots: Vec<(String, bool)>, sink: Sink) -> Streams {
        let (events, stop) = unsafe {
            (OwnedFd::from_raw_fd(libc::inotify_init1(libc::IN_CLOEXEC | libc::IN_NONBLOCK)), OwnedFd::from_raw_fd(libc::eventfd(0, libc::EFD_CLOEXEC)))
        };
        let git = roots.iter().filter(|(_, is_git)| *is_git).map(|(root, _)| PathBuf::from(root)).collect();
        let mut listener = Listener { events, folders: HashMap::new(), git, has_room: true };
        for (root, _) in &roots {
            listener.add_all(Path::new(root));
        }
        let ended = stop.as_raw_fd();
        let thread = std::thread::spawn(move || listener.listen(ended, &sink));
        Streams { stop, thread: Some(thread) }
    }
}

impl Drop for Streams {
    fn drop(&mut self) {
        let one = 1u64;
        unsafe { libc::write(self.stop.as_raw_fd(), (&raw const one).cast(), 8) };
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

impl Listener {
    fn add(&mut self, folder: &Path) -> bool {
        let Ok(name) = CString::new(folder.as_os_str().as_encoded_bytes()) else { return false };
        let number = unsafe { libc::inotify_add_watch(self.events.as_raw_fd(), name.as_ptr(), WHAT) };
        if number >= 0 {
            self.folders.insert(number, folder.to_path_buf());
        } else if self.has_room && std::io::Error::last_os_error().raw_os_error() == Some(libc::ENOSPC) {
            self.has_room = false;
            eprintln!("There are too many folders to watch. Raise fs.inotify.max_user_watches to see all changes.");
        }
        number >= 0
    }

    fn add_all(&mut self, folder: &Path) {
        if self.git.iter().any(|git| git == folder) {
            self.add(folder);
            self.add(&folder.join("refs"));
            self.add_below(&folder.join("refs").join("heads"));
        } else {
            self.add_below(folder);
        }
    }

    fn add_below(&mut self, folder: &Path) {
        if !self.add(folder) {
            return;
        }
        for entry in std::fs::read_dir(folder).into_iter().flatten().flatten() {
            let is_wanted = !SKIPPED.contains(&entry.file_name().to_string_lossy().as_ref());
            if is_wanted && files::is_folder(&entry.path()) {
                self.add_below(&entry.path());
            }
        }
    }

    fn listen(mut self, stop: i32, sink: &Sink) {
        let mut buffer = vec![0u64; 8192];
        loop {
            let mut waits = [self.events.as_raw_fd(), stop].map(|fd| libc::pollfd { fd, events: libc::POLLIN, revents: 0 });
            unsafe { libc::poll(waits.as_mut_ptr(), 2, -1) };
            // What happened before the stop still counts.
            loop {
                let count = unsafe { libc::read(self.events.as_raw_fd(), buffer.as_mut_ptr().cast(), buffer.len() * 8) };
                if count <= 0 {
                    break;
                }
                let bytes = unsafe { std::slice::from_raw_parts(buffer.as_ptr().cast::<u8>(), count as usize) };
                let changes = self.changes(bytes);
                sink(&changes);
            }
            if waits[1].revents != 0 {
                return;
            }
        }
    }

    fn changes(&mut self, mut bytes: &[u8]) -> Vec<Change> {
        let head = std::mem::size_of::<libc::inotify_event>();
        let mut found = Vec::new();
        while bytes.len() >= head {
            let event: libc::inotify_event = unsafe { std::ptr::read_unaligned(bytes.as_ptr().cast()) };
            let end = head + event.len as usize;
            let name = bytes[head..end].split(|byte| *byte == 0).next().unwrap_or_default();
            let name = String::from_utf8_lossy(name).into_owned();
            bytes = &bytes[end..];
            if event.mask & libc::IN_Q_OVERFLOW != 0 {
                found.push(Change::Everything("/".into()));
                continue;
            }
            if event.mask & libc::IN_IGNORED != 0 {
                self.folders.remove(&event.wd);
                continue;
            }
            let Some(path) = self.folders.get(&event.wd).map(|folder| if name.is_empty() { folder.clone() } else { folder.join(&name) }) else { continue };
            let is_new = event.mask & libc::IN_ISDIR != 0 && event.mask & (libc::IN_CREATE | libc::IN_MOVED_TO) != 0;
            if is_new && (self.git.contains(&path) || (!SKIPPED.contains(&name.as_str()) && self.is_wanted(&path))) {
                self.add_all(&path);
                // Something may already be in there that nobody saw come.
                if self.git.contains(&path) {
                    found.push(Change::Path(path.join("HEAD").to_string_lossy().into_owned()));
                }
            }
            found.push(Change::Path(path.to_string_lossy().into_owned()));
        }
        found
    }

    /// Of what Git keeps for itself, only the branches.
    fn is_wanted(&self, path: &Path) -> bool {
        self.git.iter().all(|git| path.strip_prefix(git).map_or(true, |rest| rest.starts_with("refs/heads") || rest == Path::new("refs")))
    }
}
