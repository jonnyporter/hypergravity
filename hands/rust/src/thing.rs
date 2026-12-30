//! What can be read or pressed in a window, and the window at one moment.

use serde::Serialize;
use sha2::{Digest, Sha256};
use std::collections::HashSet;

/// One line of what can be read or pressed in a window.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct Thing {
    /// Stays the same as long as the thing is there.
    pub n: i64,
    pub role: String,
    pub name: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub value: Option<String>,
    /// How long the whole value is, when only its beginning is here.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub length: Option<usize>,
    /// Only what is out of the ordinary: disabled, selected, on, off, mixed, open, closed.
    pub states: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub section: Option<String>,
    /// The row that it belongs to.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub row: Option<i64>,
    /// Left, top, width and height inside the window.
    pub frame: Vec<i64>,
    /// The app's own name for it. It is the same tomorrow, but many things have none.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub identifier: Option<String>,
    /// Part of a web page, so somebody else wrote it.
    pub is_web: bool,
    /// A password or the like. What is in it never leaves the hands.
    pub is_secret: bool,
    /// Which site the web page or frame belongs to. Only in pages.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub site: Option<String>,
    /// Where a link leads. Only for links.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub address: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct AppName {
    pub id: String,
    pub name: String,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct OtherWindow {
    pub window: i64,
    pub title: String,
    pub states: Vec<String>,
    /// It has to be answered before anything else in this app can go on.
    pub is_modal: bool,
}

/// A window at one moment.
#[derive(Clone, Debug, Default, PartialEq, Serialize)]
pub struct WindowState {
    pub app: AppName,
    pub window: i64,
    pub title: String,
    /// The file that it shows, if the app says so.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub file: Option<String>,
    /// The site and address of the largest web page in the window, if there is one.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub site: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub address: Option<String>,
    pub size: [i64; 2],
    /// front, minimised, hidden, elsewhere (another desktop), modal (it has to be answered before anything else in this
    /// app), loading (a web page that is not complete yet), incomplete (the app did not say everything in time)
    pub states: Vec<String>,
    /// A sheet or an alert that lies over the window. Then only this part can be used, and only it is listed.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub over: Option<String>,
    pub things: Vec<Thing>,
    /// Things that were left out because there were too many.
    pub more: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub focused: Option<i64>,
    /// The thing under the person's pointer in this window, if any. Never counted in `mark`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub hovered: Option<i64>,
    /// Where the person's pointer sits inside this window. Never counted in `mark`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pointer: Option<[i64; 2]>,
    /// What Return would press, and what Escape would press.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub default: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub cancel: Option<i64>,
    /// How far the largest list or text is scrolled, in percent.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub scroll: Option<i64>,
    pub others: Vec<OtherWindow>,
    /// Changes when something changes that a person would want to know before they say yes. Whoever asked them gives it
    /// back with the step, and nothing happens if the window has another one by then.
    pub mark: String,
}

struct Sum(Sha256);

impl Sum {
    fn add(&mut self, word: Option<&str>) {
        self.0.update(word.unwrap_or("\u{1}").as_bytes());
        self.0.update([0x1f]);
    }

    fn add_all<const N: usize>(&mut self, words: [Option<&str>; N]) {
        words.into_iter().for_each(|word| self.add(word));
    }
}

impl WindowState {
    pub fn thing(&self, number: i64) -> Option<&Thing> {
        self.things.iter().find(|thing| thing.n == number)
    }

    pub fn has(&self, state: &str) -> bool {
        self.states.iter().any(|known| known == state)
    }

    /// Counts: the title, the site, what lies over the window, what is in the fields, what is chosen, the headings, what
    /// Return and Escape press, every text that says how much or to whom, and in a sheet, an alert or a window that has to
    /// be answered every word. Other texts, new lines in a list and the place it is scrolled to don't count, or a yes would
    /// never hold. Neither does what never rests, such as a clock, unless it says how much or to whom.
    pub fn make_mark(&self, restless: &HashSet<i64>) -> String {
        let mut sum = Sum(Sha256::new());
        let is_question = self.over.is_some() || self.has("modal");
        sum.add_all([
            Some(&self.app.id),
            Some(&self.window.to_string()),
            Some(&self.title),
            self.file.as_deref(),
            self.site.as_deref(),
            self.over.as_deref(),
            is_question.then_some("modal"),
            self.focused.map(|number| number.to_string()).as_deref(),
        ]);
        for number in [self.default, self.cancel] {
            let button = number.and_then(|number| self.thing(number));
            sum.add_all([
                number.map(|number| number.to_string()).as_deref(),
                button.map(|button| button.name.as_str()),
                button.and_then(|button| button.site.as_deref()),
            ]);
        }
        for thing in &self.things {
            if restless.contains(&thing.n) && thing.role == "text" && !is_weighty(&thing.name) {
                continue;
            }
            let (number, site, name) = (thing.n.to_string(), thing.site.as_deref(), Some(thing.name.as_str()));
            match thing.role.as_str() {
                "link" | "button" | "menu" => sum.add_all([Some(&number), Some(&thing.role), site, name, thing.address.as_deref()]),
                "field" | "search" | "textarea" | "date" | "combobox" | "popup" | "slider" | "stepper" | "color" => {
                    let length = thing.length.map(|length| length.to_string());
                    sum.add_all([Some(&number), site, name, thing.value.as_deref(), length.as_deref()]);
                }
                "checkbox" | "switch" | "radio" => sum.add_all([Some(&number), site, name, Some(&thing.states.join(" "))]),
                "tab" | "row" | "item" => {
                    if is_question || thing.states.iter().any(|state| state == "selected") || is_weighty(&thing.name) {
                        sum.add_all([Some(&number), site, name]);
                    }
                }
                "heading" => sum.add_all([site, name]),
                _ => {
                    if is_question || is_weighty(&thing.name) {
                        sum.add_all([site, name]);
                    }
                }
            }
        }
        sum.0.finalize()[..6].iter().map(|byte| format!("{byte:02x}")).collect()
    }

    /// Whether everything is as in the other look, besides what never rests and where the pointer happens to sit.
    pub fn is_like(&self, other: &WindowState, restless: &HashSet<i64>) -> bool {
        self == other || self.calm(restless) == other.calm(restless)
    }

    fn calm(&self, restless: &HashSet<i64>) -> WindowState {
        let mut state = self.clone();
        if !restless.is_empty() {
            state.mark.clear();
        }
        (state.hovered, state.pointer) = (None, None);
        for thing in state.things.iter_mut().filter(|thing| restless.contains(&thing.n)) {
            thing.name.clear();
            (thing.value, thing.length) = (None, None);
            thing.frame.clear();
        }
        state
    }
}

/// Whether a text says how much or to whom.
pub fn is_weighty(text: &str) -> bool {
    if text.contains('@') {
        return true;
    }
    text.contains(char::is_numeric)
        && (text.contains(is_currency_sign)
            || text.split(|letter: char| !letter.is_alphabetic()).any(|word| CURRENCIES.contains(&word.to_uppercase().as_str())))
}

const CURRENCIES: [&str; 23] = [
    "USD", "EUR", "GBP", "CHF", "JPY", "CNY", "CAD", "AUD", "NZD", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "INR", "BRL", "MXN", "KR", "ZŁ",
    "FR", "BTC", "ETH",
];

fn is_currency_sign(sign: char) -> bool {
    matches!(
        sign,
        '$' | '¢'..='¥' | '֏' | '؋' | '৲' | '৳' | '৻' | '૱' | '௹' | '฿' | '៛' | '\u{20a0}'..='\u{20cf}' | '\u{a838}' | '﷼' | '﹩' | '＄' | '￠' | '￡' | '￥' | '￦'
    )
}

/// What a yes is tied to.
#[cfg(test)]
mod tests {
    use super::*;

    fn thing(n: i64, role: &str, name: &str) -> Thing {
        Thing { n, role: role.into(), name: name.into(), frame: vec![0, 0, 10, 10], ..Thing::default() }
    }

    fn valued(n: i64, role: &str, name: &str, value: &str) -> Thing {
        Thing { value: Some(value.into()), ..thing(n, role, name) }
    }

    fn window(things: Vec<Thing>) -> WindowState {
        let app = AppName { id: "a".into(), name: "A".into() };
        WindowState { app, window: 1, title: "Bill".into(), size: [100, 100], things, ..WindowState::default() }
    }

    fn mark(state: &WindowState) -> String {
        state.make_mark(&HashSet::new())
    }

    fn besides(state: &WindowState, number: i64) -> String {
        state.make_mark(&HashSet::from([number]))
    }

    type Change = fn(&mut WindowState);

    #[test]
    fn counts_what_a_person_would_want_to_know() {
        let mut row = thing(3, "row", "Monday");
        row.states = vec!["selected".into()];
        let before = window(vec![thing(1, "text", "Send $10.00 to Alice"), valued(2, "field", "Note", "Rent"), row, valued(4, "slider", "Tip", "5")]);
        let changes: [Change; 7] = [
            |state| state.things[0].name = "Send $10,000.00 to Alice".into(),
            |state| state.things[1].value = Some("Rent and more".into()),
            |state| state.things[2].name = "Tuesday".into(),
            |state| state.things[3].value = Some("50".into()),
            |state| state.title = "Another bill".into(),
            |state| state.over = Some("sheet".into()),
            |state| state.things.push(thing(5, "text", "To: eve@example.com")),
        ];
        for (index, change) in changes.iter().enumerate() {
            let mut after = before.clone();
            change(&mut after);
            assert_ne!(mark(&after), mark(&before), "{index}");
        }
    }

    #[test]
    fn does_not_count_what_changes_by_itself() {
        let mut after = window(vec![thing(1, "text", "12:04"), thing(2, "row", "One more message")]);
        assert_eq!(mark(&window(vec![thing(1, "text", "12:03")])), mark(&after));
        // In a question every word counts, only a clock does not.
        after.states = vec!["modal".into()];
        let mut later = after.clone();
        later.things[0].name = "12:05".into();
        assert_ne!(mark(&after), mark(&later));
        assert_eq!(besides(&after, 1), besides(&later, 1));
    }

    /// Not even something that never rests may change how much it is.
    #[test]
    fn an_amount_always_counts() {
        let (before, after) = (window(vec![thing(1, "text", "$10")]), window(vec![thing(1, "text", "$11")]));
        assert_ne!(besides(&before, 1), besides(&after, 1));
        for text in ["Total 12.50 EUR", "CHF 3", "€5", "a@b.example"] {
            assert!(is_weighty(text), "{text}");
        }
        for text in ["12:04", "3 new messages", "Kroner", "Send"] {
            assert!(!is_weighty(text), "{text}");
        }
    }

    #[test]
    fn a_clock_is_no_change() {
        let before = window(vec![thing(1, "text", "1"), thing(2, "text", "Ready")]);
        let mut after = before.clone();
        after.things[0].name = "20".into();
        assert!(!after.is_like(&before, &HashSet::new()));
        assert!(after.is_like(&before, &HashSet::from([1])));
        after.things[1].name = "Done".into();
        assert!(!after.is_like(&before, &HashSet::from([1])));
    }

    #[test]
    fn a_yes_stays_with_the_same_control_and_destination() {
        let mut before = window(vec![thing(1, "link", "Open"), valued(2, "field", "Name", "Jane"), thing(3, "field", "Note")]);
        before.focused = Some(2);
        before.things[0].address = Some("https://shop.example/order".into());
        let changes: [Change; 4] = [
            |state| state.things[0].address = Some("https://shop.example/pay".into()),
            |state| state.things[1].value = Some("Jill".into()),
            |state| state.focused = Some(3),
            |state| state.states = vec!["modal".into()],
        ];
        for change in changes {
            let mut after = before.clone();
            change(&mut after);
            assert_ne!(besides(&before, 2), besides(&after, 2));
        }
    }

    #[test]
    fn the_site_of_the_window_counts() {
        let mut before = window(vec![thing(1, "text", "Hello")]);
        (before.site, before.address) = (Some("bank.example".into()), Some("https://bank.example/a".into()));
        let same = WindowState { address: Some("https://bank.example/b".into()), ..before.clone() };
        assert_eq!(mark(&same), mark(&before));
        assert_ne!(mark(&WindowState { site: Some("other.example".into()), ..before.clone() }), mark(&before));
        assert_ne!(mark(&WindowState { site: None, ..before.clone() }), mark(&before));
    }

    #[test]
    fn the_site_of_a_thing_counts() {
        let mut before = window(vec![valued(1, "field", "Note", "Rent"), thing(2, "heading", "Transfer"), thing(3, "text", "Send $10.00"), thing(4, "button", "Send")]);
        (before.site, before.default) = (Some("shop.example".into()), Some(4));
        for thing in &mut before.things {
            (thing.is_web, thing.site) = (true, Some("pay.example".into()));
        }
        for index in 0..before.things.len() {
            let mut after = before.clone();
            after.things[index].site = Some("other.example".into());
            assert_ne!(mark(&after), mark(&before), "{index}");
        }
    }

    #[test]
    fn the_pointer_changes_neither_the_mark_nor_whether_it_is_alike() {
        let before = window(vec![thing(1, "button", "Save")]);
        let after = WindowState { hovered: Some(1), pointer: Some([15, 25]), ..before.clone() };
        assert_eq!(mark(&after), mark(&before));
        assert!(after.is_like(&before, &HashSet::new()));
    }

    #[test]
    fn is_written_as_the_helper_reads_it() {
        let text = serde_json::to_value(window(vec![thing(1, "button", "Save")])).unwrap().to_string();
        assert_eq!(
            text,
            r#"{"app":{"id":"a","name":"A"},"mark":"","more":0,"others":[],"size":[100,100],"states":[],"things":[{"frame":[0,0,10,10],"is_secret":false,"is_web":false,"n":1,"name":"Save","role":"button","states":[]}],"title":"Bill","window":1}"#
        );
    }
}
