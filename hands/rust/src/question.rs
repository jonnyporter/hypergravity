//! One line that comes in: `{"id": 7, "do": "press", "session": "a", "app": "notepad.exe", "window": 1, "thing": 4}`.
//! Everything but `id` and `do` depends on what is asked.

use serde::Deserialize;

#[derive(Clone, Debug, Default, Deserialize)]
pub struct Question {
    pub id: i64,
    #[serde(rename = "do")]
    pub what: String,
    /// Whose work it is. Every session has its own yes for each app.
    pub session: Option<String>,
    /// The name that the system has for an app, such as `notepad.exe` or `Microsoft.WindowsNotepad_8wekyb3d8bbwe!App`.
    pub app: Option<String>,
    /// Only needed when an app runs twice.
    pub pid: Option<i64>,
    pub window: Option<i64>,
    pub thing: Option<i64>,
    /// A place in the window, from its top left, for things that have no words.
    pub at: Option<Vec<f64>>,
    /// What was there when it was decided. If it is something else now, nothing happens.
    pub expect: Option<Expected>,
    pub text: Option<String>,
    pub path: Option<Vec<String>>,
    pub option: Option<String>,
    pub keys: Option<String>,
    /// `append` for write, and `say` for keys and choose: say what it would do, and do nothing.
    pub how: Option<String>,
    /// Press twice.
    pub times: Option<i64>,
    pub to: Option<Target>,
    pub pages: Option<f64>,
    pub seconds: Option<f64>,
    pub gone: Option<bool>,
    pub file: Option<String>,
    pub url: Option<String>,
    pub search: Option<String>,
    pub ask: Option<String>,
    pub on: Option<bool>,
    /// With `watch`: this session takes over the PC. It works in front of the person, who ends that with the mouse or a key.
    pub front: Option<bool>,
    /// Live uses a separate pointer. Between messages only that pointer and Stop stay on.
    pub live: Option<bool>,
    pub idle: Option<bool>,
    /// Non-strict proactive mode in Slingshot: allows dev, editor and AI apps while passwords, money and prompts stay closed.
    pub relaxed: Option<bool>,
    /// Includes the last step of an app_do with several steps.
    pub batch: Option<bool>,
    #[serde(rename = "handOver")]
    pub hand_over: Option<bool>,
    /// The person allowed the clipboard for this.
    pub clipboard: Option<bool>,
    /// More steps follow at once, and the next one looks for itself whether its thing is there. So nobody waits longer than
    /// needed after one that opens nothing, such as writing into a field.
    pub quick: Option<bool>,
    /// The longest side of a picture.
    pub most: Option<i64>,
    /// What the badge and the menu say.
    pub words: Option<Words>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Deserialize)]
pub struct Expected {
    pub role: Option<String>,
    pub name: Option<String>,
    pub site: Option<String>,
    /// The `mark` of the window that a person said yes to.
    pub mark: Option<String>,
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Deserialize)]
pub struct Words {
    pub badge: String,
    pub stop: String,
}

/// Another thing, a place, or a word such as `down`.
#[derive(Clone, Debug, PartialEq, Deserialize)]
#[serde(untagged)]
pub enum Target {
    Thing(i64),
    Place([f64; 2]),
    Word(String),
}

impl Question {
    pub fn mark(&self) -> Option<&str> {
        self.expect.as_ref().and_then(|expect| expect.mark.as_deref())
    }

    /// Somebody only wants to know what it would do.
    pub fn only_says(&self) -> bool {
        self.how.as_deref() == Some("say")
    }

    pub fn is_quick(&self) -> bool {
        self.quick == Some(true)
    }

    pub fn place(&self) -> Option<crate::geometry::Point> {
        match self.at.as_deref() {
            Some([x, y]) => Some(crate::geometry::Point::new(*x, *y)),
            _ => None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn question(line: &str) -> Question {
        serde_json::from_str(line).unwrap()
    }

    #[test]
    fn reads_where_to() {
        assert_eq!(question(r#"{"id":1,"do":"drag","to":7}"#).to, Some(Target::Thing(7)));
        assert_eq!(question(r#"{"id":1,"do":"drag","to":[10,20.5]}"#).to, Some(Target::Place([10.0, 20.5])));
        assert_eq!(question(r#"{"id":1,"do":"scroll","to":"bottom"}"#).to, Some(Target::Word("bottom".into())));
    }

    #[test]
    fn reads_what_was_expected() {
        let asked = question(r#"{"id":1,"do":"press","thing":1,"expect":{"role":"button","name":"Send","site":"bank.example"}}"#);
        let expect = Expected { role: Some("button".into()), name: Some("Send".into()), site: Some("bank.example".into()), mark: None };
        assert_eq!(asked.expect, Some(expect));
        assert_eq!(question(r#"{"id":1,"do":"open","app":"chrome","url":"https://example.com"}"#).url.as_deref(), Some("https://example.com"));
    }

    #[test]
    fn refuses_what_is_no_question() {
        for line in ["this is no question", r#"{"id":"#, r#"{"id":1,"do":"press","thing":"the third"}"#, r#"{"do":"look"}"#] {
            assert!(serde_json::from_str::<Question>(line).is_err(), "{line}");
        }
    }
}
