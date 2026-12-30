//! The work that arrived in a project.

use super::facts::{deadline, seconds_until, Commit};
use super::question::{needed, Question};
use super::{answer, Answer, Core};
use crate::date::Date;
use crate::error::{Error, Result};
use crate::git::worktrees::worktrees;
use crate::git::{places, Places, Worktree};
use crate::landed;
use crate::landed::model::{ArrivalState, ChangeKind, LandedFinding, LandedLineKind, WorkRange};
use crate::landed::piece::{unread, PieceDetail, Wanted};
use crate::landed::pieces::{count_files, Picture, Piece, PieceKind, Stage};
use crate::landed::reconcile::{has_ignorant_merge, reconcile_arrival, CheckStop};
use crate::landed::source::SourceKind;
use crate::path;
use crate::task;
use regex::Regex;
use serde::Serialize;
use std::sync::OnceLock;
use std::time::Instant;

const MOST_LANDED: usize = 100;
const WEEK: f64 = 7.0 * 86400.0;

#[derive(Serialize)]
struct ClashAnswer {
    /// The other piece.
    piece: String,
    files: Vec<String>,
}

#[derive(Serialize)]
struct PieceInProject {
    id: String,
    kind: &'static str,
    /// Left out when neither its commits nor its branch say what it is.
    #[serde(skip_serializing_if = "Option::is_none")]
    title: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    branch: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    folder: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    agent: Option<&'static str>,
    stage: &'static str,
    #[serde(skip_serializing_if = "Option::is_none")]
    clash: Option<ClashAnswer>,
    commits: usize,
    open_files: usize,
    lost_lines: usize,
    lost_files: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    landed_at: Option<Date>,
    #[serde(skip_serializing_if = "Option::is_none")]
    tip: Option<String>,
    changed_later: bool,
    is_complete: bool,
}

impl PieceInProject {
    fn new(piece: Piece) -> PieceInProject {
        PieceInProject {
            id: piece.id,
            kind: piece.kind.word(),
            title: piece.title,
            branch: piece.branch,
            folder: piece.folder.map(|folder| path::real(&folder)),
            agent: piece.agent.map(|agent| agent.word()),
            stage: piece.stage.word(),
            clash: piece.clash.map(|clash| ClashAnswer { piece: clash.other, files: clash.paths }),
            commits: piece.commits,
            open_files: piece.open_files,
            lost_lines: piece.lost_lines,
            lost_files: piece.lost_files,
            landed_at: piece.landed_at,
            tip: piece.tip,
            changed_later: piece.is_changed_later,
            is_complete: piece.is_complete,
        }
    }
}

#[derive(Serialize)]
struct Project {
    root: String,
    target: String,
    target_tip: Commit,
    pieces: Vec<PieceInProject>,
    /// Older ones that landed and are not listed.
    more_landed: usize,
    landed_this_week: usize,
    #[serde(skip_serializing_if = "Option::is_none")]
    last_merge: Option<Commit>,
    is_complete: bool,
}

impl Project {
    fn new(picture: Picture, root: &str) -> Project {
        let now = Date::now();
        let landed = || picture.pieces.iter().filter(|piece| piece.stage == Stage::Landed);
        let more_landed = landed().count().saturating_sub(MOST_LANDED);
        let is_new = |piece: &&Piece| piece.landed_at.is_some_and(|date| now.seconds_since(date) < WEEK);
        Project {
            root: path::real(root),
            more_landed,
            landed_this_week: landed().filter(is_new).count(),
            target: picture.target,
            target_tip: Commit::new(picture.target_commit),
            last_merge: picture.last_merge.map(Commit::new),
            is_complete: picture.is_complete,
            // The ones that landed come last, the newest first.
            pieces: picture.pieces.iter().take(picture.pieces.len() - more_landed).cloned().map(PieceInProject::new).collect(),
        }
    }
}

pub fn project(core: &Core, question: &Question) -> Result<Answer> {
    let deadline = deadline(question, 60.0);
    let path = question.place()?;
    let mut picture = landed::pieces::picture(path, question.target.as_deref(), seconds_until(deadline), &core.store)?;
    let Places { root, git_dir, common_dir } = places(path)?;
    let main = Worktree {
        id: root.clone(),
        name: path::name(&root),
        is_main: git_dir == common_dir,
        root,
        git_dir,
        common_dir,
        branch: None,
        head: None,
    };

    // Reconcile pieces whose commits crossed an ignorant merge so `project` agrees with `facts` and `piece`.
    for index in 0..picture.pieces.len() {
        task::check()?;
        if Instant::now() >= deadline {
            picture.is_complete = false;
            break;
        }
        match reconciled(&picture.pieces[index], &main, question.target.as_deref(), &picture.target_commit.oid, deadline)? {
            Again::Same => {}
            Again::Changed(piece) => {
                picture.is_complete &= piece.is_complete;
                picture.pieces[index] = *piece;
            }
            Again::NoTime => {
                picture.is_complete = false;
                break;
            }
        }
    }
    picture.sort();
    answer(&Project::new(picture, &main.root))
}

/// What a second look at a piece says.
enum Again {
    Same,
    Changed(Box<Piece>),
    NoTime,
}

fn reconciled(piece: &Piece, main: &Worktree, target: Option<&str>, target_tip: &str, deadline: Instant) -> Result<Again> {
    let is_settled = matches!(piece.stage, Stage::Lost | Stage::Unclear | Stage::Landed);
    let Some(tip) = piece.tip.as_ref().filter(|_| is_settled && piece.open_files == 0 && matches!(piece.kind, PieceKind::Folder | PieceKind::Branch)) else {
        return Ok(Again::Same);
    };
    match has_ignorant_merge(&main.root, tip, target_tip, deadline) {
        Ok(true) => {}
        Ok(false) | Err(CheckStop::TooLarge) => return Ok(Again::Same),
        Err(CheckStop::TimeLimit) => return Ok(Again::NoTime),
        Err(CheckStop::Other(error)) => return Err(error),
    }
    let left = seconds_until(deadline);
    if left <= 0.0 {
        return Ok(Again::NoTime);
    }
    // The commits are asked about directly, so that no time goes into reading files.
    let folder = unread(&Worktree { branch: piece.branch.clone(), head: Some(tip.clone()), ..main.clone() });
    let range = WorkRange { tip: Some(tip.clone()), ..WorkRange::default() };
    let mut facts = match landed::facts(&folder, target, &range, true, left) {
        Ok(facts) => facts,
        Err(error) if error.is_stop() => return Err(error),
        Err(Error::TimedOut { .. }) => return Ok(Again::NoTime),
        Err(_) => return Ok(Again::Same),
    };
    if facts.arrival.is_complete {
        reconcile_arrival(&mut facts, None, deadline)?;
    }
    let arrival = facts.arrival;
    let mut updated = piece.clone();
    if !arrival.is_complete {
        updated.is_complete = false;
        if updated.stage == Stage::Landed {
            (updated.stage, updated.landed_at, updated.is_changed_later) = (Stage::Unclear, None, false);
        }
        return Ok(Again::Changed(Box::new(updated)));
    }
    match arrival.state {
        ArrivalState::Lost => (updated.stage, updated.landed_at) = (Stage::Lost, None),
        ArrivalState::Unclear => (updated.stage, updated.landed_at) = (Stage::Unclear, None),
        ArrivalState::Arrived => {
            updated.stage = Stage::Landed;
            updated.landed_at = updated.landed_at.or(arrival.arrived_with.map(|commit| commit.date));
        }
        ArrivalState::Open | ArrivalState::Nothing => return Ok(Again::Same),
    }
    let missing = || arrival.findings.iter().filter(|finding| finding.is_gone());
    updated.lost_lines = missing().map(|finding| finding.count).sum();
    updated.lost_files = count_files(missing());
    updated.is_changed_later = updated.stage == Stage::Landed && arrival.changed > 0;
    Ok(Again::Changed(Box::new(updated)))
}

/// Lines of one place in a file that are not in the target any more.
#[derive(Serialize)]
struct Lost {
    path: String,
    kind: &'static str,
    /// Where they were, in the file as this work had it.
    #[serde(skip_serializing_if = "Option::is_none")]
    line: Option<usize>,
    lines: Vec<String>,
    /// How many more there are than the ones that are listed.
    #[serde(skip_serializing_if = "Option::is_none")]
    more_lines: Option<usize>,
    /// The other way round: this work deleted them, and they are there again.
    is_back: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    lost_in: Option<Commit>,
}

impl Lost {
    /// One hunk can hold both an added or replaced group and a separate one that only deletes. Two entries keep the deleted
    /// lines visible with `is_back` instead of counting them as more lines.
    fn entries(finding: &LandedFinding) -> Vec<Lost> {
        let missing = || finding.lines.iter().enumerate().filter(|(_, line)| line.is_missing);
        if finding.omitted_lines == 0 {
            let (mut added, mut removed) = (Vec::new(), Vec::new());
            let indices: Vec<usize> = (0..finding.lines.len()).collect();
            for group in indices.split(|index| finding.lines[*index].kind == LandedLineKind::Context) {
                let of = |kind| group.iter().copied().filter(move |index| finding.lines[*index].is_missing && finding.lines[*index].kind == kind);
                if of(LandedLineKind::Added).next().is_some() {
                    added.extend(of(LandedLineKind::Added));
                } else {
                    removed.extend(of(LandedLineKind::Removed));
                }
            }
            if !added.is_empty() && !removed.is_empty() && added.len() + removed.len() == finding.count {
                return vec![Lost::new(finding, finding.kind, false, &added, None), Lost::new(finding, ChangeKind::DeletedLines, true, &removed, None)];
            }
        }
        let is_back = if missing().next().is_none() {
            finding.kind == ChangeKind::DeletedLines
        } else {
            missing().all(|(_, line)| line.kind == LandedLineKind::Removed)
        };
        let shown: Vec<usize> = missing().filter(|(_, line)| is_back || line.kind != LandedLineKind::Removed).map(|(index, _)| index).collect();
        let more = Some(finding.count.saturating_sub(shown.len())).filter(|more| *more > 0);
        let mut entry = Lost::new(finding, finding.kind, is_back, &shown, more);
        entry.line = missing().next().and_then(|(first, _)| line_number(finding, is_back, first));
        vec![entry]
    }

    fn new(finding: &LandedFinding, kind: ChangeKind, is_back: bool, indices: &[usize], more_lines: Option<usize>) -> Lost {
        Lost {
            path: finding.path.clone(),
            kind: kind.word(),
            line: indices.first().and_then(|first| line_number(finding, is_back, *first)),
            lines: indices.iter().map(|index| finding.lines[*index].text.clone()).collect(),
            more_lines,
            is_back,
            lost_in: finding.later_commit.clone().map(Commit::new),
        }
    }
}

/// `@@ -12,7 +12,9 @@` counts the lines before and after. The deleted ones are only in the first.
fn line_number(finding: &LandedFinding, is_back: bool, index: usize) -> Option<usize> {
    static HEADER: OnceLock<Regex> = OnceLock::new();
    let header = HEADER.get_or_init(|| Regex::new(r"^@@ -(\d+)(?:,\d+)? \+(\d+)").expect("the pattern is right"));
    let start: usize = header.captures(&finding.header)?[if is_back { 1 } else { 2 }].parse().ok()?;
    let other = if is_back { LandedLineKind::Added } else { LandedLineKind::Removed };
    Some(start + finding.lines[..index].iter().filter(|line| line.kind != other).count())
}

#[derive(Serialize)]
struct PieceAnswer {
    id: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    branch: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    folder: Option<String>,
    state: &'static str,
    commits: Vec<Commit>,
    lost: Vec<Lost>,
    #[serde(skip_serializing_if = "Option::is_none")]
    landed_by: Option<Commit>,
    /// What merging it would do. Left out where only the lines are compared, as for a stash.
    #[serde(skip_serializing_if = "Option::is_none")]
    clash: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    files: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    added: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    removed: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    open_files: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    behind: Option<usize>,
    is_complete: bool,
}

impl PieceAnswer {
    fn new(detail: PieceDetail) -> PieceAnswer {
        let PieceDetail { source, facts, arrival, commits } = detail;
        let facts = facts.as_ref();
        let named = || Some(source.name.clone()).filter(|_| source.id.starts_with("branch:"));
        PieceAnswer {
            branch: if matches!(source.kind, SourceKind::Worktree | SourceKind::Branch) { facts.and_then(|facts| facts.branch.clone()).or_else(named) } else { None },
            id: source.id,
            folder: source.folder.map(|folder| path::real(&folder)),
            state: arrival.state.word(),
            commits: commits.into_iter().map(Commit::counted).collect(),
            // What never arrived is still open, and then nothing counts as missing.
            lost: if arrival.missing == 0 { vec![] } else { arrival.findings.iter().filter(|finding| finding.is_gone()).flat_map(Lost::entries).collect() },
            landed_by: arrival.arrived_with.map(Commit::new),
            clash: facts.and_then(|facts| facts.clash.clone()),
            files: facts.map(|facts| facts.files.len()),
            added: facts.map(|facts| facts.files.iter().filter_map(|file| file.added).sum()),
            removed: facts.map(|facts| facts.files.iter().filter_map(|file| file.removed).sum()),
            open_files: facts.map(|facts| facts.open_files()),
            behind: facts.map(|facts| facts.behind),
            is_complete: arrival.is_complete && source.is_complete,
        }
    }
}

pub fn piece(core: &Core, question: &Question) -> Result<Answer> {
    let deadline = deadline(question, 60.0);
    let id = needed(question.piece.as_deref(), "a piece of work")?;
    let folders = worktrees(question.place()?)?;
    let wanted = Wanted { id, target: question.target.as_deref(), start: question.from.as_deref(), seconds: seconds_until(deadline) };
    let mut detail = landed::piece::piece(&wanted, folders, &core.store)?;
    if let Some(facts) = &mut detail.facts {
        if facts.open_files() == 0 && !facts.is_merging {
            reconcile_arrival(facts, None, deadline)?;
        }
        detail.arrival = facts.arrival.clone();
    }
    answer(&PieceAnswer::new(detail))
}
