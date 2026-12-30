//! Gives every thing in a window a number, and the same one again as long as it is there.

use crate::element::Element;
use crate::geometry::Rect;
use std::collections::{HashMap, HashSet};
use std::sync::atomic::{AtomicI64, Ordering};
use std::sync::Arc;

/// Hands out numbers, each only once, to everybody who asks.
#[derive(Debug, Default)]
pub struct Counter(AtomicI64);

impl Counter {
    pub fn next(&self) -> i64 {
        self.0.fetch_add(1, Ordering::Relaxed) + 1
    }
}

/// What a thing looks like. Pages that draw themselves again put a new thing in the place of an old one.
#[derive(Clone, Debug, PartialEq)]
pub struct Sign {
    pub role: String,
    pub name: String,
    pub section: Option<String>,
    pub frame: Rect,
}

impl Sign {
    fn is_probably(&self, other: &Sign) -> bool {
        self.role == other.role
            && self.name == other.name
            && self.section == other.section
            && (self.frame.x - other.frame.x).abs() < 4.0
            && (self.frame.y - other.frame.y).abs() < 4.0
    }
}

/// With one counter for all windows of all apps, a number never means two things.
#[derive(Debug, Default)]
pub struct Numbers {
    counter: Arc<Counter>,
    known: HashMap<Element, i64>,
    /// What the last reading saw under each number.
    seen: HashMap<i64, Sign>,
}

const MOST_KNOWN: usize = 4_000;

impl Numbers {
    pub fn new(counter: Arc<Counter>) -> Self {
        Numbers { counter, ..Numbers::default() }
    }

    /// Numbers for some things that were searched for. The others stay as they are.
    pub fn number_some(&mut self, things: &[(Element, Sign)]) -> Vec<i64> {
        things.iter().map(|(element, _)| *self.known.entry(element.clone()).or_insert_with(|| self.counter.next())).collect()
    }

    /// Numbers for all things that are there now.
    pub fn number(&mut self, things: &[(Element, Sign)]) -> Vec<i64> {
        // Long lists would fill the memory over time.
        if self.known.len() > MOST_KNOWN {
            self.known.retain(|_, number| self.seen.contains_key(number));
        }
        let here: HashSet<&Element> = things.iter().map(|(element, _)| element).collect();
        // Numbers whose thing is gone. One that looks the same in the same place gets it.
        let mut free: Vec<(Element, i64)> = self
            .known
            .iter()
            .filter(|(element, number)| !here.contains(element) && self.seen.contains_key(number))
            .map(|(element, number)| (element.clone(), *number))
            .collect();
        free.sort_by_key(|(_, number)| *number);
        let mut now = HashMap::new();
        let mut numbers = Vec::with_capacity(things.len());
        for (element, sign) in things {
            let number = if let Some(old) = self.known.get(element) {
                *old
            } else if let Some(place) = free.iter().position(|(_, number)| self.seen[number].is_probably(sign)) {
                let (gone, number) = free.remove(place);
                self.known.remove(&gone);
                number
            } else {
                self.counter.next()
            };
            self.known.insert(element.clone(), number);
            now.insert(number, sign.clone());
            numbers.push(number);
        }
        self.seen = now;
        numbers
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn thing(id: i32, role: &str, name: &str, x: f64) -> (Element, Sign) {
        (Element::of(id), Sign { role: role.into(), name: name.into(), section: None, frame: Rect::new(x, 0.0, 10.0, 10.0) })
    }

    fn save(id: i32) -> (Element, Sign) {
        thing(id, "button", "Save", 0.0)
    }

    fn send(id: i32) -> (Element, Sign) {
        thing(id, "button", "Send", 0.0)
    }

    #[test]
    fn a_thing_keeps_its_number() {
        let mut numbers = Numbers::default();
        assert_eq!(numbers.number(&[save(1), send(2)]), [1, 2]);
        assert_eq!(numbers.number(&[thing(3, "text", "Hello", 0.0), send(2), save(1)]), [3, 2, 1]);
        // Also when it was away for a while, as behind a sheet.
        assert_eq!(numbers.number(&[thing(4, "button", "Cancel", 0.0)]), [4]);
        assert_eq!(numbers.number(&[save(1), send(2)]), [1, 2]);
    }

    #[test]
    fn a_page_that_drew_itself_again_keeps_its_numbers() {
        let mut numbers = Numbers::default();
        numbers.number(&[save(1), thing(2, "button", "Save", 50.0)]);
        assert_eq!(numbers.number(&[save(11), thing(12, "button", "Save", 50.0)]), [1, 2]);
    }

    #[test]
    fn something_else_gets_a_new_number() {
        let mut numbers = Numbers::default();
        numbers.number(&[save(1)]);
        assert_eq!(numbers.number(&[send(5)]), [2]);
        assert_eq!(numbers.number(&[thing(6, "button", "Send", 200.0)]), [3]);
    }

    #[test]
    fn two_windows_never_share_a_number() {
        let counter = Arc::new(Counter::default());
        let (mut one, mut two) = (Numbers::new(counter.clone()), Numbers::new(counter));
        assert_eq!(one.number(&[save(1), send(2)]), [1, 2]);
        assert_eq!(two.number(&[save(3), send(4)]), [3, 4]);
        assert_eq!(one.number(&[send(2), thing(5, "text", "Sent", 0.0)]), [2, 5]);
    }

    #[test]
    fn a_search_leaves_the_others_as_they_are() {
        let mut numbers = Numbers::default();
        numbers.number(&[save(1), send(2)]);
        assert_eq!(numbers.number_some(&[thing(7, "row", "R-1", 0.0), send(2)]), [3, 2]);
        assert_eq!(numbers.number(&[save(11), send(2)]), [1, 2]);
        assert_eq!(numbers.number(&[thing(7, "row", "R-1", 0.0)]), [3]);
    }
}
