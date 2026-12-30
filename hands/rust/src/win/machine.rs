//! Windows, as the hands need it.

use super::desk::WinDesk;
use super::senses::{desktop, on_wish, Desktop, Wish};
use super::signs::{Screen, Ui, WinSigns};
use super::{apps, window};
use crate::answer::{AppInfo, MacCheck, PermissionsAnswer};
use crate::apps::Offer;
use crate::machine::{Desk, Machine, Opening, Room, Running, Signs};
use crate::pointer::Pointer;
use crate::senses::{Pid, ScreenWindow, Senses, WindowId};
use crate::trouble::{Outcome, Trouble};
use crate::watch::Watch;
use std::sync::{Arc, OnceLock};
use windows::Win32::System::Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS};
use windows::Win32::System::Registry::{RegGetValueW, HKEY_LOCAL_MACHINE, RRF_RT_REG_DWORD, RRF_RT_REG_SZ};

pub struct WinMachine {
    pub ui: Ui,
    pointer: Arc<Pointer>,
    signs: OnceLock<Arc<WinSigns>>,
}

impl WinMachine {
    pub fn new(senses: Arc<dyn Senses>) -> WinMachine {
        let ui = Ui::default();
        let pointer = Arc::new(Pointer::new(senses, Arc::new(Screen(ui.clone()))));
        WinMachine { ui, pointer, signs: OnceLock::new() }
    }
}

fn as_administrator() -> Trouble {
    Trouble::impossible("This app runs as administrator. Windows lets no other program use its windows, so it is for the person only.")
}

/// Programs through which Windows asks the person something.
const PROMPTS: [&str; 4] = ["consent.exe", "credentialuibroker.exe", "coreauthenticationui.exe", "smartscreen.exe"];

pub fn is_prompt(program: &str) -> bool {
    PROMPTS.contains(&program)
}

impl Machine for WinMachine {
    fn leave(&self) {
        self.ui.close();
    }

    fn check(&self) -> MacCheck {
        let state = desktop();
        let mut power = SYSTEM_POWER_STATUS::default();
        let is_known = unsafe { GetSystemPowerStatus(&mut power) }.is_ok() && power.ACLineStatus <= 1;
        let front = window::front().and_then(apps::of);
        let is_asking = state == Desktop::Asking || front.is_some_and(|app| is_prompt(&app.program));
        MacCheck {
            locked: Some(state == Desktop::Locked),
            battery: is_known.then_some(power.ACLineStatus == 0),
            // Windows tells it only to a window that waited for it to change.
            lid_closed: None,
            question: (state != Desktop::Locked).then_some(is_asking),
            recording: true,
            accessibility: true,
        }
    }

    /// Windows asks nobody for these, so there is nothing to give and nothing to ask for.
    fn permissions(&self, _: Option<&str>) -> PermissionsAnswer {
        PermissionsAnswer { accessibility: true, screen: true, is_own: true, system: version() }
    }

    fn running(&self, offer: &Offer, relaxed: bool) -> Vec<AppInfo> {
        apps::running(offer, relaxed)
    }

    fn installed(&self, offer: &Offer, search: &str, relaxed: bool) -> Vec<AppInfo> {
        apps::found(offer, search, relaxed)
    }

    fn find(&self, id: &str, pid: Option<Pid>) -> Option<Running> {
        apps::find(id, pid)
    }

    fn open(&self, offer: &Offer, what: &Opening) -> Outcome<Running> {
        let app = apps::open(offer, what)?;
        if apps::is_out_of_reach(app.pid) { Err(as_administrator()) } else { Ok(app) }
    }

    fn desk(&self, app: &Running, room: Room) -> Outcome<Arc<dyn Desk>> {
        if apps::is_out_of_reach(app.pid) {
            return Err(as_administrator());
        }
        Ok(Arc::new(WinDesk::new(app, room, self.pointer.clone())))
    }

    fn bring_back(&self, pid: Pid) {
        let is_theirs = |window: &windows::Win32::Foundation::HWND| window::is_window(*window) && !window::is_minimised(*window) && window::pid(*window) == pid;
        if let Some(window) = window::all().into_iter().find(is_theirs) {
            apps::to_front(window);
        }
    }

    fn focused(&self, pid: Pid) -> Option<WindowId> {
        window::front().filter(|front| window::pid(*front) == pid).map(|front| window::number(window::root(front)))
    }

    fn lift(&self, window: &ScreenWindow) {
        window::lift(window::handle(window.id));
    }

    fn signs(&self, watch: &Arc<Watch>) -> Arc<dyn Signs> {
        let signs = self.signs.get_or_init(|| {
            let stopped = Arc::downgrade(watch);
            on_wish(move |wish| {
                let Some(watch) = stopped.upgrade() else { return };
                match wish {
                    Wish::Stop => watch.stop(None, "key"),
                    Wish::Escape(when) => watch.escape_while_idle(when),
                }
            });
            Arc::new(WinSigns::new(self.ui.clone(), watch.clone(), self.pointer.clone()))
        });
        signs.clone()
    }
}

/// Such as `10.0.26100.4061`.
fn version() -> String {
    let place = windows::core::w!("SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion");
    let number = |name: windows::core::PCWSTR| {
        let (mut value, mut size) = (0u32, 4u32);
        let read = unsafe { RegGetValueW(HKEY_LOCAL_MACHINE, place, name, RRF_RT_REG_DWORD, None, Some((&mut value as *mut u32).cast()), Some(&mut size)) };
        read.is_ok().then_some(value)
    };
    let mut build = [0u16; 32];
    let mut size = size_of_val(&build) as u32;
    let name = windows::core::w!("CurrentBuildNumber");
    let _ = unsafe { RegGetValueW(HKEY_LOCAL_MACHINE, place, name, RRF_RT_REG_SZ, None, Some(build.as_mut_ptr().cast()), Some(&mut size)) };
    let build = String::from_utf16_lossy(&build);
    let first = number(windows::core::w!("CurrentMajorVersionNumber")).unwrap_or(10);
    let update = number(windows::core::w!("UBR")).unwrap_or(0);
    format!("{first}.0.{}.{update}", build.trim_end_matches('\0'))
}
