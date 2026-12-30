//! What a right click on the button in the taskbar offers, as the Dock does on the Mac: sessions that wait, and a new one.

use super::{app_id, NEW_SESSION_FLAG};
use std::path::Path;
use windows::core::{Interface, Result, HSTRING, PCWSTR};
use windows::Win32::Storage::EnhancedStorage::PKEY_Title;
use windows::Win32::System::Com::StructuredStorage::PROPVARIANT;
use windows::Win32::System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER};
use windows::Win32::UI::Shell::Common::{IObjectArray, IObjectCollection};
use windows::Win32::UI::Shell::PropertiesSystem::IPropertyStore;
use windows::Win32::UI::Shell::{DestinationList, EnumerableObjectCollection, ICustomDestinationList, IShellLinkW, ShellLink};

const MOST_SESSIONS: usize = 5;
const LONGEST_TITLE: usize = 100;

/// `sessions` are the titles and ids of those that wait. None of them stay behind when the app ends.
pub fn show(sessions: &[(String, String)]) -> Result<()> {
    let program = std::env::current_exe().map_err(|_| windows::core::Error::from_thread())?;
    unsafe {
        let list: ICustomDestinationList = CoCreateInstance(&DestinationList, None, CLSCTX_INPROC_SERVER)?;
        list.SetAppID(&HSTRING::from(app_id()))?;
        let mut room = 0;
        let removed: IObjectArray = list.BeginList(&mut room)?;
        let gone = arguments_of(&removed);
        let entries: Vec<_> = sessions
            .iter()
            .map(|(title, id)| (title, format!("hypergravity://session/{id}")))
            // The whole group is refused when one is in it that the person has just removed there.
            .filter(|(_, link)| !gone.contains(link))
            .take(MOST_SESSIONS)
            .map(|(title, link)| entry(&program, &shortened(title), &link))
            .collect::<Result<_>>()?;
        if !entries.is_empty() {
            // Refused as well where the person turned such lists off in the settings of Windows.
            let _ = list.AppendCategory(&HSTRING::from("Needs you"), &together(&entries)?);
        }
        list.AddUserTasks(&together(&[entry(&program, "New session", NEW_SESSION_FLAG)?])?)?;
        list.CommitList()
    }
}

fn shortened(title: &str) -> String {
    let line = title.split_whitespace().collect::<Vec<_>>().join(" ");
    match line.char_indices().nth(LONGEST_TITLE) {
        Some((end, _)) => format!("{}…", line[..end].trim_end()),
        None if line.is_empty() => "Untitled".to_string(),
        None => line,
    }
}

unsafe fn entry(program: &Path, title: &str, argument: &str) -> Result<IShellLinkW> {
    let link: IShellLinkW = CoCreateInstance(&ShellLink, None, CLSCTX_INPROC_SERVER)?;
    let program = HSTRING::from(program);
    link.SetPath(&program)?;
    link.SetArguments(&HSTRING::from(argument))?;
    link.SetIconLocation(&program, 0)?;
    let store: IPropertyStore = link.cast()?;
    store.SetValue(&PKEY_Title, &PROPVARIANT::from(title))?;
    store.Commit()?;
    Ok(link)
}

unsafe fn together(entries: &[IShellLinkW]) -> Result<IObjectArray> {
    let all: IObjectCollection = CoCreateInstance(&EnumerableObjectCollection, None, CLSCTX_INPROC_SERVER)?;
    for one in entries {
        all.AddObject(one)?;
    }
    all.cast()
}

unsafe fn arguments_of(entries: &IObjectArray) -> Vec<String> {
    (0..entries.GetCount().unwrap_or(0))
        .filter_map(|at| {
            let link: IShellLinkW = entries.GetAt(at).ok()?;
            let mut text = [0u16; 1024];
            link.GetArguments(&mut text).ok()?;
            PCWSTR(text.as_ptr()).to_string().ok()
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn titles_fit_in_one_line() {
        assert_eq!(shortened("  Fix the\n flaky  test "), "Fix the flaky test");
        assert_eq!(shortened(" \n"), "Untitled");
        assert_eq!(shortened(&"é".repeat(130)), format!("{}…", "é".repeat(100)));
    }

    #[test]
    fn windows_takes_the_list() {
        super::super::set_app_id("net.oovra.hypergravity.test");
        unsafe {
            let _ = windows::Win32::System::Com::CoInitializeEx(None, windows::Win32::System::Com::COINIT_APARTMENTTHREADED);
        }
        let waiting: Vec<_> = (0..7).map(|at| (format!("Session {at}"), format!("id-{at}"))).collect();
        show(&waiting).unwrap();
        show(&[]).unwrap();
        unsafe {
            let list: ICustomDestinationList = CoCreateInstance(&DestinationList, None, CLSCTX_INPROC_SERVER).unwrap();
            list.DeleteList(&HSTRING::from(app_id())).unwrap();
        }
    }
}
