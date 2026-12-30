//! One change that the target does not have: it never arrived, or one commit took it away.

use super::canonical::{self, is_distinctive, is_significant, words, CanonicalFile};
use super::compare::Lost;
use super::decision::{hunks_removing, removes_rewrapped, telling_lines, Decision};
use super::follow::{Item, Outcome};
use super::model::{HistoryCommit, LandedStatus};
use super::reader::{Found, RawChange, EXACT};
use super::run::{LandedRun, MOST_TEXT};
use super::segment::{Commit, Segment, WorkLine};
use super::verdict::Verdict;
use super::wording::{is_import, is_vague, mentions, pieces};
use crate::git::diff::{DiffFile, DiffHunk, LineKind};
use std::collections::{HashMap, HashSet};

type Keys = HashSet<Vec<u8>>;

const LATER: LandedStatus = LandedStatus::ChangedLater;

/// The newest commit with a change to one of these files that passes the test, with that change and its place in the list.
pub fn newest<'a>(history: &'a [Commit], paths: &HashSet<&str>, test: impl Fn(&DiffFile) -> bool) -> Option<(&'a Commit, &'a DiffFile, usize)> {
    history.iter().enumerate().find_map(|(index, commit)| {
        let file = commit.files.iter().find(|file| paths.contains(file.path.as_str()) && test(file))?;
        Some((commit, file, index))
    })
}

/// Added minus removed copies of these lines.
pub fn net(keys: &Keys, file: &DiffFile) -> isize {
    let lines = file.hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| matches!(line.kind, LineKind::Addition | LineKind::Deletion));
    let own = lines.filter(|line| keys.contains(&canonical::line(line.text.as_bytes())));
    own.map(|line| if line.kind == LineKind::Addition { 1 } else { -1 }).sum()
}

fn joined<'a>(lines: impl IntoIterator<Item = &'a str>) -> CanonicalFile {
    CanonicalFile::of_lines(lines.into_iter().enumerate().map(|(index, text)| (index + 1, text)))
}

/// Nothing when the merge dropped some of the lines.
fn verdict_of(merge: &Commit, decision: &Decision) -> Option<Verdict> {
    if !decision.dropped.is_empty() {
        return None;
    }
    Some(if decision.doubtful.is_empty() {
        Verdict::new(LATER, format!("Merge {} wrote both versions into one here.", merge.title()), merge)
    } else {
        Verdict::new(LandedStatus::Unclear, format!("Merge {} resolved a conflict here with text that neither side had.", merge.title()), merge)
    })
}

impl LandedRun {
    pub fn judge(&self, lost: &Lost, history: &[Commit], segment: &Segment) -> Found<Verdict> {
        if let Some(verdict) = &lost.verdict {
            return Ok(verdict.clone());
        }
        if let Some(kind) = lost.whole_file {
            return self.judge_whole_file(&lost.change, kind, history);
        }
        let target = &self.target_name;
        if lost.is_left_out {
            return Ok(Verdict::open(format!("{target} still has the old text there.")));
        }
        let paths: HashSet<&str> = lost.history_paths().collect();
        if let Some(order) = &lost.order {
            return self.judge_order(order, &paths, history);
        }
        if lost.is_deletion {
            return self.judge_deletion(lost, &paths, history);
        }

        if lost.is_old_text {
            // Only spacing or order changed. When the target still has the exact old lines, the change is not there.
            let is_old = |text: &str| lost.group.removed.iter().any(|line| line.text == text);
            let mut here: HashMap<Vec<u8>, Vec<&str>> = HashMap::new();
            for text in &lost.target_text {
                here.entry(canonical::line(text.as_bytes())).or_default().push(text);
            }
            let is_untouched = |line: &&WorkLine| here.get(&line.key).is_some_and(|texts| texts.iter().all(|text| is_old(text)));
            let untouched: HashSet<usize> = lost.lines.iter().filter(is_untouched).map(|line| line.number).collect();
            if untouched.len() == lost.lines.len() || (!lost.target_text.is_empty() && lost.target_text.iter().all(|text| is_old(text))) {
                return Ok(old_spelling(lost, &paths, history));
            }
            if lost.keys().all(|key| here.contains_key(key)) {
                // The same words in the same place, spelled in a third way. That is what a formatter does.
                return Ok(if untouched.is_empty() {
                    Verdict { status: Some(LATER), ..Verdict::open(format!("{target} has these lines with other spacing.")) }
                } else {
                    Verdict { only: Some(untouched), ..Verdict::default() }
                });
            }
            if self.target_has(lost)? {
                let reason = format!("{target} has these lines, but with other spacing or in another place.");
                return Ok(Verdict { status: Some(LandedStatus::Unclear), ..Verdict::open(reason) });
            }
        }

        // A squash can leave an exact copy of this file. Follow it from there when formatting and later insertions have
        // changed both neighbours.
        if !segment.can_be_followed() && !lost.lines.is_empty() {
            let copy = newest(history, &HashSet::from([lost.change.path.as_str()]), |file| file.new_blob == lost.change.new_oid);
            if let Some((commit, ..)) = copy {
                if self.is_still_there(lost, &commit.oid)? {
                    return Ok(Verdict { status: Some(LandedStatus::Landed), ..Verdict::default() });
                }
            }
        }

        let keys = lost.telling_keys();
        if let Some((commit, file, _)) = newest(history, &paths, |file| net(&keys, file) < 0) {
            return self.explain_removal(commit, file, lost, segment);
        }
        // The merge that brought the work in may have written something else here, because the target had changed the same place.
        let decision = match segment.merge().filter(|merge| merge.is_merge()) {
            Some(merge) => self.decision_on_lost(merge, lost, None)?.map(|decision| (merge, decision)),
            None => None,
        };
        let Some((merge, decision)) = decision else { return self.explain_absence(lost, &paths, history, segment) };
        if let Some(verdict) = verdict_of(merge, &decision) {
            return Ok(verdict);
        }
        let mut verdict = self.explain_absence(lost, &paths, history, segment)?;
        if verdict.status == Some(LandedStatus::Unclear) {
            verdict = Verdict::default();
        }
        verdict.only = Some(decision.dropped);
        Ok(verdict)
    }

    fn is_still_there(&self, lost: &Lost, commit: &str) -> Found<bool> {
        for line in &lost.lines {
            let item = Item::line(&lost.change.path, line);
            match self.follow(&item, commit, &self.target.oid)? {
                Outcome::There(now) if now.altered.is_none() => {}
                _ => return Ok(false),
            }
        }
        Ok(true)
    }

    // It never arrived

    fn explain_absence(&self, lost: &Lost, paths: &HashSet<&str>, history: &[Commit], segment: &Segment) -> Found<Verdict> {
        let target = &self.target_name;
        let present = lost.target_text.iter().map(|text| canonical::line(text.as_bytes()));
        let keys: Keys = present.filter(|key| is_significant(key) && !lost.group.removed.iter().any(|line| line.key == *key)).collect();
        if keys.is_empty() {
            // Nothing stands in its place. In a block that did arrive, a line may have been left out while it was brought
            // in by hand.
            if lost.most_was_found && !lost.is_deletion && segment.merge().is_none() {
                let reason = format!("The rest of this block is in {target}. These lines may have been left out on purpose.");
                return Ok(Verdict { status: Some(LandedStatus::Unclear), ..Verdict::open(reason) });
            }
            return Ok(Verdict::default());
        }
        let Some((writer, ..)) = newest(history, paths, |file| net(&keys, file) > 0) else { return Ok(Verdict::default()) };

        // The target may simply have an earlier version of the same work.
        if let Some(commits) = &segment.commits {
            let own = self.own_history(commits, paths.iter().copied())?;
            let written: Keys = own.iter().flat_map(|commit| &commit.files).flat_map(|file| telling_lines(LineKind::Addition, &file.hunks)).map(|(_, key)| key).collect();
            if keys.is_subset(&written) {
                return Ok(Verdict::open(format!("{target} has an earlier version of it.")));
            }
        }
        if self.is_landing(writer, segment)? {
            let reason = format!("Commit {} brought this work in with different text here.", writer.title());
            return Ok(Verdict::new(LandedStatus::Unclear, reason, writer));
        }
        Ok(Verdict { commit: Some(writer.clone()), ..Verdict::open(format!("{target} has the text from {} there.", writer.title())) })
    }

    /// True when a commit of the target brought in other parts of the same work.
    fn is_landing(&self, commit: &Commit, segment: &Segment) -> Found<bool> {
        if let Some(merge) = segment.merge() {
            return Ok(merge.oid == commit.oid);
        }
        let Some(parent) = commit.parents.first() else { return Ok(false) };
        let changes = self.raw_changes(segment.base.as_deref().unwrap_or(&self.empty_tree), &segment.tip)?;
        let mut own: HashMap<&str, &RawChange> = HashMap::new();
        for change in changes.iter() {
            own.entry(&change.path).or_insert(change);
        }
        let theirs = self.raw_changes(parent, &commit.oid)?;
        let shared: Vec<&RawChange> = theirs.iter().filter(|change| own.contains_key(change.path.as_str())).collect();
        if shared.iter().any(|change| change.new_oid == own[change.path.as_str()].new_oid && !change.is_deleted()) {
            return Ok(true);
        }
        if shared.is_empty() {
            return Ok(false);
        }
        // Agents write similar lines, so a single one that both have proves nothing.
        let (mut own_lines, mut common) = (0, 0);
        let paths: Vec<String> = shared.iter().map(|change| change.path.clone()).collect();
        for file in self.git.diff(parent, &commit.oid, &EXACT, Some(&paths))? {
            let Some(change) = own.get(file.path.as_str()) else { continue };
            let texts = self.files([change.old_oid.as_str(), &change.new_oid])?;
            let (before, after) = (texts.get(&change.old_oid), texts.get(&change.new_oid));
            let is_novel = |key: &&Vec<u8>| is_distinctive(key) && before.is_none_or(|before| before.count(key) == 0);
            let novel: HashSet<&Vec<u8>> = after.iter().flat_map(|after| after.keys()).filter(is_novel).collect();
            let written: Keys = telling_lines(LineKind::Addition, &file.hunks).into_iter().map(|(_, key)| key).collect();
            own_lines += novel.len();
            common += written.iter().filter(|key| novel.contains(key)).count();
        }
        Ok(common > 0 && common * 3 >= own_lines)
    }

    // It arrived and was taken away

    pub fn explain_removal(&self, commit: &Commit, file: &DiffFile, lost: &Lost, segment: &Segment) -> Found<Verdict> {
        if !commit.is_merge() {
            return self.explain_edit(commit, file, lost, segment);
        }
        let side = &commit.parents[1];
        let keys = lost.telling_keys();
        let start = self.merge_base(&commit.parents[0], side)?;
        // The target may have renamed the file since then, and the branch still knows it by its old name.
        let old_path = match &start {
            Some(start) => self.raw_changes(start, &commit.parents[0])?.iter().find(|change| change.path == file.path).and_then(|change| change.old_path.clone()),
            None => None,
        };
        let side_path = old_path.as_deref().unwrap_or(&file.path);
        let was_known = match &start {
            Some(start) => self.has_any(&keys, side_path, start)?,
            None => false,
        };

        // What the merged branch did with these lines itself.
        let range = start.map_or_else(|| side.clone(), |start| format!("{start}..{side}"));
        let paths: HashSet<&str> = lost.history_paths().chain([side_path]).collect();
        let own = self.own_history(&range, paths.iter().copied())?;
        let edit = newest(&own, &paths, |file| net(&keys, file) < 0).or_else(|| newest(&own, &paths, |file| removes_rewrapped(&keys, &file.hunks)));
        if let Some((edit, file, _)) = edit {
            return self.explain_edit(edit, file, lost, segment);
        }
        if was_known {
            // The branch had the lines and none of its own commits removed them, so a merge on that branch did.
            let culprit = self.merge_that_dropped(&keys, side_path, &range)?.unwrap_or_else(|| commit.clone());
            let decision = self.decision_on_lost(&culprit, lost, Some(side_path))?;
            if let Some(verdict) = decision.as_ref().and_then(|decision| verdict_of(&culprit, decision)) {
                return Ok(verdict);
            }
            let reason = format!("Merge {} dropped these lines. None of the merged commits removed them.", culprit.title());
            return Ok(Verdict { only: decision.map(|decision| decision.dropped), ..Verdict::new(LandedStatus::Missing, reason, &culprit) });
        }
        if newest(&own, &paths, |file| net(&keys, file) > 0).is_some() {
            return Ok(Verdict::new(LATER, format!("Merge {} brought in a newer version from the same work.", commit.title()), commit));
        }
        let decision = self.decision_on_lost(commit, lost, Some(&file.path))?;
        if let Some(verdict) = decision.as_ref().and_then(|decision| verdict_of(commit, decision)) {
            return Ok(verdict);
        }
        let is_empty = telling_lines(LineKind::Addition, hunks_removing(&file.hunks, &keys)).is_empty();
        let instead = if is_empty { "" } else { " and kept the text from the other side" };
        let reason = format!("Merge {} dropped these lines{instead}. The merged branch never had them.", commit.title());
        Ok(Verdict { only: decision.map(|decision| decision.dropped), ..Verdict::new(LandedStatus::Missing, reason, commit) })
    }

    pub fn has_any(&self, keys: &Keys, path: &str, commit: &str) -> Found<bool> {
        Ok(self.file(path, commit)?.is_some_and(|text| keys.iter().any(|key| text.count_wrapped(key) > 0)))
    }

    fn merge_that_dropped(&self, keys: &Keys, path: &str, range: &str) -> Found<Option<Commit>> {
        for oid in self.git.lines(&["rev-list", "--merges", "--reverse", "--max-count=50", range])? {
            let Some(merge) = self.git.commit(&oid)? else { continue };
            let mut parent_had_it = false;
            for parent in &merge.parents {
                parent_had_it = parent_had_it || self.has_any(keys, path, parent)?;
            }
            if parent_had_it && !self.has_any(keys, path, &oid)? {
                return Ok(Some(merge.into()));
            }
        }
        Ok(None)
    }

    /// An ordinary commit removed the lines. Most of the time that is simply later work.
    pub fn explain_edit(&self, commit: &Commit, file: &DiffFile, lost: &Lost, segment: &Segment) -> Found<Verdict> {
        let title = commit.title();
        let old_copy = |from: &str| {
            let reason = format!("Commit {title} took this file from {from}, which never had these lines.");
            Verdict { is_old_copy: true, ..Verdict::new(LandedStatus::Missing, reason, commit) }
        };
        let later = |what: String| Ok(Verdict::new(LATER, format!("Commit {title} {what}"), commit));
        if let Some(branch) = self.stale_branch(&file.new_blob, &file.path, commit, segment)? {
            return Ok(old_copy(&branch));
        }
        if let Some(verdict) = Verdict::taken_back(commit) {
            return Ok(verdict);
        }
        let keys = lost.telling_keys();
        let hunks = hunks_removing(&file.hunks, &keys);
        let replacement = telling_lines(LineKind::Addition, hunks.iter().copied());
        let new_text = joined(replacement.iter().map(|(text, _)| *text));
        if !replacement.is_empty() && lost.keys().all(|key| new_text.count_wrapped(key) > 0) {
            return later("reformatted these lines, and they changed again later.".into());
        }

        if let Some(rival) = self.rival_that_won(commit, file, &keys, &replacement, lost, segment)? {
            return Ok(old_copy(&rival));
        }
        if let Some(verdict) = self.conflict_while_rebasing(commit, file, &keys, &replacement)? {
            return Ok(verdict);
        }

        // The same commit put the text into another file.
        if let Some(parent) = commit.parents.first() {
            let patch = self.whole_patch(parent, &commit.oid)?;
            let moved = joined(patch.iter().filter(|other| other.path != file.path).flat_map(|file| telling_lines(LineKind::Addition, &file.hunks)).map(|(text, _)| text));
            if keys.iter().filter(|key| moved.count_wrapped(key) > 0).count() * 10 >= keys.len() * 6 {
                return later("moved these lines to another file, and they changed there later.".into());
            }
        }
        // A squash merge says little, but the branch behind it may show that the removal was part of its work.
        if let Some(origin) = self.own_removal(&keys, &file.path, commit)? {
            return Ok(Verdict::new(LATER, format!("Commit {} removed these lines, and {title} brought that in.", origin.title()), commit));
        }
        if lost.lines.iter().all(|line| is_import(&line.text)) {
            return later("removed this import.".into());
        }
        if let Some(verdict) = self.undoing(commit, file, lost, is_answered(&lost.lines, &keys, &hunks))? {
            return Ok(verdict);
        }
        if lost.most_was_found {
            return later("edited this part.".into());
        }
        if file.is_deleted_file() {
            return later("deleted this file.".into());
        }
        // Whoever makes a commit on top of the finished work has seen it.
        if segment.can_be_followed() {
            return later(format!("{} these lines.", if replacement.is_empty() { "removed" } else { "replaced" }));
        }
        let unclear = |what: &str| Ok(Verdict { is_known: true, ..Verdict::new(LandedStatus::Unclear, format!("Commit {title} {what}"), commit) });
        if replacement.is_empty() {
            return unclear("removed these lines and does not say why.");
        }
        let own = words(lost.lines.iter().map(|line| line.text.as_str()));
        let new = words(replacement.iter().map(|(text, _)| *text));
        if own.intersection(&new).count() * 10 < own.len() * 3 {
            return unclear("replaced these lines with something different.");
        }
        later("edited these lines.".into())
    }

    /// A commit of another branch, or one that no branch holds any more, that removed these lines itself.
    fn own_removal(&self, keys: &Keys, path: &str, except: &Commit) -> Found<Option<Commit>> {
        let removes = |other: &&Commit| {
            other.oid != except.oid
                && !other.is_merge()
                && other.identity() != except.identity()
                && other.files.iter().any(|file| file.path == path && net(keys, file) < 0)
        };
        if let Some(found) = self.former.values().flatten().find(removes) {
            return Ok(Some(found.clone()));
        }
        for rival in &self.rivals {
            let own = self.own_history(&format!("{}..{}", rival.base, rival.tip), [path])?;
            if let Some(found) = own.iter().find(removes) {
                return Ok(Some(found.clone()));
            }
        }
        Ok(None)
    }

    /// Did the commit put the file back to what it was before the work? An old copy of a file does that, and so does a
    /// person who changes their mind. Only the size of it, what else the commit does and its message tell them apart.
    fn undoing(&self, commit: &Commit, file: &DiffFile, lost: &Lost, is_replaced: bool) -> Found<Option<Verdict>> {
        if file.is_deleted_file() || file.is_new_file() || lost.change.is_added() {
            return Ok(None);
        }
        let texts = self.files([lost.change.old_oid.as_str(), &lost.change.new_oid, &file.old_blob, &file.new_blob])?;
        let text = |oid: &str| texts.get(oid);
        let (Some(before), Some(tip)) = (text(&lost.change.old_oid), text(&lost.change.new_oid)) else { return Ok(None) };
        let (Some(previous), Some(after)) = (text(&file.old_blob), text(&file.new_blob)) else { return Ok(None) };
        let is_added = |key: &&Vec<u8>| is_significant(key) && before.count_wrapped(key) == 0 && previous.count_wrapped(key) > 0;
        let is_removed = |key: &&Vec<u8>| is_significant(key) && tip.count_wrapped(key) == 0 && previous.count_wrapped(key) == 0;
        let added: Vec<&Vec<u8>> = tip.keys().filter(is_added).collect();
        let removed: Vec<&Vec<u8>> = before.keys().filter(is_removed).collect();
        if added.iter().any(|key| after.count_wrapped(key) > 0) || removed.iter().any(|key| after.count_wrapped(key) == 0) {
            return Ok(None);
        }
        // Something new in the place of lines that were only added is a new version of them. An old copy has nothing there.
        if removed.is_empty() && is_replaced {
            return Ok(None);
        }

        let adds_more = telling_lines(LineKind::Addition, &file.hunks).iter().any(|(_, key)| before.count_wrapped(key) == 0);
        let changes_others = self.raw_changes(commit.parents.first().unwrap_or(&self.empty_tree), &commit.oid)?.len() > 1;
        // A name that the rest of the file uses as well says nothing about these lines.
        let rest_oid = if lost.is_deletion { &file.old_blob } else { &file.new_blob };
        let rest = self.git.contents([rest_oid.as_str()])?.remove(rest_oid).unwrap_or_default();
        let title = commit.title();
        if mentions(lost.lines.iter().map(|line| line.text.as_str()), &String::from_utf8_lossy(&rest), commit) {
            let what = if lost.is_deletion { "added these lines again" } else { "took these lines out" };
            return Ok(Some(Verdict::new(LATER, format!("Commit {title} {what}, and its message is about them."), commit)));
        }
        let restores_old_text = !removed.is_empty();
        // A small change, a commit that does nothing else, or a message such as "wip" is too little to call it an accident.
        if added.len() + removed.len() < 3 || !(adds_more || changes_others) || is_vague(commit) {
            let what = if restores_old_text { "put the old text back" } else { "removed these lines" };
            let reason = format!("Commit {title} {what} and does not say why.");
            return Ok(Some(Verdict { restores_old_text, is_known: true, ..Verdict::new(LandedStatus::Unclear, reason, commit) }));
        }
        let reason = format!(
            "Commit {title} put this file back to its old text while changing something else, and does not mention it. \
             That is what overwriting a file with an old copy looks like."
        );
        Ok(Some(Verdict { is_old_copy: true, restores_old_text, ..Verdict::new(LandedStatus::Missing, reason, commit) }))
    }

    /// Another branch whose version of the file replaced this one, although that branch never saw this work.
    fn rival_that_won(
        &self, commit: &Commit, file: &DiffFile, keys: &Keys, replacement: &[(&str, Vec<u8>)], lost: &Lost, segment: &Segment,
    ) -> Found<Option<String>> {
        let added: Vec<Vec<u8>> = telling_lines(LineKind::Addition, &file.hunks).into_iter().map(|(_, key)| key).collect();
        for rival in self.rivals.iter().filter(|rival| rival.tip != segment.tip) {
            let changes = self.raw_changes(&rival.base, &rival.tip)?;
            let Some(change) = changes.iter().find(|change| change.path == file.path).filter(|change| !change.is_deleted() && !change.is_submodule()) else { continue };
            // A mode change did not supply the text. A copy descended from this edit inherited it and cannot have caused it
            // either.
            if change.old_oid == change.new_oid || self.merge_base(&commit.oid, &rival.tip)?.as_ref() == Some(&commit.oid) {
                continue;
            }
            let texts = self.files([change.old_oid.as_str(), &change.new_oid])?;
            let Some(tip) = texts.get(&change.new_oid) else { continue };
            let has = |key: &[u8]| tip.count_wrapped(key) > 0;
            let had = |key: &[u8]| texts.get(&change.old_oid).is_some_and(|before| before.count_wrapped(key) > 0);
            let is_own = |key: &[u8]| has(key) && !had(key);
            if keys.iter().any(|key| has(key) || had(key)) {
                continue;
            }
            // A newer version of the same work knows the lines and changed them on purpose.
            if lost.group.added.iter().any(|line| is_distinctive(&line.key) && is_own(&line.key)) {
                continue;
            }
            let own = self.own_history(&format!("{}..{}", rival.base, rival.tip), [file.path.as_str()])?;
            let mut lines = own.iter().flat_map(|commit| &commit.files).flat_map(|file| &file.hunks).flat_map(|hunk| &hunk.lines);
            if lines.any(|line| line.kind != LineKind::Context && keys.contains(&canonical::line(line.text.as_bytes()))) {
                continue;
            }
            if file.new_blob == change.new_oid {
                return Ok(Some(rival.name.clone()));
            }
            if !added.iter().any(|key| is_own(key)) {
                continue;
            }
            let is_theirs = if replacement.is_empty() {
                added.iter().filter(|key| has(key)).count() * 10 >= added.len() * 6
            } else {
                replacement.iter().all(|(_, key)| has(key))
            };
            if is_theirs {
                return Ok(Some(rival.name.clone()));
            }
        }
        Ok(None)
    }

    /// A rebased commit that removes lines which its original did not remove got that from solving a conflict.
    fn conflict_while_rebasing(&self, commit: &Commit, file: &DiffFile, keys: &Keys, replacement: &[(&str, Vec<u8>)]) -> Found<Option<Verdict>> {
        for original in self.former.get(&commit.identity()).into_iter().flatten().filter(|original| original.oid != commit.oid && !original.is_merge()) {
            let base = original.parents.first().unwrap_or(&self.empty_tree);
            let patch = self.git.diff(base, &original.oid, &EXACT, Some(std::slice::from_ref(&file.path)))?;
            let Some(before) = patch.first().filter(|before| net(keys, before) >= 0 && !removes_rewrapped(keys, &before.hunks)) else { continue };
            // The original must not have known the lines either, or it was simply amended later.
            if self.has_any(keys, &file.path, &original.oid)? {
                continue;
            }
            let own: Keys = telling_lines(LineKind::Addition, &before.hunks).into_iter().map(|(_, key)| key).collect();
            let title = commit.title();
            return Ok(Some(if replacement.iter().all(|(_, key)| own.contains(key)) {
                let reason = format!("Commit {title} dropped these lines when it was rebased. Its original version did not touch them.");
                Verdict::new(LandedStatus::Missing, reason, commit)
            } else {
                let reason = format!("Commit {title} was rebased, and a conflict here was resolved with new text.");
                Verdict::new(LandedStatus::Unclear, reason, commit)
            }));
        }
        Ok(None)
    }

    // Removed lines that are back, or still there

    fn judge_deletion(&self, lost: &Lost, paths: &HashSet<&str>, history: &[Commit]) -> Found<Verdict> {
        let (keys, target) = (lost.telling_keys(), &self.target_name);
        let weak = |verdict: Verdict| {
            let reason = || format!("{target} still has these short lines, which may belong to something else.");
            if lost.is_weak { Verdict { status: Some(LandedStatus::Unclear), ..Verdict::open(reason()) } } else { verdict }
        };
        let back = newest(history, paths, |file| net(&keys, file) > 0);
        let back = back.filter(|(_, _, index)| newest(&history[index + 1..], paths, |file| net(&keys, file) < 0).is_some());
        let Some((commit, file, _)) = back else { return Ok(weak(Verdict::open(format!("{target} still has the lines that this change removed.")))) };
        if commit.is_merge() {
            if newest(&self.merged_history(commit, paths.iter().copied())?, paths, |file| net(&keys, file) > 0).is_none() {
                let reason = format!("Merge {} brought back lines that this change had removed.", commit.title());
                return Ok(weak(Verdict::new(LandedStatus::Missing, reason, commit)));
            }
            return Ok(Verdict::new(LATER, format!("Merge {} added these lines again.", commit.title()), commit));
        }
        self.explain_return(commit, file, lost)
    }

    /// An ordinary commit brought back lines that the work had taken out.
    pub fn explain_return(&self, commit: &Commit, file: &DiffFile, lost: &Lost) -> Found<Verdict> {
        if let Some(verdict) = Verdict::taken_back(commit) {
            return Ok(verdict);
        }
        if let Some(verdict) = self.undoing(commit, file, lost, false)? {
            return Ok(verdict);
        }
        let reason = format!("Commit {} added these lines again and does not say why.", commit.title());
        Ok(Verdict { is_known: true, ..Verdict::new(LandedStatus::Unclear, reason, commit) })
    }

    /// The commits that a merge brought in, with what they changed in these files.
    pub fn merged_history<'a>(&self, merge: &HistoryCommit, paths: impl IntoIterator<Item = &'a str>) -> Found<super::run::Commits> {
        let side = &merge.parents[1];
        let range = self.merge_base(&merge.parents[0], side)?.map_or_else(|| side.clone(), |start| format!("{start}..{side}"));
        self.own_history(&range, paths)
    }

    /// A branch that wrote exactly this version of a file and never had the finished work.
    pub fn stale_branch(&self, blob: &str, path: &str, commit: &Commit, segment: &Segment) -> Found<Option<String>> {
        let Some(parent) = commit.parents.first().filter(|_| blob.bytes().any(|sign| sign != b'0') && !path.contains('\n')) else { return Ok(None) };
        let known = self.cache().branches.clone();
        let branches = match known {
            Some(branches) => branches,
            None => {
                let lines = self.git.lines(&["for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads", "refs/remotes"])?;
                let named = lines.iter().filter_map(|line| line.split_once(' ')).map(|(tip, name)| (tip.to_string(), name.to_string()));
                self.cache().branches.insert(std::sync::Arc::new(named.collect())).clone()
            }
        };
        let blobs = self.cached(|cache| &mut cache.branch_blobs, path.to_string(), || {
            let mut found: HashMap<String, Vec<usize>> = HashMap::new();
            let names: Vec<String> = branches.iter().map(|(tip, _)| format!("{tip}:{path}")).collect();
            if !names.is_empty() {
                for (index, line) in self.git.lines_for(&["cat-file", "--batch-check=%(objectname)"], &names)?.into_iter().enumerate() {
                    if !line.ends_with(" missing") {
                        found.entry(line).or_default().push(index);
                    }
                }
            }
            Ok(std::sync::Arc::new(found))
        })?;
        for index in blobs.get(blob).into_iter().flatten() {
            let (tip, name) = &branches[*index];
            let mut is_stale = true;
            for known in [&segment.tip, &commit.oid] {
                is_stale = is_stale && !self.git.run(&["merge-base", "--is-ancestor", known, tip])?.succeeded();
            }
            if !is_stale {
                continue;
            }
            let Some(base) = self.merge_base(tip, parent)? else { continue };
            if self.blob(path, &base)?.as_deref() != Some(blob) {
                return Ok(Some(name.clone()));
            }
        }
        Ok(None)
    }

    /// Whether the target has this file, and it is small enough to read.
    pub fn is_readable(&self, path: &str) -> bool {
        self.target_tree.get(path).is_some_and(|entry| entry.size <= MOST_TEXT && entry.mode != "160000")
    }
}

/// The old spelling is there. The new one can have been there before that, and only the letters tell the two apart.
fn old_spelling(lost: &Lost, paths: &HashSet<&str>, history: &[Commit]) -> Verdict {
    let new: HashSet<&str> = lost.lines.iter().map(|line| line.text.as_str()).filter(|text| !lost.group.removed.iter().any(|line| line.text == *text)).collect();
    let net = |file: &DiffFile| -> isize {
        let lines = file.hunks.iter().flat_map(|hunk| &hunk.lines).filter(|line| new.contains(line.text.as_str()));
        lines.map(|line| match line.kind {
            LineKind::Addition => 1,
            LineKind::Deletion => -1,
            _ => 0,
        }).sum()
    };
    let back = if new.is_empty() { None } else { newest(history, paths, |file| net(file) < 0) };
    match back.filter(|(_, _, index)| newest(&history[index + 1..], paths, |file| net(file) > 0).is_some()) {
        None => Verdict::default(),
        Some((commit, ..)) if commit.is_merge() => {
            Verdict::new(LandedStatus::Missing, format!("Merge {} wrote the old version over it.", commit.title()), commit)
        }
        Some((commit, ..)) => {
            let later = || Verdict::new(LATER, format!("Commit {} wrote it the old way again.", commit.title()), commit);
            Verdict::taken_back(commit).unwrap_or_else(later)
        }
    }
}

/// Whether the new text in these places stands for these lines, and not for others that were changed next to them.
fn is_answered(lines: &[WorkLine], keys: &Keys, hunks: &[&DiffHunk]) -> bool {
    let own: Vec<HashSet<String>> = lines.iter().map(|line| pieces(&line.text)).collect();
    hunks.iter().any(|hunk| {
        let is_other = |key: &Vec<u8>| !keys.contains(key) && !lines.iter().any(|line| line.key == *key);
        let others: Vec<HashSet<String>> =
            telling_lines(LineKind::Deletion, [*hunk]).into_iter().filter(|(_, key)| is_other(key)).map(|(text, _)| pieces(text)).collect();
        telling_lines(LineKind::Addition, [*hunk]).into_iter().any(|(text, _)| {
            let words = pieces(text);
            let most = |texts: &[HashSet<String>]| texts.iter().map(|text| text.intersection(&words).count()).max().unwrap_or(0);
            others.is_empty() || most(&own) >= most(&others)
        })
    })
}
