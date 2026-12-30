//! Commits that no branch holds any more.

use super::canonical::is_distinctive;
use super::decision::telling_lines;
use super::reader::{or_nothing, Found, Reader};
use super::run::LandedRun;
use super::segment::{Commit, DropEvidence, Relation, Segment};
use super::source::{Source, SourceKind};
use super::survey::{Survey, Work, MOST_COMMITS, SINCE};
use super::title::Agent;
use crate::git::diff::{DiffFile, LineKind};
use crate::task;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};
use std::path::PathBuf;
use std::sync::Arc;

const MOST: usize = 128 * 1024 * 1024;

#[derive(Default)]
pub struct Former {
    /// Newest first, with their changes.
    pub all: Vec<Commit>,
    /// What happened after a commit according to the reflogs, and on which branch.
    events: HashMap<String, (String, String)>,
}

type Lines = BTreeMap<String, HashSet<Vec<u8>>>;

/// Lines that a commit added before it was rebased but not after.
struct Loss {
    commit: Commit,
    lines: Lines,
    /// Nothing came in their place.
    is_pure: bool,
}

fn loss_while_rebasing(commit: &Commit, successors: &[&Commit]) -> Option<Loss> {
    let added = |files: &mut dyn Iterator<Item = &DiffFile>| -> HashSet<Vec<u8>> {
        files.flat_map(|file| telling_lines(LineKind::Addition, &file.hunks)).map(|(_, key)| key).filter(|key| is_distinctive(key)).collect()
    };
    let after = added(&mut successors.iter().flat_map(|commit| &commit.files));
    let mut lines = Lines::new();
    for file in &commit.files {
        let gone: HashSet<Vec<u8>> = added(&mut std::iter::once(file)).difference(&after).cloned().collect();
        if !gone.is_empty() {
            lines.insert(file.path.clone(), gone);
        }
    }
    let is_pure = after.is_subset(&added(&mut commit.files.iter()));
    Some(Loss { commit: commit.clone(), lines, is_pure }).filter(|loss| !loss.lines.is_empty())
}

impl Survey {
    pub fn former_commits(&mut self) -> Found<Former> {
        let own = ["--exclude=refs/deckel/*", "--exclude=refs/oovra/*", "--exclude=refs/hypergravity/*"];
        let mut held: Vec<String> = ["--not"].iter().chain(&own).chain(&["--exclude=refs/stash", "--all"]).map(|word| word.to_string()).collect();
        held.push(self.target.commit.oid.clone());
        held.extend(self.folders.iter().filter(|folder| folder.worktree.branch.is_none()).filter_map(|folder| folder.worktree.head.clone()));
        let list = |start: &[&str]| -> Vec<String> {
            start.iter().chain(&["--no-merges", SINCE, "--max-count=5000"]).map(|word| word.to_string()).chain(held.iter().cloned()).collect()
        };
        let (in_reflog, is_readable) = or_nothing(self.git.lines(&list(&["rev-list", "--reflog"])))?;
        self.is_complete &= is_readable;
        let in_reflog: BTreeSet<String> = in_reflog.into_iter().collect();
        // Removing a worktree and its branch deletes the reflogs too. The commits are still in the object store for some weeks.
        let (loose, _) = or_nothing(self.git.lines(&["cat-file", "--batch-all-objects", "--unordered", "--batch-check=%(objecttype) %(objectname)"]).and_then(|objects| {
            let commits: Vec<String> = objects.iter().filter_map(|line| line.strip_prefix("commit ")).map(str::to_string).collect();
            self.git.lines_for(&list(&["rev-list", "--stdin"]), &commits)
        }))?;
        let stashes: HashSet<String> = self.stash_commits()?.into_iter().collect();
        let names: BTreeSet<&String> = in_reflog.iter().chain(&loose).filter(|name| !stashes.contains(*name)).collect();
        let mut former = Former::default();
        if names.is_empty() {
            return Ok(former);
        }
        let names: Vec<String> = names.into_iter().cloned().collect();
        let mut newest = self.git.lines_for(&["rev-list", "--stdin", "--no-walk=sorted"], &names)?;
        if newest.len() > MOST_COMMITS {
            newest.truncate(MOST_COMMITS);
            self.is_complete = false;
        }
        // Tools keep snapshots as loose commits, usually under a name of their own.
        let authors = self.git.lines(&["log", "--format=%ae", "--branches", "--remotes", &self.target.commit.oid, "--max-count=20000", "--"])?;
        let authors: HashSet<String> = authors.into_iter().collect();
        const INTERNAL: [&str; 6] = ["index on ", "untracked files on ", "WIP on ", "Deckel checkpoint", "Hypergravity: ", "codex snapshot"];
        let range: Vec<&str> = std::iter::once("--no-walk=sorted").chain(newest.iter().map(String::as_str)).collect();
        let found = self.git.history(&range, &["-U0"], None, MOST)?.into_iter().filter(|commit| {
            !INTERNAL.iter().any(|start| commit.subject.starts_with(start)) && (in_reflog.contains(&commit.oid) || authors.contains(&commit.author_email))
        });
        former.all = found.map(Arc::new).collect();
        if !former.all.is_empty() {
            former.events = self.events()?;
        }
        Ok(former)
    }

    /// What came after each commit in the reflogs. Branch logs say more than HEAD logs, so they come first.
    fn events(&self) -> Found<HashMap<String, (String, String)>> {
        let refs = self.git.lines(&["for-each-ref", "--format=%(refname)", "refs/heads"])?;
        let branches = refs.into_iter().map(|name| (name.strip_prefix("refs/heads/").unwrap_or(&name).to_string(), name, self.git.folder.clone()));
        let heads = self.folders.iter().map(|folder| (folder.worktree.shown_branch(), "HEAD".to_string(), PathBuf::from(&folder.worktree.root)));
        let logs: Vec<(String, String, PathBuf)> = branches.chain(heads).collect();
        let told = task::side_by_side(&logs, 4, |(_, reference, folder)| {
            Reader { folder: folder.clone(), ..self.git.clone() }.run(&["log", "-g", "--format=%H%x00%gs", reference, "--"])
        });
        let mut events: HashMap<String, (String, String)> = HashMap::new();
        for ((name, ..), output) in logs.iter().zip(told) {
            let output = output?;
            let text = if output.succeeded() { output.text() } else { String::new() };
            let mut next: Option<&str> = None;
            for (oid, event) in text.split('\n').filter_map(|line| line.split_once('\0')) {
                if let Some(next) = next.filter(|_| !events.contains_key(oid)) {
                    // After a checkout the old branch is the one that is named in the event.
                    let left = next.strip_prefix("checkout: moving from ").and_then(|rest| rest.split_once(" to")).map(|(left, _)| left).filter(|left| !left.contains(' '));
                    events.insert(oid.to_string(), (left.unwrap_or(name).to_string(), next.to_string()));
                }
                next = Some(event);
            }
        }
        Ok(events)
    }

    pub fn add_dropped_commits(&mut self, former: &Former, run: &LandedRun) -> Found<()> {
        if former.all.is_empty() {
            return Ok(());
        }
        // A rebased or amended commit lives on under a new name.
        let mut successors: HashMap<String, Vec<String>> = HashMap::new();
        for line in self.git.lines(&[
            "log", "--no-merges", "--format=%H%x00%ae%x00%at%x00%s", "--branches", "--remotes", "--tags", &self.target.commit.oid, SINCE, "--max-count=20000", "--",
        ])? {
            if let Some((oid, identity)) = line.split_once('\0') {
                successors.entry(identity.to_string()).or_default().push(oid.to_string());
            }
        }
        let mut same_moment: HashMap<String, Vec<String>> = HashMap::new();
        for (identity, commits) in &successors {
            let moment = identity.splitn(3, '\0').take(2).collect::<Vec<_>>().join("\0");
            same_moment.entry(moment).or_default().extend(commits.iter().cloned());
        }
        let relatives = |commit: &Commit| successors.get(&commit.identity()).or_else(|| same_moment.get(&commit.moment()));
        let needed: BTreeSet<&str> = former.all.iter().filter_map(relatives).flatten().map(String::as_str).collect();
        let needed: Vec<&str> = needed.into_iter().collect();
        let mut kept: HashMap<String, Commit> = HashMap::new();
        for names in needed.chunks(MOST_COMMITS) {
            let range: Vec<&str> = std::iter::once("--no-walk").chain(names.iter().copied()).collect();
            kept.extend(self.git.history(&range, &["-U0"], None, MOST)?.into_iter().map(|commit| (commit.oid.clone(), Arc::new(commit))));
        }
        let known = |names: Option<&Vec<String>>| -> Vec<&Commit> { names.into_iter().flatten().filter_map(|oid| kept.get(oid)).collect() };

        let mut open: HashMap<&str, &Commit> = HashMap::new();
        let mut shrunk: Vec<Loss> = Vec::new();
        for (index, commit) in former.all.iter().enumerate() {
            let same = known(successors.get(&commit.identity()));
            if !same.is_empty() {
                // Same parent means that it was amended, not rebased.
                if same.iter().any(|other| other.parents == commit.parents) {
                    continue;
                }
                let Some(mut loss) = loss_while_rebasing(commit, &same) else { continue };
                self.keep_what_survived(&mut loss, &former.all, run)?;
                if !loss.lines.is_empty() {
                    shrunk.push(loss);
                }
                continue;
            }
            // Amending changes the text and maybe the message, but not the moment.
            let mut others = known(same_moment.get(&commit.moment())).into_iter().chain(former.all[..index].iter().filter(|other| other.moment() == commit.moment()));
            if others.any(|other| other.files.iter().any(|file| commit.files.iter().any(|own| own.path == file.path))) {
                continue;
            }
            if former.events.get(&commit.oid).is_some_and(|(_, event)| event.starts_with("commit (amend)")) {
                continue;
            }
            open.insert(&commit.oid, commit);
        }

        let mut works: Vec<Work> = Vec::new();
        // Commits that follow each other count as one piece of work, so that earlier drafts do not matter.
        let mut visited: HashSet<&str> = HashSet::new();
        for tip in &former.all {
            if !open.contains_key(tip.oid.as_str()) || !visited.insert(&tip.oid) {
                continue;
            }
            let mut first = tip;
            while let Some(earlier) = first.parents.first().and_then(|parent| open.get(parent.as_str())).filter(|earlier| visited.insert(&earlier.oid)) {
                first = earlier;
            }
            let (branch, event) = former.events.get(&tip.oid).map_or(("deleted branch", ""), |(branch, event)| (branch, event));
            let count = if first.oid == tip.oid { format!("commit {}", tip.title()) } else { format!("the commits up to {}", tip.title()) };
            let (event, evidence) = if event.starts_with("rebase") {
                (format!("A rebase of {branch} dropped {count}."), DropEvidence::Rebase)
            } else if event.starts_with("reset") {
                (format!("A reset removed {count} from {branch}, on purpose or not."), DropEvidence::Reset)
            } else if former.all.iter().any(|commit| commit.parents.first() == Some(&tip.oid) && successors.contains_key(&commit.identity())) {
                // The commit after this one may still be there, which is what an interactive rebase leaves behind.
                (format!("A rebase dropped {count}."), DropEvidence::Rebase)
            } else {
                (format!("No branch holds {count} any more."), DropEvidence::Gone)
            };
            let base = first.parents.first().cloned();
            let segment = Segment {
                tip: tip.oid.clone(),
                relation: Relation::Dropped { event, evidence },
                fork: self.fork_of(&tip.oid)?,
                commits: Some(base.as_ref().map_or_else(|| tip.oid.clone(), |base| format!("{base}..{}", tip.oid))),
                is_guess: self.is_shallow && base.is_none(),
                base,
                ..Segment::default()
            };
            self.add_dropped(&mut works, branch, segment);
        }
        for Loss { commit, lines, is_pure } in shrunk {
            let title = commit.title();
            let (event, evidence) = if is_pure {
                (format!("Commit {title} lost these lines when it was rebased."), DropEvidence::Rebase)
            } else {
                (format!("Commit {title} has different text here since it was rebased or amended."), DropEvidence::Reset)
            };
            let segment = Segment {
                base: commit.parents.first().cloned(),
                tip: commit.oid.clone(),
                relation: Relation::Dropped { event, evidence },
                fork: self.fork_of(&commit.oid)?,
                commits: Some(format!("{}^!", commit.oid)),
                paths: Some(lines.keys().cloned().collect()),
                only_lines: Some(lines),
                ..Segment::default()
            };
            self.add_dropped(&mut works, former.events.get(&commit.oid).map_or("rebased branch", |(branch, _)| branch), segment);
        }
        self.works.extend(works);
        Ok(())
    }

    /// Only what was still there at the end of the old branch counts.
    fn keep_what_survived(&self, loss: &mut Loss, all: &[Commit], run: &LandedRun) -> Found<()> {
        let mut end = &loss.commit;
        while let Some(child) = all.iter().find(|commit| commit.parents.first() == Some(&end.oid)) {
            end = child;
        }
        if end.oid == loss.commit.oid {
            return Ok(());
        }
        for (path, lines) in &mut loss.lines {
            let text = run.file(path, &end.oid)?;
            lines.retain(|key| text.as_ref().is_some_and(|text| text.count_wrapped(key) > 0));
        }
        loss.lines.retain(|_, lines| !lines.is_empty());
        Ok(())
    }

    fn add_dropped(&self, works: &mut Vec<Work>, branch: &str, segment: Segment) {
        let id = format!("dropped:{branch}");
        if let Some(work) = works.iter_mut().find(|work| work.source.id == id) {
            return work.segments.push(segment);
        }
        let mut source = Source::new(id, branch, SourceKind::DroppedCommits, Some(&segment.tip));
        if let Some(folder) = self.folders.iter().find(|folder| folder.worktree.shown_branch() == branch) {
            (source.agent, source.folder) = (Agent::in_folder(folder.worktree.folder()), Some(folder.worktree.root.clone()));
        }
        works.push(Work { source, segments: vec![segment] });
    }
}
