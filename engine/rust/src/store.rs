//! What the engine remembers: a small database, and folders for copies, outputs and files that were moved aside. The
//! format is the same on every system.

use crate::date::Date;
use crate::error::{Error, Result};
use rusqlite::{params, Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Mutex, MutexGuard};
use std::time::Duration;
use uuid::Uuid;

pub fn new_id() -> String {
    Uuid::new_v4().hyphenated().to_string().to_uppercase()
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum Trigger {
    Manual,
    Hook,
    Quiet,
    PreRestore,
    PreRevert,
    PreGate,
}

impl Trigger {
    pub fn label(self) -> &'static str {
        match self {
            Trigger::Manual => "Manual",
            Trigger::Hook => "Agent Hook",
            Trigger::Quiet => "Auto Quiet",
            Trigger::PreRestore => "Pre-Restore Safety",
            Trigger::PreRevert => "Pre-Revert Safety",
            Trigger::PreGate => "Gate Snapshot",
        }
    }
}

/// A file that Git ignores, and where a copy of it is.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct IgnoredCopy {
    pub relative_path: String,
    pub vault_path: String,
    pub byte_size: u64,
    #[serde(rename = "usedAPFSClone")]
    pub used_clone: bool,
    /// A file or folder that a restore had to move out of the way because Git was ignoring it. Restoring the safety
    /// checkpoint always puts it back.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub was_displaced: Option<bool>,
    /// Undo must put back the absence of a file created by a restore.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub was_absent: Option<bool>,
}

impl IgnoredCopy {
    pub fn is_displaced(&self) -> bool {
        self.was_displaced == Some(true)
    }
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Checkpoint {
    pub id: String,
    #[serde(rename = "worktreeID")]
    pub worktree_id: String,
    pub worktree_path: String,
    pub branch_name: String,
    pub ref_name: String,
    #[serde(rename = "commitOID")]
    pub commit: String,
    #[serde(rename = "treeOID")]
    pub tree: String,
    #[serde(rename = "headOID", default, skip_serializing_if = "Option::is_none")]
    pub head: Option<String>,
    #[serde(rename = "indexTreeOID", default, skip_serializing_if = "Option::is_none")]
    pub index_tree: Option<String>,
    pub trigger: Trigger,
    pub label: String,
    pub created_at: Date,
    pub is_pinned: bool,
    pub changed_file_count: usize,
    pub ignored_clones: Vec<IgnoredCopy>,
    pub is_safety_backup: bool,
    /// Commit holding what a plain Git tree cannot: the staging area, exact bytes of converted files, file modes.
    #[serde(rename = "sidecarCommitOID", default, skip_serializing_if = "Option::is_none")]
    pub sidecar: Option<String>,
    /// Fingerprint of HEAD plus any merge, rebase, cherry-pick or revert that was in progress.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub repository_state: Option<String>,
    /// Submodules and nested repositories. Their contents belong to their own history and are never captured or touched.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub nested_repositories: Option<Vec<String>>,
}

impl Checkpoint {
    pub fn second_ref(&self) -> String {
        format!("refs/deckel/checkpoints/{}", self.id.to_lowercase())
    }
}

/// Stands for the shell of the system, whichever that is.
pub const SHELL: &str = "/bin/sh";

/// A check: what to call, and where.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GateSpec {
    pub id: String,
    pub workspace_path: String,
    pub name: String,
    pub executable: String,
    pub arguments: Vec<String>,
    #[serde(rename = "relativeCWD")]
    pub folder: String,
    pub timeout_seconds: u32,
    pub preset: String,
    pub is_trusted: bool,
}

impl GateSpec {
    /// The command as somebody wrote it, or as somebody would type it.
    pub fn summary(&self) -> String {
        if let ("/bin/sh" | "/bin/zsh", [option, words]) = (self.executable.as_str(), self.arguments.as_slice()) {
            if option == "-c" {
                return words.clone();
            }
        }
        std::iter::once(&self.executable).chain(&self.arguments).cloned().collect::<Vec<_>>().join(" ")
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum GateStatus {
    Queued,
    Running,
    Passed,
    Failed,
    Blocked,
    #[serde(rename = "Timed Out")]
    TimedOut,
    Cancelled,
    Stale,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum GateObstacle {
    NoFolder,
    NoProgram,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct GateRun {
    pub id: String,
    #[serde(rename = "gateID")]
    pub gate_id: String,
    pub gate_name: String,
    #[serde(rename = "worktreeID")]
    pub worktree_id: String,
    #[serde(rename = "checkpointID", default, skip_serializing_if = "Option::is_none")]
    pub checkpoint_id: Option<String>,
    #[serde(rename = "pinnedTreeOID")]
    pub tree: String,
    pub status: GateStatus,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub exit_code: Option<i32>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub signal_code: Option<i32>,
    pub started_at: Date,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub finished_at: Option<Date>,
    pub duration_seconds: f64,
    pub log_path: String,
    pub log_excerpt: String,
    pub command_summary: String,
    /// What the tests said.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub results: Option<crate::checks::results::TestResults>,
    /// It ran in the folder itself, because no copy could be made.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub ran_in_folder: Option<bool>,
    /// Why it could not even start, for a blocked one.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub obstacle: Option<GateObstacle>,
}

pub struct Store {
    pub vault: PathBuf,
    pub logs: PathBuf,
    pub quarantine: PathBuf,
    connection: Mutex<Connection>,
}

const TABLES: [&str; 13] = [
    "PRAGMA journal_mode=WAL;",
    "PRAGMA synchronous=FULL;",
    "PRAGMA foreign_keys=ON;",
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at REAL NOT NULL);",
    "CREATE TABLE IF NOT EXISTS checkpoints (id TEXT PRIMARY KEY, worktree_id TEXT NOT NULL, created_at REAL NOT NULL, is_pinned INTEGER NOT NULL DEFAULT 0,
     is_safety INTEGER NOT NULL DEFAULT 0, payload TEXT NOT NULL);",
    "CREATE INDEX IF NOT EXISTS idx_checkpoints_worktree ON checkpoints(worktree_id, created_at DESC);",
    "CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, worktree_id TEXT NOT NULL, path TEXT NOT NULL, layer TEXT NOT NULL, old_blob TEXT NOT NULL,
     new_blob TEXT NOT NULL, hunk_hash TEXT NOT NULL, approved_at REAL NOT NULL);",
    "CREATE INDEX IF NOT EXISTS idx_approvals_worktree ON approvals(worktree_id);",
    "CREATE TABLE IF NOT EXISTS gate_specs (id TEXT PRIMARY KEY, workspace_path TEXT NOT NULL, payload TEXT NOT NULL);",
    "CREATE INDEX IF NOT EXISTS idx_gate_specs_ws ON gate_specs(workspace_path);",
    "CREATE TABLE IF NOT EXISTS gate_runs (id TEXT PRIMARY KEY, worktree_id TEXT NOT NULL, gate_id TEXT NOT NULL, started_at REAL NOT NULL, payload TEXT NOT NULL);",
    "CREATE INDEX IF NOT EXISTS idx_gate_runs_ws ON gate_runs(worktree_id, started_at DESC);",
    "CREATE TABLE IF NOT EXISTS restore_journal (id TEXT PRIMARY KEY, worktree_id TEXT NOT NULL, target_checkpoint_id TEXT NOT NULL,
     safety_checkpoint_id TEXT NOT NULL, state TEXT NOT NULL, created_at REAL NOT NULL, detail TEXT NOT NULL);",
];

fn trouble(error: impl ToString) -> Error {
    Error::Store(error.to_string())
}

fn is_busy(error: &rusqlite::Error) -> bool {
    matches!(error.sqlite_error_code(), Some(rusqlite::ErrorCode::DatabaseBusy | rusqlite::ErrorCode::DatabaseLocked))
}

impl Store {
    pub fn open(folder: &Path) -> Result<Store> {
        let (vault, logs, quarantine) = (folder.join("Vault"), folder.join("GateLogs"), folder.join("Quarantine"));
        for folder in [&vault, &logs, &quarantine] {
            fs::create_dir_all(folder)?;
        }
        let flags = OpenFlags::SQLITE_OPEN_CREATE | OpenFlags::SQLITE_OPEN_READ_WRITE | OpenFlags::SQLITE_OPEN_FULL_MUTEX;
        let connection = Connection::open_with_flags(folder.join("deckel.sqlite"), flags).map_err(trouble)?;
        // Several helpers can use one store at the same moment.
        connection.busy_timeout(Duration::from_secs(10)).map_err(trouble)?;
        for table in TABLES {
            // Switching to WAL reports "busy" at once, without waiting for the time above.
            let mut attempts = 0;
            loop {
                match connection.execute_batch(table) {
                    Err(error) if is_busy(&error) && attempts < 200 => {
                        attempts += 1;
                        std::thread::sleep(Duration::from_millis(50));
                    }
                    result => break result.map_err(trouble)?,
                }
            }
        }
        Ok(Store { vault, logs, quarantine, connection: Mutex::new(connection) })
    }

    fn connection(&self) -> MutexGuard<'_, Connection> {
        self.connection.lock().unwrap_or_else(|broken| broken.into_inner())
    }

    fn change(&self, sql: &str, values: impl rusqlite::Params) -> Result<()> {
        self.connection().execute(sql, values).map(|_| ()).map_err(trouble)
    }

    /// What was written by something newer, and cannot be read here, is left out.
    fn list<T: for<'de> Deserialize<'de>>(&self, sql: &str, values: impl rusqlite::Params) -> Result<Vec<T>> {
        let connection = self.connection();
        let mut query = connection.prepare(sql).map_err(trouble)?;
        let rows = query.query_map(values, |row| row.get::<_, String>(0)).map_err(trouble)?;
        let texts = rows.collect::<rusqlite::Result<Vec<String>>>().map_err(trouble)?;
        Ok(texts.iter().filter_map(|text| serde_json::from_str(text).ok()).collect())
    }

    pub fn save_checkpoint(&self, checkpoint: &Checkpoint) -> Result<()> {
        self.change(
            "INSERT OR REPLACE INTO checkpoints (id, worktree_id, created_at, is_pinned, is_safety, payload) VALUES (?, ?, ?, ?, ?, ?);",
            params![checkpoint.id, checkpoint.worktree_id, checkpoint.created_at.0, checkpoint.is_pinned, checkpoint.is_safety_backup, json(checkpoint)?],
        )
    }

    /// The newest first.
    pub fn checkpoints(&self, worktree_id: &str, most: Option<u32>) -> Result<Vec<Checkpoint>> {
        let most = most.map_or(-1, i64::from);
        self.list("SELECT payload FROM checkpoints WHERE worktree_id = ? ORDER BY created_at DESC LIMIT ?;", params![worktree_id, most])
    }

    /// Those of all folders, the newest first.
    pub fn all_checkpoints(&self) -> Result<Vec<Checkpoint>> {
        self.list("SELECT payload FROM checkpoints ORDER BY created_at DESC;", params![])
    }

    pub fn delete_checkpoint(&self, id: &str) -> Result<()> {
        self.change("DELETE FROM checkpoints WHERE id = ?;", params![id])
    }

    pub fn save_spec(&self, spec: &GateSpec) -> Result<()> {
        self.change("INSERT OR REPLACE INTO gate_specs (id, workspace_path, payload) VALUES (?, ?, ?);", params![spec.id, spec.workspace_path, json(spec)?])
    }

    pub fn specs(&self, workspace: &str) -> Result<Vec<GateSpec>> {
        self.list("SELECT payload FROM gate_specs WHERE workspace_path = ?;", params![workspace])
    }

    pub fn delete_spec(&self, id: &str) -> Result<()> {
        self.change("DELETE FROM gate_specs WHERE id = ?;", params![id])
    }

    pub fn save_run(&self, run: &GateRun) -> Result<()> {
        self.change(
            "INSERT OR REPLACE INTO gate_runs (id, worktree_id, gate_id, started_at, payload) VALUES (?, ?, ?, ?, ?);",
            params![run.id, run.worktree_id, run.gate_id, run.started_at.0, json(run)?],
        )
    }

    /// The newest first.
    pub fn runs(&self, worktree_id: &str, most: u32) -> Result<Vec<GateRun>> {
        self.list("SELECT payload FROM gate_runs WHERE worktree_id = ? ORDER BY started_at DESC LIMIT ?;", params![worktree_id, most])
    }

    /// What the checks said about exactly this content, the newest first. Runs for a saved state are left out, since their
    /// mark also counts files by the thousand that others only count.
    pub fn runs_for(&self, worktree_id: &str, tree: &str) -> Result<Vec<GateRun>> {
        self.list(
            "SELECT payload FROM gate_runs WHERE worktree_id = ? AND json_extract(payload, '$.pinnedTreeOID') = ?
             AND json_extract(payload, '$.checkpointID') IS NULL ORDER BY started_at DESC;",
            params![worktree_id, tree],
        )
    }

    /// Takes out all but the newest runs of the same check in the same worktree, and returns them.
    pub fn delete_old_runs(&self, run: &GateRun, kept: u32) -> Result<Vec<GateRun>> {
        self.list(
            "DELETE FROM gate_runs WHERE id IN (
                 SELECT id FROM gate_runs WHERE worktree_id = ? AND gate_id = ? ORDER BY started_at DESC LIMIT -1 OFFSET ?
             ) RETURNING payload;",
            params![run.worktree_id, run.gate_id, kept],
        )
    }

    pub fn note_restore(&self, id: &str, worktree_id: &str, target: &str, safety: &str, state: &str, detail: &str) -> Result<()> {
        self.change(
            "INSERT OR REPLACE INTO restore_journal (id, worktree_id, target_checkpoint_id, safety_checkpoint_id, state, created_at, detail)
             VALUES (?, ?, ?, ?, ?, ?, ?);",
            params![id, worktree_id, target, safety, state, Date::now().0, detail],
        )
    }
}

fn json(value: &impl Serialize) -> Result<String> {
    serde_json::to_string(value).map_err(trouble)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::path::TemporaryFolder;

    #[test]
    fn several_can_write_at_the_same_time() {
        let folder = TemporaryFolder::new("engine-store").unwrap();
        std::thread::scope(|scope| {
            for _ in 0..12 {
                scope.spawn(|| {
                    let store = Store::open(folder.path()).unwrap();
                    for _ in 0..10 {
                        store.note_restore(&new_id(), "w", "t", "s", "started", "d").unwrap();
                    }
                });
            }
        });
        let store = Store::open(folder.path()).unwrap();
        let count: i64 = store.connection().query_row("SELECT count(*) FROM restore_journal", [], |row| row.get(0)).unwrap();
        assert_eq!(count, 120);
    }

    #[test]
    fn a_state_from_the_mac_can_be_read() {
        let text = r#"{"id":"8C1E9C4F-0000-4000-8000-000000000001","worktreeID":"/w","worktreePath":"/w","branchName":"main","refName":"refs/oovra/cp/x/y",
            "commitOID":"c","treeOID":"t","trigger":"preRestore","label":"Safety","createdAt":"2026-03-01T12:30:00Z","isPinned":true,"changedFileCount":2,
            "ignoredClones":[{"relativePath":"a.db","vaultPath":"/v/a.db","byteSize":3,"usedAPFSClone":true}],"isSafetyBackup":true,"sidecarCommitOID":"s"}"#;
        let state: Checkpoint = serde_json::from_str(text).unwrap();
        assert!(state.trigger == Trigger::PreRestore && state.head.is_none() && state.ignored_clones[0].used_clone && state.sidecar.as_deref() == Some("s"));
        let back: serde_json::Value = serde_json::to_value(&state).unwrap();
        assert_eq!(back, serde_json::from_str::<serde_json::Value>(text).unwrap());
    }
}
