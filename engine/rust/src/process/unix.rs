//! Asks Linux about its programs.

use super::{Key, Listener, Seen};
use crate::error::{Error, Result};
use std::collections::HashMap;
use std::fs;
use std::os::unix::fs::MetadataExt;
use std::sync::LazyLock;

/// Ticks in a second, in which Linux counts the work of a process and the time since the computer started.
static TICKS: LazyLock<u64> = LazyLock::new(|| unsafe { libc::sysconf(libc::_SC_CLK_TCK) }.max(1) as u64);

/// When the computer started, in seconds since 1970.
static START: LazyLock<u64> = LazyLock::new(|| {
    let told = fs::read_to_string("/proc/stat").unwrap_or_default();
    told.lines().find_map(|line| line.strip_prefix("btime ")?.trim().parse().ok()).unwrap_or(0)
});

struct Stat {
    name: String,
    parent: u32,
    key: Key,
    work: f64,
    memory: u64,
}

/// Nothing for a process that is gone or has ended already and only waits for its parent to collect the exit code.
fn stat(pid: u32) -> Option<Stat> {
    let told = fs::read(format!("/proc/{pid}/stat")).ok()?;
    let told = String::from_utf8_lossy(&told);
    // The name is in brackets and can have any letter in it.
    let (name, rest) = (told.split_once('(')?.1, told.rsplit_once(')')?.1);
    let name = name.rsplit_once(')')?.0.to_string();
    let fields: Vec<&str> = rest.split_whitespace().collect();
    if matches!(*fields.first()?, "Z" | "X" | "x") {
        return None;
    }
    let number = |index: usize| fields.get(index)?.parse::<u64>().ok();
    let started = *START * 1_000_000 + number(19)? * 1_000_000 / *TICKS;
    let page = unsafe { libc::sysconf(libc::_SC_PAGESIZE) }.max(1) as u64;
    Some(Stat { name, parent: number(1)? as u32, key: Key { pid, started }, work: (number(11)? + number(12)?) as f64 / *TICKS as f64, memory: number(21)? * page })
}

fn pids() -> Option<Vec<u32>> {
    Some(fs::read_dir("/proc").ok()?.flatten().filter_map(|entry| entry.file_name().to_str()?.parse().ok()).collect())
}

fn path_of(pid: u32) -> Option<String> {
    let path = fs::read_link(format!("/proc/{pid}/exe")).ok()?.to_string_lossy().into_owned();
    // An update can replace a program while it runs.
    Some(path.strip_suffix(" (deleted)").map_or(path.clone(), str::to_string))
}

/// Every process there is. Nothing when Linux does not say.
pub fn everything() -> Option<Vec<Seen>> {
    let own = unsafe { libc::getuid() };
    let stats: Vec<Stat> = pids()?.into_iter().filter_map(stat).collect();
    // What lost its parent gets the first process of the computer or of the person as its new one.
    let starters: HashMap<u32, bool> = stats.iter().map(|stat| (stat.key.pid, stat.key.pid == 1 || stat.name == "systemd")).collect();
    let seen = stats.into_iter().map(|stat| Seen {
        key: stat.key,
        parent: Some(stat.parent).filter(|parent| starters.get(parent) == Some(&false)),
        path: path_of(stat.key.pid).unwrap_or(stat.name),
        work: stat.work,
        memory: stat.memory,
        is_own: fs::metadata(format!("/proc/{}", stat.key.pid)).is_ok_and(|info| info.uid() == own),
    });
    Some(seen.collect())
}

/// Who has this number now. Nobody when it has ended already.
pub fn key_of(pid: u32) -> Option<Key> {
    stat(pid).map(|stat| stat.key)
}

/// The list of arguments, the program first.
pub fn arguments(pid: u32) -> Option<Vec<String>> {
    let told = fs::read(format!("/proc/{pid}/cmdline")).ok()?;
    let mut arguments: Vec<String> = told.split(|byte| *byte == 0).map(|one| String::from_utf8_lossy(one).into_owned()).collect();
    while arguments.last().is_some_and(String::is_empty) {
        arguments.pop();
    }
    match &arguments[..] {
        [] => None,
        // Node programs replace their arguments with a title such as "npm run dev".
        [title] if title.contains(' ') => Some(title.split(' ').filter(|word| !word.is_empty()).map(str::to_string).collect()),
        _ => Some(arguments),
    }
}

/// The folder in which a process works.
pub fn folder_of(pid: u32) -> Option<String> {
    fs::read_link(format!("/proc/{pid}/cwd")).ok().map(|folder| folder.to_string_lossy().into_owned())
}

/// Every port that is open right now, as far as Linux tells this person who has it.
pub fn listeners() -> Option<Vec<Listener>> {
    let mut ports: HashMap<String, u16> = HashMap::new();
    for name in ["/proc/net/tcp", "/proc/net/tcp6"] {
        for line in fs::read_to_string(name).unwrap_or_default().lines().skip(1) {
            let fields: Vec<&str> = line.split_whitespace().collect();
            if let [_, local, _, "0A", _, _, _, _, _, socket, ..] = fields[..] {
                if let Some(port) = local.rsplit_once(':').and_then(|(_, port)| u16::from_str_radix(port, 16).ok()) {
                    ports.insert(format!("socket:[{socket}]"), port);
                }
            }
        }
    }
    let mut found = Vec::new();
    for pid in pids()? {
        for file in fs::read_dir(format!("/proc/{pid}/fd")).into_iter().flatten().flatten() {
            let Ok(target) = fs::read_link(file.path()) else { continue };
            if let Some(port) = ports.get(&*target.to_string_lossy()) {
                found.push(Listener { port: *port, pid });
            }
        }
    }
    Some(found)
}

/// Sends a signal to exactly this process. The number can belong to another one by now, or the same one can have become
/// another program, and then nothing is sent.
pub fn signal(key: Key, path: &str, signal: i32) -> Result<()> {
    let live = key_of(key.pid).ok_or(Error::NoProcess(key.pid))?;
    if live != key || path_of(key.pid).is_some_and(|own| own != path) {
        return Err(Error::AnotherProcess(key.pid));
    }
    if unsafe { libc::kill(key.pid as i32, signal) } == 0 {
        return Ok(());
    }
    match std::io::Error::last_os_error().raw_os_error().unwrap_or(0) {
        libc::ESRCH => Err(Error::NoProcess(key.pid)),
        code => Err(Error::SignalFailed { pid: key.pid, code }),
    }
}

pub fn is_alive(pid: u32) -> bool {
    unsafe { libc::kill(pid as i32, 0) == 0 || *libc::__errno_location() == libc::EPERM }
}

/// Memory in bytes that programs can still get.
pub fn free_memory() -> u64 {
    let told = std::fs::read_to_string("/proc/meminfo").unwrap_or_default();
    let line = told.lines().find_map(|line| line.strip_prefix("MemAvailable:"));
    line.and_then(|line| line.split_whitespace().next()?.parse::<u64>().ok()).map_or(u64::MAX, |kilobytes| kilobytes * 1024)
}

/// Whether there is more to do than there are processors.
pub fn is_at_its_limit() -> bool {
    let load = std::fs::read_to_string("/proc/loadavg").unwrap_or_default();
    let load: f64 = load.split(' ').next().and_then(|load| load.parse().ok()).unwrap_or(0.0);
    load > std::thread::available_parallelism().map_or(1, |count| count.get()) as f64
}
