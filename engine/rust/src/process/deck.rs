//! The programs that run in some folders. A program with everything it started is one entry: `npm run dev` with the server
//! below it.

use super::tools::{classify, file_name, protection, runs_one_command};
use super::{Key, Seen};
use crate::error::{Error, Result};
use crate::{path, task};
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime};

const MUCH_WORK: f64 = 150.0;
const MUCH_MEMORY: u64 = 2 * 1024 * 1024 * 1024;
/// A program without its parent counts as forgotten after this many seconds.
const FORGOTTEN: u64 = 600;
/// Work is measured over at most this long, so that a short effort does not look like a program that ran away.
const LONG: Duration = Duration::from_secs(60);
const SHORT: Duration = Duration::from_millis(1000);

#[derive(Debug, Clone)]
pub struct Row {
    pub key: Key,
    pub path: String,
    pub name: String,
    pub label: String,
    pub arguments: Vec<String>,
    pub seconds: u64,
    /// In percent of one processor.
    pub cpu: f64,
    pub memory: u64,
    pub ports: BTreeSet<u16>,
    pub is_agent: bool,
    /// Whatever started it is gone.
    pub is_left_behind: bool,
    /// Which of the folders it belongs to.
    folder: usize,
    launcher: Option<Member>,
}

impl Row {
    fn member(&self) -> Member {
        Member { key: self.key, path: self.path.clone(), name: self.name.clone() }
    }
}

pub struct Program {
    /// The one that all the others come from.
    pub top: Row,
    /// Those below it that are known, `top` not among them.
    pub others: Vec<Row>,
    /// One of the folders that were asked about.
    pub folder: String,
    /// The process that whoever started the program knows, and that ends all of it.
    pub first: Member,
}

impl Program {
    fn all(&self) -> impl Iterator<Item = &Row> {
        std::iter::once(&self.top).chain(&self.others)
    }

    /// The one that serves a port says more than what started it.
    pub fn title(&self) -> &str {
        &self.all().find(|row| !row.ports.is_empty()).unwrap_or(&self.top).label
    }

    pub fn ports(&self) -> Vec<u16> {
        self.all().flat_map(|row| &row.ports).copied().collect::<BTreeSet<_>>().into_iter().collect()
    }

    pub fn cpu(&self) -> f64 {
        self.all().map(|row| row.cpu).sum()
    }

    pub fn memory(&self) -> u64 {
        self.all().map(|row| row.memory).sum()
    }

    pub fn is_heavy(&self) -> bool {
        self.cpu() >= MUCH_WORK || self.memory() >= MUCH_MEMORY
    }
}

/// One process of a program that is to end.
#[derive(Debug, Clone, PartialEq)]
pub struct Member {
    pub key: Key,
    pub path: String,
    pub name: String,
}

pub struct Outcome {
    /// The ones that are still running.
    pub left: Vec<Member>,
    /// With whoever uses the port now. Nobody when it is free.
    pub ports: Vec<(u16, Option<String>)>,
}

/// All processes of one moment.
struct Moment {
    seen: Vec<Seen>,
    places: HashMap<u32, usize>,
}

impl Moment {
    fn now() -> Result<Moment> {
        let Some(seen) = super::everything() else { return Err(Error::TimedOut { program: "The list of programs".into(), seconds: 15.0 }) };
        let places = seen.iter().enumerate().map(|(index, seen)| (seen.key.pid, index)).collect();
        Ok(Moment { seen, places })
    }

    fn of(&self, pid: u32) -> Option<&Seen> {
        self.places.get(&pid).map(|index| &self.seen[*index])
    }

    /// Whatever started a process, and what started that, the nearest first.
    fn ancestors(&self, pid: u32) -> Vec<u32> {
        let mut found = Vec::new();
        let mut current = pid;
        while let Some(above) = self.of(current).and_then(|seen| seen.parent).filter(|above| found.len() < 64 && !found.contains(above)) {
            found.push(above);
            current = above;
        }
        found
    }

    /// Everything that comes from a process, the nearest first.
    fn descendants(&self, pid: u32) -> Vec<&Seen> {
        let mut children: HashMap<u32, Vec<&Seen>> = HashMap::new();
        for seen in &self.seen {
            children.entry(seen.parent.unwrap_or(0)).or_default().push(seen);
        }
        let mut found: Vec<&Seen> = Vec::new();
        let mut next = vec![pid];
        while !next.is_empty() {
            let below: Vec<&Seen> = next.iter().flat_map(|pid| children.remove(pid).unwrap_or_default()).filter(|seen| seen.key.pid != pid).collect();
            next = below.iter().map(|seen| seen.key.pid).collect();
            found.extend(below);
        }
        found
    }

    /// The shell that was started for one command and now runs nothing but this process. A shell of a Mac turns into the
    /// program that it runs, but others wait for it.
    fn launcher(&self, pid: u32, ancestors: &HashSet<u32>) -> Option<&Seen> {
        let of_nobody_else = |seen: &&Seen| {
            self.seen.iter().filter(|below| below.parent == Some(seen.key.pid) && !is_console(below)).count() == 1
                && protection(seen.key.pid, seen.is_own, &seen.path, ancestors).is_none()
                && super::arguments(seen.key.pid).is_some_and(|arguments| runs_one_command(&seen.path, &arguments))
        };
        self.ancestors(pid).into_iter().map_while(|above| self.of(above).filter(of_nobody_else)).last()
    }

    fn of_this(&self) -> HashSet<u32> {
        self.ancestors(std::process::id()).into_iter().collect()
    }
}

/// How much each process had worked at some earlier moments.
#[derive(Default)]
pub struct Deck {
    before: Mutex<Vec<(Instant, HashMap<Key, f64>)>>,
}

impl Deck {
    /// The processes of now, and how busy each one was over the last time, in percent of one processor.
    fn look(&self) -> Result<(Moment, HashMap<Key, f64>)> {
        let mut before = self.before.lock().unwrap_or_else(|broken| broken.into_inner());
        before.retain(|(at, _)| at.elapsed() <= LONG);
        let work = |moment: &Moment| moment.seen.iter().map(|seen| (seen.key, seen.work)).collect::<HashMap<_, _>>();
        if before.first().is_none_or(|(at, _)| at.elapsed() < SHORT) {
            if before.is_empty() {
                before.push((Instant::now(), work(&Moment::now()?)));
            }
            // Long enough to tell a busy program from one that waits.
            task::sleep(Duration::from_millis(300))?;
        }
        let moment = Moment::now()?;
        let (since, then) = &before[0];
        let time = since.elapsed().as_secs_f64();
        let busy = moment.seen.iter().map(|seen| {
            let share = match then.get(&seen.key) {
                Some(earlier) => (seen.work - earlier) / time,
                // It started in the meantime.
                None => seen.work / (seconds_since(seen.key) as f64).clamp(0.3, time.max(0.3)),
            };
            (seen.key, share.max(0.0) * 100.0)
        });
        let busy = busy.collect();
        if before.last().is_none_or(|(at, _)| at.elapsed() > Duration::from_secs(5)) {
            before.push((Instant::now(), work(&moment)));
        }
        Ok((moment, busy))
    }

    /// What runs in these folders and can be ended, without the agents and checks that this program or the one that started
    /// it have running, because those are shown elsewhere.
    pub fn programs(&self, folders: &[String]) -> Result<Vec<Program>> {
        let mut roots: BTreeMap<String, &String> = BTreeMap::new();
        for folder in folders {
            roots.entry(path::real(folder)).or_insert(folder);
        }
        let roots: Vec<(String, &String)> = roots.into_iter().collect();
        if roots.is_empty() {
            return Ok(vec![]);
        }
        let (moment, busy) = self.look()?;
        let rows = rows(&moment, &busy, &roots)?;
        let known: HashMap<u32, &Row> = rows.iter().map(|row| (row.key.pid, row)).collect();
        let own = std::process::id();
        let starter = moment.of(own).and_then(|seen| seen.parent);

        let mut programs: Vec<Program> = Vec::new();
        let mut places: HashMap<Key, usize> = HashMap::new();
        for row in &rows {
            let (mut top, mut is_ours, mut is_below_agent) = (row, false, false);
            for above in moment.ancestors(row.key.pid) {
                is_ours |= above == own || (Some(above) == starter && row.is_agent);
                let found = known.get(&above);
                // What an agent has started can live on without it, so it is an entry of its own.
                if let Some(found) = found.filter(|found| found.folder == row.folder && !is_below_agent && found.is_agent == row.is_agent) {
                    top = found;
                }
                is_below_agent |= !row.is_agent && found.is_some_and(|found| found.is_agent);
            }
            if is_ours {
                continue;
            }
            let place = *places.entry(top.key).or_insert_with(|| {
                let first = top.launcher.clone().unwrap_or_else(|| top.member());
                programs.push(Program { top: top.clone(), others: vec![], folder: roots[top.folder].1.clone(), first });
                programs.len() - 1
            });
            if top.key != row.key {
                programs[place].others.push(row.clone());
            }
        }
        programs.sort_by_key(|program| (program.top.ports.is_empty(), program.top.ports.first().copied().unwrap_or(0), program.top.key.pid));
        Ok(programs)
    }

    /// Ends a program with everything that it started. Nothing else is touched, also when a number belongs to someone else by
    /// now. `force` does not wait for programs that do not listen.
    pub fn stop(&self, program: &Program, force: bool) -> Result<Outcome> {
        let patience = Duration::from_secs(if force { 1 } else { 4 });
        let moment = Moment::now()?;
        let ancestors = moment.of_this();
        let top = program.first.clone();
        if let Some(reason) = protection(top.key.pid, true, &top.path, &ancestors) {
            return Err(Error::Protected { pid: top.key.pid, reason });
        }
        let below = moment.descendants(top.key.pid).into_iter().filter(|seen| !is_console(seen) && protection(seen.key.pid, seen.is_own, &seen.path, &ancestors).is_none());
        let below = below.map(|seen| Member { key: seen.key, path: seen.path.clone(), name: file_name(&seen.path).to_string() });
        // From the top, since many programs start again what is ended below them.
        let family: Vec<Member> = std::iter::once(top).chain(below).collect();
        let mut left = ask_to_end(&family, &moment, patience)?;
        if force && !left.is_empty() {
            for member in &left {
                let _ = end_now(member);
            }
            left = still_there(&left, Duration::from_secs(2));
        }
        let ports = program.ports();
        let listeners = if ports.is_empty() { vec![] } else { super::listeners().unwrap_or_default() };
        let holder = |port: u16| {
            let pid = listeners.iter().find(|listener| listener.port == port)?.pid;
            Some(Moment::now().ok()?.of(pid).map_or_else(|| pid.to_string(), |seen| file_name(&seen.path).to_string()))
        };
        Ok(Outcome { left, ports: ports.into_iter().map(|port| (port, holder(port))).collect() })
    }
}

fn seconds_since(key: Key) -> u64 {
    let now = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap_or_default();
    now.as_secs().saturating_sub(key.started / 1_000_000)
}

/// What draws the text of a program on Windows. It goes when the program goes.
fn is_console(seen: &Seen) -> bool {
    cfg!(windows) && ["conhost", "openconsole"].contains(&&*file_name(&seen.path).to_lowercase())
}

/// Tools, agents, whatever has a port open and whatever is busy, each with the folder it belongs to.
fn rows(moment: &Moment, busy: &HashMap<Key, f64>, roots: &[(String, &String)]) -> Result<Vec<Row>> {
    let Some(listeners) = super::listeners() else { return Err(Error::TimedOut { program: "The list of ports".into(), seconds: 15.0 }) };
    let mut ports: HashMap<u32, BTreeSet<u16>> = HashMap::new();
    for listener in listeners {
        ports.entry(listener.pid).or_default().insert(listener.port);
    }
    let ancestors = moment.of_this();
    let mut candidates = Vec::new();
    for seen in &moment.seen {
        let has_ports = ports.contains_key(&seen.key.pid);
        if !seen.is_own && !has_ports {
            continue;
        }
        let arguments = super::arguments(seen.key.pid).unwrap_or_else(|| vec![seen.path.clone()]);
        let tool = classify(&seen.path, &arguments);
        let cpu = busy.get(&seen.key).copied().unwrap_or(0.0);
        if has_ports || tool.is_developer_tool || cpu >= MUCH_WORK || seen.memory >= MUCH_MEMORY {
            let folder = if seen.is_own { super::folder_of(seen.key.pid).map(|folder| path::real(&folder)) } else { None };
            candidates.push((seen, arguments, tool, cpu, folder));
        }
    }
    task::check()?;
    let folders: HashMap<u32, &String> = candidates.iter().filter_map(|(seen, _, _, _, folder)| Some((seen.key.pid, folder.as_ref()?))).collect();
    let mut rows: Vec<Row> = Vec::new();
    for (seen, arguments, tool, cpu, folder) in &candidates {
        let Some(place) = belongs_to(moment, seen.key.pid, arguments, &folders, roots) else { continue };
        if protection(seen.key.pid, seen.is_own, &seen.path, &ancestors).is_some() {
            continue;
        }
        let is_inside = folder.as_ref().is_some_and(|folder| roots.iter().any(|(root, _)| path::below(root, folder).is_some()));
        let launcher = moment.launcher(seen.key.pid, &ancestors);
        let first = launcher.unwrap_or(seen);
        let seconds = seconds_since(first.key);
        rows.push(Row {
            key: seen.key,
            path: seen.path.clone(),
            name: file_name(&seen.path).to_string(),
            label: tool.label.clone(),
            arguments: arguments.clone(),
            seconds,
            cpu: *cpu,
            memory: seen.memory,
            ports: ports.get(&seen.key.pid).cloned().unwrap_or_default(),
            is_agent: tool.is_agent,
            is_left_behind: first.parent.is_none() && tool.is_developer_tool && is_inside && seconds >= FORGOTTEN,
            folder: place,
            launcher: launcher.map(|seen| Member { key: seen.key, path: seen.path.clone(), name: file_name(&seen.path).to_string() }),
        });
    }
    let order = |a: &Row, b: &Row| a.ports.is_empty().cmp(&b.ports.is_empty()).then(b.cpu.total_cmp(&a.cpu)).then(a.key.pid.cmp(&b.key.pid));
    rows.sort_by(order);
    Ok(rows)
}

/// By the folder that a process works in, or that its command names, or that whatever started it works in.
fn belongs_to(moment: &Moment, pid: u32, arguments: &[String], folders: &HashMap<u32, &String>, roots: &[(String, &String)]) -> Option<usize> {
    // The innermost folder first.
    let mut order: Vec<usize> = (0..roots.len()).collect();
    order.sort_by_key(|index| std::cmp::Reverse(roots[*index].0.len()));
    let place_of = |pid: u32| {
        let folder = folders.get(&pid)?;
        order.iter().copied().find(|index| path::below(&roots[*index].0, folder).is_some())
    };
    let is_named = |index: &usize| {
        let (real, asked) = &roots[*index];
        arguments.iter().any(|argument| names_folder(argument, real) || names_folder(argument, asked))
    };
    place_of(pid).or_else(|| order.iter().copied().find(is_named)).or_else(|| moment.ancestors(pid).into_iter().take(6).find_map(place_of))
}

/// Whether an argument has a folder or something in it in its text, for example `--dir=/work/shop/src`.
fn names_folder(argument: &str, folder: &str) -> bool {
    let plain = |text: &str| if cfg!(windows) { text.replace('/', "\\").to_lowercase() } else { text.to_string() };
    let (argument, folder) = (plain(argument), plain(folder.trim_end_matches(['/', '\\'])));
    let is_end = |rest: &str| rest.chars().next().is_none_or(|sign| !(sign.is_alphanumeric() || matches!(sign, '-' | '_' | '.')));
    !folder.is_empty() && argument.match_indices(&folder).any(|(at, _)| is_end(&argument[at + folder.len()..]))
}

fn still_there(members: &[Member], patience: Duration) -> Vec<Member> {
    let end = Instant::now() + patience;
    loop {
        let left: Vec<Member> = members.iter().filter(|member| super::key_of(member.key.pid) == Some(member.key)).cloned().collect();
        if left.is_empty() || Instant::now() >= end || task::is_cancelled() {
            return left;
        }
        std::thread::sleep(Duration::from_millis(50));
    }
}

#[cfg(unix)]
fn end_now(member: &Member) -> Result<()> {
    super::signal(member.key, &member.path, libc::SIGKILL)
}

#[cfg(windows)]
fn end_now(member: &Member) -> Result<()> {
    super::end(member.key, &member.path)
}

/// Lets every process end in its own way, and gives those that did not.
#[cfg(unix)]
fn ask_to_end(family: &[Member], _: &Moment, patience: Duration) -> Result<Vec<Member>> {
    let ask = |member: &Member| super::signal(member.key, &member.path, libc::SIGTERM);
    ask(&family[0])?;
    for member in &family[1..] {
        let _ = ask(member);
    }
    Ok(still_there(family, patience))
}

/// Lets every process end in its own way, and gives those that did not. Windows can only ask programs that have a console to
/// themselves. All others have no way to notice, so they end at once.
#[cfg(windows)]
fn ask_to_end(family: &[Member], moment: &Moment, patience: Duration) -> Result<Vec<Member>> {
    use super::Keys;
    let start = Instant::now();
    match super::key_of(family[0].key.pid) {
        None => return Err(Error::NoProcess(family[0].key.pid)),
        Some(key) if key != family[0].key => return Err(Error::AnotherProcess(key.pid)),
        _ => {}
    }
    let asked = press(Keys::ControlC, family);
    let (asked, others): (Vec<Member>, Vec<Member>) = family.iter().cloned().partition(|member| asked.contains(&member.key.pid));
    if !asked.is_empty() {
        let mut left = still_there(&asked, Duration::from_millis(1500).min(patience));
        if left.len() == asked.len() {
            // Programs that were started as a group of their own only notice the other keys.
            press(Keys::ControlBreak, family);
        }
        while !left.is_empty() && start.elapsed() < patience && !task::is_cancelled() {
            // A batch file asks whether it should end when the program that it ran was ended, and nobody can answer.
            for member in left.iter().filter(|member| member.name.eq_ignore_ascii_case("cmd")) {
                let below = moment.descendants(member.key.pid);
                if !left.iter().any(|other| below.iter().any(|seen| seen.key == other.key)) {
                    let _ = end_now(member);
                }
            }
            left = still_there(&left, Duration::from_millis(200));
        }
    }
    let mut refusal = None;
    for (index, member) in others.iter().enumerate() {
        match end_now(member) {
            Err(error) if index == 0 && *member == family[0] => refusal = Some(error),
            _ => {}
        }
    }
    let left = still_there(family, patience.saturating_sub(start.elapsed()).max(Duration::from_millis(500)));
    match refusal {
        Some(error) if !matches!(error, Error::NoProcess(_)) => Err(error),
        _ => Ok(left),
    }
}

/// Presses keys from a process of its own, because this one keeps its console.
#[cfg(windows)]
fn press(keys: super::Keys, family: &[Member]) -> Vec<u32> {
    use crate::runner::Run;
    let Ok(program) = std::env::current_exe() else { return vec![] };
    let word = if keys == super::Keys::ControlC { "control-c" } else { "control-break" };
    let pids: Vec<String> = family.iter().filter(|member| super::key_of(member.key.pid) == Some(member.key)).map(|member| member.key.pid.to_string()).collect();
    let args: Vec<&str> = [PRESS, word].into_iter().chain(pids.iter().map(String::as_str)).collect();
    let output = Run::new(&program.to_string_lossy(), &args).limit(5.0).go();
    output.map(|output| output.text().split_whitespace().filter_map(|pid| pid.parse().ok()).collect()).unwrap_or_default()
}

/// What this program is called with to press keys.
#[cfg(windows)]
const PRESS: &str = "--press";

/// The other side of `press`. False when the program was started for something else.
#[cfg(windows)]
pub fn is_pressing_keys(arguments: &[String]) -> bool {
    let [first, word, pids @ ..] = arguments else { return false };
    if first != PRESS {
        return false;
    }
    let keys = if word == "control-c" { super::Keys::ControlC } else { super::Keys::ControlBreak };
    let pids: Vec<u32> = pids.iter().filter_map(|pid| pid.parse().ok()).collect();
    let noticed: Vec<String> = super::press(keys, &pids).iter().map(u32::to_string).collect();
    println!("{}", noticed.join(" "));
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_folder_is_not_the_start_of_another_name() {
        assert!(names_folder("--dir=/work/shop/src", "/work/shop"));
        assert!(names_folder("/work/shop", "/work/shop"));
        assert!(!names_folder("/work/shopping/a", "/work/shop"));
        assert!(!names_folder("/work/shop-old/a", "/work/shop"));
        #[cfg(windows)]
        assert!(names_folder("--dir=c:/Work/shop\\src", r"C:\work\shop"));
    }

    #[test]
    fn this_process_and_what_started_it_are_protected() {
        let moment = Moment::now().unwrap();
        let ancestors = moment.of_this();
        assert!(!ancestors.is_empty());
        let own = moment.of(std::process::id()).unwrap();
        assert!(own.is_own && own.memory > 100_000 && super::super::key_of(own.key.pid) == Some(own.key));
        for pid in ancestors.iter().chain([&std::process::id(), &1]) {
            assert!(protection(*pid, true, "/work/server", &ancestors).is_some());
        }
        assert_eq!(super::super::folder_of(own.key.pid).map(|folder| path::real(&folder)), Some(path::real(&std::env::current_dir().unwrap().to_string_lossy())));
        assert_eq!(super::super::arguments(own.key.pid), Some(std::env::args().collect::<Vec<_>>()));
    }

    #[test]
    fn a_number_that_belongs_to_another_program_by_now_is_left_alone() {
        let mut child = std::process::Command::new(if cfg!(windows) { "ping" } else { "sleep" });
        let mut child = child.args(if cfg!(windows) { &["-n", "30", "127.0.0.1"][..] } else { &["30"] }).stdout(std::process::Stdio::null()).spawn().unwrap();
        let moment = Moment::now().unwrap();
        let seen = moment.of(child.id()).unwrap().clone();
        let member = |key: Key, path: &str| Member { key, path: path.to_string(), name: String::new() };
        let later = Key { started: seen.key.started + 999_000_000, ..seen.key };
        for wrong in [member(later, &seen.path), member(seen.key, "/usr/local/bin/node")] {
            assert_eq!(end_now(&wrong), Err(Error::AnotherProcess(child.id())));
        }
        assert!(child.try_wait().unwrap().is_none());
        let right = member(seen.key, &seen.path);
        assert_eq!(end_now(&right), Ok(()));
        // On Linux it waits for this test to collect its exit code, and counts as ended all the same.
        assert!(still_there(&[right], Duration::from_secs(5)).is_empty());
        child.wait().unwrap();
    }
}
