//! What was read in a window, before it has numbers: names for what has none, what must be hidden, and the order in which a
//! person would read it.

use crate::element::Element;
use crate::geometry::{Point, Rect};
use crate::numbers::Sign;
use crate::question::Expected;
use crate::secret;
use crate::site::MAX_TEXT;
use crate::thing::Thing;
use crate::trouble::{Outcome, Trouble, Why};
use std::collections::{HashMap, HashSet};

/// More than this helps nobody. The rest is counted, and scrolling or searching brings it up.
pub const MAX_THINGS: usize = 400;
pub const POPOVER: &str = "Popover";
pub const TOOLBAR: &str = "Toolbar";

/// Something found in the window, before it has a number.
#[derive(Clone, Debug)]
pub struct Found {
    pub element: Element,
    pub role: String,
    pub name: String,
    pub value: Option<String>,
    pub length: Option<usize>,
    pub states: Vec<String>,
    pub section: Option<String>,
    pub row: Option<Element>,
    pub frame: Rect,
    /// The part of it that is in sight. None for something that was only found by a search.
    pub seen: Rect,
    pub identifier: Option<String>,
    pub is_web: bool,
    pub is_secret: bool,
    pub site: Option<String>,
    pub address: Option<String>,
    /// A text in a field that nobody can change. What it is about stands beside it, as with any field.
    pub is_fixed: bool,
}

impl Found {
    pub fn new(element: Element, role: &str, name: impl Into<String>, frame: Rect) -> Found {
        Found {
            element,
            role: role.into(),
            name: name.into(),
            value: None,
            length: None,
            states: Vec::new(),
            section: None,
            row: None,
            frame,
            seen: Rect::NULL,
            identifier: None,
            is_web: false,
            is_secret: false,
            site: None,
            address: None,
            is_fixed: false,
        }
    }

    pub fn has(&self, state: &str) -> bool {
        self.states.iter().any(|known| known == state)
    }

    pub fn is(&self, roles: &[&str]) -> bool {
        roles.contains(&self.role.as_str())
    }

    /// Whether two things are of one page, or both of none.
    fn is_near(&self, other: &Found) -> bool {
        self.section == other.section && self.is_web == other.is_web && self.site == other.site
    }
}

/// Whether a click on this kind of thing does something.
pub fn is_pressable(role: &str) -> bool {
    ["button", "link", "checkbox", "radio", "popup", "menu", "stepper", "disclosure", "item", "switch", "tab"].contains(&role)
}

/// Kinds of things that one writes into.
pub const FIELDS: [&str; 5] = ["field", "textarea", "combobox", "search", "date"];

/// The largest web page in the window, with its site and address.
#[derive(Clone, Debug, PartialEq)]
pub struct Page {
    size: f64,
    pub site: Option<String>,
    pub address: Option<String>,
}

#[derive(Clone, Debug)]
pub struct Reading {
    pub found: Vec<Found>,
    /// Where passwords are, on the screen. Pictures are blacked out there.
    pub secrets: Vec<Rect>,
    pub page: Option<Page>,
    /// How many points of the screen are one point for the eye. Distances between a label and its field grow with it.
    pub unit: f64,
}

impl Default for Reading {
    fn default() -> Self {
        Reading { found: Vec::new(), secrets: Vec::new(), page: None, unit: 1.0 }
    }
}

impl Reading {
    pub fn note_page(&mut self, seen: Rect, frame: Rect, site: Option<String>, address: Option<String>) {
        if !seen.is_seen() && !frame.is_null() {
            return;
        }
        let size = if seen.is_seen() { seen.area() } else { 0.0 };
        if self.page.as_ref().is_none_or(|page| size > page.size) {
            self.page = Some(Page { size, site, address });
        }
    }

    /// Whether a text continues the previous one on the same line, within the same site and section.
    pub fn joins_text(&self, last: &Found, next: &Found) -> bool {
        next.is_web
            && last.role == "text"
            && last.is_near(next)
            && last.length.is_none()
            && last.row == next.row
            && !secret::is_secret_label(&last.name)
            && (last.frame.middle().y - next.frame.middle().y).abs() < 4.0 * self.unit
            && last.name.chars().count() + next.name.chars().count() < MAX_TEXT
    }

    pub fn hide(&mut self, index: usize) {
        let thing = &mut self.found[index];
        (thing.is_secret, thing.role) = (true, "password".into());
        (thing.value, thing.length) = (None, None);
        self.secrets.push(thing.frame);
    }

    /// A field without a name gets the words beside or above it, and the line with these words goes. What stands beside a
    /// word such as Password is hidden, whatever kind of thing it is.
    pub fn join_labels(&mut self) {
        const NAMELESS: [&str; 9] = ["field", "textarea", "combobox", "popup", "password", "slider", "stepper", "search", "date"];
        let texts: Vec<usize> = (0..self.found.len()).filter(|index| self.found[*index].role == "text" && !self.found[*index].is_fixed).collect();
        let labels: Vec<usize> = texts.iter().copied().filter(|index| self.found[*index].name.chars().count() < 60).collect();
        let colons: Vec<usize> = texts.iter().copied().filter(|index| self.found[*index].name.ends_with(':')).collect();
        // What stands behind "Number:" is most likely the number, and says nothing about the field that comes next.
        let is_value: HashSet<usize> = labels
            .iter()
            .copied()
            .filter(|text| {
                let text_found = &self.found[*text];
                colons.iter().any(|colon| colon != text && self.found[*colon].is_near(text_found) && self.is_beside(&self.found[*colon], text_found))
            })
            .collect();
        let mut used = HashSet::new();
        for index in 0..self.found.len() {
            let field = &self.found[index];
            if !field.is(&NAMELESS) && !field.is_fixed {
                continue;
            }
            // Pages name their fields themselves. Only those that forgot it are looked at.
            if field.is_web && !field.name.is_empty() {
                continue;
            }
            let distance = |label: usize| (self.found[label].frame.middle().y - field.frame.middle().y).abs();
            let label = labels
                .iter()
                .copied()
                .filter(|label| *label != index && !used.contains(label) && self.found[*label].is_near(field) && self.is_label(&self.found[*label], field))
                .min_by(|one, other| (is_value.contains(one), distance(*one)).partial_cmp(&(is_value.contains(other), distance(*other))).unwrap_or(std::cmp::Ordering::Equal));
            let Some(label) = label else { continue };
            let words = without_colon(&self.found[label].name);
            let (is_fixed, is_secret) = (field.is_fixed, field.is_secret);
            let names_secret = secret::is_secret_name(&words);
            let field = &mut self.found[index];
            if is_fixed {
                used.insert(label);
                field.name = if names_secret { words.clone() } else { format!("{words}: {}", field.name) };
            } else {
                if field.name.is_empty() {
                    field.name = words.clone();
                }
                if field.name.to_lowercase() == words.to_lowercase() {
                    used.insert(label);
                }
            }
            if !is_secret && (names_secret || !is_fixed && secret::is_secret_name(&self.found[index].name)) {
                self.hide(index);
            }
        }
        // Texts side by side, where the first says that the next one is a secret.
        let secrets: Vec<usize> = labels.iter().copied().filter(|label| secret::is_secret_label(&self.found[*label].name)).collect();
        for label in secrets.iter().copied() {
            if used.contains(&label) {
                continue;
            }
            let place = self.found[label].clone();
            for index in texts.iter().copied() {
                let text = &self.found[index];
                if secrets.contains(&index) || !text.is_near(&place) || text.row != place.row || !self.is_beside(&place, text) {
                    continue;
                }
                used.insert(label);
                self.found[index].name = without_colon(&place.name);
                self.hide(index);
            }
        }
        let mut index = 0;
        self.found.retain(|_| {
            index += 1;
            !used.contains(&(index - 1))
        });
    }

    /// Whether a text is where the label of a field would be: before it in the same line, or right above it.
    fn is_label(&self, text: &Found, field: &Found) -> bool {
        if self.is_beside(text, field) {
            return true;
        }
        let (label, place) = (text.frame.scaled(1.0 / self.unit), field.frame.scaled(1.0 / self.unit));
        let edge = if is_right_to_left(&text.name) { label.right() - place.right() } else { label.x - place.x };
        let is_above = label.bottom() <= place.y + 4.0 && place.y - label.bottom() < 14.0 && edge.abs() < 24.0;
        let is_at_top = field.role == "textarea" && has_small_gap(label, place, &text.name) && (label.y - place.y).abs() < 12.0;
        is_above || is_at_top
    }

    fn is_beside(&self, label: &Found, field: &Found) -> bool {
        let (place, other) = (label.frame.scaled(1.0 / self.unit), field.frame.scaled(1.0 / self.unit));
        (place.middle().y - other.middle().y).abs() < place.height.max(14.0) * 0.7 && has_small_gap(place, other, &label.name)
    }

    /// Pages repeat the name of a control as a text beside it.
    pub fn drop_echoes(&mut self) {
        let is_echo = |index: usize| {
            let text = &self.found[index];
            text.is_web
                && text.role == "text"
                && (index.saturating_sub(2)..(index + 3).min(self.found.len())).any(|near| {
                    let other = &self.found[near];
                    near != index && other.role != "text" && other.is_web && other.site == text.site && other.name.to_lowercase() == text.name.to_lowercase()
                })
        };
        let echoes: Vec<bool> = (0..self.found.len()).map(is_echo).collect();
        let mut echoes = echoes.into_iter();
        self.found.retain(|_| !echoes.next().unwrap_or(false));
    }
}

fn without_colon(text: &str) -> String {
    text.trim_matches([':', ' ']).to_owned()
}

/// Whether the label ends shortly before the field begins. In Arabic and Hebrew that is on the right.
fn has_small_gap(label: Rect, field: Rect, words: &str) -> bool {
    let gap = if is_right_to_left(words) { label.x - field.right() } else { field.x - label.right() };
    (-6.0..60.0).contains(&gap)
}

fn is_right_to_left(text: &str) -> bool {
    text.chars().find(|letter| letter.is_alphabetic()).is_some_and(|letter| matches!(letter, '\u{590}'..='\u{8ff}' | '\u{fb1d}'..='\u{fefc}'))
}

/// From the top to the bottom, and in one line from left to right. The places of the list in that order.
pub fn in_lines(frames: &[Rect]) -> Vec<usize> {
    let mut placed: Vec<usize> = (0..frames.len()).collect();
    let frame = |index: usize| if frames[index].is_null() { Rect::ZERO } else { frames[index] };
    placed.sort_by(|one, other| frame(*one).y.total_cmp(&frame(*other).y));
    let mut lines: Vec<Vec<usize>> = Vec::new();
    for index in placed {
        let here = frame(index);
        match lines.last_mut() {
            Some(line) if here.middle().y < frame(line[0]).bottom() - frame(line[0]).height.min(here.height) * 0.3 => line.push(index),
            _ => lines.push(vec![index]),
        }
    }
    for line in &mut lines {
        line.sort_by(|one, other| frame(*one).x.total_cmp(&frame(*other).x));
    }
    lines.concat()
}

/// One line without needless spaces, not too long.
pub fn short(text: &str) -> String {
    let line = text.split_whitespace().collect::<Vec<_>>().join(" ");
    line.chars().take(200).collect()
}

/// The words that somebody searches for, and whether a text has all of them in any order.
pub fn words(text: &str) -> Vec<String> {
    text.to_lowercase().split_whitespace().map(str::to_owned).collect()
}

pub fn fits(text: &str, words: &[String]) -> bool {
    let text = text.to_lowercase();
    words.iter().all(|word| text.contains(word.as_str()))
}

/// What numbers know a thing by. The site is a part of it, so that a number never goes from one site to another.
pub fn sign(thing: &Found) -> Sign {
    let section = if thing.is_web {
        let or_none = |text: &Option<String>| text.clone().unwrap_or_else(|| "\u{1}".into());
        Some(format!("w\u{1f}{}\u{1f}{}", or_none(&thing.site), or_none(&thing.section)))
    } else {
        thing.section.as_ref().map(|section| format!("n\u{1f}{section}"))
    };
    Sign { role: thing.role.clone(), name: thing.name.clone(), section, frame: thing.frame }
}

pub fn describe(number: i64, thing: &Found, window: Rect, numbers: &HashMap<Element, i64>) -> Thing {
    let frame = [thing.frame.x - window.x, thing.frame.y - window.y, thing.frame.width, thing.frame.height];
    Thing {
        n: number,
        role: thing.role.clone(),
        name: thing.name.clone(),
        value: thing.value.clone(),
        length: thing.length,
        states: thing.states.clone(),
        section: thing.section.clone(),
        row: thing.row.as_ref().and_then(|row| numbers.get(row).copied()),
        frame: frame.map(|side| if side.is_finite() { side.round() as i64 } else { 0 }).to_vec(),
        identifier: thing.identifier.clone(),
        is_web: thing.is_web,
        is_secret: thing.is_secret,
        site: if thing.is_web { thing.site.clone() } else { None },
        address: if thing.role == "link" { thing.address.clone() } else { None },
    }
}

/// What a search leaves out: the site and the address. `visible` is the same thing as the last look saw it.
pub fn enrich(
    thing: &mut Found,
    visible: Option<&Found>,
    site_of: impl FnOnce(&Element) -> Option<String>,
    address_of: impl FnOnce(&Element) -> Option<String>,
) {
    if let Some(visible) = visible {
        (thing.is_web, thing.site, thing.address) = (visible.is_web, visible.site.clone(), visible.address.clone());
        return;
    }
    if thing.is_web {
        thing.site = site_of(&thing.element);
    }
    if thing.role == "link" {
        thing.address = address_of(&thing.element);
    }
}

/// Whether a thing still is what somebody decided about.
pub fn must_be_as_expected(number: i64, thing: &Found, expect: Option<&Expected>) -> Outcome<()> {
    let Some(expect) = expect else { return Ok(()) };
    let is_same = |wanted: &Option<String>, now: Option<&String>| wanted.is_none() || wanted.as_ref() == now;
    if is_same(&expect.role, Some(&thing.role)) && is_same(&expect.name, Some(&thing.name)) && is_same(&expect.site, thing.site.as_ref()) {
        return Ok(());
    }
    let on_site = thing.site.as_ref().map(|site| format!(" on {site}")).unwrap_or_default();
    Err(Trouble::new(Why::Changed, format!("e{number} is now {} \"{}\"{on_site}.", thing.role, thing.name)))
}

/// What lies under the pointer of the person: `hit` are the things there from the inside to the outside, as the app says it.
/// Nothing is said about a place where a secret is.
pub fn hover(
    pointer: Point,
    window: Rect,
    numbers: &HashMap<Element, i64>,
    found: &HashMap<i64, Found>,
    secrets: &[Rect],
    hit: impl FnOnce() -> Vec<Element>,
) -> (Option<i64>, Option<[i64; 2]>) {
    if secrets.iter().any(|secret| secret.contains(pointer)) {
        return (None, None);
    }
    let direct = hit().iter().take(4).find_map(|element| numbers.get(element).copied());
    let matched = direct.or_else(|| {
        found
            .iter()
            .filter(|(_, thing)| thing.frame.area() > 0.0 && thing.frame.contains(pointer))
            .min_by(|one, other| one.1.frame.area().total_cmp(&other.1.frame.area()))
            .map(|(number, _)| *number)
    });
    if matched.and_then(|number| found.get(&number)).is_some_and(|thing| thing.is_secret) {
        return (None, None);
    }
    (matched, Some([(pointer.x - window.x).round() as i64, (pointer.y - window.y).round() as i64]))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn thing(id: i32, role: &str, name: &str, frame: Rect) -> Found {
        Found { section: Some("Page".into()), ..Found::new(Element::of(id), role, name, frame) }
    }

    fn web(id: i32, role: &str, name: &str, frame: Rect, site: &str) -> Found {
        Found { is_web: true, site: Some(site.into()), ..thing(id, role, name, frame) }
    }

    fn reading(found: Vec<Found>) -> Reading {
        Reading { found, ..Reading::default() }
    }

    fn has(reading: &Reading, role: &str, name: &str, is_secret: bool) -> bool {
        reading.found.iter().any(|thing| thing.role == role && thing.name == name && thing.is_secret == is_secret)
    }

    #[test]
    fn joins_texts_only_within_one_site() {
        let line = web(1, "text", "Total", Rect::new(10.0, 10.0, 40.0, 14.0), "shop.example");
        let next = web(2, "text", "$10", Rect::new(54.0, 10.0, 40.0, 14.0), "shop.example");
        let reading = Reading::default();
        assert!(reading.joins_text(&line, &next));
        assert!(!reading.joins_text(&line, &Found { site: Some("other.example".into()), ..next.clone() }));
        assert!(!reading.joins_text(&line, &Found { site: None, ..next }));
    }

    #[test]
    fn labels_and_echoes_stay_within_one_site() {
        let pin = web(1, "text", "PIN:", Rect::new(40.0, 100.0, 50.0, 20.0), "ad.evil");
        let amount = web(2, "text", "Send $10,000.00", Rect::new(100.0, 100.0, 140.0, 20.0), "bank.example");
        let promo = web(3, "text", "Promo:", Rect::new(40.0, 140.0, 50.0, 20.0), "ad.evil");
        let field = web(4, "field", "", Rect::new(100.0, 140.0, 140.0, 24.0), "bank.example");
        let mut cross = reading(vec![pin, amount.clone(), promo, field.clone()]);
        cross.join_labels();
        assert!(has(&cross, "text", "Send $10,000.00", false));
        assert!(has(&cross, "field", "", false));
        assert!(cross.secrets.is_empty());

        let same_pin = web(5, "text", "PIN:", Rect::new(40.0, 100.0, 50.0, 20.0), "bank.example");
        let same_label = web(6, "text", "Note:", Rect::new(40.0, 140.0, 50.0, 20.0), "bank.example");
        let mut same = reading(vec![same_pin, amount.clone(), same_label, field]);
        same.join_labels();
        assert!(has(&same, "password", "PIN", true));
        assert!(has(&same, "field", "Note", false));
        assert_eq!(same.secrets, [Rect::new(100.0, 100.0, 140.0, 20.0)]);

        // A label of the app beside a text of a page does not hide it.
        let native = thing(9, "text", "PIN:", Rect::new(40.0, 100.0, 50.0, 20.0));
        let mut boundary = reading(vec![native, Found { site: None, ..amount }]);
        boundary.join_labels();
        assert!(has(&boundary, "text", "Send $10,000.00", false));

        let place = Rect::new(10.0, 10.0, 60.0, 24.0);
        let echo = web(8, "text", "Send", place, "bank.example");
        let mut echoes = reading(vec![web(7, "button", "Send", place, "ad.evil"), echo.clone()]);
        echoes.drop_echoes();
        assert_eq!(echoes.found.len(), 2);
        let mut same_echo = reading(vec![web(11, "button", "Send", place, "bank.example"), echo]);
        same_echo.drop_echoes();
        assert_eq!(same_echo.found.len(), 1);
    }

    /// Nothing marks these as secret but the words beside them, on the left, on the right or above.
    #[test]
    fn hides_what_stands_beside_the_word_password() {
        let at = |x: f64, y: f64, width: f64| Rect::new(x, y, width, 20.0);
        let mut odd = reading(vec![
            thing(1, "text", "Password:", at(20.0, 20.0, 70.0)),
            Found { value: Some("open-text-77".into()), ..thing(2, "field", "", at(100.0, 20.0, 160.0)) },
            thing(3, "text", "סיסמה", at(270.0, 60.0, 50.0)),
            thing(4, "text", "hebrew-hunter", at(100.0, 60.0, 160.0)),
            thing(5, "text", "API key", at(20.0, 100.0, 60.0)),
            Found { is_fixed: true, ..thing(6, "text", "sk-live-999", at(20.0, 122.0, 160.0)) },
            thing(7, "text", "Name:", at(20.0, 160.0, 50.0)),
            Found { value: Some("Jane".into()), ..thing(8, "field", "", at(80.0, 160.0, 160.0)) },
        ]);
        odd.join_labels();
        assert!(["open-text-77", "hebrew-hunter", "sk-live-999"].iter().all(|secret| !format!("{:?}", odd.found).contains(secret)));
        assert_eq!(odd.secrets.len(), 3);
        assert_eq!(odd.found.iter().find(|thing| thing.name == "Name").unwrap().value.as_deref(), Some("Jane"));
        assert_eq!(odd.found.len(), 4);
    }

    #[test]
    fn labels_keep_their_distance_on_a_dense_screen() {
        let mut dense = reading(vec![
            thing(1, "text", "Password", Rect::new(40.0, 40.0, 140.0, 40.0)),
            thing(2, "field", "", Rect::new(280.0, 44.0, 320.0, 40.0)),
        ]);
        dense.unit = 2.0;
        dense.join_labels();
        assert!(has(&dense, "password", "Password", true));
    }

    #[test]
    fn the_largest_page_wins_and_invisible_frames_are_ignored() {
        let (big, small, zero) = (Rect::new(0.0, 0.0, 1_200.0, 800.0), Rect::new(20.0, 20.0, 300.0, 250.0), Rect::new(10.0, 10.0, 0.0, 0.0));
        let mut empty = Reading::default();
        empty.note_page(zero, zero, Some("tracker.example".into()), None);
        assert!(empty.page.is_none());
        let mut without_address = Reading::default();
        without_address.note_page(big, big, None, None);
        without_address.note_page(small, small, Some("tracker.example".into()), None);
        assert_eq!(without_address.page.unwrap().site, None);
        let mut several = Reading::default();
        for (place, site) in [(small, "sidebar.example"), (big, "main.example"), (big, "overlay.example")] {
            several.note_page(place, place, Some(site.into()), Some(format!("https://{site}/")));
        }
        let page = several.page.unwrap();
        assert_eq!((page.site.as_deref(), page.address.as_deref()), (Some("main.example"), Some("https://main.example/")));
    }

    #[test]
    fn hovering_falls_back_to_the_smallest_thing_and_leaves_out_secrets() {
        let window = Rect::new(100.0, 50.0, 400.0, 300.0);
        let mut pin = thing(3, "password", "PIN", Rect::new(250.0, 100.0, 80.0, 24.0));
        pin.is_secret = true;
        let secret = pin.frame;
        let found = HashMap::from([
            (1, thing(1, "table", "List", Rect::new(110.0, 60.0, 300.0, 200.0))),
            (2, thing(2, "button", "Send", Rect::new(150.0, 100.0, 60.0, 24.0))),
            (3, pin),
        ]);
        let numbers: HashMap<Element, i64> = (1..=3).map(|number| (Element::of(number as i32), number)).collect();
        let look = |x: f64, y: f64, secrets: &[Rect], hit: Option<i32>| {
            hover(Point::new(x, y), window, &numbers, &found, secrets, || hit.map(Element::of).into_iter().collect())
        };
        assert_eq!(look(170.0, 110.0, &[secret], Some(2)), (Some(2), Some([70, 60])));
        assert_eq!(look(170.0, 110.0, &[secret], None), (Some(2), Some([70, 60])));
        assert_eq!(look(450.0, 300.0, &[secret], None), (None, Some([350, 250])));
        assert_eq!(look(280.0, 110.0, &[secret], Some(1)), (None, None));
        assert_eq!(look(170.0, 110.0, &[], Some(3)), (None, None));
    }

    #[test]
    fn reads_line_by_line() {
        let frames = [
            Rect::new(200.0, 12.0, 50.0, 20.0),
            Rect::new(10.0, 60.0, 50.0, 20.0),
            Rect::new(10.0, 10.0, 50.0, 24.0),
            Rect::NULL,
        ];
        assert_eq!(in_lines(&frames), [3, 2, 0, 1]);
    }

    #[test]
    fn searches_for_all_words_in_any_order() {
        assert!(fits("R-1002 | Ashdown | 74.50", &words("ashdown 1002")));
        assert!(!fits("R-1002 | Ashdown | 74.50", &words("ashdown 1003")));
    }

    fn expected(site: Option<&str>) -> Expected {
        Expected { role: Some("button".into()), name: Some("Send".into()), site: site.map(str::to_owned), mark: None }
    }

    #[test]
    fn a_search_keeps_the_site_and_the_address() {
        let place = Rect::new(0.0, 0.0, 60.0, 20.0);
        let visible = Found { address: Some("https://shop.example/".into()), ..web(1, "link", "Home", place, "shop.example") };
        let bare = |id: i32, role: &str, name: &str| Found { is_web: true, ..thing(id, role, name, Rect::NULL) };
        let look = |mut found: Found, visible: Option<&Found>| {
            enrich(&mut found, visible, |_| Some("shop.example".into()), |_| Some("https://files.example/42.pdf".into()));
            (found.site.unwrap_or_default(), found.address)
        };
        assert_eq!(look(bare(1, "link", "Home"), Some(&visible)), ("shop.example".into(), Some("https://shop.example/".into())));
        assert_eq!(look(bare(2, "row", "Order 42"), None), ("shop.example".into(), None));
        assert_eq!(look(bare(3, "link", "Invoice"), None), ("shop.example".into(), Some("https://files.example/42.pdf".into())));
    }

    #[test]
    fn what_somebody_decided_about_has_to_be_on_the_same_site() {
        let place = Rect::new(0.0, 0.0, 80.0, 28.0);
        let button = web(1, "button", "Send", place, "bank.example");
        let text = |number: i64, thing: &Found, site: Option<&str>| must_be_as_expected(number, thing, Some(&expected(site))).map_err(|trouble| (trouble.why, trouble.text));
        assert_eq!(text(1, &button, Some("bank.example")), Ok(()));
        assert_eq!(text(1, &button, None), Ok(()));
        assert_eq!(text(1, &button, Some("other.example")), Err((Why::Changed, "e1 is now button \"Send\" on bank.example.".into())));
        let outside = Found { section: None, ..thing(2, "button", "Send", place) };
        assert_eq!(text(2, &outside, Some("bank.example")), Err((Why::Changed, "e2 is now button \"Send\".".into())));
    }

    #[test]
    fn a_site_is_said_only_in_pages_and_an_address_only_of_links() {
        let (window, place) = (Rect::new(0.0, 0.0, 800.0, 600.0), Rect::new(0.0, 0.0, 50.0, 16.0));
        let with = |found: Found, address: &str| Found { address: Some(address.into()), site: Some("shop.example".into()), ..found };
        let say = |found: Found| {
            let said = serde_json::to_value(describe(1, &found, window, &HashMap::new())).unwrap();
            (said.get("site").and_then(|site| site.as_str()).map(str::to_owned), said.get("address").and_then(|address| address.as_str()).map(str::to_owned))
        };
        let (pdf, docs) = ("https://files.example/1.pdf", "https://docs.example/");
        assert_eq!(say(with(web(1, "link", "Invoice", place, "shop.example"), pdf)), (Some("shop.example".into()), Some(pdf.into())));
        assert_eq!(say(with(web(2, "button", "Buy", place, "shop.example"), docs)), (Some("shop.example".into()), None));
        assert_eq!(say(with(thing(3, "button", "OK", place), docs)), (None, None));
        assert_eq!(say(with(thing(4, "link", "Help", place), docs)), (None, Some(docs.into())));
    }
}
