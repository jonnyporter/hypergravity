//! `hypergravity-hands [--only <app>]` works in the windows of other apps, for the helper of Hypergravity. One question
//! per line comes in, one answer per line goes out, and it ends with its input. `--only` is for tests: nothing but this
//! app exists then. `--screen` shows the screen of the person to their own phone instead, and takes its input.

use hypergravity_hands::hands::Hands;
use hypergravity_hands::machine::Machine;
use hypergravity_hands::rules::TEST_APP;
use hypergravity_hands::screen::ScreenOwner;
use hypergravity_hands::senses::Senses;
use std::io::{BufRead, Write};
use std::sync::Arc;

fn refuse() -> ! {
    let _ = writeln!(std::io::stdout(), "{{\"error\":\"Only Hypergravity may start this.\"}}");
    std::process::exit(1)
}

#[cfg(windows)]
fn system(only: Option<&str>) -> (Arc<dyn Machine>, Arc<dyn Senses>) {
    use hypergravity_hands::win::{machine::WinMachine, own, senses::RealSenses, window};
    if !own::may_work() {
        refuse();
    }
    window::use_real_points();
    // A test must not notice what the person does.
    let senses: Arc<dyn Senses> = Arc::new(RealSenses::new(only.is_none()));
    (Arc::new(WinMachine::new(senses.clone())), senses)
}

#[cfg(not(windows))]
fn system(_: Option<&str>) -> (Arc<dyn Machine>, Arc<dyn Senses>) {
    use hypergravity_hands::other;
    (Arc::new(other::OtherMachine), Arc::new(other::NoSenses))
}

fn write(line: &[u8]) {
    let mut out = std::io::stdout().lock();
    // Whoever listened may be gone. The input ends too then.
    let _ = out.write_all(line).and_then(|()| out.flush());
}

#[cfg(windows)]
fn screen() -> ScreenOwner {
    use hypergravity_hands::win::{capture::Capture, own, owner::OwnerEvents, senses, uia, viewing::ScreenGuard, window};
    if !own::may_share_screen() {
        refuse();
    }
    window::use_real_points();
    senses::serve_phone();
    // Nobody on the phone waits for an app that says nothing.
    uia::be_patient(100);
    // The first question takes longer than all others, so it is asked before the first tap.
    std::thread::spawn(uia::uia);
    ScreenOwner::new(Box::new(ScreenGuard::default()), Box::new(OwnerEvents::default()), Box::new(|| Arc::new(Capture::of_screen())), write)
}

#[cfg(not(windows))]
fn screen() -> ScreenOwner {
    use hypergravity_hands::other::NoScreen;
    ScreenOwner::new(Box::new(NoScreen), Box::new(NoScreen), Box::new(|| Arc::new(NoScreen)), write)
}

/// Gives each line of the input to somebody, until it ends.
fn listen(take: impl Fn(&[u8])) {
    let mut input = std::io::stdin().lock();
    let mut line = Vec::new();
    while input.read_until(b'\n', &mut line).is_ok_and(|length| length > 0) {
        let said = line.trim_ascii();
        if !said.is_empty() {
            take(said);
        }
        line.clear();
    }
}

fn main() {
    let arguments: Vec<String> = std::env::args().collect();
    let only = arguments.iter().position(|word| word == "--only").and_then(|place| arguments.get(place + 1)).cloned();
    if arguments.iter().any(|word| word == "--with-parent") && only.as_deref() != Some(TEST_APP) {
        refuse();
    }
    if arguments.iter().any(|word| word == "--screen") {
        if only.is_some() {
            refuse();
        }
        let owner = screen();
        listen(|line| owner.take(line));
        owner.close();
    } else {
        let (machine, senses) = system(only.as_deref());
        let hands = Hands::new(machine, senses, only, write);
        listen(|line| hands.take(line));
        hands.close();
    }
    std::process::exit(0);
}
