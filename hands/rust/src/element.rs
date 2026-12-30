//! One thing in another app, as the system describes it to programs that assist people.

use std::hash::{Hash, Hasher};
use std::sync::Arc;

#[cfg(windows)]
pub type Handle = crate::win::uia::Handle;
#[cfg(not(windows))]
pub type Handle = ();

/// Two of them are equal when they stand for the same thing.
#[derive(Clone, Debug)]
pub struct Element {
    /// What the system calls it as long as it is there.
    pub id: Arc<[i32]>,
    /// How to reach it. Only things in tests have none.
    pub handle: Option<Handle>,
}

impl Element {
    #[cfg(test)]
    pub fn of(id: i32) -> Element {
        Element { id: Arc::from([id]), handle: None }
    }
}

impl PartialEq for Element {
    fn eq(&self, other: &Self) -> bool {
        self.id == other.id
    }
}

impl Eq for Element {}

impl Hash for Element {
    fn hash<H: Hasher>(&self, state: &mut H) {
        self.id.hash(state);
    }
}
