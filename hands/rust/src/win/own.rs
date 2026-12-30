//! Whether this program may work for the one that started it.
//!
//! What an agent runs is shut in, with a token that may do little, and what it starts is shut in as well. The hands never
//! work for that. Beside the app they work only for the app: somewhere above them it has to be the one that started them.

use super::apps::{own_rights, program_of};
use crate::senses::Pid;
use std::collections::HashMap;
use std::path::Path;
use windows::Win32::Foundation::{CloseHandle, HANDLE};
use windows::Win32::Security::{GetTokenInformation, IsTokenRestricted, TokenIsAppContainer, TOKEN_QUERY};
use windows::Win32::System::Diagnostics::ToolHelp::{CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS};
use windows::Win32::System::Threading::{GetCurrentProcess, GetProcessTimes, OpenProcess, OpenProcessToken, PROCESS_QUERY_LIMITED_INFORMATION};

/// The names of the app beside which the hands are installed.
const APPS: [&str; 2] = ["Hypergravity.exe", "hypergravity-windows.exe"];

/// What Windows gives to every program that a person starts.
const USUAL_RIGHTS: u32 = 0x2000;

/// The helper is a Python, and one from a virtual environment starts another one.
const MOST_BETWEEN: usize = 4;

pub fn may_work() -> bool {
    let Ok(own) = std::env::current_exe() else { return false };
    allows(&own, is_shut_in(), &starters(), &|path| path.is_file())
}

/// The screen of the person is only for the app that is installed: beside it nobody else can have started this.
pub fn may_share_screen() -> bool {
    let is_beside_app = std::env::current_exe().is_ok_and(|own| !apps_beside(&own, &|path| path.is_file()).is_empty());
    is_beside_app && may_work()
}

/// In the folder of the hands, or in the one around it.
fn apps_beside(executable: &Path, is_file: &dyn Fn(&Path) -> bool) -> Vec<String> {
    let folders = executable.ancestors().skip(1).take(2);
    let places = folders.flat_map(|folder| APPS.map(|name| folder.join(name)));
    places.filter(|path| is_file(path)).map(|path| path.to_string_lossy().to_lowercase()).collect()
}

/// `starters`: the programs above this one, the nearest first.
fn allows(executable: &Path, is_shut_in: Option<bool>, starters: &[String], is_file: &dyn Fn(&Path) -> bool) -> bool {
    if is_shut_in != Some(false) || !executable.is_absolute() {
        return false;
    }
    let apps = apps_beside(executable, is_file);
    apps.is_empty() || starters.iter().take(MOST_BETWEEN).any(|starter| apps.contains(&starter.to_lowercase()))
}

/// None when Windows did not say it, which counts as a yes.
fn is_shut_in() -> Option<bool> {
    unsafe {
        let mut token = HANDLE::default();
        OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &mut token).ok()?;
        let (mut is_contained, mut size) = (0u32, 0);
        let asked = GetTokenInformation(token, TokenIsAppContainer, Some((&mut is_contained as *mut u32).cast()), 4, &mut size);
        let is_restricted = IsTokenRestricted(token).is_ok();
        let _ = CloseHandle(token);
        asked.ok()?;
        Some(is_contained != 0 || is_restricted || own_rights() < USUAL_RIGHTS)
    }
}

/// When a process began. A number is given again after its process ended, and that one is younger than its children.
fn began(pid: Pid) -> Option<u64> {
    unsafe {
        let process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid).ok()?;
        let mut times = [windows::Win32::Foundation::FILETIME::default(); 4];
        let [began, ended, inside, outside] = &mut times;
        let is_known = GetProcessTimes(process, began, ended, inside, outside).is_ok();
        let _ = CloseHandle(process);
        is_known.then(|| u64::from(times[0].dwHighDateTime) << 32 | u64::from(times[0].dwLowDateTime))
    }
}

fn starters() -> Vec<String> {
    let mut parents: HashMap<Pid, Pid> = HashMap::new();
    unsafe {
        let Ok(list) = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0) else { return Vec::new() };
        let mut entry = PROCESSENTRY32W { dwSize: size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
        let mut is_more = Process32FirstW(list, &mut entry).is_ok();
        while is_more {
            parents.insert(entry.th32ProcessID, entry.th32ParentProcessID);
            is_more = Process32NextW(list, &mut entry).is_ok();
        }
        let _ = CloseHandle(list);
    }
    let above = |pid: &Pid| {
        let parent = *parents.get(pid)?;
        (parent > 4 && began(parent)? <= began(*pid)?).then_some(parent)
    };
    std::iter::successors(Some(std::process::id()), above).skip(1).take(MOST_BETWEEN).map(|pid| program_of(pid).unwrap_or_default()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    const HANDS: &str = r"C:\Apps\Hypergravity\hypergravity-hands.exe";
    const APP: &str = r"C:\Apps\Hypergravity\Hypergravity.exe";

    fn allowed(executable: &str, is_shut_in: Option<bool>, starters: &[&str]) -> bool {
        let starters: Vec<String> = starters.iter().map(|path| path.to_string()).collect();
        allows(Path::new(executable), is_shut_in, &starters, &|path| path == Path::new(APP))
    }

    #[test]
    fn a_command_that_is_shut_in_cannot_borrow_the_hands() {
        let built = r"C:\Build\hands\rust\target\release\hypergravity-hands.exe";
        assert!(allowed(built, Some(false), &[]));
        for is_shut_in in [Some(true), None] {
            assert!(!allowed(built, is_shut_in, &[]));
            assert!(!allowed(HANDS, is_shut_in, &[APP]));
        }
        assert!(!allowed("hypergravity-hands.exe", Some(false), &[APP]));
    }

    #[test]
    fn beside_the_app_only_the_app_may_start_them() {
        let (python, base) = (r"C:\Apps\Hypergravity\server\.venv\Scripts\python.exe", r"C:\Python\python.exe");
        assert!(allowed(HANDS, Some(false), &[python, APP]));
        assert!(allowed(HANDS, Some(false), &[base, python, r"c:\apps\hypergravity\hypergravity.exe"]));
        assert!(allowed(r"C:\Apps\Hypergravity\server\hypergravity-hands.exe", Some(false), &[python, APP]));
        assert!(!allowed(HANDS, Some(false), &[]));
        assert!(!allowed(HANDS, Some(false), &[r"C:\Windows\System32\cmd.exe", r"C:\Windows\explorer.exe"]));
        assert!(!allowed(HANDS, Some(false), &[python, r"C:\Other\Hypergravity.exe"]));
        assert!(!allowed(HANDS, Some(false), &["a", "b", "c", "d", APP]));
    }

    #[test]
    fn knows_who_started_it() {
        assert_eq!(is_shut_in(), Some(false));
        assert!(!starters().is_empty());
    }
}
