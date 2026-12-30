//! Windows tells about every file below a folder that somebody holds open.

use super::Change;
use crate::path;
use std::fs::{File, OpenOptions};
use std::os::windows::fs::OpenOptionsExt;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::sync::mpsc::{channel, Sender};
use std::sync::Arc;
use std::thread::JoinHandle;
use std::time::Duration;
use windows::Win32::Foundation::{HANDLE, WAIT_OBJECT_0};
use windows::Win32::Storage::FileSystem::{
    ReadDirectoryChangesW, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OVERLAPPED, FILE_LIST_DIRECTORY, FILE_NOTIFY_CHANGE_DIR_NAME, FILE_NOTIFY_CHANGE_FILE_NAME,
    FILE_NOTIFY_CHANGE_LAST_WRITE, FILE_NOTIFY_CHANGE_SIZE, FILE_NOTIFY_INFORMATION,
};
use windows::Win32::System::Threading::{CreateEventW, SetEvent, WaitForMultipleObjects, INFINITE};
use windows::Win32::System::IO::{CancelIoEx, GetOverlappedResult, OVERLAPPED};

type Sink = Arc<dyn Fn(&[Change]) + Send + Sync>;

/// More than 64 KB is not possible for a folder on another computer.
const ROOM: usize = 16 * 1024;

pub struct Streams {
    stop: Arc<OwnedHandle>,
    threads: Vec<JoinHandle<()>>,
}

fn event() -> OwnedHandle {
    unsafe { OwnedHandle::from_raw_handle(CreateEventW(None, true, false, None).expect("an event").0) }
}

fn raw(handle: &impl AsRawHandle) -> HANDLE {
    HANDLE(handle.as_raw_handle())
}

impl Streams {
    pub fn start(roots: Vec<(String, bool)>, sink: Sink) -> Streams {
        let stop = Arc::new(event());
        // What is below another one comes along with it.
        let outer: Vec<String> = roots
            .iter()
            .filter(|(root, _)| !roots.iter().any(|(other, _)| !path::same(other, root) && path::below(other, root).is_some()))
            .map(|(root, _)| root.clone())
            .collect();
        let (ready, are_ready) = channel();
        let threads = outer
            .into_iter()
            .map(|root| {
                let (stop, sink, ready) = (stop.clone(), sink.clone(), ready.clone());
                std::thread::spawn(move || listen(&root, &stop, &sink, ready))
            })
            .collect::<Vec<_>>();
        drop(ready);
        for _ in &threads {
            let _ = are_ready.recv_timeout(Duration::from_secs(2));
        }
        Streams { stop, threads }
    }
}

impl Drop for Streams {
    fn drop(&mut self) {
        let _ = unsafe { SetEvent(raw(&*self.stop)) };
        for thread in self.threads.drain(..) {
            let _ = thread.join();
        }
    }
}

/// Listens until somebody stops it. A folder that goes away can come back.
fn listen(root: &str, stop: &OwnedHandle, sink: &Sink, ready: Sender<()>) {
    let mut ready = Some(ready);
    let mut is_back = false;
    loop {
        let options = OpenOptions::new().access_mode(FILE_LIST_DIRECTORY.0).share_mode(7).custom_flags(FILE_FLAG_BACKUP_SEMANTICS.0 | FILE_FLAG_OVERLAPPED.0).open(root);
        if let Ok(folder) = options {
            if is_back {
                sink(&[Change::Everything(root.to_string())]);
            }
            if read(root, &folder, stop, sink, &mut ready) {
                return;
            }
            sink(&[Change::Everything(root.to_string())]);
        }
        is_back = true;
        ready = None;
        if unsafe { WaitForMultipleObjects(&[raw(stop)], false, 1000) } == WAIT_OBJECT_0 {
            return;
        }
    }
}

/// True when it was stopped, false when the folder is gone.
fn read(root: &str, folder: &File, stop: &OwnedHandle, sink: &Sink, ready: &mut Option<Sender<()>>) -> bool {
    let done = event();
    let mut buffer = vec![0u32; ROOM];
    let what = FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_DIR_NAME | FILE_NOTIFY_CHANGE_LAST_WRITE | FILE_NOTIFY_CHANGE_SIZE;
    let mut is_stopped = false;
    loop {
        let mut state = OVERLAPPED { hEvent: raw(&done), ..Default::default() };
        let mut count = 0;
        let started = unsafe { ReadDirectoryChangesW(raw(folder), buffer.as_mut_ptr().cast(), (ROOM * 4) as u32, true, what, None, Some(&raw mut state), None) };
        if started.is_err() {
            return is_stopped;
        }
        drop(ready.take());
        // What happened before the stop is already there, and still counts.
        let first = unsafe { WaitForMultipleObjects(&[raw(&done), raw(stop)], false, if is_stopped { 0 } else { INFINITE }) };
        if first != WAIT_OBJECT_0 {
            if is_stopped {
                unsafe {
                    let _ = CancelIoEx(raw(folder), Some(&raw const state));
                    let _ = GetOverlappedResult(raw(folder), &raw const state, &mut count, true);
                }
                return true;
            }
            is_stopped = true;
            // The question to the system is still open. Its answer is taken if it comes at once.
            if unsafe { WaitForMultipleObjects(&[raw(&done)], false, 0) } != WAIT_OBJECT_0 {
                unsafe {
                    let _ = CancelIoEx(raw(folder), Some(&raw const state));
                    if GetOverlappedResult(raw(folder), &raw const state, &mut count, true).is_err() {
                        return true;
                    }
                }
            }
        }
        if unsafe { GetOverlappedResult(raw(folder), &raw const state, &mut count, true) }.is_err() {
            return is_stopped;
        }
        let bytes = unsafe { std::slice::from_raw_parts(buffer.as_ptr().cast::<u8>(), count as usize) };
        let changes = changes(root, bytes);
        sink(if changes.is_empty() { vec![Change::Everything(root.to_string())] } else { changes }.as_slice());
    }
}

/// Nothing when there was too much to say.
fn changes(root: &str, bytes: &[u8]) -> Vec<Change> {
    let mut found = Vec::new();
    let mut start = 0;
    let head = std::mem::offset_of!(FILE_NOTIFY_INFORMATION, FileName);
    while let Some(entry) = bytes.get(start..).filter(|entry| entry.len() >= head) {
        let number = |at: usize| u32::from_le_bytes([entry[at], entry[at + 1], entry[at + 2], entry[at + 3]]) as usize;
        let (next, length) = (number(0), number(8));
        let name: Vec<u16> = entry[head..(head + length).min(entry.len())].chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
        let name = String::from_utf16_lossy(&name);
        let path = format!("{}\\{name}", root.trim_end_matches('\\'));
        // Some programs still use the short names of old times.
        found.push(Change::Path(if name.contains('~') { path::real_as_far_as_there(&path) } else { path }));
        if next == 0 {
            break;
        }
        start += next;
    }
    found
}
