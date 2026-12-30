//! Lets two checks run at a time on the whole computer, and one when it is busy. The others wait in the order they came.
//! A place is a lock on a file, so it also counts for other programs, and nobody keeps it after a crash.

use crate::error::Result;
use crate::task;
use std::fs::{self, File, TryLockError};
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::Duration;
use uuid::Uuid;

/// One check that may run. The place is free again when nobody holds this any more.
pub struct Place(#[allow(dead_code)] File);

pub struct CheckRoom {
    folder: PathBuf,
    is_busy: fn() -> bool,
    line: Mutex<Vec<Uuid>>,
}

struct InLine<'a>(&'a CheckRoom, Uuid);

impl Drop for InLine<'_> {
    fn drop(&mut self) {
        self.0.change_line(|line| line.retain(|number| *number != self.1));
    }
}

impl CheckRoom {
    pub fn new(folder: PathBuf, is_busy: fn() -> bool) -> CheckRoom {
        CheckRoom { folder, is_busy, line: Mutex::default() }
    }

    fn change_line<T>(&self, change: impl FnOnce(&mut Vec<Uuid>) -> T) -> T {
        change(&mut self.line.lock().unwrap_or_else(|broken| broken.into_inner()))
    }

    pub fn enter(&self, on_wait: &dyn Fn()) -> Result<Place> {
        let number = InLine(self, Uuid::new_v4());
        self.change_line(|line| line.push(number.1));
        let mut has_said_it = false;
        loop {
            task::check()?;
            if self.change_line(|line| line.first() == Some(&number.1)) {
                if let Some(place) = self.free_place()? {
                    return Ok(place);
                }
            }
            if !has_said_it {
                on_wait();
            }
            has_said_it = true;
            task::sleep(Duration::from_millis(250))?;
        }
    }

    fn free_place(&self) -> Result<Option<Place>> {
        fs::create_dir_all(&self.folder)?;
        let mut free = Vec::new();
        for name in ["first", "second"] {
            let file = File::options().create(true).truncate(false).read(true).write(true).open(self.folder.join(name))?;
            match file.try_lock() {
                Ok(()) => free.push(Place(file)),
                Err(TryLockError::WouldBlock) => {}
                Err(TryLockError::Error(error)) => return Err(error.into()),
            }
        }
        Ok(if free.len() == 2 || !(self.is_busy)() { free.into_iter().next() } else { None })
    }
}

/// Less than 6 GB of memory left, or more to do than there are cores.
pub fn computer_is_busy() -> bool {
    crate::process::free_memory() < 6_000_000_000 || crate::process::is_at_its_limit()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::path::TemporaryFolder;
    use crate::task::{within, Task};
    use std::sync::atomic::{AtomicUsize, Ordering};

    fn most_at_once(is_busy: fn() -> bool) -> usize {
        let folder = TemporaryFolder::new("engine-room").unwrap();
        // Two rooms stand for two programs.
        let rooms = [0, 1].map(|_| CheckRoom::new(folder.path().to_path_buf(), is_busy));
        let (inside, most) = (AtomicUsize::new(0), AtomicUsize::new(0));
        std::thread::scope(|scope| {
            for number in 0..5 {
                let (room, inside, most) = (&rooms[number % 2], &inside, &most);
                scope.spawn(move || {
                    let _place = room.enter(&|| {}).unwrap();
                    most.fetch_max(inside.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
                    std::thread::sleep(Duration::from_millis(60));
                    inside.fetch_sub(1, Ordering::SeqCst);
                });
            }
        });
        most.into_inner()
    }

    #[test]
    fn two_at_a_time_and_one_when_the_computer_is_busy() {
        assert_eq!(most_at_once(|| false), 2);
        assert_eq!(most_at_once(|| true), 1);
    }

    #[test]
    fn whoever_is_stopped_while_waiting_leaves_the_line() {
        let folder = TemporaryFolder::new("engine-room").unwrap();
        let room = CheckRoom::new(folder.path().to_path_buf(), || true);
        let place = room.enter(&|| {}).unwrap();
        let task = Task::new();
        std::thread::scope(|scope| {
            let waiting = scope.spawn(|| within(Some(task.clone()), || room.enter(&|| task.cancel()).map(|_| ())));
            assert!(waiting.join().unwrap().unwrap_err().is_stop());
        });
        assert!(room.change_line(|line| line.is_empty()));
        drop(place);
        room.enter(&|| panic!("nobody is in there")).unwrap();
    }
}
