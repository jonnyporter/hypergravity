//! Work that happens one after the other on a thread of its own.

use std::cmp::Reverse;
use std::collections::BinaryHeap;
use std::sync::{Arc, Condvar, Mutex};
use std::time::{Duration, Instant};

type Job = Box<dyn FnOnce() + Send>;

#[derive(Default)]
struct Waiting {
    /// When each job is due, with a number that keeps those of the same moment in order.
    due: BinaryHeap<Reverse<(Instant, u64)>>,
    jobs: std::collections::HashMap<u64, Job>,
    count: u64,
    is_over: bool,
}

#[derive(Default)]
struct Line {
    waiting: Mutex<Waiting>,
    news: Condvar,
}

/// Ends its thread when nobody holds it any more. What waits by then is not done.
pub struct Queue {
    line: Arc<Line>,
}

impl Queue {
    pub fn new(name: &str) -> Queue {
        let line = Arc::new(Line::default());
        let work = line.clone();
        let thread = std::thread::Builder::new().name(name.to_owned()).spawn(move || {
            while let Some(job) = work.next() {
                // One question that goes wrong must not take the others with it.
                let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(job));
            }
        });
        if thread.is_err() {
            eprintln!("No thread could be started for {name}.");
        }
        Queue { line }
    }

    pub fn run(&self, job: impl FnOnce() + Send + 'static) {
        self.run_after(Duration::ZERO, job);
    }

    pub fn run_after(&self, delay: Duration, job: impl FnOnce() + Send + 'static) {
        let mut waiting = self.line.waiting.lock().unwrap_or_else(|broken| broken.into_inner());
        waiting.count += 1;
        let number = waiting.count;
        waiting.due.push(Reverse((Instant::now() + delay, number)));
        waiting.jobs.insert(number, Box::new(job));
        self.line.news.notify_one();
    }
}

impl Drop for Queue {
    fn drop(&mut self) {
        self.line.waiting.lock().unwrap_or_else(|broken| broken.into_inner()).is_over = true;
        self.line.news.notify_one();
    }
}

impl Line {
    fn next(&self) -> Option<Job> {
        let mut waiting = self.waiting.lock().unwrap_or_else(|broken| broken.into_inner());
        loop {
            if waiting.is_over {
                return None;
            }
            let now = Instant::now();
            waiting = match waiting.due.peek().map(|Reverse((due, number))| (*due, *number)) {
                Some((due, number)) if due <= now => {
                    waiting.due.pop();
                    return waiting.jobs.remove(&number);
                }
                Some((due, _)) => self.news.wait_timeout(waiting, due - now).unwrap_or_else(|broken| broken.into_inner()).0,
                None => self.news.wait(waiting).unwrap_or_else(|broken| broken.into_inner()),
            };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::mpsc;

    #[test]
    fn does_one_after_the_other() {
        let queue = Queue::new("test");
        let (tell, hear) = mpsc::channel();
        for (delay, name) in [(60, "late"), (0, "first"), (0, "second")] {
            let tell = tell.clone();
            queue.run_after(Duration::from_millis(delay), move || tell.send(name).unwrap());
        }
        queue.run(|| panic!("this one goes wrong on purpose"));
        assert_eq!(hear.iter().take(3).collect::<Vec<_>>(), ["first", "second", "late"]);
    }
}
