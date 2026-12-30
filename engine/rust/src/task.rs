//! A question can be taken back while it is worked on. Whatever works on it asks here from time to time.

use crate::error::{Error, Result};
use std::cell::RefCell;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// Git programs that work on one question at the same time, so that a slow computer is not flooded.
const SEATS: usize = 6;

#[derive(Default)]
pub struct Task {
    is_cancelled: AtomicBool,
    parent: Option<Arc<Task>>,
    seats_taken: Mutex<usize>,
    seat_is_free: Condvar,
}

impl Task {
    pub fn new() -> Arc<Task> {
        Arc::new(Task::default())
    }

    /// Ends with the task that starts it, and can be ended on its own.
    pub fn below_current() -> Arc<Task> {
        Arc::new(Task { parent: current(), ..Task::default() })
    }

    pub fn cancel(&self) {
        self.is_cancelled.store(true, Ordering::SeqCst);
    }

    pub fn is_cancelled(&self) -> bool {
        self.is_cancelled.load(Ordering::SeqCst) || self.parent.as_ref().is_some_and(|parent| parent.is_cancelled())
    }

    fn seats(&self) -> MutexGuard<'_, usize> {
        self.seats_taken.lock().unwrap_or_else(|broken| broken.into_inner())
    }
}

/// The place of one program among those of its question. It is free again when this is dropped.
pub struct Seat(Option<Arc<Task>>);

impl Drop for Seat {
    fn drop(&mut self) {
        if let Some(task) = &self.0 {
            *task.seats() -= 1;
            task.seat_is_free.notify_one();
        }
    }
}

/// Waits until the question has a seat free. What is taken back or belongs to no question does not wait.
pub fn seat() -> Seat {
    let Some(mut task) = current() else { return Seat(None) };
    while let Some(parent) = task.parent.clone() {
        task = parent;
    }
    let mut taken = task.seats();
    while *taken >= SEATS && !is_cancelled() {
        taken = task.seat_is_free.wait_timeout(taken, Duration::from_millis(20)).unwrap_or_else(|broken| broken.into_inner()).0;
    }
    *taken += 1;
    drop(taken);
    Seat(Some(task))
}

thread_local! {
    static CURRENT: RefCell<Option<Arc<Task>>> = const { RefCell::new(None) };
}

fn current() -> Option<Arc<Task>> {
    CURRENT.with(|current| current.borrow().clone())
}

/// Runs something as part of a task.
pub fn within<T>(task: Option<Arc<Task>>, work: impl FnOnce() -> T) -> T {
    struct Back(Option<Arc<Task>>);
    impl Drop for Back {
        fn drop(&mut self) {
            let before = self.0.take();
            CURRENT.with(|current| *current.borrow_mut() = before);
        }
    }
    let _back = Back(CURRENT.with(|current| current.replace(task)));
    work()
}

/// Runs something that has to be finished even when nobody waits for it any more.
pub fn undisturbed<T>(work: impl FnOnce() -> T) -> T {
    within(None, work)
}

pub fn is_cancelled() -> bool {
    CURRENT.with(|current| current.borrow().as_ref().is_some_and(|task| task.is_cancelled()))
}

pub fn check() -> Result<()> {
    if is_cancelled() {
        Err(Error::Stopped)
    } else {
        Ok(())
    }
}

pub fn sleep(time: Duration) -> Result<()> {
    let end = Instant::now() + time;
    loop {
        check()?;
        let left = end.saturating_duration_since(Instant::now());
        if left.is_zero() {
            return Ok(());
        }
        std::thread::sleep(left.min(Duration::from_millis(20)));
    }
}

/// Does the same for every item, some of them side by side, and gives the answers in the order of the items.
pub fn side_by_side<T: Sync, R: Send>(items: &[T], width: usize, work: impl Fn(&T) -> R + Sync) -> Vec<R> {
    let width = width.min(items.len()).max(1);
    if width == 1 {
        return items.iter().map(work).collect();
    }
    let next = AtomicUsize::new(0);
    let task = current();
    let mut answers: Vec<(usize, R)> = std::thread::scope(|scope| {
        let threads: Vec<_> = (0..width)
            .map(|_| {
                scope.spawn(|| {
                    within(task.clone(), || {
                        let mut done = Vec::new();
                        loop {
                            let index = next.fetch_add(1, Ordering::Relaxed);
                            let Some(item) = items.get(index) else { return done };
                            done.push((index, work(item)));
                        }
                    })
                })
            })
            .collect();
        threads.into_iter().flat_map(|thread| thread.join().unwrap_or_else(|panic| std::panic::resume_unwind(panic))).collect()
    });
    answers.sort_by_key(|(index, _)| *index);
    answers.into_iter().map(|(_, answer)| answer).collect()
}

/// Two things at the same time.
pub fn both<A: Send, B: Send>(first: impl FnOnce() -> A + Send, second: impl FnOnce() -> B) -> (A, B) {
    let task = current();
    std::thread::scope(|scope| {
        let first = scope.spawn(move || within(task, first));
        let second = second();
        (first.join().unwrap_or_else(|panic| std::panic::resume_unwind(panic)), second)
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_question_never_has_more_programs_than_seats() {
        let (now, most) = (AtomicUsize::new(0), AtomicUsize::new(0));
        within(Some(Task::new()), || {
            side_by_side(&[(); 20], 20, |()| {
                // A part of the question has the same seats.
                within(Some(Task::below_current()), || {
                    let _seat = seat();
                    most.fetch_max(now.fetch_add(1, Ordering::SeqCst) + 1, Ordering::SeqCst);
                    std::thread::sleep(Duration::from_millis(10));
                    now.fetch_sub(1, Ordering::SeqCst);
                })
            });
        });
        assert_eq!(most.into_inner(), SEATS);
    }

    #[test]
    fn whoever_is_taken_back_does_not_wait_for_a_seat() {
        let task = Task::new();
        within(Some(task.clone()), || {
            let _all: Vec<Seat> = (0..SEATS).map(|_| seat()).collect();
            let start = Instant::now();
            both(|| drop(seat()), || task.cancel());
            assert!(start.elapsed() < Duration::from_secs(5));
        });
        assert_eq!(*task.seats(), 0);
        drop(seat());
    }
}
