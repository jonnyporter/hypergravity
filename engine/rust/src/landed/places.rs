//! Where work can be: worktrees, branches, merges, stashes and saved states.

use super::reader::{short, Found};
use super::segment::{Relation, Segment};
use super::source::{Source, SourceKind};
use super::survey::{Survey, Work, MOST_COMMITS, SINCE};
use super::title::Agent;
use crate::checkpoints::snapshot::current_tree;
use crate::store::{Checkpoint, Store};
use regex::Regex;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::Path;
use std::sync::{Arc, OnceLock};

const MOST_CHECKPOINTS: usize = 15;

/// What the worktrees and branches hold now.
#[derive(Debug, Default)]
pub struct Live {
    pub tips: Vec<String>,
    /// Files of each worktree as they are now, by worktree id.
    pub trees: HashMap<String, String>,
    pub branch_tips: BTreeMap<String, String>,
}

pub fn branch_name(subject: &str) -> Option<String> {
    static BRANCH: OnceLock<Regex> = OnceLock::new();
    static REQUEST: OnceLock<Regex> = OnceLock::new();
    let branch = BRANCH.get_or_init(|| Regex::new(r"^Merge (?:remote-tracking )?branch '([^']+)'").expect("the pattern is right"));
    let request = REQUEST.get_or_init(|| Regex::new(r"^Merge pull request #\d+ from [^/\s]+/(\S+)").expect("the pattern is right"));
    Some(branch.captures(subject).or_else(|| request.captures(subject))?[1].to_string())
}

impl Survey {
    pub fn add_live_sources(&mut self, objects: &Path) -> Found<Live> {
        let mut live = Live::default();
        for line in self.git.lines(&["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads"])? {
            if let Some((tip, name)) = line.split_once(" refs/heads/") {
                live.branch_tips.insert(name.to_string(), tip.to_string());
            }
        }
        for listed in self.folders.clone() {
            let worktree = &listed.worktree;
            // The list of worktrees can be a little older than the branches.
            let tip = worktree.branch.as_ref().and_then(|branch| live.branch_tips.get(branch)).or(worktree.head.as_ref()).cloned();
            live.tips.extend(tip.clone());
            let mut source = Source::new(format!("worktree:{}", worktree.id), &worktree.shown_branch(), SourceKind::Worktree, tip.as_deref());
            (source.agent, source.folder) = (Agent::in_folder(worktree.folder()), Some(worktree.root.clone()));
            let mut work = Work { source, segments: Vec::new() };
            if let Some(tip) = tip.as_ref().filter(|_| worktree.branch.as_ref() != Some(&self.target.name)) {
                self.add_commits(tip, &mut work)?;
            }
            if listed.is_dirty {
                match current_tree(worktree, Some(objects), false) {
                    Ok(tree) => {
                        live.trees.insert(worktree.id.clone(), tree.clone());
                        live.tips.push(tree.clone());
                        let fork = match &tip {
                            Some(tip) => self.fork_of(tip)?,
                            None => None,
                        };
                        work.segments.push(Segment { base: tip, tip: tree, relation: Relation::Uncommitted, fork, ..Segment::default() });
                    }
                    Err(error) if error.is_stop() => return Err(error.into()),
                    Err(_) => work.source.is_complete = false,
                }
            }
            self.works.push(work);
        }

        let checked_out: HashSet<&String> = self.folders.iter().filter_map(|folder| folder.worktree.branch.as_ref()).collect();
        let is_other = |name: &&String| !checked_out.contains(name) && **name != self.target.name;
        let others: Vec<(String, String)> = live.branch_tips.iter().filter(|(name, _)| is_other(name)).map(|(name, tip)| (name.clone(), tip.clone())).collect();
        for (name, tip) in others {
            let mut work = Work { source: Source::new(format!("branch:{name}"), &name, SourceKind::Branch, Some(&tip)), segments: Vec::new() };
            self.add_commits(&tip, &mut work)?;
            self.works.push(work);
            live.tips.push(tip);
        }
        Ok(live)
    }

    pub fn fork_of(&self, commit: &str) -> Found<Option<String>> {
        self.git.line(&["merge-base", commit, &self.target.commit.oid])
    }

    /// Branches that are gone but were merged.
    pub fn add_merged_branches(&mut self) -> Found<()> {
        let most = format!("--max-count={MOST_COMMITS}");
        let merges = self.git.lines(&["rev-list", "--first-parent", "--merges", SINCE, &most, &self.target.commit.oid])?;
        self.is_complete &= merges.len() < MOST_COMMITS;
        let parents: HashMap<&String, &Vec<String>> = self.mainline.iter().map(|(oid, parents)| (oid, parents)).collect();
        let mut found = Vec::new();
        for oid in &merges {
            let Some(parents) = parents.get(oid) else { continue };
            for side in &parents[1..] {
                if self.claimed.contains(&(oid.clone(), side.clone())) {
                    continue;
                }
                let Some(merge) = self.git.commit(oid)?.map(Arc::new) else { continue };
                let base = self.git.line(&["merge-base", &parents[0], side])?;
                if base.as_ref() == Some(side) {
                    continue;
                }
                let name = branch_name(&merge.subject).unwrap_or_else(|| short(side).to_string());
                let source = Source::new(format!("merge:{oid}:{side}"), &name, SourceKind::MergedBranch, Some(side));
                found.push(Work { source, segments: vec![self.merged_segment(merge, base.as_deref(), side)] });
            }
        }
        self.works.extend(found);
        Ok(())
    }

    pub fn stash_commits(&self) -> Found<Vec<String>> {
        let output = self.git.run(&["log", "-g", "--format=%H", "refs/stash", "--"])?;
        Ok(if output.succeeded() { output.text().split('\n').filter(|line| !line.is_empty()).map(str::to_string).collect() } else { vec![] })
    }

    pub fn add_stashes(&mut self) -> Found<()> {
        for (number, oid) in self.stash_commits()?.into_iter().enumerate() {
            let Some(stash) = self.git.commit(&oid)? else { continue };
            let Some(base) = stash.parents.first() else { continue };
            let fork = self.fork_of(base)?;
            let source = Source::new(format!("stash:{oid}"), &format!("stash@{{{number}}}"), SourceKind::Stash, Some(&oid));
            let segment = |base: Option<&String>, tip: &str| Segment {
                base: base.cloned(),
                tip: tip.into(),
                relation: Relation::Stash,
                fork: fork.clone(),
                ..Segment::default()
            };
            let mut segments = vec![segment(Some(base), &oid)];
            // Untracked files are kept in a commit of their own.
            segments.extend(stash.parents.get(2).map(|untracked| segment(None, untracked)));
            self.works.push(Work { source, segments });
        }
        Ok(())
    }

    pub fn add_checkpoints(&mut self, store: &Store, live: &Live) -> Found<()> {
        let records: HashMap<String, Checkpoint> = store.all_checkpoints().unwrap_or_default().into_iter().map(|record| (record.commit.clone(), record)).collect();
        // The hidden refs are what keeps a checkpoint alive, so they decide what exists.
        let refs = self.git.lines(&[
            "for-each-ref", "--sort=-creatordate", "--format=%(objectname)%00%(tree)%00%(parent)%00%(contents:subject)", "refs/deckel/checkpoints",
        ])?;
        let mut seen: HashSet<String> = live.trees.values().cloned().collect();
        let mut per_owner: HashMap<String, usize> = HashMap::new();
        for line in refs {
            let [oid, tree, parents, subject] = line.split('\0').collect::<Vec<_>>()[..] else { continue };
            let record = records.get(oid);
            // A safety backup holds what someone chose to replace.
            if record.is_some_and(|record| record.is_safety_backup) || subject.contains("Safety backup before") {
                continue;
            }
            let head = match record {
                Some(record) => record.head.clone(),
                None => parents.split_once(' ').map(|(head, _)| head.to_string()),
            };
            let worktree = record.and_then(|record| self.folders.iter().find(|folder| folder.worktree.id == record.worktree_id)).map(|folder| folder.worktree.clone());
            let owner = record.map_or("unknown", |record| &record.branch_name);
            let count = per_owner.entry(owner.to_string()).or_default();
            if !seen.insert(tree.to_string()) || *count == MOST_CHECKPOINTS {
                continue;
            }
            *count += 1;

            // What the same place holds now. Without a later state, the checkpoint is the last word.
            let own = worktree.as_ref().and_then(|worktree| live.trees.get(&worktree.id).or(worktree.head.as_ref()));
            let current = own.or_else(|| live.branch_tips.get(owner).filter(|tip| Some(*tip) != head.as_ref())).cloned();
            let (mut fork, mut base) = (None, None);
            if let Some(head) = &head {
                fork = self.fork_of(head)?;
                // Commits under the checkpoint count as well when no branch has them any more.
                base = if self.is_reachable(head)? { Some(head.clone()) } else { fork.clone() };
            }
            let mut source = Source::new(format!("checkpoint:{oid}"), owner, SourceKind::Checkpoint, Some(oid));
            source.agent = worktree.and_then(|worktree| Agent::in_folder(worktree.folder()));
            source.folder = record.map(|record| record.worktree_path.clone());
            let segment = Segment { base, tip: tree.to_string(), relation: Relation::Checkpoint { current }, fork, ..Segment::default() };
            self.works.push(Work { source, segments: vec![segment] });
        }
        Ok(())
    }

    fn is_reachable(&self, commit: &str) -> Found<bool> {
        let output = self.git.run(&["rev-list", "--max-count=1", commit, "--not", "--branches", "--remotes", "--tags", &self.target.commit.oid, "--"])?;
        Ok(output.succeeded() && output.stdout.is_empty())
    }
}
