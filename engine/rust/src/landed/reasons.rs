//! Why something that was followed is gone.

use super::canonical;
use super::compare::{is_silent, Lost};
use super::follow::{texts, Gone, ItemKind, Outcome};
use super::model::LandedStatus;
use super::reader::Found;
use super::route::{Edit, LineMap};
use super::run::LandedRun;
use super::segment::{Segment, WorkLine};
use super::verdict::Verdict;
use super::whole::exact_old_version;
use super::wording::is_import;
use crate::git::diff::LineKind;
use std::collections::HashSet;

/// What there is to say about the items with these marks.
pub struct Reason {
    pub ids: HashSet<String>,
    pub verdict: Verdict,
}

impl Reason {
    fn new<'a>(gone: impl IntoIterator<Item = &'a Gone>, verdict: Verdict) -> Reason {
        Reason { ids: gone.into_iter().map(|entry| entry.item.id.clone()).collect(), verdict }
    }
}

impl LandedRun {
    /// One answer for everything that went away in the same way.
    pub fn reasons(&self, gone: Vec<Gone>, lost: &Lost, segment: &Segment, depth: usize) -> Found<Vec<Reason>> {
        let mut result = Vec::new();
        let mut groups: Vec<Vec<Gone>> = Vec::new();
        for item in gone {
            let is_same = |other: &Gone| other.edit.step == item.edit.step && other.path == item.path && other.item.kind == item.item.kind;
            match groups.iter_mut().find(|group| is_same(&group[0])) {
                Some(group) => group.push(item),
                None => groups.push(vec![item]),
            }
        }
        for group in groups {
            let edit = group[0].edit.clone();
            if edit.step.others.is_empty() {
                let verdict = self.explain_gone(&group, lost, segment)?;
                result.push(Reason::new(&group, verdict));
                continue;
            }
            let (mut unknown, mut earlier, mut known) = (Vec::new(), Vec::new(), Vec::new());
            for item in group {
                match if depth < 20 { self.other_side(&item)? } else { None } {
                    Some(Outcome::Gone(before)) => earlier.push(*before),
                    Some(Outcome::There(_)) => known.push(item),
                    None => unknown.push(item),
                }
            }
            if !earlier.is_empty() {
                result.extend(self.reasons(earlier, lost, segment, depth + 1)?);
            }
            if let Some(first) = known.first() {
                let what = if first.item.kind == ItemKind::OldLine { "wrote these lines again" } else { "changed this" };
                let reason = format!("Merge {} {what}. Both sides had it.", edit.commit.title());
                result.push(Reason::new(&known, Verdict::new(LandedStatus::ChangedLater, reason, &edit.commit)));
            }
            if !unknown.is_empty() {
                result.extend(self.dropped(&unknown, &edit, lost, segment)?);
            }
        }
        Ok(result)
    }

    /// An ordinary commit did it. Whoever made it had the finished work in front of them.
    fn explain_gone(&self, gone: &[Gone], lost: &Lost, segment: &Segment) -> Found<Verdict> {
        let (edit, item) = (&gone[0].edit, &gone[0].item);
        let commit = &edit.commit;
        let title = commit.title();
        let say = |status: LandedStatus, what: String| Ok(Verdict::new(status, format!("Commit {title} {what}"), commit));
        let mut part = Lost { novel: HashSet::new(), ..lost.clone() };
        match item.kind {
            ItemKind::Line => {
                if edit.file.is_binary {
                    return say(LandedStatus::Unclear, "made this file too large to compare, or no text.".into());
                }
                // The lines as they were then. The numbers stay those of the work.
                let texts = texts(LineKind::Deletion, &edit.file.hunks);
                let lines = gone.iter().map(|entry| match (&entry.item.numbers[..], &entry.item.line) {
                    ([number], line) if texts.contains_key(number) => {
                        let text = texts[number];
                        WorkLine { number: line.number, text: text.to_string(), key: canonical::line(text.as_bytes()), is_significant: true }
                    }
                    (_, line) => line.clone(),
                });
                (part.lines, part.is_deletion) = (lines.collect(), false);
                self.explain_edit(commit, &edit.file, &part, segment)
            }
            ItemKind::OldLine => {
                (part.lines, part.is_deletion) = (gone.iter().map(|entry| entry.item.line.clone()).collect(), true);
                self.explain_return(commit, &edit.file, &part)
            }
            _ => {
                if let Some(verdict) = Verdict::taken_back(commit) {
                    return Ok(verdict);
                }
                if item.kind == ItemKind::Mode {
                    return say(LandedStatus::ChangedLater, "changed the permissions again.".into());
                }
                if item.kind == ItemKind::Absence {
                    let reason = format!("Commit {title} added this file again.");
                    return Ok(Verdict { is_known: true, ..Verdict::new(LandedStatus::Unclear, reason, commit) });
                }
                if edit.file.is_deleted_file() || item.kind != ItemKind::Content {
                    return say(LandedStatus::ChangedLater, "deleted this file.".into());
                }
                if let Some(branch) = self.stale_branch(&edit.file.new_blob, &item.path, commit, segment)? {
                    let reason = format!("Commit {title} took this file from {branch}, which never had this version.");
                    return Ok(Verdict { is_old_copy: true, ..Verdict::new(LandedStatus::Missing, reason, commit) });
                }
                let before = self.edits(&item.path, &gone[0].start, &edit.step.oid)?;
                let new = &edit.file.new_blob;
                if *new != item.value && (*new == lost.change.old_oid || before.iter().any(|edit| edit.file.old_blob == *new)) {
                    // The exact old bytes are back.
                    let changes_others = self.raw_changes(&edit.step.from, &commit.oid)?.len() > 1;
                    return Ok(Verdict { is_known: true, ..exact_old_version(commit, changes_others) });
                }
                say(LandedStatus::ChangedLater, "replaced this file.".into())
            }
        }
    }

    /// A merge did it, and one of its other sides never knew of it.
    fn dropped(&self, gone: &[Gone], edit: &Edit, lost: &Lost, segment: &Segment) -> Found<Vec<Reason>> {
        let (merge, target) = (&edit.commit, &self.target_name);
        let title = merge.title();
        let is_landing = segment.merge().is_some_and(|landing| landing.oid == merge.oid);
        let missing = |early: String, later: &str| match is_landing {
            true => Verdict { commit: Some(merge.clone()), ..Verdict::open(early) },
            false => Verdict::new(LandedStatus::Missing, format!("Merge {title} {later}"), merge),
        };
        let all = |verdict: Verdict| Ok(vec![Reason::new(gone, verdict)]);
        let other_version = || missing(format!("{target} has another version."), "replaced it with a version that was made without it.");
        match gone[0].item.kind {
            ItemKind::Mode => all(missing(format!("{target} has other permissions there."), "put the old permissions back.")),
            ItemKind::Absence => all(missing(format!("{target} still has the file."), "brought back a file that this change had deleted.")),
            ItemKind::Presence => all(missing(String::new(), "dropped this file. The merged branch never had it.")),
            ItemKind::Content => all(other_version()),
            ItemKind::OldLine => {
                let mut result: Vec<Reason> = Vec::new();
                for entry in gone {
                    // Lines that no side had were written by hand, and an import comes back because something needs it.
                    let mut is_theirs = false;
                    for side in &edit.step.others {
                        let map = LineMap::new(&self.hunks(side, &edit.step.oid, &entry.path)?).reversed();
                        is_theirs = is_theirs || map.place(entry.number.unwrap_or(0)).is_some();
                    }
                    let verdict = if is_theirs && !is_import(&entry.item.line.text) {
                        missing(format!("{target} still has the lines that this change removed."), "brought back lines that this change had removed.")
                    } else {
                        Verdict::new(LandedStatus::ChangedLater, format!("Merge {title} added these lines again."), merge)
                    };
                    match result.iter_mut().find(|reason| reason.verdict.status == verdict.status) {
                        Some(reason) => drop(reason.ids.insert(entry.item.id.clone())),
                        None => result.push(Reason::new([entry], verdict)),
                    }
                }
                Ok(result)
            }
            ItemKind::Line if edit.file.is_binary => {
                // There are no lines to compare in what stands there now. It is the file of another side, or nobody can tell.
                for side in &edit.step.others {
                    if !self.raw_changes(side, &edit.step.oid)?.iter().any(|change| change.path == edit.file.path) {
                        return all(other_version());
                    }
                }
                all(Verdict::new(LandedStatus::Unclear, format!("Merge {title} made this file too large to compare, or no text."), merge))
            }
            ItemKind::Line => self.dropped_lines(gone, edit, lost, missing),
        }
    }

    fn dropped_lines(&self, gone: &[Gone], edit: &Edit, lost: &Lost, missing: impl Fn(String, &str) -> Verdict) -> Found<Vec<Reason>> {
        let merge = &edit.commit;
        let title = merge.title();
        let renamed = if edit.file.is_deleted_file() { self.renamed(&edit.file.path, &edit.step)? } else { None };
        let (hunks, path) = match renamed {
            Some(raw) => (self.hunks_of(&raw.old_oid, &raw.new_oid)?, raw.path),
            None => (std::sync::Arc::new(edit.file.hunks.clone()), edit.file.path.clone()),
        };
        if lost.group.is_layout() {
            // Only the line breaks were new, and the other side changed the statement itself. The exact old text is another
            // matter.
            let is_about = |hunk: &[_]| gone.iter().any(|entry| LineMap::new(hunk).place(entry.item.numbers[0]).is_none());
            let here: HashSet<&str> = hunks.chunks(1).filter(|hunk| is_about(hunk)).flat_map(|hunk| texts(LineKind::Addition, hunk).into_values()).collect();
            if !here.is_empty() && lost.group.removed.iter().any(|line| line.is_significant && !here.contains(line.text.as_str())) {
                let reason = format!("Merge {title} changed the statement that got new line breaks here.");
                return Ok(vec![Reason::new(gone, Verdict::new(LandedStatus::ChangedLater, reason, merge))]);
            }
        }
        let lines: Vec<(&WorkLine, usize)> = gone.iter().map(|entry| (&entry.item.line, entry.item.numbers[0])).collect();
        let decision = self.decision(merge, &edit.step.from, &lines, &hunks, &path, &edit.file.path)?;
        let named = |is_wanted: &dyn Fn(usize) -> bool| gone.iter().filter(|entry| is_wanted(entry.item.line.number)).collect::<Vec<_>>();
        let mut result = Vec::new();
        if !decision.dropped.is_empty() {
            let instead = if is_silent(&hunks) { "" } else { " and kept the text from the other side" };
            let verdict = missing(String::new(), &format!("dropped these lines{instead}. The merged branch never had them."));
            result.push(Reason::new(named(&|number| decision.dropped.contains(&number)), verdict));
        }
        if !decision.doubtful.is_empty() {
            let reason = format!("Merge {title} resolved a conflict here with text that neither side had.");
            result.push(Reason::new(named(&|number| decision.doubtful.contains(&number)), Verdict::new(LandedStatus::Unclear, reason, merge)));
        }
        let rest = named(&|number| !decision.dropped.contains(&number) && !decision.doubtful.contains(&number));
        if !rest.is_empty() {
            let reason = format!("Merge {title} wrote both versions into one here.");
            result.push(Reason::new(rest, Verdict::new(LandedStatus::ChangedLater, reason, merge)));
        }
        Ok(result)
    }
}
