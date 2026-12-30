//! Asks Windows about its programs.

use super::{Key, Listener, Seen};
use crate::error::{Error, Result};
use std::collections::HashMap;
use std::ffi::c_void;
use std::mem::{size_of, size_of_val};
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::sync::LazyLock;
use windows::core::PWSTR;
use windows::Wdk::System::Threading::{NtQueryInformationProcess, ProcessBasicInformation, ProcessWow64Information, PROCESSINFOCLASS};
use windows::Win32::Foundation::{ERROR_ACCESS_DENIED, FILETIME, HANDLE, HLOCAL, LocalFree, WAIT_TIMEOUT};
use windows::Win32::NetworkManagement::IpHelper::{
    GetExtendedTcpTable, MIB_TCP6ROW_OWNER_PID, MIB_TCPROW_OWNER_PID, TCP_TABLE_OWNER_PID_LISTENER,
};
use windows::Win32::Networking::WinSock::{AF_INET, AF_INET6};
use windows::Win32::Security::{EqualSid, GetTokenInformation, TokenUser, PSID, TOKEN_QUERY, TOKEN_USER};
use windows::Win32::System::Console::{
    AttachConsole, FreeConsole, GenerateConsoleCtrlEvent, GetConsoleProcessList, SetConsoleCtrlHandler, CTRL_BREAK_EVENT, CTRL_C_EVENT,
};
use windows::Win32::System::Diagnostics::Debug::ReadProcessMemory;
use windows::Win32::System::Diagnostics::ToolHelp::{CreateToolhelp32Snapshot, Process32FirstW, Process32NextW, PROCESSENTRY32W, TH32CS_SNAPPROCESS};
use windows::Win32::System::ProcessStatus::{K32GetProcessMemoryInfo, PROCESS_MEMORY_COUNTERS};
use windows::Win32::System::Threading::{
    GetCurrentProcess, GetProcessTimes, OpenProcess, OpenProcessToken, QueryFullProcessImageNameW, TerminateProcess, WaitForSingleObject, PROCESS_ACCESS_RIGHTS,
    PROCESS_BASIC_INFORMATION, PROCESS_NAME_WIN32, PROCESS_QUERY_INFORMATION, PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_SYNCHRONIZE, PROCESS_TERMINATE,
    PROCESS_VM_READ,
};
use windows::Win32::UI::Shell::CommandLineToArgvW;

pub(crate) fn open(pid: u32, rights: PROCESS_ACCESS_RIGHTS) -> Option<OwnedHandle> {
    unsafe { OpenProcess(rights, false, pid).ok().map(|handle| OwnedHandle::from_raw_handle(handle.0)) }
}

fn raw(handle: &OwnedHandle) -> HANDLE {
    HANDLE(handle.as_raw_handle())
}

fn is_running(process: &OwnedHandle) -> bool {
    unsafe { WaitForSingleObject(raw(process), 0) == WAIT_TIMEOUT }
}

pub fn is_alive(pid: u32) -> bool {
    open(pid, PROCESS_SYNCHRONIZE).is_some_and(|process| is_running(&process))
}

/// When it started, in microseconds since 1970, and the seconds of work that it did.
fn times(process: &OwnedHandle) -> Option<(u64, f64)> {
    let (mut start, mut end, mut kernel, mut user) = (FILETIME::default(), FILETIME::default(), FILETIME::default(), FILETIME::default());
    unsafe { GetProcessTimes(raw(process), &mut start, &mut end, &mut kernel, &mut user) }.ok()?;
    let whole = |time: FILETIME| (u64::from(time.dwHighDateTime) << 32) | u64::from(time.dwLowDateTime);
    Some(((whole(start) / 10).saturating_sub(11_644_473_600_000_000), (whole(kernel) + whole(user)) as f64 / 1e7))
}

fn path_of(process: &OwnedHandle) -> Option<String> {
    let mut path = vec![0u16; 32768];
    let mut size = path.len() as u32;
    unsafe { QueryFullProcessImageNameW(raw(process), PROCESS_NAME_WIN32, PWSTR(path.as_mut_ptr()), &mut size) }.ok()?;
    Some(String::from_utf16_lossy(&path[..size as usize]))
}

fn memory_of(process: &OwnedHandle) -> u64 {
    let mut memory = PROCESS_MEMORY_COUNTERS::default();
    let is_known = unsafe { K32GetProcessMemoryInfo(raw(process), &mut memory, size_of::<PROCESS_MEMORY_COUNTERS>() as u32) };
    if is_known.as_bool() { memory.WorkingSetSize as u64 } else { 0 }
}

/// The person that a process belongs to, as the system keeps it.
fn user_of(process: HANDLE) -> Option<Vec<u64>> {
    let mut token = HANDLE::default();
    unsafe { OpenProcessToken(process, TOKEN_QUERY, &mut token) }.ok()?;
    let token = unsafe { OwnedHandle::from_raw_handle(token.0) };
    let mut user = vec![0u64; 32];
    let mut size = 0;
    unsafe { GetTokenInformation(raw(&token), TokenUser, Some(user.as_mut_ptr().cast()), size_of_val(&user[..]) as u32, &mut size) }.ok()?;
    Some(user)
}

fn is_own(process: &OwnedHandle) -> bool {
    static OWN: LazyLock<Option<Vec<u64>>> = LazyLock::new(|| user_of(unsafe { GetCurrentProcess() }));
    let sid = |user: &Vec<u64>| -> PSID { unsafe { (*user.as_ptr().cast::<TOKEN_USER>()).User.Sid } };
    match (&*OWN, user_of(raw(process))) {
        (Some(own), Some(user)) => unsafe { EqualSid(sid(own), sid(&user)) }.is_ok(),
        _ => false,
    }
}

/// Every process there is. Nothing when Windows does not say.
pub fn everything() -> Option<Vec<Seen>> {
    let mut found = Vec::new();
    unsafe {
        let snapshot = OwnedHandle::from_raw_handle(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0).ok()?.0);
        let mut entry = PROCESSENTRY32W { dwSize: size_of::<PROCESSENTRY32W>() as u32, ..Default::default() };
        let mut is_there = Process32FirstW(raw(&snapshot), &mut entry).is_ok();
        while is_there {
            let pid = entry.th32ProcessID;
            let name = String::from_utf16_lossy(&entry.szExeFile).trim_end_matches('\0').to_string();
            let process = open(pid, PROCESS_QUERY_LIMITED_INFORMATION);
            let process = process.as_ref();
            let (started, work) = process.and_then(times).unwrap_or_default();
            found.push(Seen {
                key: Key { pid, started },
                parent: Some(entry.th32ParentProcessID),
                path: process.and_then(path_of).unwrap_or(name),
                work,
                memory: process.map_or(0, memory_of),
                is_own: process.is_some_and(is_own),
            });
            is_there = Process32NextW(raw(&snapshot), &mut entry).is_ok();
        }
    }
    // The number of a parent that is gone can belong to a program that started later.
    let started: HashMap<u32, u64> = found.iter().map(|seen| (seen.key.pid, seen.key.started)).collect();
    for seen in &mut found {
        seen.parent = seen.parent.filter(|parent| *parent != 0 && *parent != seen.key.pid && started.get(parent).is_some_and(|time| *time <= seen.key.started));
    }
    Some(found)
}

/// Who has this number now. Nobody when it has ended already.
pub fn key_of(pid: u32) -> Option<Key> {
    let process = open(pid, PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE)?;
    let (started, _) = times(&process)?;
    is_running(&process).then_some(Key { pid, started })
}

fn query(process: &OwnedHandle, class: PROCESSINFOCLASS, buffer: *mut c_void, size: usize) -> Option<()> {
    let mut used = 0;
    unsafe { NtQueryInformationProcess(raw(process), class, buffer, size as u32, &mut used) }.is_ok().then_some(())
}

fn command_line(process: &OwnedHandle) -> Option<Vec<u16>> {
    // A counted text, and behind it the letters.
    const COMMAND_LINE: PROCESSINFOCLASS = PROCESSINFOCLASS(60);
    let mut buffer = vec![0u64; 8192 + 16];
    query(process, COMMAND_LINE, buffer.as_mut_ptr().cast(), size_of_val(&buffer[..]))?;
    let length = (buffer[0] & 0xffff) as usize / 2;
    let start = size_of::<usize>() * 2;
    let letters = unsafe { std::slice::from_raw_parts(buffer.as_ptr().cast::<u8>().add(start).cast::<u16>(), length) };
    Some(letters.to_vec())
}

/// The list of arguments, the program first.
pub fn arguments(pid: u32) -> Option<Vec<String>> {
    let mut line = command_line(&open(pid, PROCESS_QUERY_LIMITED_INFORMATION)?)?;
    if line.iter().all(|letter| *letter == 0 || *letter == u16::from(b' ')) {
        return None;
    }
    line.push(0);
    let mut count = 0;
    unsafe {
        let list = CommandLineToArgvW(windows::core::PCWSTR(line.as_ptr()), &mut count);
        if list.is_null() {
            return None;
        }
        let arguments = std::slice::from_raw_parts(list, count as usize).iter().map(|one| String::from_utf16_lossy(one.as_wide())).collect();
        LocalFree(Some(HLOCAL(list.cast())));
        Some(arguments)
    }
}

/// The folder in which a process works. Windows keeps it only in the memory of the process itself.
pub fn folder_of(pid: u32) -> Option<String> {
    let process = open(pid, PROCESS_QUERY_INFORMATION | PROCESS_VM_READ)?;
    let read = |address: usize, size: usize| -> Option<Vec<u8>> {
        let mut bytes = vec![0u8; size];
        let mut count = 0;
        unsafe { ReadProcessMemory(raw(&process), address as *const c_void, bytes.as_mut_ptr().cast(), size, Some(&mut count)) }.ok()?;
        (count == size).then_some(bytes)
    };
    let number = |bytes: &[u8]| bytes.iter().rev().fold(0usize, |number, byte| (number << 8) | usize::from(*byte));
    // Programs with 32 bits have a second block with the same content in another form.
    let mut small = 0usize;
    query(&process, ProcessWow64Information, (&raw mut small).cast(), size_of::<usize>())?;
    let (block, parameters, folder, width) = if small != 0 {
        (small, 0x10, 0x24, 4)
    } else {
        let mut basic = PROCESS_BASIC_INFORMATION::default();
        query(&process, ProcessBasicInformation, (&raw mut basic).cast(), size_of::<PROCESS_BASIC_INFORMATION>())?;
        (basic.PebBaseAddress as usize, 0x20, 0x38, 8)
    };
    let parameters = number(&read(block + parameters, width)?);
    let text = read(parameters + folder, width * 2)?;
    let units: Vec<u16> = read(number(&text[width..]), number(&text[..2]))?.chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
    Some(String::from_utf16_lossy(&units)).filter(|folder| !folder.is_empty())
}

/// Every port that is open right now. Nothing when Windows does not say.
pub fn listeners() -> Option<Vec<Listener>> {
    fn table<Row: Copy>(family: u32) -> Option<Vec<Row>> {
        let mut size = 0;
        for _ in 0..5 {
            // Room for a few more than there were when Windows told the size.
            let mut buffer = vec![0u64; size as usize / 8 + 128];
            size = size_of_val(&buffer[..]) as u32;
            let result = unsafe { GetExtendedTcpTable(Some(buffer.as_mut_ptr().cast()), &mut size, false, family, TCP_TABLE_OWNER_PID_LISTENER, 0) };
            if result == 0 {
                let count = (buffer[0] & 0xffff_ffff) as usize;
                let rows = unsafe { buffer.as_ptr().cast::<u8>().add(4).cast::<Row>() };
                return Some((0..count).map(|index| unsafe { rows.add(index).read_unaligned() }).collect());
            }
        }
        None
    }
    let port = |number: u32| u16::from_be(number as u16);
    let four = table::<MIB_TCPROW_OWNER_PID>(AF_INET.0.into())?;
    let six = table::<MIB_TCP6ROW_OWNER_PID>(AF_INET6.0.into()).unwrap_or_default();
    let four = four.iter().map(|row| Listener { port: port(row.dwLocalPort), pid: row.dwOwningPid });
    Some(four.chain(six.iter().map(|row| Listener { port: port(row.dwLocalPort), pid: row.dwOwningPid })).collect())
}

/// Ends exactly this process at once. The number can belong to another one by now, or the same one can have become another
/// program, and then nothing happens.
pub fn end(key: Key, path: &str) -> Result<()> {
    let rights = PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_SYNCHRONIZE;
    let process = open(key.pid, rights).filter(is_running).ok_or(Error::NoProcess(key.pid))?;
    if times(&process).is_none_or(|(started, _)| started != key.started) || path_of(&process).is_none_or(|own| own != path) {
        return Err(Error::AnotherProcess(key.pid));
    }
    // The first handle keeps the number from being given again.
    let refused = Error::SignalFailed { pid: key.pid, code: ERROR_ACCESS_DENIED.0 as i32 };
    let Some(last) = open(key.pid, PROCESS_TERMINATE) else { return Err(refused) };
    match unsafe { TerminateProcess(raw(&last), 1) } {
        Err(_) if is_running(&process) => Err(refused),
        _ => Ok(()),
    }
}

/// How somebody at the keyboard asks a program in a window of text to end.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Keys {
    ControlC,
    ControlBreak,
}

/// Presses these keys in every console that only these processes use, and says which of them noticed. A console is one for
/// all that is in it, so when anybody else is there, such as a shell or an agent, nothing is pressed.
///
/// A process can only be in one console and gets every key that is pressed there, so this runs in a process of its own.
pub fn press(keys: Keys, family: &[u32]) -> Vec<u32> {
    unsafe extern "system" fn ignore(_: u32) -> windows::core::BOOL {
        true.into()
    }
    let own = std::process::id();
    let mut noticed: Vec<u32> = Vec::new();
    for pid in family {
        if noticed.contains(pid) {
            continue;
        }
        unsafe {
            let _ = FreeConsole();
            if AttachConsole(*pid).is_err() {
                continue;
            }
            let _ = SetConsoleCtrlHandler(Some(ignore), true);
            let mut there = vec![0u32; 1024];
            let count = GetConsoleProcessList(&mut there) as usize;
            there.truncate(count);
            there.retain(|pid| *pid != own);
            if (1..1024).contains(&count) && there.iter().all(|pid| family.contains(pid)) {
                let event = if keys == Keys::ControlC { CTRL_C_EVENT } else { CTRL_BREAK_EVENT };
                if GenerateConsoleCtrlEvent(event, 0).is_ok() {
                    noticed.extend(there);
                    // The keys also arrive here, and leaving before that would close the console on them.
                    std::thread::sleep(std::time::Duration::from_millis(50));
                }
            }
            let _ = FreeConsole();
        }
    }
    noticed
}

/// Whether a program has windows instead of text, as Windows decides it before the start.
pub fn has_windows(path: &str) -> bool {
    use std::io::Read;
    let mut head = Vec::new();
    let is_read = std::fs::File::open(path).is_ok_and(|file| file.take(4096).read_to_end(&mut head).is_ok());
    let number = |at: usize, size: usize| head.get(at..at + size).map(|bytes| bytes.iter().rev().fold(0usize, |number, byte| (number << 8) | usize::from(*byte)));
    is_read && number(0x3c, 4).and_then(|start| number(start.checked_add(24 + 68)?, 2)) == Some(2)
}

/// Memory in bytes that programs can still get.
pub fn free_memory() -> u64 {
    use windows::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};
    let mut state = MEMORYSTATUSEX { dwLength: std::mem::size_of::<MEMORYSTATUSEX>() as u32, ..Default::default() };
    if unsafe { GlobalMemoryStatusEx(&mut state) }.is_ok() { state.ullAvailPhys } else { u64::MAX }
}

/// Whether hardly any time was left over on all processors since the last question. Windows does not count who waits.
pub fn is_at_its_limit() -> bool {
    use std::sync::Mutex;
    use std::time::{Duration, Instant};
    use windows::Win32::System::Threading::GetSystemTimes;
    static LAST: Mutex<Option<(Instant, u64, u64, bool)>> = Mutex::new(None);
    let times = || {
        let (mut idle, mut kernel, mut user) = (FILETIME::default(), FILETIME::default(), FILETIME::default());
        unsafe { GetSystemTimes(Some(&mut idle), Some(&mut kernel), Some(&mut user)) }.ok()?;
        let whole = |time: FILETIME| (u64::from(time.dwHighDateTime) << 32) | u64::from(time.dwLowDateTime);
        // The idle time is a part of the kernel's.
        Some((whole(idle), whole(kernel) + whole(user)))
    };
    let mut last = LAST.lock().unwrap_or_else(|broken| broken.into_inner());
    if last.is_none_or(|(at, ..)| at.elapsed() > Duration::from_secs(10)) {
        *last = times().map(|(idle, all)| (Instant::now(), idle, all, false));
        std::thread::sleep(Duration::from_millis(200));
    }
    let (Some((at, idle_before, all_before, was)), Some((idle, all))) = (*last, times()) else { return false };
    if at.elapsed() < Duration::from_millis(150) || all <= all_before {
        return was;
    }
    let is_at_limit = (idle - idle_before) * 100 < (all - all_before) * 4;
    *last = Some((Instant::now(), idle, all, is_at_limit));
    is_at_limit
}
