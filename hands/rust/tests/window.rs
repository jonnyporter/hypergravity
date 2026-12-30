//! The whole program at work in a small window of its own, `examples/test_window.rs`. Everything here happens behind the
//! windows of whoever uses this PC: nothing takes the front, moves the pointer or presses a key of the real keyboard.
#![cfg(windows)]

use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::mpsc::{channel, Receiver};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};
use windows::core::BOOL;
use windows::Win32::Foundation::{HWND, LPARAM};
use windows::Win32::UI::WindowsAndMessaging::*;

const APP: &str = "net.oovra.hypergravity.hands.testapp";

/// Two windows at a time are enough on the screen of somebody else.
static PLACES: [Mutex<()>; 2] = [Mutex::new(()), Mutex::new(())];
static STARTED: AtomicUsize = AtomicUsize::new(0);

struct Program {
    child: Child,
    input: Option<ChildStdin>,
}

impl Program {
    fn start(path: PathBuf, arguments: &[&str]) -> (Program, BufReader<std::process::ChildStdout>) {
        let mut child = Command::new(&path).args(arguments).stdin(Stdio::piped()).stdout(Stdio::piped()).spawn().unwrap_or_else(|why| panic!("{path:?}: {why}"));
        let (input, output) = (child.stdin.take(), child.stdout.take().unwrap());
        (Program { child, input }, BufReader::new(output))
    }
}

impl Drop for Program {
    /// Both end with their input.
    fn drop(&mut self) {
        drop(self.input.take());
        let end = Instant::now() + Duration::from_secs(5);
        while Instant::now() < end {
            if self.child.try_wait().is_ok_and(|ended| ended.is_some()) {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let _ = self.child.kill();
    }
}

struct Test {
    hands: Program,
    window: Program,
    handle: HWND,
    /// What the window says that happened to it.
    log: Arc<Mutex<Vec<String>>>,
    answers: Receiver<Value>,
    events: Arc<Mutex<Vec<Value>>>,
    number: i64,
    last: Value,
    _place: MutexGuard<'static, ()>,
}

impl Test {
    fn new(arguments: &[&str]) -> Test {
        let place = PLACES[STARTED.fetch_add(1, Ordering::Relaxed) % 2].lock().unwrap_or_else(|broken| broken.into_inner());
        let hands = PathBuf::from(env!("CARGO_BIN_EXE_hypergravity-hands"));
        let example = hands.parent().unwrap().join("examples").join("test_window.exe");
        let (window, mut said) = Program::start(example, arguments);
        let log = Arc::new(Mutex::new(Vec::new()));
        let handle = loop {
            let mut line = String::new();
            assert!(said.read_line(&mut line).is_ok_and(|length| length > 0), "The window did not open.");
            if let Some(rest) = line.trim().strip_prefix("ready ") {
                break HWND(rest.split(' ').next().unwrap().parse::<isize>().unwrap() as *mut _);
            }
        };
        let heard = log.clone();
        std::thread::spawn(move || said.lines().map_while(Result::ok).for_each(|line| heard.lock().unwrap().push(line)));

        let (hands, output) = Program::start(hands, &["--only", APP]);
        let (send, answers) = channel();
        let events = Arc::new(Mutex::new(Vec::new()));
        let noted = events.clone();
        std::thread::spawn(move || {
            for line in output.lines().map_while(Result::ok) {
                let line: Value = serde_json::from_str(&line).expect("Every line is JSON.");
                if line.get("event").is_some() {
                    noted.lock().unwrap().push(line);
                } else {
                    let _ = send.send(line);
                }
            }
        });
        Test { hands, window, handle, log, answers, events, number: 0, last: Value::Null, _place: place }
    }

    fn begun(arguments: &[&str]) -> Test {
        let mut test = Test::new(arguments);
        assert_eq!(test.ok("allow", json!({})), json!({ "done": true }));
        assert_eq!(test.ok("watch", json!({ "on": true, "words": { "badge": "Test works here", "stop": "Stop" } })), json!({ "done": true }));
        test.look();
        test
    }

    fn ask(&mut self, what: &str, given: Value) -> Value {
        self.number += 1;
        let mut question = json!({ "id": self.number, "do": what, "session": "test", "app": APP, "pid": self.window.child.id() });
        question.as_object_mut().unwrap().extend(given.as_object().unwrap().clone());
        let mut line = question.to_string();
        line.push('\n');
        self.hands.input.as_mut().unwrap().write_all(line.as_bytes()).unwrap();
        let answer = self.answers.recv_timeout(Duration::from_secs(20)).expect("an answer");
        assert_eq!(answer["id"], self.number);
        if let Some(state) = answer["ok"].get("state").or_else(|| answer["ok"].get("things").map(|_| &answer["ok"])) {
            self.last = state.clone();
        }
        // Whatever was done, the person keeps the front.
        let mut front = 0;
        unsafe { GetWindowThreadProcessId(GetForegroundWindow(), Some(&mut front)) };
        assert!(front != self.window.child.id() && front != self.hands.child.id(), "{what} took the front.");
        answer
    }

    fn ok(&mut self, what: &str, given: Value) -> Value {
        let answer = self.ask(what, given);
        assert!(answer.get("ok").is_some(), "{what}: {answer}");
        answer["ok"].clone()
    }

    fn trouble(&mut self, what: &str, given: Value) -> (String, String) {
        let answer = self.ask(what, given);
        assert!(answer.get("error").is_some(), "{what}: {answer}");
        (answer["error"]["why"].as_str().unwrap().into(), answer["error"]["text"].as_str().unwrap().into())
    }

    fn look(&mut self) -> Value {
        self.ok("look", json!({}))
    }

    /// A thing of the last look, by its role and name.
    fn thing(&self, role: &str, name: &str) -> &Value {
        let things = self.last["things"].as_array().unwrap();
        things.iter().find(|thing| thing["role"] == role && thing["name"] == name).unwrap_or_else(|| panic!("There is no {role} {name}: {}", self.last))
    }

    fn n(&self, role: &str, name: &str) -> i64 {
        self.thing(role, name)["n"].as_i64().unwrap()
    }

    fn logged(&self, what: &str) -> bool {
        let end = Instant::now() + Duration::from_secs(1);
        while Instant::now() < end {
            if self.log.lock().unwrap().iter().any(|line| line == what) {
                return true;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        false
    }
}

fn why(why: &str, text: &str) -> (String, String) {
    (why.into(), text.into())
}

#[test]
fn reads_a_window_and_keeps_its_secrets() {
    let mut test = Test::new(&[]);
    assert_eq!(test.trouble("look", json!({})), why("not_allowed", "Nobody allowed this app yet."));
    // With `--only` nothing else exists, whatever somebody says yes to.
    assert_eq!(test.trouble("allow", json!({ "app": "notepad.exe" })).0, "never");
    assert_eq!(test.trouble("press", json!({ "thing": 1 })).0, "not_allowed");
    let apps = test.ok("apps", json!({}));
    assert!(apps["apps"].as_array().unwrap().iter().all(|app| app["id"] == APP));

    test.ok("allow", json!({}));
    let look = test.look();
    assert_eq!((&look["title"], &look["app"]["id"], &look["states"]), (&json!("Hands test"), &json!(APP), &json!([])));
    assert_eq!(test.thing("field", "Name")["value"], "Jane");
    for name in ["Password", "API key"] {
        let secret = test.thing("password", name);
        assert_eq!((secret["is_secret"].as_bool(), secret.get("value")), (Some(true), None));
    }
    assert!(!look.to_string().contains("hunter2") && !look.to_string().contains("sk-"));
    assert_eq!(test.thing("checkbox", "Send news")["states"], json!(["on"]));
    assert_eq!(test.thing("button", "Never")["states"], json!(["disabled"]));
    assert_eq!(test.thing("popup", "Color")["value"], "Red");
    assert_eq!(test.thing("slider", "Volume")["value"], "0");
    assert_eq!(look["default"], test.thing("button", "Count")["n"]);
    let table = look["things"].as_array().unwrap().iter().find(|thing| thing["role"] == "table").unwrap();
    assert!(table["value"].as_str().unwrap().ends_with("of 500"));
    test.thing("row", "R-1002 | Cole | 72.50");
    // The numbers and the mark stay as long as nothing changes.
    let again = test.look();
    assert_eq!((&again["mark"], &again["things"]), (&look["mark"], &look["things"]));

    // More of a long text, and rows that are out of sight.
    let note = test.n("textarea", "Note");
    let text = test.ok("look", json!({ "thing": note }));
    assert!(text.to_string().contains("Line 60"), "{text}");
    let found = test.ok("look", json!({ "search": "R-1300" }));
    assert!(found.to_string().contains("R-1300 | "), "{found}");
}

#[test]
fn presses_by_name() {
    let mut test = Test::begun(&[]);
    let (count, mark) = (test.n("button", "Count"), test.last["mark"].clone());
    let pressed = test.ok("press", json!({ "thing": count, "expect": { "role": "button", "name": "Count", "mark": mark } }));
    assert_eq!((&pressed["how"], &pressed["changed"], &pressed["notes"]), (&json!("action"), &json!(true), &json!([])));
    test.thing("text", "Total 1");
    assert!(test.logged("count"));
    // The mark is an old one now, and another name is no longer there.
    let old = test.trouble("press", json!({ "thing": count, "expect": { "name": "Send" } }));
    assert_eq!(old, why("changed", &format!("e{count} is now button \"Count\".")));

    let (never, password) = (test.n("button", "Never"), test.n("password", "Password"));
    assert_eq!(test.trouble("press", json!({ "thing": never })), why("not_possible", "\"Never\" is switched off."));
    assert_eq!(test.trouble("press", json!({ "thing": password })), why("secret", "Passwords are for the person."));
    let (popup, slider) = (test.n("popup", "Color"), test.n("slider", "Volume"));
    assert_eq!(test.trouble("press", json!({ "thing": popup })), why("unclear", "Use choose, and say what to choose."));
    assert_eq!(test.trouble("press", json!({ "thing": slider })), why("unclear", "Use write, and say the number."));
    assert_eq!(test.trouble("press", json!({ "thing": 9_999 })).0, "gone");

    let (news, large, row) = (test.n("checkbox", "Send news"), test.n("radio", "Large"), test.n("row", "R-1002 | Cole | 72.50"));
    test.ok("press", json!({ "thing": news }));
    assert_eq!(test.thing("checkbox", "Send news")["states"], json!(["off"]));
    test.ok("press", json!({ "thing": large }));
    assert_eq!(test.thing("radio", "Large")["states"], json!(["selected"]));
    assert_eq!(test.ok("press", json!({ "thing": row }))["how"], "value");
    assert_eq!(test.thing("row", "R-1002 | Cole | 72.50")["states"], json!(["selected"]));
}

#[test]
fn a_place_is_only_for_what_has_no_number() {
    let mut test = Test::begun(&[]);
    let middle = |thing: &Value| {
        let side = |index: usize| thing["frame"][index].as_f64().unwrap();
        json!([side(0) + side(2) / 2.0, side(1) + side(3) / 2.0])
    };
    let (count, password) = (test.thing("button", "Count").clone(), middle(test.thing("password", "Password")));
    let text = format!("e{} button \"Count\" is at this place. Use its number.", count["n"]);
    assert_eq!(test.trouble("press", json!({ "at": middle(&count) })), why("unclear", &text));
    assert_eq!(test.trouble("press", json!({ "at": password })).0, "secret");
    assert_eq!(test.trouble("press", json!({ "at": [5_000, 20] })), why("unclear", "This place is outside the window."));

    // The drawing hears of the click where it was meant to be.
    let table = test.last["things"].as_array().unwrap().iter().find(|thing| thing["role"] == "table").unwrap()["frame"].clone();
    let (x, y) = (table[0].as_i64().unwrap() + 100, table[1].as_i64().unwrap() + table[3].as_i64().unwrap() + 80);
    assert_eq!(test.ok("press", json!({ "at": [x, y] }))["how"], "click");
    let log = test.log.lock().unwrap().join("\n");
    assert!(log.contains("down (") && log.contains("up ("), "{log}");
}

#[test]
fn writes_into_fields() {
    let mut test = Test::begun(&[]);
    let (name, note, volume) = (test.n("field", "Name"), test.n("textarea", "Note"), test.n("slider", "Volume"));
    let written = test.ok("write", json!({ "thing": name, "text": "Bob Ü 你好" }));
    assert_eq!(written["how"], "text");
    assert_eq!(test.thing("field", "Name")["value"], "Bob Ü 你好");
    test.ok("write", json!({ "thing": name, "text": " Smith", "how": "append" }));
    assert_eq!(test.thing("field", "Name")["value"], "Bob Ü 你好 Smith");
    assert!(test.logged("name Bob Ü 你好 Smith"), "The app heard of it as of any typing.");
    test.ok("write", json!({ "thing": note, "text": "One\nTwo" }));
    assert_eq!(test.thing("textarea", "Note")["value"], "One\nTwo");
    test.ok("write", json!({ "thing": volume, "text": "40" }));
    assert_eq!(test.thing("slider", "Volume")["value"], "40");
    assert!(test.logged("volume 40"), "The app heard of it as if somebody had moved it.");

    let (password, key, count) = (test.n("password", "Password"), test.n("password", "API key"), test.n("button", "Count"));
    assert_eq!(test.trouble("write", json!({ "thing": name, "text": "a\nb" })), why("unclear", "Only one line fits into this field."));
    assert_eq!(test.trouble("write", json!({ "thing": password, "text": "x" })).0, "secret");
    assert_eq!(test.trouble("write", json!({ "thing": key, "text": "x" })).0, "secret");
    assert_eq!(test.trouble("write", json!({ "thing": volume, "text": "loud" })), why("unclear", "Write a number."));
    assert_eq!(test.trouble("write", json!({ "thing": count, "text": "x" })), why("not_possible", "Nothing can be written into this button."));
    assert_eq!(test.trouble("write", json!({ "thing": name, "text": "a\u{1b}" })).0, "unclear");
    assert_eq!(test.trouble("write", json!({ "thing": name })), why("unclear", "Say what to write."));
}

#[test]
fn chooses_from_lists_and_menus() {
    let mut test = Test::begun(&[]);
    let color = test.n("popup", "Color");
    let titles = |answer: &Value| answer["choices"].as_array().unwrap().iter().map(|choice| choice["title"].as_str().unwrap().to_owned()).collect::<Vec<_>>();
    assert_eq!(titles(&test.ok("choose", json!({ "thing": color }))), ["Red", "Green", "Blue", "Green tea"]);
    let said = test.ok("choose", json!({ "thing": color, "option": "Blue", "how": "say" }));
    assert_eq!(said["means"], json!({ "what": "menu", "thing": color, "name": "Blue" }));
    assert_eq!(test.thing("popup", "Color")["value"], "Red");
    test.ok("choose", json!({ "thing": color, "option": "Blue" }));
    assert_eq!(test.thing("popup", "Color")["value"], "Blue");
    assert!(test.logged("choice"));
    let none = test.trouble("choose", json!({ "thing": color, "option": "Pink" }));
    assert_eq!(none, why("unclear", "There is no Pink. There are: Red, Green, Blue, Green tea."));

    assert_eq!(titles(&test.ok("choose", json!({ "path": [] }))), ["File", "Edit"]);
    assert_eq!(titles(&test.ok("choose", json!({ "path": ["File"] }))), ["Save", "Export", "Print"]);
    let saved = test.ok("choose", json!({ "path": ["File", "Save"] }));
    assert_eq!((&saved["how"], &saved["means"]["path"]), (&json!("menu"), &json!(["File", "Save"])));
    assert!(test.logged("save"));
    assert_eq!(test.trouble("choose", json!({ "path": ["Edit", "Copy"] })), why("not_allowed", "The clipboard belongs to the person."));
    assert_eq!(test.trouble("choose", json!({ "path": ["File", "Burn"] })).0, "unclear");

    let row = test.n("row", "R-1002 | Cole | 72.50");
    assert_eq!(titles(&test.ok("choose", json!({ "thing": row }))), ["Open row", "Copy"]);
    let copy = test.trouble("choose", json!({ "thing": row, "option": "Copy" }));
    assert_eq!(copy.0, "not_allowed");
    // No menu stays open on the screen of the person.
    assert!(unsafe { FindWindowW(windows::core::w!("#32768"), None) }.map_or(true, |menu| {
        let mut pid = 0;
        unsafe { GetWindowThreadProcessId(menu, Some(&mut pid)) };
        pid != test.window.child.id() || !unsafe { IsWindowVisible(menu) }.as_bool()
    }));
}

#[test]
fn presses_keys() {
    let mut test = Test::begun(&[]);
    let said = test.ok("keys", json!({ "keys": "ctrl+s", "how": "say" }));
    assert_eq!(said["means"], json!({ "what": "menu", "name": "Save", "path": ["File", "Save"] }));
    test.ok("keys", json!({ "keys": "ctrl+s" }));
    assert!(test.logged("save"));
    let (count, city, password) = (test.n("button", "Count"), test.n("field", "City"), test.n("password", "Password"));
    let returned = test.ok("keys", json!({ "keys": "return" }));
    assert_eq!(returned["means"], json!({ "what": "button", "thing": count, "name": "Count" }));
    test.thing("text", "Total 1");

    let typed = test.ok("keys", json!({ "keys": "shift+b", "thing": city }));
    assert_eq!((&typed["how"], &typed["means"]["what"]), (&json!("keys"), &json!("text")));
    assert_eq!(test.ok("write", json!({ "text": "erlin" }))["how"], "keys");
    assert_eq!(test.thing("field", "City")["value"], "Berlin");
    test.ok("keys", json!({ "keys": "backspace backspace" }));
    assert_eq!(test.thing("field", "City")["value"], "Berl");
    let next = test.ok("keys", json!({ "keys": "tab" }));
    assert_eq!(next["state"]["focused"], test.thing("textarea", "Note")["n"]);

    assert_eq!(test.trouble("keys", json!({ "keys": "a", "thing": password })).0, "secret");
    assert_eq!(test.trouble("keys", json!({ "keys": "ctrl+v" })).0, "not_allowed");
    assert_eq!(test.trouble("keys", json!({ "keys": "down return" })).0, "unclear");
    assert_eq!(test.trouble("keys", json!({ "keys": "ctrl+nothing" })).0, "unclear");
}

#[test]
fn scrolls_a_list() {
    let mut test = Test::begun(&[]);
    let table = test.last["things"].as_array().unwrap().iter().find(|thing| thing["role"] == "table").unwrap()["n"].clone();
    let first = |test: &Test| test.last["things"].as_array().unwrap().iter().find(|thing| thing["role"] == "row").unwrap()["name"].as_str().unwrap()[..6].to_owned();
    assert_eq!(first(&test), "R-1000");
    let down = test.ok("scroll", json!({ "thing": table, "to": "down" }));
    assert_eq!((&down["how"], &down["changed"]), (&json!("value"), &json!(true)));
    assert_ne!(first(&test), "R-1000");
    test.ok("scroll", json!({ "thing": table, "to": "bottom" }));
    assert!(test.last.to_string().contains("R-1499"));
    assert_eq!(test.ok("scroll", json!({ "thing": table, "to": "down" }))["how"], "nothing");
    test.ok("scroll", json!({ "thing": table, "to": "top" }));
    assert_eq!(first(&test), "R-1000");
    assert_eq!(test.trouble("scroll", json!({ "to": "around" })), why("unclear", "Say up, down, left, right, top or bottom."));
}

#[test]
fn a_question_of_the_app_comes_first() {
    let mut test = Test::begun(&[]);
    let (ask, window) = (test.n("button", "Ask"), test.last["window"].clone());
    test.ok("press", json!({ "thing": ask }));
    let state = test.last.clone();
    assert_eq!((&state["title"], &state["states"]), (&json!("Delete everything?"), &json!(["modal"])));
    assert_ne!(state["window"], window);
    assert_eq!(state["others"][0]["window"], window);
    test.thing("text", "This deletes 42 files.");
    assert_eq!((&state["default"], &state["cancel"]), (&json!(test.n("button", "Delete")), &json!(test.n("button", "Cancel"))));
    let says = test.ok("keys", json!({ "keys": "return", "how": "say" }));
    assert_eq!(says["means"]["name"], "Delete");
    let closed = test.ok("keys", json!({ "keys": "escape" }));
    assert_eq!((&closed["notes"], &closed["state"]["window"]), (&json!(["window_closed"]), &window));
    assert!(test.logged("no"));
}

#[test]
fn takes_a_picture_without_the_secrets() {
    let mut test = Test::begun(&[]);
    let picture = test.ok("picture", json!({}));
    assert_eq!((&picture["hidden"], &picture["mark"]), (&json!(2), &test.last["mark"]));
    assert_eq!(picture["size"], test.last["size"]);
    // Base64 of how every JPEG begins.
    assert!(picture["picture"].as_str().unwrap().starts_with("/9j/"));
}

#[test]
fn waits_for_a_text_and_a_clock_does_not_hold_it_up() {
    let mut test = Test::begun(&["--clock"]);
    assert_eq!(test.ok("wait_for", json!({ "text": "Total 0", "seconds": 2 }))["notes"], json!([]));
    assert_eq!(test.ok("wait_for", json!({ "text": "Total 1", "seconds": 0.5 }))["notes"], json!(["time_over"]));
    assert_eq!(test.ok("wait_for", json!({ "text": "Total 1", "gone": true, "seconds": 2 }))["notes"], json!([]));
    let (count, start) = (test.n("button", "Count"), Instant::now());
    test.ok("press", json!({ "thing": count }));
    assert!(start.elapsed() < Duration::from_secs(3), "{:?}", start.elapsed());
    test.thing("text", "Total 1");
}

fn shown_by(pid: u32, class: &str) -> Vec<HWND> {
    unsafe extern "system" fn note(window: HWND, list: LPARAM) -> BOOL {
        unsafe { (*(list.0 as *mut Vec<HWND>)).push(window) };
        true.into()
    }
    let mut all: Vec<HWND> = Vec::new();
    let _ = unsafe { EnumWindows(Some(note), LPARAM(&mut all as *mut _ as isize)) };
    let is_it = |window: &HWND| unsafe {
        let (mut owner, mut name) = (0, [0u16; 64]);
        GetWindowThreadProcessId(*window, Some(&mut owner));
        let length = GetClassNameW(*window, &mut name) as usize;
        owner == pid && IsWindowVisible(*window).as_bool() && String::from_utf16_lossy(&name[..length]) == class
    };
    all.into_iter().filter(is_it).collect()
}

#[test]
fn the_window_that_is_worked_in_has_a_mark() {
    let mut test = Test::begun(&[]);
    let pid = test.hands.child.id();
    assert!(shown_by(pid, "HypergravityBadge").is_empty());
    let count = test.n("button", "Count");
    test.ok("press", json!({ "thing": count }));
    let wait = |is_shown: bool| {
        let end = Instant::now() + Duration::from_secs(2);
        while shown_by(pid, "HypergravityBadge").is_empty() == is_shown && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(20));
        }
        shown_by(pid, "HypergravityBadge")
    };
    let badges = wait(true);
    assert_eq!(badges.len(), 1);
    unsafe {
        let mut affinity = 0;
        GetWindowDisplayAffinity(badges[0], &mut affinity).unwrap();
        assert_eq!(affinity, WDA_EXCLUDEFROMCAPTURE.0, "It is in no picture.");
        // Right over the window, and under whatever covers that. It follows a few times a second.
        let end = Instant::now() + Duration::from_secs(3);
        while GetWindow(test.handle, GW_HWNDPREV).ok() != Some(badges[0]) {
            assert!(Instant::now() < end, "The mark is not on its window.");
            std::thread::sleep(Duration::from_millis(5));
        }
        assert!(GetWindowLongPtrW(badges[0], GWL_EXSTYLE) as u32 & WS_EX_NOACTIVATE.0 != 0);

        // A click on its right side stops the work, as a person would do it.
        let mut edges = windows::Win32::Foundation::RECT::default();
        GetClientRect(badges[0], &mut edges).unwrap();
        let place = LPARAM(((edges.bottom / 2) << 16 | (edges.right - 6)) as isize);
        PostMessageW(Some(badges[0]), WM_LBUTTONUP, Default::default(), place).unwrap();
    }
    std::thread::sleep(Duration::from_millis(200));
    assert_eq!(*test.events.lock().unwrap(), [json!({ "event": "stopped", "sessions": ["test"], "by": "badge" })]);
    assert_eq!(test.trouble("press", json!({ "thing": count })).0, "stopped");
    test.ok("go_on", json!({}));
    test.ok("press", json!({ "thing": count }));
    test.ok("watch", json!({ "on": false }));
    assert!(wait(false).is_empty());
    assert_eq!(test.trouble("press", json!({ "thing": count })), why("unclear", "Say watch first."));
}

/// It brings the window to the front and shows a pointer of its own there. Run it only on a PC that nobody uses right now.
#[test]
#[ignore = "takes the front for a few seconds"]
fn works_live_with_a_pointer_of_its_own() {
    let mut test = Test::new(&[]);
    test.ok("allow", json!({}));
    let words = json!({ "badge": "Test works here", "stop": "Stop" });
    test.ok("watch", json!({ "on": true, "live": true, "words": words }));
    test.look();
    let count = test.n("button", "Count");
    let mut place = Default::default();
    unsafe { GetCursorPos(&mut place) }.unwrap();
    let question = json!({ "id": 100, "do": "press", "session": "test", "app": APP, "thing": count });
    writeln!(test.hands.input.as_mut().unwrap(), "{question}").unwrap();
    let answer = test.answers.recv_timeout(Duration::from_secs(20)).unwrap();
    assert_eq!(answer["ok"]["changed"], true, "{answer}");
    assert_eq!(shown_by(test.hands.child.id(), "HypergravityPointer").len(), 1);
    // The pointer of the person stays where it is.
    let mut now = Default::default();
    unsafe { GetCursorPos(&mut now) }.unwrap();
    assert_eq!(place, now);
}

#[test]
fn the_screen_is_only_for_the_app_that_is_installed() {
    for arguments in [&["--screen"][..], &["--screen", "--only", APP]] {
        let (mut program, output) = Program::start(PathBuf::from(env!("CARGO_BIN_EXE_hypergravity-hands")), arguments);
        assert_eq!(output.lines().map_while(Result::ok).collect::<Vec<_>>(), [r#"{"error":"Only Hypergravity may start this."}"#]);
        assert_eq!(program.child.wait().unwrap().code(), Some(1));
    }
}

#[test]
#[ignore = "moves the real pointer and presses real keys, in the window of this test, which lies in front for that moment"]
fn a_phone_clicks_and_writes_with_real_input() {
    use hypergravity_hands::owner_input::OwnerInput;
    use hypergravity_hands::screen::Sink;
    use hypergravity_hands::win::{owner::OwnerEvents, viewing::main_screen, window};
    let test = Test::new(&[]);
    window::use_real_points();
    let (screen, _) = main_screen().unwrap();
    let mut before = Default::default();
    unsafe {
        GetCursorPos(&mut before).unwrap();
        SetWindowPos(test.handle, Some(HWND_TOPMOST), 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE).unwrap();
    }
    let place = |part: i32| {
        let middle = window::frame(unsafe { GetDlgItem(Some(test.handle), part) }.unwrap()).middle();
        Some(vec![(middle.x - screen.x) / (screen.width - 1.0), (middle.y - screen.y) / (screen.height - 1.0)])
    };
    let mut phone = OwnerEvents::default();
    let mut send = |kind: &str, at: Option<Vec<f64>>, key: Option<&str>, text: Option<&str>| {
        phone.perform(&OwnerInput { kind: kind.into(), at, key: key.map(Into::into), text: text.map(Into::into), ..OwnerInput::default() }).unwrap();
        std::thread::sleep(Duration::from_millis(100));
    };
    send("tap", place(303), None, None);
    send("key", None, Some("cmd+a"), None);
    send("text", None, None, Some("Hé 1"));
    send("tap", place(101), None, None);
    unsafe { SetCursorPos(before.x, before.y) }.unwrap();
    let log = test.log.lock().unwrap().clone();
    assert!(log.contains(&"name Hé 1".to_owned()) && log.contains(&"count".to_owned()), "{log:?}");
}
