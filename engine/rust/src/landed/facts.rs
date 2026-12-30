//! One folder: what was changed in it, and how that stands against the branch where it should end up.

use super::changed_files::{chain_of, changed_files, joined, Chains};
use super::model::{Arrival, ArrivalState, ChangedFile, FolderFacts, Stretch, WorkRange};
use super::reader::{empty_tree, Found, Reader};
use super::segment::{Relation, Segment};
use super::source::{Source, SourceKind};
use super::stretches::{is_ancestor, moments, with_held, Asked};
use super::survey::{Objects, Survey};
use super::target::{self, Target};
use crate::checkpoints::snapshot::current_tree;
use crate::error::{Error, Result};
use crate::git::clash::conflict_paths;
use crate::git::worktrees::ListedWorktree;
use crate::git::{names, FileHeaps, FolderReading};
use crate::task;
use std::collections::{BTreeSet, HashSet};
use std::path::Path;
use std::sync::Arc;

const AUTHOR: [(&str, &str); 4] = [
    ("GIT_AUTHOR_NAME", "Deckel"),
    ("GIT_AUTHOR_EMAIL", "deckel@oovra.local"),
    ("GIT_COMMITTER_NAME", "Deckel"),
    ("GIT_COMMITTER_EMAIL", "deckel@oovra.local"),
];

/// Reads one folder and nothing else of its repository, so it is quick enough to be asked after every change. With
/// `is_thorough` it also reads commits that no branch holds any more. They explain some losses better.
pub fn facts(folder: &FolderReading, wanted: Option<&str>, range: &WorkRange, is_thorough: bool, seconds: f64) -> Result<FolderFacts> {
    let objects = Objects::new(&folder.worktree.common_dir)?;
    let mut git = objects.reader(folder.worktree.folder(), seconds);
    git.vars.extend(AUTHOR.map(|(name, value)| (name.to_string(), value.to_string())));
    let look = Look { folder, wanted, range, is_thorough, git: &git, objects: &objects.place };
    look.facts().map_err(|stop| stop.told(seconds, "This repository is too large to compare."))
}

struct Look<'a> {
    folder: &'a FolderReading,
    wanted: Option<&'a str>,
    range: &'a WorkRange,
    is_thorough: bool,
    git: &'a Reader,
    objects: &'a Path,
}

/// The state of the folder that is compared.
struct Content {
    /// The commit, with a merge under way as one of its own. Empty before the first one.
    point: String,
    tree: String,
    has_open_files: bool,
    is_merging: bool,
}

/// What the commits alone say, whatever is in the files.
struct Past {
    target: Target,
    /// The commit that all of this starts from.
    point: String,
    fork: Option<String>,
    behind: usize,
    ahead: usize,
    is_contained: bool,
    /// As it was asked for, with a start that was found.
    range: WorkRange,
    stretches: Vec<Stretch>,
    survey: Option<Survey>,
}

fn count(told: Option<String>) -> usize {
    told.and_then(|told| told.parse().ok()).unwrap_or(0)
}

/// Work that has nothing to arrive in yet.
fn set_all_open(facts: &mut FolderFacts) {
    let state = if facts.files.is_empty() { ArrivalState::Nothing } else { ArrivalState::Open };
    facts.arrival = Arrival { state, lines: added_lines(&facts.files), ..Arrival::default() };
}

fn added_lines(files: &[ChangedFile]) -> usize {
    files.iter().filter_map(|file| file.added).sum()
}

impl Look<'_> {
    fn facts(&self) -> Found<FolderFacts> {
        let (worktree, range, git) = (&self.folder.worktree, self.range, self.git);
        let head = self.point()?;
        let open_paths: BTreeSet<String> = match &range.paths {
            Some(paths) => paths.intersection(&self.folder.open_paths).cloned().collect(),
            None => self.folder.open_paths.clone(),
        };
        let has_open_files = range.tip.is_none() && !open_paths.is_empty();
        // Reading the files and asking about the commits take equally long, and neither needs the other.
        let about = || match &head {
            Some(head) => task::both(|| self.server(head), || self.past(head, has_open_files)),
            None => (Ok((None, 0)), Ok(None)),
        };
        let (content, (server, past)) = task::both(|| self.content(head.as_deref(), has_open_files), about);
        let (all, content) = content?;
        let mut facts = FolderFacts {
            root: worktree.root.clone(),
            branch: worktree.branch.clone(),
            tip: worktree.head.clone(),
            tree: all,
            heaps: if range.tip.is_none() && range.paths.is_none() { self.folder.heaps.clone() } else { FileHeaps::default() },
            ..FolderFacts::default()
        };
        let Some(head) = head else {
            facts.files = changed_files(git, empty_tree(&content.tree), &content.tree, &open_paths, false)?;
            facts.files.retain(|file| range.includes(file));
            set_all_open(&mut facts);
            return Ok(facts);
        };
        (facts.remote, facts.unpushed) = server?;
        match past? {
            Some(past) => self.compare(&mut facts, &head, &content, &open_paths, past)?,
            None => {
                facts.files = changed_files(git, &head, &content.tree, &open_paths, false)?;
                facts.files.retain(|file| range.includes(file));
                facts.base = Some(head);
                set_all_open(&mut facts);
            }
        }
        Ok(facts)
    }

    /// The mark of all that is in the folder, also when somebody else has open files there, and the content that is compared.
    fn content(&self, head: Option<&str>, has_open_files: bool) -> Found<(String, Content)> {
        let committed = || match head.filter(|_| !has_open_files) {
            Some(head) => Ok(Some(self.git.lines(&["rev-parse", "--verify", &format!("{head}^{{tree}}")])?.into_iter().next().unwrap_or_default())),
            None => Ok(None),
        };
        let is_as_committed = head.is_some() && (self.range.tip.is_some() || self.folder.open_paths.is_empty());
        let current = || if is_as_committed { Ok(None) } else { current_tree(&self.folder.worktree, Some(self.objects), true).map(Some) };
        let (committed, current): (Found<_>, Result<_>) = task::both(committed, current);
        let (committed, current) = (committed?, current?);
        let all = current.or_else(|| committed.clone()).unwrap_or_default();
        let tree = committed.unwrap_or_else(|| all.clone());
        let is_merging = self.is_merging();
        let point = match head {
            // A merge under way counts as made. Otherwise all that it brings in would look like work of this folder.
            Some(head) if is_merging => self.merge_under_way(&tree, head)?,
            head => head.unwrap_or_default().to_string(),
        };
        Ok((all, Content { point, tree, has_open_files: has_open_files && !is_merging, is_merging }))
    }

    fn is_merging(&self) -> bool {
        self.range.tip.is_none() && !self.folder.merging.is_empty()
    }

    fn merge_under_way(&self, tree: &str, head: &str) -> Found<String> {
        self.commit(tree, std::iter::once(head).chain(self.folder.merging.iter().map(String::as_str)), "merge under way")
    }

    fn point(&self) -> Found<Option<String>> {
        let Some(tip) = &self.range.tip else { return Ok(self.folder.worktree.head.clone()) };
        let oid = if tip.is_empty() || tip.starts_with('-') { None } else { self.git.object(&format!("{tip}^{{commit}}"))? };
        let unknown = || Error::InvalidPath(format!("{tip} is not a commit of {}", self.folder.worktree.name));
        Ok(Some(oid.ok_or_else(unknown)?))
    }

    fn commit<'a>(&self, tree: &str, parents: impl Iterator<Item = &'a str>, message: &str) -> Found<String> {
        let parents = parents.flat_map(|parent| ["-p", parent]);
        let args: Vec<&str> = ["commit-tree", tree].into_iter().chain(parents).chain(["-m", message]).collect();
        Ok(self.git.lines(&args)?.into_iter().next().unwrap_or_default())
    }

    fn listed(&self) -> Vec<ListedWorktree> {
        vec![ListedWorktree { worktree: self.folder.worktree.clone(), is_dirty: false }]
    }

    fn target(&self) -> Found<Option<Target>> {
        let folders = self.listed();
        let mut target = target::resolve(self.git, &folders, self.wanted);
        // The branch it was meant for can be gone meanwhile.
        if target.is_err() && self.wanted.is_some() {
            target = target::resolve(self.git, &folders, None);
        }
        self.git.check_time()?;
        Ok(target.ok())
    }

    /// Name of a server, and the commits that none of its branches has.
    fn server(&self, point: &str) -> Found<(Option<String>, usize)> {
        let names = self.git.lines(&["remote"])?;
        let Some(first) = names.first() else { return Ok((None, 0)) };
        let mut args = vec!["rev-list", "--count", point, "--not", "--remotes"];
        // In a shared folder only the commits since the work started count, and only those with its files.
        args.extend(self.range.start.as_deref().filter(|start| self.range.paths.is_some() && !start.is_empty()));
        let unpushed = count(self.git.line_about(&args, &self.range.path_list())?);
        let name = if names.iter().any(|name| name == "origin") { "origin" } else { first };
        Ok((Some(name.to_string()), unpushed))
    }

    /// How the commits of the folder stand against the target. Nothing without a target.
    fn past(&self, head: &str, has_open_files: bool) -> Found<Option<Past>> {
        let git = self.git;
        let is_merging = self.is_merging();
        // Where a merge under way comes from is known before its files are read.
        let point = || if is_merging { self.merge_under_way(&format!("{head}^{{tree}}"), head) } else { Ok(head.to_string()) };
        let (target, point) = task::both(|| self.target(), point);
        let (Some(target), point) = (target?, point?) else { return Ok(None) };
        let (target_name, target_tip) = (&target.name, &target.commit.oid);
        let both = format!("{target_tip}...{point}");
        let count_sides = || git.line(&["rev-list", "--left-right", "--count", &both, "--"]);
        let sides = || task::both(count_sides, || git.line(&["merge-base", &point, target_tip]));
        // Whoever merges has almost always taken in something newer than the start, and then the rest is needed as well.
        let rest = || (is_merging && self.range.start.is_some()).then(|| task::both(|| moments(git, self.range), || self.survey(&target).map(Some)));
        let ((sides, fork), rest) = task::both(sides, rest);
        let (sides, fork) = (sides?.unwrap_or_default(), fork?);
        let (behind, ahead) = sides.split_once('\t').map_or((0, 0), |(behind, ahead)| (behind.parse().unwrap_or(0), ahead.parse::<usize>().unwrap_or(0)));

        // Where the work starts. When all of it is in the target already, only a merge or the one who asks knows.
        let is_contained = fork.as_ref() == Some(&point);
        let is_inside = is_contained && (!has_open_files || is_merging);
        let mut range = self.range.clone();
        if is_contained && range.start.is_none() {
            range.start = self.creation(&point, target_name)?;
        }
        let is_since = |start: &Option<String>| start.is_some() && *start != fork;
        let branch = self.folder.worktree.branch.as_deref();
        let has_taken_in = fork.is_some() && is_since(&range.start) && (is_merging || branch != Some(target_name));
        // Most of the time a folder has nothing in the target yet, and then this does not have to be looked for. A turn
        // starting at an already merged tip has no earlier work to count.
        let has_landed = (is_inside && range.start.as_ref() != Some(&point)) || (is_since(&range.start) && (is_contained || fork.is_some()));
        let has_moments = has_landed || has_taken_in;
        let (moments, survey) = rest.unwrap_or_else(|| {
            task::both(
                || if has_moments { moments(git, &range) } else { Ok(Vec::new()) },
                || if has_landed { self.survey(&target).map(Some) } else { Ok(None) },
            )
        });
        let moments = if has_moments { moments? } else { Vec::new() };
        let mut survey = if has_landed { survey? } else { survey.ok().flatten() };

        let newest = (!is_contained).then(|| Stretch { is_contained: false, ..Stretch::new(fork.clone(), point.clone()) });
        let asked = Asked { point: &point, range: &range, branch, moments: &moments };
        let mut older = || match survey.as_mut().filter(|_| has_landed) {
            Some(survey) => survey.landed_stretches(if is_contained { None } else { fork.as_deref() }, &asked),
            None => Ok(Vec::new()),
        };
        let stretches = match range.start.as_deref().filter(|_| has_taken_in) {
            Some(start) => with_held(git, newest, older, start, &moments, target_tip)?,
            None => newest.into_iter().chain(older()?).collect(),
        };
        Ok(Some(Past { target, point, fork, behind, ahead: ahead.saturating_sub(is_merging.into()), is_contained, range, stretches, survey }))
    }

    fn compare(&self, facts: &mut FolderFacts, head: &str, content: &Content, open_paths: &BTreeSet<String>, past: Past) -> Found<()> {
        let git = self.git;
        let point = content.point.as_str();
        let Past { target, fork, is_contained, range, mut stretches, survey, .. } = past;
        for stretch in stretches.iter_mut().filter(|stretch| stretch.tip == past.point) {
            stretch.tip = point.to_string();
        }
        let target_tip = target.commit.oid.clone();
        (facts.target, facts.target_tip) = (Some(target.name.clone()), Some(target_tip.clone()));
        (facts.behind, facts.ahead) = (past.behind, past.ahead);
        let is_inside = is_contained && !content.has_open_files;
        let empty_tree = empty_tree(&target_tip);
        facts.base = stretches.first().map_or(fork.clone(), |first| first.base.clone());
        facts.end = stretches.first().map(|first| if first.tip == point { head.to_string() } else { first.tip.clone() });
        (facts.stretches, facts.is_merging) = (stretches, content.is_merging);
        let stretches = facts.stretches.clone();

        // The newest commit of the target can be a merge of somebody else.
        let is_newest = stretches.first().is_none_or(|first| first.tip == point);
        let from = if is_newest { facts.base.as_deref().unwrap_or(empty_tree) } else { point };
        let none = BTreeSet::new();
        let open_paths = if content.has_open_files || content.is_merging { open_paths } else { &none };
        let before = &stretches[usize::from(is_newest).min(stretches.len())..];
        let files_before = |stretch: &Stretch| changed_files(git, stretch.base.as_deref().unwrap_or(empty_tree), &format!("{}^{{tree}}", stretch.tip), &none, false);
        let files = || task::both(|| changed_files(git, from, &content.tree, open_paths, content.is_merging), || task::side_by_side(before, 4, files_before));
        // The clash and the changes of the target are only needed when there are files, and that is so nearly always.
        let clash = || self.clash(content, &target_tip, is_inside || facts.behind == 0);
        let theirs = || match fork.as_deref().filter(|_| facts.behind > 0 && (content.has_open_files || !is_contained)) {
            Some(fork) => Ok(names(&git.data(&["diff-tree", "-r", "--name-only", "--no-renames", "-z", fork, &target_tip])?).collect()),
            None => Ok(HashSet::new()),
        };
        let numbers = || task::both(|| self.count_commits(&stretches, &range), theirs);
        let ((files, older_files), (clash, (commits, theirs))) = task::both(files, || task::both(clash, numbers));
        let theirs: Found<HashSet<String>> = theirs;
        (facts.files, facts.commits) = (files?, commits?);
        // The target can have all that is here. Then only what came before says anything.
        let newest_paths: HashSet<String> = facts.files.iter().map(|file| file.path.clone()).collect();
        let mut known = newest_paths.clone();
        let mut chains: Chains = facts.files.iter().map(|file| (file.path.clone(), chain_of(file))).collect();
        for (stretch, older) in before.iter().zip(older_files) {
            let older = older?;
            if stretch.held_by.is_none() {
                known.extend(older.iter().map(|file| file.path.clone()));
            }
            facts.files = joined(std::mem::take(&mut facts.files), older, stretch.held_by.is_some(), &mut known, &mut chains);
        }
        if let Some(first) = stretches.last().filter(|stretch| !stretch.goes_on) {
            facts.base = first.base.clone();
        }
        facts.files.retain(|file| range.includes(file));
        let is_new = |file: &ChangedFile| chains.get(&file.path).unwrap_or(&chain_of(file)).iter().any(|path| newest_paths.contains(path));
        let is_open = if is_contained { content.has_open_files } else { facts.files.iter().any(is_new) };
        facts.arrival.lines = added_lines(&facts.files);
        if facts.files.is_empty() {
            facts.clash = Some(Vec::new());
            return Ok(());
        }

        facts.clash = clash?;
        // Nothing of it can be there while the target has not changed any of these files.
        let (is_untouched, also_changed) = if is_open { self.untouched(facts, fork.as_deref(), &target_tip, &theirs?)? } else { (false, Vec::new()) };
        facts.also_changed = also_changed;
        if is_untouched {
            facts.arrival.state = ArrivalState::Open;
            return Ok(());
        }
        let (survey, segments) = task::both(|| survey.map_or_else(|| self.survey(&target), Ok), || self.segments(&stretches, point, is_contained));
        let (mut survey, mut segments) = (survey?, segments?);
        if content.has_open_files {
            segments.push(Segment { base: Some(point.to_string()), tip: content.tree.clone(), relation: Relation::Uncommitted, fork, ..Segment::default() });
        }
        if range.paths.is_some() {
            let chain = |file: &ChangedFile| chains.get(&file.path).cloned().unwrap_or_default().into_iter().chain(chain_of(file));
            let paths: BTreeSet<String> = facts.files.iter().flat_map(chain).collect();
            segments.iter_mut().for_each(|segment| segment.paths = Some(paths.clone()));
        }
        let source = Source::new("work".into(), &self.folder.worktree.shown_branch(), SourceKind::Branch, Some(point));
        let compared = survey.arrival(&segments, &source, facts.arrival.lines, self.is_thorough)?;
        facts.arrival = compared.arrival;
        for file in &mut facts.files {
            if let Some(count) = compared.uncounted.get(&file.path) {
                file.added = file.added.map(|added| added.saturating_sub(count.added));
                file.removed = file.removed.map(|removed| removed.saturating_sub(count.removed));
            }
        }
        if facts.arrival.is_complete {
            facts.files.retain(|file| known.contains(&file.path) || compared.held.contains(&file.path));
        }
        if facts.files.is_empty() {
            // The work gave up all of its own for what the target has.
            facts.arrival = Arrival::default();
        } else if let Some(first) = stretches.first().filter(|first| facts.arrival.state != ArrivalState::Open && first.is_contained) {
            facts.arrival.arrived_with = match &first.merge {
                Some(merge) => Some(merge.summary()),
                None => git.commit(&first.tip)?.map(|commit| commit.summary()),
            };
        }
        Ok(())
    }

    fn survey(&self, target: &Target) -> Found<Survey> {
        let mut survey = Survey::new(self.git.clone(), self.listed(), target.clone());
        survey.read_target()?;
        Ok(survey)
    }

    fn count_commits(&self, stretches: &[Stretch], range: &WorkRange) -> Found<usize> {
        let counted: Vec<&Stretch> = stretches.iter().filter(|stretch| !stretch.is_empty() && !stretch.is_within).collect();
        let counts = task::side_by_side(&counted, 4, |stretch| {
            let since = stretch.base.as_ref().map(|base| format!("^{base}"));
            let args: Vec<&str> = ["rev-list", "--count", "--no-merges", &stretch.tip].into_iter().chain(since.as_deref()).collect();
            self.git.line_about(&args, &range.path_list()).map(count)
        });
        counts.into_iter().sum()
    }

    /// Where the branch of a copy was made. A fast-forward has no merge to name the work in a copy. Only an actual creation
    /// entry can be trusted, since the oldest remaining entry can be much newer.
    fn creation(&self, point: &str, target: &str) -> Found<Option<String>> {
        let worktree = &self.folder.worktree;
        let branch = worktree.branch.as_ref().filter(|branch| self.is_thorough && self.range.tip.is_none() && !worktree.is_main && *branch != target);
        let Some(branch) = branch else { return Ok(None) };
        let log = self.git.run(&["log", "-g", "--max-count=1000", "--format=%H %gs", &format!("refs/heads/{branch}"), "--"])?.text();
        let first = log.split('\n').rfind(|line| !line.is_empty()).and_then(|line| line.split_once(' '));
        match first {
            Some((origin, event)) if event.starts_with("branch: Created from ") && origin != point && is_ancestor(self.git, origin, point)? => {
                Ok(Some(origin.to_string()))
            }
            _ => Ok(None),
        }
    }

    /// Files that Git could not join with the target. Nothing when it could not be tried.
    fn clash(&self, content: &Content, target_tip: &str, is_easy: bool) -> Found<Option<Vec<String>>> {
        let is_asked = |path: &String| self.range.paths.as_ref().is_none_or(|paths| paths.contains(path));
        let mut clash = Some(Vec::new());
        if !is_easy {
            let commit = if content.has_open_files { self.commit(&content.tree, std::iter::once(content.point.as_str()), "open files")? } else { content.point.clone() };
            let args = ["merge-tree", "--write-tree", "--name-only", "-z", "--messages", "--allow-unrelated-histories", target_tip, &commit];
            let attempt = self.git.run(&args)?;
            clash = match attempt.code {
                0 => Some(Vec::new()),
                1 => Some(conflict_paths(&attempt.stdout).into_iter().filter(is_asked).collect()),
                _ => None,
            };
        }
        if content.is_merging && !self.folder.unmerged.is_empty() {
            let all: BTreeSet<String> = clash.into_iter().flatten().chain(self.folder.unmerged.iter().filter(|path| is_asked(path)).cloned()).collect();
            clash = Some(all.into_iter().collect());
        }
        Ok(clash)
    }

    /// Whether the target has not changed any of the files since the work left it, and the ones that it changed.
    fn untouched(&self, facts: &FolderFacts, fork: Option<&str>, target_tip: &str, theirs: &HashSet<String>) -> Found<(bool, Vec<String>)> {
        let Some(fork) = fork.filter(|_| facts.behind > 0) else { return Ok((facts.behind == 0, Vec::new())) };
        let ours: Vec<&str> = facts.files.iter().flat_map(|file| std::iter::once(&file.path).chain(&file.old_path)).map(String::as_str).collect();
        let both: BTreeSet<&str> = ours.iter().copied().filter(|path| theirs.contains(*path)).collect();
        let also_changed: Vec<String> = both.into_iter().map(str::to_string).collect();
        // The files can also be as before because the work was there and somebody took it back.
        let is_untouched = also_changed.is_empty() && {
            let args = ["rev-list", "--first-parent", "--max-count=1", &format!("{fork}..{target_tip}")];
            self.git.line_about(&args, &ours[..ours.len().min(2000)])?.is_none()
        };
        Ok((is_untouched, also_changed))
    }

    fn segments(&self, stretches: &[Stretch], point: &str, is_contained: bool) -> Found<Vec<Segment>> {
        let mut segments = Vec::new();
        let mut later: HashSet<String> = HashSet::new();
        for (index, stretch) in stretches.iter().enumerate().filter(|(_, stretch)| !stretch.is_empty()) {
            let mut segment = Segment {
                base: stretch.base.clone(),
                tip: stretch.tip.clone(),
                relation: stretch.merge.clone().map_or(Relation::Branch, |merge| Relation::Merged(Arc::new(merge))),
                fork: stretch.base.clone(),
                commits: Some(stretch.base.as_ref().map_or_else(|| stretch.tip.clone(), |base| format!("{base}..{}", stretch.tip))),
                is_contained: stretch.is_contained,
                held_by: stretch.held_by.clone(),
                ..Segment::default()
            };
            if index > 0 && stretch.goes_on {
                segment.later = later.clone();
                if !stretch.is_left_behind {
                    segment.last = Some(point.to_string());
                    segment.entry = Some(point.to_string()).filter(|_| is_contained);
                }
            }
            segments.push(segment);
            if index + 1 < stretches.len() && !stretch.is_within {
                let since = stretch.base.as_ref().map(|base| format!("^{base}"));
                let args: Vec<&str> = ["rev-list", "--max-count=5000", &stretch.tip].into_iter().chain(since.as_deref()).chain(["--"]).collect();
                later.extend(self.git.lines(&args)?);
            }
        }
        Ok(segments)
    }
}
