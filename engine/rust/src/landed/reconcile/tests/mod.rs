//! Histories in a real repository, with what the first look says about them, and what the second look makes of it.

mod arrived;
mod histories;
mod left_out;
mod merges;
mod moves;
mod stops;

use super::history::{short, History};
use super::moves::landed_kind;
use super::reconcile_arrival;
use crate::landed::model::*;
use crate::path::TemporaryFolder;
use crate::runner::git;
use std::collections::{BTreeMap, BTreeSet};
use std::time::{Duration, Instant};

/// A history as `git fast-import` reads it. The name of a commit is its message as well.
struct Past {
    stream: Vec<u8>,
    names: Vec<String>,
}

enum Change<'a> {
    Put(&'a str, &'a str, Vec<u8>),
    Gone(&'a str),
    Moved(&'a str, &'a str),
}

fn put<'a>(path: &'a str, text: &str) -> Change<'a> {
    Change::Put("100644", path, text.into())
}

fn runnable<'a>(path: &'a str, text: &str) -> Change<'a> {
    Change::Put("100755", path, text.into())
}

fn bytes<'a>(path: &'a str, bytes: &[u8]) -> Change<'a> {
    Change::Put("100644", path, bytes.into())
}

fn lines(lines: impl IntoIterator<Item = impl std::fmt::Display>) -> String {
    lines.into_iter().map(|line| format!("{line}\n")).collect()
}

impl Past {
    fn new() -> Past {
        Past { stream: Vec::new(), names: Vec::new() }
    }

    fn mark(&self, name: &str) -> usize {
        1 + self.names.iter().position(|known| known == name).unwrap_or_else(|| panic!("no commit {name}"))
    }

    /// The files are those of the first parent, and then what is changed there.
    fn commit(mut self, name: &str, parents: &[&str], changes: Vec<Change>) -> Past {
        let number = self.names.len() + 1;
        let time = 1_700_000_000 + 60 * number;
        let mut head = format!("commit refs/tests/{number}\nmark :{number}\ncommitter Test <test@example.invalid> {time} +0000\ndata {}\n{name}\n", name.len());
        for (index, parent) in parents.iter().enumerate() {
            head += &format!("{} :{}\n", if index == 0 { "from" } else { "merge" }, self.mark(parent));
        }
        self.stream.extend(head.bytes());
        for change in changes {
            match change {
                Change::Put(mode, path, text) => {
                    self.stream.extend(format!("M {mode} inline {path}\ndata {}\n", text.len()).bytes());
                    self.stream.extend(text);
                    self.stream.push(b'\n');
                }
                Change::Gone(path) => self.stream.extend(format!("D {path}\n").bytes()),
                Change::Moved(old, new) => self.stream.extend(format!("R {old} {new}\n").bytes()),
            }
        }
        self.stream.push(b'\n');
        self.names.push(name.to_string());
        self
    }

    fn branch(mut self, name: &str, commit: &str) -> Past {
        let line = format!("reset refs/heads/{name}\nfrom :{}\n\n", self.mark(commit));
        self.stream.extend(line.bytes());
        self
    }

    fn made(self) -> Made {
        let folder = TemporaryFolder::new("reconcile").unwrap();
        git(folder.path(), &["init", "-q", "-b", "main", "."]).expected().unwrap();
        git(folder.path(), &["config", "core.autocrlf", "false"]).expected().unwrap();
        let marks = folder.path().join("marks");
        let output = git(folder.path(), &["fast-import", "--quiet", &format!("--export-marks={}", marks.display())]).input(self.stream).go().unwrap();
        assert!(output.succeeded(), "{}", output.complaint());
        let marks = std::fs::read_to_string(marks).unwrap();
        let oids = marks.lines().map(|line| {
            let (mark, oid) = line.split_once(' ').unwrap();
            (self.names[mark[1..].parse::<usize>().unwrap() - 1].clone(), oid.to_string())
        });
        Made { oids: oids.collect(), folder }
    }
}

struct Made {
    folder: TemporaryFolder,
    oids: BTreeMap<String, String>,
}

fn soon() -> Instant {
    Instant::now() + Duration::from_secs(60)
}

impl Made {
    fn oid(&self, name: &str) -> &str {
        &self.oids[name]
    }

    fn history(&self) -> History<'_> {
        History::new(self.folder.path(), soon())
    }

    fn stretch(&self, base: &str, tip: &str) -> Stretch {
        Stretch {
            base: Some(self.oid(base).into()), tip: self.oid(tip).into(), merge: None, is_contained: true, goes_on: true, held_by: None, is_within: false,
            is_left_behind: false,
        }
    }

    /// A stretch that the target already had when the folder took it in, for example after a squash.
    fn held(&self, base: &str, tip: &str, held_by: &str) -> Stretch {
        Stretch { held_by: Some(self.oid(held_by).into()), ..self.stretch(base, tip) }
    }

    /// The change with these lines, such as `+new` and `-old`, as the first look tells it with three lines around it. With
    /// no lines, it is all of the first change.
    fn finding(&self, (base, tip): (&str, &str), path: &str, missing: &[&str]) -> LandedFinding {
        let mut history = self.history();
        let changes = history.changes(self.oid(base), self.oid(tip)).unwrap();
        let old_path = changes.iter().find(|file| file.path == path).and_then(|file| file.old_path.clone());
        let mut patches = history.patches(self.oid(base), self.oid(tip), &Vec::from_iter(old_path.into_iter().chain([path.to_string()])), 3).unwrap();
        let patch = patches.remove(path).unwrap();
        let mut found = None;
        for hunk in &patch.hunks {
            let mut wanted: Vec<&str> = missing.to_vec();
            let shown = hunk.lines.iter().filter_map(|line| Some((landed_kind(line.kind)?, &line.text)));
            let shown = shown.map(|(kind, text)| {
                let mark = match kind {
                    LandedLineKind::Context => " ",
                    LandedLineKind::Added => "+",
                    LandedLineKind::Removed => "-",
                };
                let place = wanted.iter().position(|line| *line == format!("{mark}{text}"));
                place.map(|place| wanted.remove(place));
                LandedLine { kind, text: text.clone(), is_missing: place.is_some() }
            });
            let mut shown: Vec<LandedLine> = shown.collect();
            if missing.is_empty() {
                for group in shown.split_mut(|line| line.kind == LandedLineKind::Context) {
                    let has_added = group.iter().any(|line| line.kind == LandedLineKind::Added);
                    group.iter_mut().for_each(|line| line.is_missing = !has_added || line.kind == LandedLineKind::Added);
                }
            }
            if wanted.is_empty() {
                found = Some((hunk, shown));
                break;
            }
        }
        let (hunk, mut shown) = found.expect("a change with these lines");
        // The old line in the place of a new one is part of the same loss.
        let count = shown.split(|line| line.kind == LandedLineKind::Context).map(|group| {
            let count = |kind: LandedLineKind| group.iter().filter(|line| line.is_missing && line.kind == kind).count();
            if count(LandedLineKind::Added) > 0 { count(LandedLineKind::Added) } else { count(LandedLineKind::Removed) }
        });
        let count = count.sum();
        let kind = match hunk {
            _ if patch.old_blob.starts_with("0000000") => ChangeKind::NewFile,
            hunk if hunk.additions() == 0 => ChangeKind::DeletedLines,
            _ => ChangeKind::Text,
        };
        let first = shown.iter().position(|line| line.is_missing).unwrap_or(0).saturating_sub(3);
        let mut omitted_lines = 0;
        if shown.len() > 200 {
            let all = shown.len();
            shown = shown.into_iter().skip(first).take(200).collect();
            omitted_lines = all - shown.len();
        }
        LandedFinding {
            id: String::new(), status: LandedStatus::Missing, source_id: "work".into(), path: path.into(), kind, header: hunk.header.clone(),
            lines: shown, omitted_lines, count, reason: String::new(), last_seen_commit: None, later_commit: None, is_taken_back: false,
        }
    }

    /// Says why, with `{}` for the commit that did it.
    fn by(&self, finding: LandedFinding, status: LandedStatus, commit: &str, reason: &str) -> LandedFinding {
        let later = self.history().commit(self.oid(commit)).unwrap().unwrap();
        let title = format!("{} \"{}\"", short(&later.oid), later.subject);
        LandedFinding { status, reason: reason.replace("{}", &title), later_commit: Some(later), ..finding }
    }

    fn dropped(&self, range: (&str, &str), path: &str, missing: &[&str], merge: &str) -> LandedFinding {
        self.by(self.finding(range, path, missing), LandedStatus::Missing, merge, "Merge {} brought this work in but left this part out.")
    }

    /// What the first look found, with the newest stretch first.
    fn facts(&self, stretches: Vec<Stretch>, target: &str, findings: Vec<LandedFinding>) -> FolderFacts {
        let gone = || findings.iter().filter(|finding| finding.is_gone());
        let state = if gone().count() > 0 {
            ArrivalState::Lost
        } else if findings.iter().any(|finding| finding.status == LandedStatus::Unclear) {
            ArrivalState::Unclear
        } else {
            ArrivalState::Arrived
        };
        let changed = findings.iter().filter(|finding| finding.status == LandedStatus::ChangedLater && finding.kind != ChangeKind::DeletedLines);
        let arrival = Arrival {
            state,
            lines: 10,
            missing: gone().map(|finding| finding.count.max(1)).sum(),
            changed: changed.map(|finding| finding.count).sum(),
            lost_in: gone().next().and_then(|finding| finding.later_commit.clone()),
            findings: findings.into_iter().enumerate().map(|(index, finding)| LandedFinding { id: format!("{index}:work:{}", finding.path), ..finding }).collect(),
            ..Default::default()
        };
        FolderFacts {
            root: self.folder.path().to_string_lossy().into_owned(),
            branch: Some("work".into()),
            target: Some("main".into()),
            target_tip: Some(self.oid(target).into()),
            stretches,
            arrival,
            ..Default::default()
        }
    }

    /// Looks again, and gives the state with all numbers and what was found, with the names of commits.
    fn look(&self, facts: &mut FolderFacts) -> (String, Vec<String>) {
        self.look_at(facts, None)
    }

    fn look_at(&self, facts: &mut FolderFacts, paths: Option<&[&str]>) -> (String, Vec<String>) {
        let paths: Option<BTreeSet<String>> = paths.map(|paths| paths.iter().map(|path| path.to_string()).collect());
        reconcile_arrival(facts, paths.as_ref(), soon()).unwrap();
        self.told(&facts.arrival)
    }

    fn told(&self, arrival: &Arrival) -> (String, Vec<String>) {
        let names: BTreeMap<&str, &str> = self.oids.iter().map(|(name, oid)| (oid.as_str(), name.as_str())).collect();
        let name = |commit: &Option<LandedCommit>| commit.as_ref().map_or("", |commit| names[commit.oid.as_str()]);
        let findings = arrival.findings.iter().map(|finding| {
            let lines: Vec<&str> = finding.lines.iter().filter(|line| line.is_missing).map(|line| line.text.trim()).collect();
            let reason = self.oids.iter().fold(finding.reason.clone(), |reason, (name, oid)| reason.replace(short(oid), name));
            let back = if finding.is_taken_back { " back" } else { "" };
            format!("{} {:?} {:?}{back} {} [{}] {}: {reason}", finding.path, finding.kind, finding.status, finding.count, lines.join("|"), name(&finding.later_commit))
        });
        let cut = if arrival.is_complete { "" } else { ", cut" };
        (format!("{} {} {} by {}{cut}", arrival.state.word(), arrival.missing, arrival.changed, name(&arrival.lost_in)), findings.collect())
    }
}
