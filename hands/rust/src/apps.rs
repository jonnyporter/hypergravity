//! Which apps there are, as far as that can be said without asking the system.

use crate::answer::AppInfo;
use crate::rules::{self, Known, TEST_APP};
use crate::senses::{Pid, ScreenWindow};
use std::collections::HashMap;

/// Those that are never offered. `only`: nothing but this app exists. For tests.
#[derive(Clone, Debug, Default)]
pub struct Offer {
    pub only: Option<String>,
}

impl Offer {
    pub fn is_never(&self, app: Known, relaxed: bool) -> bool {
        if let Some(only) = &self.only {
            if !app.id.eq_ignore_ascii_case(only) {
                return true;
            }
            if only.eq_ignore_ascii_case(TEST_APP) {
                return false;
            }
        }
        rules::is_blocked(app, relaxed)
    }
}

/// The app with the nearest window first, then those without one on this screen, in the order in which they came.
pub fn nearest(apps: Vec<AppInfo>, windows: &[ScreenWindow], hovered: Option<Pid>) -> Vec<AppInfo> {
    let mut places: HashMap<i64, usize> = HashMap::new();
    for (index, window) in windows.iter().enumerate() {
        if window.level == 0 && window.frame.width > 80.0 && window.frame.height > 80.0 {
            places.entry(i64::from(window.pid)).or_insert(index);
        }
    }
    let hovered = hovered.map(i64::from);
    let mut apps: Vec<(usize, AppInfo)> = apps
        .into_iter()
        .map(|app| {
            let place = app.pid.and_then(|pid| places.get(&pid).copied());
            let is_hovered = hovered.is_some() && app.pid == hovered;
            (place.unwrap_or(usize::MAX), AppInfo { is_on_screen: place.is_some(), is_hovered, ..app })
        })
        .collect();
    apps.sort_by_key(|(place, _)| *place);
    apps.into_iter().map(|(_, app)| app).collect()
}

fn compact(text: &str) -> String {
    text.to_lowercase().chars().filter(|letter| letter.is_alphanumeric()).collect()
}

/// By a part of the name, several words in any order, a name without its spaces, or what the system calls it.
pub fn fits(search: &str, id: &str, name: &str) -> bool {
    let (wanted, plain) = (search.to_lowercase(), name.to_lowercase());
    if plain.contains(&wanted) || id.to_lowercase() == wanted {
        return true;
    }
    let short = compact(search);
    if short.chars().count() < 2 {
        return false;
    }
    if compact(name).contains(&short) {
        return true;
    }
    let words: Vec<&str> = wanted.split(|letter: char| !letter.is_alphanumeric()).filter(|word| !word.is_empty()).collect();
    let known = format!("{plain} {}", id.to_lowercase());
    words.len() >= 2 && words.iter().all(|word| known.contains(word))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::geometry::Rect;

    fn app(name: &str, pid: Option<i64>) -> AppInfo {
        AppInfo { id: name.into(), name: name.into(), pid, is_running: pid.is_some(), ..AppInfo::default() }
    }

    fn window(id: i64, pid: Pid, level: i32) -> ScreenWindow {
        ScreenWindow { id, pid, level, frame: Rect::new(0.0, 0.0, 100.0, 100.0) }
    }

    #[test]
    fn the_apps_with_the_nearest_window_come_first() {
        let windows = [window(5, 3, 25), window(20, 2, 0), window(10, 1, 0), window(21, 2, 0)];
        let apps = vec![app("far", Some(1)), app("hidden", Some(4)), app("sign", Some(3)), app("near", Some(2))];
        let sorted = nearest(apps, &windows, Some(1));
        let names: Vec<&str> = sorted.iter().map(|app| app.name.as_str()).collect();
        assert_eq!(names, ["near", "far", "hidden", "sign"]);
        assert_eq!(sorted.iter().map(|app| app.is_on_screen).collect::<Vec<_>>(), [true, true, false, false]);
        assert_eq!(sorted.iter().map(|app| app.is_hovered).collect::<Vec<_>>(), [false, true, false, false]);
    }

    #[test]
    fn finds_an_app_however_its_name_is_written() {
        assert!(fits("claude duet", "com.example.duet", "Claude - Duet"));
        assert!(fits("claudeduet", "com.example.duet", "Claude Duet"));
        assert!(fits("NOTEPAD.EXE", "notepad.exe", "Editor"));
        assert!(!fits("mail", "notepad.exe", "Notepad"));
    }

    #[test]
    fn a_test_sees_nothing_but_its_app() {
        let offer = Offer { only: Some(TEST_APP.into()) };
        assert!(!offer.is_never(Known::by_id(TEST_APP), false));
        assert!(!offer.is_never(Known::by_id("NET.oovra.Hypergravity.hands.testapp"), false));
        for id in ["explorer.exe", "outlook.exe", "net.oovra.hypergravity.windows", ""] {
            assert!(offer.is_never(Known::by_id(id), false), "{id}");
        }
        assert!(Offer::default().is_never(Known::by_id(TEST_APP), false));
    }

    #[test]
    fn only_is_no_way_around_the_list() {
        let offer = |only: &str| Offer { only: Some(only.into()) };
        assert!(offer("cmd.exe").is_never(Known::by_id("cmd.exe"), false));
        assert!(offer("example.exe").is_never(Known { id: "example.exe", name: "Some Bank", ..Known::default() }, true));
    }
}
