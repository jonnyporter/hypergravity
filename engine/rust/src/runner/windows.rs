//! A program in a job of its own: whatever it starts belongs to the job, and all of it ends with the job or with the engine.

use super::Env;
use crate::error::{Error, Result};
use std::ffi::c_void;
use std::fs::File;
use std::mem::size_of;
use std::os::windows::io::{AsRawHandle, FromRawHandle, OwnedHandle};
use std::path::Path;
use std::time::{Duration, Instant};
use windows::core::{Error as SystemError, PCWSTR, PWSTR};
use windows::Win32::Foundation::{HANDLE, HANDLE_FLAG_INHERIT, SetHandleInformation, WAIT_OBJECT_0};
use windows::Win32::Security::SECURITY_ATTRIBUTES;
use windows::Win32::Storage::FileSystem::{
    CreateFileW, FILE_FLAG_BACKUP_SEMANTICS, FILE_FLAG_OPEN_REPARSE_POINT, FILE_GENERIC_READ, FILE_READ_ATTRIBUTES, FILE_SHARE_DELETE, FILE_SHARE_READ, FILE_SHARE_WRITE,
    MAXIMUM_REPARSE_DATA_BUFFER_SIZE, OPEN_EXISTING,
};
use windows::Win32::System::Ioctl::FSCTL_GET_REPARSE_POINT;
use windows::Win32::System::JobObjects::{
    CreateJobObjectW, JobObjectBasicProcessIdList, JobObjectExtendedLimitInformation, QueryInformationJobObject, SetInformationJobObject, TerminateJobObject,
    JOBOBJECT_BASIC_PROCESS_ID_LIST, JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
};
use windows::Win32::System::Pipes::CreatePipe;
use windows::Win32::System::SystemServices::IO_REPARSE_TAG_APPEXECLINK;
use windows::Win32::System::Threading::{
    CreateProcessW, DeleteProcThreadAttributeList, GetExitCodeProcess, InitializeProcThreadAttributeList, UpdateProcThreadAttribute, WaitForSingleObject,
    CREATE_NO_WINDOW, CREATE_UNICODE_ENVIRONMENT, EXTENDED_STARTUPINFO_PRESENT, LPPROC_THREAD_ATTRIBUTE_LIST, PROCESS_INFORMATION, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
    PROCESS_SYNCHRONIZE, PROC_THREAD_ATTRIBUTE_JOB_LIST, STARTF_USESTDHANDLES, STARTUPINFOEXW,
};
use windows::Win32::System::IO::DeviceIoControl;

#[derive(Default, Clone, Copy)]
pub struct Exit {
    pub code: i32,
    pub signal: Option<i32>,
}

pub struct Pipes {
    pub input: Option<File>,
    pub output: File,
    pub errors: File,
}

pub struct Child {
    process: OwnedHandle,
    job: OwnedHandle,
}

fn raw(handle: &impl AsRawHandle) -> HANDLE {
    HANDLE(handle.as_raw_handle())
}

fn owned(handle: HANDLE) -> OwnedHandle {
    unsafe { OwnedHandle::from_raw_handle(handle.0) }
}

pub fn wide(text: &str) -> Vec<u16> {
    text.encode_utf16().chain([0]).collect()
}

fn new_job() -> windows::core::Result<OwnedHandle> {
    unsafe {
        let job = owned(CreateJobObjectW(None, PCWSTR::null())?);
        let mut limits = JOBOBJECT_EXTENDED_LIMIT_INFORMATION::default();
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        SetInformationJobObject(raw(&job), JobObjectExtendedLimitInformation, (&raw const limits).cast(), size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32)?;
        Ok(job)
    }
}

/// The two ends of a pipe: the one that the program gets, and the one that stays here.
fn pipe(is_input: bool) -> windows::core::Result<(OwnedHandle, OwnedHandle)> {
    let rights = SECURITY_ATTRIBUTES { nLength: size_of::<SECURITY_ATTRIBUTES>() as u32, lpSecurityDescriptor: std::ptr::null_mut(), bInheritHandle: true.into() };
    let (mut reading, mut writing) = (HANDLE::default(), HANDLE::default());
    unsafe {
        CreatePipe(&mut reading, &mut writing, Some(&rights), 65536)?;
        let (reading, writing) = (owned(reading), owned(writing));
        let (theirs, ours) = if is_input { (reading, writing) } else { (writing, reading) };
        SetHandleInformation(raw(&ours), HANDLE_FLAG_INHERIT.0, Default::default())?;
        Ok((theirs, ours))
    }
}

fn nothing_to_read() -> windows::core::Result<OwnedHandle> {
    let rights = SECURITY_ATTRIBUTES { nLength: size_of::<SECURITY_ATTRIBUTES>() as u32, lpSecurityDescriptor: std::ptr::null_mut(), bInheritHandle: true.into() };
    let name = wide("NUL");
    unsafe {
        CreateFileW(PCWSTR(name.as_ptr()), FILE_GENERIC_READ.0, FILE_SHARE_READ | FILE_SHARE_WRITE, Some(&rights), OPEN_EXISTING, Default::default(), None).map(owned)
    }
}

/// One argument as programs take them apart again. A star in quotes stays a star.
fn add_quoted(line: &mut String, arg: &str) {
    if !arg.is_empty() && !arg.contains([' ', '\t', '\n', '\u{b}', '"', '*', '?', '[', '\'']) {
        return line.push_str(arg);
    }
    line.push('"');
    let mut slashes = 0;
    for character in arg.chars() {
        match character {
            '\\' => slashes += 1,
            '"' => {
                line.extend(std::iter::repeat_n('\\', slashes + 1));
                slashes = 0;
            }
            _ => slashes = 0,
        }
        line.push(character);
    }
    line.extend(std::iter::repeat_n('\\', slashes));
    line.push('"');
}

/// One argument for a script, which the command prompt reads first.
fn add_for_script(line: &mut String, arg: &str) {
    line.push('"');
    let mut slashes = 0;
    for character in arg.chars() {
        match character {
            '\\' => slashes += 1,
            '"' => {
                line.extend(std::iter::repeat_n('\\', slashes));
                line.push('"');
                slashes = 0;
            }
            // Without a name between them two of these would be read as a variable.
            '%' => {
                line.push_str("%%cd:~,");
                slashes = 0;
            }
            _ => slashes = 0,
        }
        line.push(character);
    }
    line.extend(std::iter::repeat_n('\\', slashes));
    line.push('"');
}

/// The program that Windows starts, and the line it gets.
fn command_line(program: &str, args: &[String]) -> std::result::Result<(String, String), &'static str> {
    if args.iter().any(|arg| arg.contains('\0')) {
        return Err("An argument has a zero in it.");
    }
    let ending = Path::new(program).extension().map(|ending| ending.to_string_lossy().to_lowercase());
    let mut line = String::new();
    if !matches!(ending.as_deref(), Some("cmd" | "bat")) {
        line.push('"');
        line.push_str(program);
        line.push('"');
        for arg in args {
            line.push(' ');
            add_quoted(&mut line, arg);
        }
        return Ok((program.to_string(), line));
    }
    if program.contains(['"', '%']) || args.iter().any(|arg| arg.contains(['\r', '\n'])) {
        return Err("A script cannot be called with this.");
    }
    let prompt = std::env::var("ComSpec").unwrap_or_else(|_| "C:\\Windows\\System32\\cmd.exe".into());
    line.push_str(&format!("\"{prompt}\" /e:ON /v:OFF /d /c \"\"{program}\""));
    for arg in args {
        line.push(' ');
        add_for_script(&mut line, arg);
    }
    line.push('"');
    Ok((prompt, line))
}

struct Attributes(Vec<usize>);

impl Attributes {
    fn new(count: u32) -> windows::core::Result<Attributes> {
        let mut size = 0;
        unsafe {
            let _ = InitializeProcThreadAttributeList(None, count, None, &mut size);
            let mut list = Attributes(vec![0; size.div_ceil(size_of::<usize>())]);
            InitializeProcThreadAttributeList(Some(list.list()), count, None, &mut size)?;
            Ok(list)
        }
    }

    fn list(&mut self) -> LPPROC_THREAD_ATTRIBUTE_LIST {
        LPPROC_THREAD_ATTRIBUTE_LIST(self.0.as_mut_ptr().cast())
    }

    fn set(&mut self, attribute: u32, handles: &[HANDLE]) -> windows::core::Result<()> {
        unsafe { UpdateProcThreadAttribute(self.list(), 0, attribute as usize, Some(handles.as_ptr().cast::<c_void>()), size_of_val(handles), None, None) }
    }
}

impl Drop for Attributes {
    fn drop(&mut self) {
        unsafe { DeleteProcThreadAttributeList(self.list()) }
    }
}

impl Child {
    pub fn start(program: &str, args: &[String], folder: Option<&Path>, env: &Env, has_input: bool) -> Result<(Child, Pipes)> {
        let failed = |code: i32, words: String| Error::CommandFailed { program: program.to_string(), code, words };
        let (file, line) = command_line(program, args).map_err(|words| failed(-1, words.to_string()))?;
        Child::start_line(&file, &line, folder, env, has_input)
            .map_err(|error: SystemError| failed(error.code().0 & 0xFFFF, format!("It could not be started: {}", error.message())))
    }

    fn start_line(file: &str, line: &str, folder: Option<&Path>, env: &Env, has_input: bool) -> windows::core::Result<(Child, Pipes)> {
        let job = new_job()?;
        let (their_input, input) = if has_input { pipe(true).map(|(theirs, ours)| (theirs, Some(ours)))? } else { (nothing_to_read()?, None) };
        let (their_output, output) = pipe(false)?;
        let (their_errors, errors) = pipe(false)?;

        // Exactly these three are passed on, whatever else is open here at this moment.
        let handles = [raw(&their_input), raw(&their_output), raw(&their_errors)];
        let jobs = [raw(&job)];
        let mut attributes = Attributes::new(2)?;
        attributes.set(PROC_THREAD_ATTRIBUTE_HANDLE_LIST, &handles)?;
        attributes.set(PROC_THREAD_ATTRIBUTE_JOB_LIST, &jobs)?;

        let mut start = STARTUPINFOEXW::default();
        start.StartupInfo.cb = size_of::<STARTUPINFOEXW>() as u32;
        start.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
        (start.StartupInfo.hStdInput, start.StartupInfo.hStdOutput, start.StartupInfo.hStdError) = (handles[0], handles[1], handles[2]);
        start.lpAttributeList = attributes.list();

        let mut block: Vec<u16> = env.iter().flat_map(|(name, value)| wide(&format!("{name}={value}"))).chain([0]).collect();
        let (file, mut line) = (wide(file), wide(line));
        let folder = folder.map(|folder| wide(&crate::path::plain(folder)));
        let mut process = PROCESS_INFORMATION::default();
        unsafe {
            CreateProcessW(
                PCWSTR(file.as_ptr()),
                Some(PWSTR(line.as_mut_ptr())),
                None,
                None,
                true,
                EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW,
                Some(block.as_mut_ptr().cast()),
                folder.as_ref().map_or(PCWSTR::null(), |folder| PCWSTR(folder.as_ptr())),
                &start.StartupInfo,
                &mut process,
            )?;
            drop(owned(process.hThread));
        }
        let pipes = Pipes { input: input.map(File::from), output: File::from(output), errors: File::from(errors) };
        Ok((Child { process: owned(process.hProcess), job }, pipes))
    }

    pub fn ended(&mut self) -> Option<Exit> {
        unsafe {
            if WaitForSingleObject(raw(&self.process), 0) != WAIT_OBJECT_0 {
                return None;
            }
            let mut code = 0;
            let _ = GetExitCodeProcess(raw(&self.process), &mut code);
            Some(Exit { code: code as i32, signal: None })
        }
    }

    pub fn wait(&mut self, most: Duration) {
        unsafe { WaitForSingleObject(raw(&self.process), most.as_millis() as u32) };
    }

    /// There is no way to ask a program without a window, so it ends at once.
    pub fn ask_all_to_end(&self) {
        self.end_all();
    }

    pub fn end_all(&self) {
        let _ = unsafe { TerminateJobObject(raw(&self.job), 1) };
    }

    /// Waits until nothing holds on to files any more.
    pub fn end_leftovers(&self) {
        let left: Vec<OwnedHandle> = self.members().into_iter().filter_map(|pid| crate::process::open(pid, PROCESS_SYNCHRONIZE)).collect();
        self.end_all();
        let end = Instant::now() + Duration::from_secs(2);
        for process in &left {
            unsafe { WaitForSingleObject(raw(process), end.saturating_duration_since(Instant::now()).as_millis() as u32) };
        }
    }

    fn members(&self) -> Vec<u32> {
        // Two numbers, how many there are and how many are listed, and then the list itself.
        let mut list = vec![0usize; 1 + 1024];
        let size = size_of_val(list.as_slice()) as u32;
        unsafe {
            if QueryInformationJobObject(Some(raw(&self.job)), JobObjectBasicProcessIdList, list.as_mut_ptr().cast(), size, None).is_err() {
                return Vec::new();
            }
            let listed = (*list.as_ptr().cast::<JOBOBJECT_BASIC_PROCESS_ID_LIST>()).NumberOfProcessIdsInList as usize;
            list[8 / size_of::<usize>()..].iter().take(listed).map(|pid| *pid as u32).collect()
        }
    }
}

/// Programs of the store are empty files that lead to the real one. The one that only opens the store does not count.
pub fn is_store_program(path: &Path) -> bool {
    let name = wide(&path.to_string_lossy());
    unsafe {
        let flags = FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_BACKUP_SEMANTICS;
        let Ok(file) = CreateFileW(PCWSTR(name.as_ptr()), FILE_READ_ATTRIBUTES.0, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, None, OPEN_EXISTING, flags, None).map(owned)
        else {
            return false;
        };
        let mut data = vec![0u8; MAXIMUM_REPARSE_DATA_BUFFER_SIZE as usize];
        let mut size = 0;
        if DeviceIoControl(raw(&file), FSCTL_GET_REPARSE_POINT, None, 0, Some(data.as_mut_ptr().cast()), data.len() as u32, Some(&mut size), None).is_err() || size < 12 {
            return false;
        }
        let tag = u32::from_le_bytes([data[0], data[1], data[2], data[3]]);
        let units: Vec<u16> = data[12..size as usize].chunks_exact(2).map(|pair| u16::from_le_bytes([pair[0], pair[1]])).collect();
        tag == IO_REPARSE_TAG_APPEXECLINK && !String::from_utf16_lossy(&units).contains("Microsoft.DesktopAppInstaller")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn arguments_arrive_as_they_are() {
        let line = |args: &[&str]| command_line("C:\\a b\\x.exe", &args.iter().map(|arg| arg.to_string()).collect::<Vec<_>>()).unwrap().1;
        assert_eq!(line(&["a", "b c", ""]), r#""C:\a b\x.exe" a "b c" """#);
        assert_eq!(line(&[r#"say "hi""#, r"C:\end of\"]), r#""C:\a b\x.exe" "say \"hi\"" "C:\end of\\""#);
        assert_eq!(line(&[r"C:\no\space", "*.txt"]), r#""C:\a b\x.exe" C:\no\space "*.txt""#);
    }

    #[test]
    fn scripts_get_their_arguments_too() {
        let folder = std::env::temp_dir().join(format!("engine script {}", std::process::id()));
        std::fs::create_dir_all(&folder).unwrap();
        let script = folder.join("say it.cmd");
        std::fs::write(&script, "@echo off\r\necho \"%~1\" \"%~2\"\r\nexit /b 3\r\n").unwrap();
        let output = super::super::Run::new(&script.to_string_lossy(), &["100% & more", "run test"]).go().unwrap();
        std::fs::remove_dir_all(&folder).unwrap();
        assert_eq!((output.line().as_str(), output.code), ("\"100% & more\" \"run test\"", 3));
    }
}
