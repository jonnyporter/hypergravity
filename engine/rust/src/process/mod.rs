//! What runs on this computer, and how to end it.

pub mod deck;
pub mod tools;
#[cfg(unix)]
mod unix;
#[cfg(windows)]
mod windows;

#[cfg(unix)]
pub use unix::*;
#[cfg(windows)]
pub use windows::*;

/// Numbers are given again, so only the number and the moment of the start name a process.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub struct Key {
    pub pid: u32,
    /// Microseconds since 1970.
    pub started: u64,
}

/// A process as the system lists it.
#[derive(Debug, Clone)]
pub struct Seen {
    pub key: Key,
    /// Nothing when whatever started it is gone.
    pub parent: Option<u32>,
    pub path: String,
    /// Seconds of work that it did so far, on all processors.
    pub work: f64,
    pub memory: u64,
    /// Whether it belongs to the person who runs this.
    pub is_own: bool,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Listener {
    pub port: u16,
    pub pid: u32,
}
