//! Where the windows of other apps can't be used yet. The program answers, and says so.

use crate::answer::{AppInfo, MacCheck, PermissionsAnswer};
use crate::apps::Offer;
use crate::geometry::Point;
use crate::machine::{Desk, Machine, Opening, Room, Running, Signs};
use crate::owner_input::OwnerInput;
use crate::question::Words;
use crate::screen::{Failure, Guard, Sink, Source};
use crate::senses::{Pid, ScreenWindow, Senses, WindowId};
use crate::trouble::{Outcome, Trouble};
use crate::watch::Watch;
use std::sync::Arc;

fn not_here() -> Trouble {
    Trouble::impossible("Using other apps is not possible on this system yet.")
}

pub struct OtherMachine;

impl Machine for OtherMachine {
    fn must_be_able(&self) -> Outcome<()> {
        Err(not_here())
    }

    fn check(&self) -> MacCheck {
        MacCheck { locked: None, battery: on_battery(), lid_closed: None, question: None, recording: false, accessibility: false }
    }

    fn permissions(&self, _: Option<&str>) -> PermissionsAnswer {
        PermissionsAnswer { accessibility: false, screen: false, is_own: true, system: version() }
    }

    fn running(&self, _: &Offer, _: bool) -> Vec<AppInfo> {
        Vec::new()
    }

    fn installed(&self, _: &Offer, _: &str, _: bool) -> Vec<AppInfo> {
        Vec::new()
    }

    fn find(&self, _: &str, _: Option<Pid>) -> Option<Running> {
        None
    }

    fn open(&self, _: &Offer, _: &Opening) -> Outcome<Running> {
        Err(not_here())
    }

    fn desk(&self, _: &Running, _: Room) -> Outcome<Arc<dyn Desk>> {
        Err(not_here())
    }

    fn bring_back(&self, _: Pid) {}

    fn focused(&self, _: Pid) -> Option<WindowId> {
        None
    }

    fn lift(&self, _: &ScreenWindow) {}

    fn signs(&self, _: &Arc<Watch>) -> Arc<dyn Signs> {
        Arc::new(NoSigns)
    }
}

struct NoSigns;

impl Signs for NoSigns {
    fn begin(&self, _: &str, _: Option<&Words>, _: bool, _: bool) {}
    fn end(&self, _: &str, _: bool) {}
}

/// Nobody can see the screen here yet, and it says so before anything begins.
pub struct NoScreen;

impl Guard for NoScreen {
    fn show(&mut self, _: bool) -> Result<(), Failure> {
        Err(Failure::Unavailable)
    }
    fn check(&mut self) -> Result<(), Failure> {
        Err(Failure::Unavailable)
    }
    fn hide(&mut self) {}
}

impl Source for NoScreen {
    fn failure(&self) -> Option<Failure> {
        Some(Failure::Unavailable)
    }
    fn start(&self) -> Result<(), Failure> {
        Err(Failure::Unavailable)
    }
    fn next(&self, _: usize) -> Result<Option<Vec<u8>>, Failure> {
        Err(Failure::Unavailable)
    }
    fn stop(&self) {}
}

impl Sink for NoScreen {
    fn perform(&mut self, _: &OwnerInput) -> Result<(), Failure> {
        Err(Failure::Unavailable)
    }
    fn release(&mut self) {}
}

/// Nothing is known about the person, so for the hands they are always there.
pub struct NoSenses;

impl Senses for NoSenses {
    fn keys(&self) -> u32 {
        0
    }
    fn clicks(&self) -> u32 {
        0
    }
    fn moves(&self) -> u32 {
        0
    }
    fn idle(&self) -> f64 {
        0.0
    }
    fn since_click(&self) -> f64 {
        0.0
    }
    fn pointer(&self) -> Point {
        Point::default()
    }
    fn is_escape_down(&self) -> bool {
        false
    }
    fn is_switch_down(&self) -> bool {
        false
    }
    fn is_locked(&self) -> bool {
        false
    }
    fn front(&self) -> Option<Pid> {
        None
    }
    fn windows(&self) -> Vec<ScreenWindow> {
        Vec::new()
    }
    fn app_at(&self, _: Point) -> Option<Pid> {
        None
    }
}

fn read(path: impl AsRef<std::path::Path>) -> Option<String> {
    std::fs::read_to_string(path).ok().map(|text| text.trim().to_owned())
}

/// Whether the PC runs on its battery. None when it has none, or when nobody says it.
fn on_battery() -> Option<bool> {
    let supplies: Vec<_> = std::fs::read_dir("/sys/class/power_supply").ok()?.flatten().map(|entry| entry.path()).collect();
    let is = |kind: &str| supplies.iter().filter(move |path| read(path.join("type")).as_deref() == Some(kind)).collect::<Vec<_>>();
    if is("Battery").is_empty() {
        return None;
    }
    let mains: Vec<_> = is("Mains").iter().filter_map(|path| read(path.join("online"))).collect();
    (!mains.is_empty()).then(|| !mains.iter().any(|online| online == "1"))
}

fn version() -> String {
    read("/proc/sys/kernel/osrelease").unwrap_or_default()
}
