//! A program in a process group of its own, which ends with its parent.

use super::Env;
use crate::error::{Error, Result};
use std::os::fd::OwnedFd;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::{Duration, Instant};

#[derive(Default, Clone, Copy)]
pub struct Exit {
    pub code: i32,
    pub signal: Option<i32>,
}

pub struct Pipes {
    pub input: Option<std::fs::File>,
    pub output: std::fs::File,
    pub errors: std::fs::File,
}

pub struct Child {
    child: std::process::Child,
    group: i32,
}

impl Child {
    pub fn start(program: &str, args: &[String], folder: Option<&Path>, env: &Env, has_input: bool) -> Result<(Child, Pipes)> {
        let mut command = Command::new(program);
        command.args(args).env_clear().envs(env.iter()).process_group(0);
        command.stdin(if has_input { Stdio::piped() } else { Stdio::null() }).stdout(Stdio::piped()).stderr(Stdio::piped());
        if let Some(folder) = folder {
            command.current_dir(folder);
        }
        #[cfg(target_os = "linux")]
        unsafe {
            command.pre_exec(|| {
                libc::prctl(libc::PR_SET_PDEATHSIG, libc::SIGKILL);
                Ok(())
            });
        }
        let mut child = command.spawn().map_err(|error| Error::CommandFailed {
            program: program.to_string(),
            code: error.raw_os_error().unwrap_or(-1),
            words: format!("It could not be started: {error}"),
        })?;
        let file = |fd: OwnedFd| std::fs::File::from(fd);
        let pipes = Pipes {
            input: child.stdin.take().map(|pipe| file(pipe.into())),
            output: file(child.stdout.take().expect("a pipe that was asked for").into()),
            errors: file(child.stderr.take().expect("a pipe that was asked for").into()),
        };
        let group = child.id() as i32;
        Ok((Child { child, group }, pipes))
    }

    pub fn ended(&mut self) -> Option<Exit> {
        match self.child.try_wait() {
            Ok(None) => None,
            Ok(Some(status)) => Some(Exit { code: status.code().unwrap_or_else(|| 128 + status.signal().unwrap_or(0)), signal: status.signal() }),
            Err(_) => Some(Exit::default()),
        }
    }

    pub fn wait(&mut self, most: Duration) {
        let end = Instant::now() + most;
        while self.ended().is_none() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    fn signal(&self, signal: i32) -> bool {
        unsafe { libc::kill(-self.group, signal) == 0 }
    }

    pub fn ask_all_to_end(&self) {
        self.signal(libc::SIGTERM);
    }

    pub fn end_all(&self) {
        self.signal(libc::SIGKILL);
    }

    pub fn end_leftovers(&self) {
        if !self.signal(libc::SIGTERM) {
            return;
        }
        for _ in 0..20 {
            if !self.signal(0) {
                return;
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        self.signal(libc::SIGKILL);
    }
}
