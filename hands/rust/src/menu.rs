//! What is known about the entries of a menu besides how to press them.

use crate::answer::Choice;
use crate::key::Key;

/// Copy, Cut and Paste as the first word, for menus that say nothing else about them.
const CLIPBOARD_WORDS: &[&str] = &[
    "copy", "cut", "paste", "kopieren", "ausschneiden", "einsetzen", "einfügen", "copier", "couper", "coller", "copiar", "cortar", "pegar", "colar",
    "copia", "taglia", "incolla", "kopiëren", "kopieer", "knip", "knippen", "plak", "plakken", "kopiera", "klipp", "klistra", "kopier", "klip", "sæt",
    "indsæt", "kopioi", "leikkaa", "sijoita", "liitä", "kopiuj", "wytnij", "wklej", "копировать", "скопировать", "вырезать", "вставить", "نسخ", "قص",
    "لصق", "העתק", "גזור", "הדבק",
];
const CLIPBOARD_SIGNS: &[&str] = &["拷贝", "复制", "剪切", "粘贴", "拷貝", "複製", "剪下", "貼上", "コピー", "カット", "切り取り", "貼り付け", "ペースト", "복사", "오려", "잘라", "붙여"];

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Entry {
    pub title: String,
    /// What is written beside it, such as `Ctrl+S`.
    pub shortcut: Option<Key>,
    pub is_enabled: bool,
    pub has_mark: bool,
    pub has_more: bool,
}

impl Entry {
    /// The title and the key as they stand in one text, with a tab between them and a sign before the letter for Alt.
    pub fn read(text: &str) -> (String, Option<Key>) {
        let (title, key) = text.split_once('\t').unwrap_or((text, ""));
        (without_signs(title), Key::written(key))
    }

    /// Copy, Cut and Paste use the clipboard of the person. Their keys are the same in every language. Menus that show no
    /// keys say it with their first word.
    pub fn uses_clipboard(&self) -> bool {
        if self.shortcut.as_ref().is_some_and(Key::uses_clipboard) {
            return true;
        }
        let title = self.title.to_lowercase();
        let first = title.split(|letter: char| !letter.is_alphabetic()).find(|word| !word.is_empty()).unwrap_or("");
        CLIPBOARD_WORDS.contains(&first) || CLIPBOARD_SIGNS.iter().any(|sign| title.contains(sign))
    }

    pub fn choice(&self) -> Choice {
        let states = [(!self.is_enabled, "disabled"), (self.has_mark, "on"), (self.has_more, "more")];
        Choice {
            title: self.title.clone(),
            keys: self.shortcut.as_ref().and_then(Key::spelled),
            states: states.iter().filter(|(is_so, _)| *is_so).map(|(_, state)| state.to_string()).collect(),
        }
    }
}

/// Menus mark the letter that goes with Alt with a sign before it. Two of them are one real sign.
fn without_signs(title: &str) -> String {
    let mut plain = String::new();
    let mut letters = title.chars().peekable();
    while let Some(letter) = letters.next() {
        if letter != '&' {
            plain.push(letter);
        } else if letters.peek() == Some(&'&') {
            plain.push('&');
            letters.next();
        }
    }
    // In some languages the letter stands behind the title, in brackets.
    let title = plain.trim();
    match title.strip_suffix(')').and_then(|title| title.rsplit_once('(')) {
        Some((name, letter)) if letter.len() == 1 && !name.is_ascii() => name.trim().to_owned(),
        _ => title.to_owned(),
    }
}

/// The entry that is meant: the same words, or the same without the dots at the end. Or the only one that begins so, where
/// whoever asked is told which one it is before anything happens.
pub fn best<S: AsRef<str>>(name: &str, titles: &[S], is_beginning_enough: bool) -> Option<usize> {
    let plain = |text: &str| text.to_lowercase().replace('…', "").replace("...", "").trim().to_owned();
    if let Some(same) = titles.iter().position(|title| title.as_ref() == name) {
        return Some(same);
    }
    let wanted = plain(name);
    if wanted.is_empty() {
        return None;
    }
    if let Some(same) = titles.iter().position(|title| plain(title.as_ref()) == wanted) {
        return Some(same);
    }
    let mut similar = titles.iter().enumerate().filter(|(_, title)| is_beginning_enough && plain(title.as_ref()).starts_with(&wanted));
    let first = similar.next()?.0;
    similar.next().is_none().then_some(first)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn finds_an_entry_by_its_name() {
        let titles = ["New", "Save…", "Save As...", "Export", "Find", "Find Next"];
        assert_eq!(best("Save", &titles, true), Some(1));
        assert_eq!(best("save as", &titles, true), Some(2));
        assert_eq!(best("Exp", &titles, true), Some(3));
        assert_eq!(best("Find", &titles, true), Some(4));
        assert_eq!(best("Fin", &titles, true), None);
        assert_eq!(best("Print", &titles, true), None);
        assert_eq!(best("", &titles, true), None);
        // Where nobody is asked again, only the whole name counts.
        assert_eq!(best("Exp", &titles, false), None);
        assert_eq!(best("save as", &titles, false), Some(2));
    }

    #[test]
    fn reads_a_title_and_its_key() {
        let (title, key) = Entry::read("&Save\tCtrl+S");
        assert_eq!((title.as_str(), key.unwrap().spelled().as_deref()), ("Save", Some("ctrl+s")));
        assert_eq!(Entry::read("Fish && Chips").0, "Fish & Chips");
        assert_eq!(Entry::read("ファイル(&F)").0, "ファイル");
        assert_eq!(Entry::read("Zoom (1)").0, "Zoom (1)");
    }

    #[test]
    fn the_clipboard_belongs_to_the_person_in_every_menu() {
        let entry = |text: &str| {
            let (title, shortcut) = Entry::read(text);
            Entry { title, shortcut, is_enabled: true, ..Entry::default() }
        };
        for text in ["&Copy\tCtrl+C", "Copy as Text", "Paste special…", "Einfügen", "Duplicate\tCtrl+V", "复制", "Cu&t\tShift+Del"] {
            assert!(entry(text).uses_clipboard(), "{text}");
        }
        for text in ["Save\tCtrl+S", "Copyright", "Delete\tDel", "Select all\tCtrl+A"] {
            assert!(!entry(text).uses_clipboard(), "{text}");
        }
    }

    #[test]
    fn says_what_an_entry_is() {
        let choice = Entry { title: "Export".into(), has_more: true, ..Entry::default() }.choice();
        assert_eq!(choice, Choice { title: "Export".into(), keys: None, states: vec!["disabled".into(), "more".into()] });
    }
}
