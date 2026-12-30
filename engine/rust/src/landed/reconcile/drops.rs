//! Follows a permission or an exact change to the target, and finds the merge that left it out.

use super::history::{Checked, FileState, History, Route, Step};
use super::text::{Blocks, Text};
use super::Crossing;
use std::collections::HashSet;
use std::rc::Rc;

/// Merges into merges are followed this deep.
const DEEPEST: usize = 20;

/// The merge that left something out, and the file as it was after it.
pub struct LeftOut {
    pub step: Step,
    pub state: Option<FileState>,
    /// The way on which the merge was found.
    pub route: Rc<Route>,
}

/// The one of two modes that the work gave to a file, and the one from before.
#[derive(Clone, Copy)]
pub struct Modes<'a> {
    pub old: &'a str,
    pub new: &'a str,
}

/// The newest merge that put the old permissions back. When somebody repaired that and took the new ones away later, there
/// is none.
pub fn find_mode(history: &mut History, crossing: &Crossing, start: &FileState, modes: Modes, route: &Rc<Route>, depth: usize) -> Checked<Option<LeftOut>> {
    if depth >= DEEPEST {
        return Ok(None);
    }
    let states = history.trace(start, &route.steps)?;
    if states.last().and_then(Option::as_ref).is_none_or(|state| state.mode != modes.old) {
        return Ok(None);
    }
    let mut previous = modes.new;
    let mut found = None;
    for (step, state) in route.steps.iter().zip(&states) {
        let now = state.as_ref().map_or(previous, |state| &state.mode);
        if now == modes.new {
            found = None;
        } else if previous == modes.new {
            found = None;
            if now == modes.old && crossing.merges.contains_key(&step.oid) {
                found = Some(LeftOut { step: step.clone(), state: state.clone(), route: route.clone() });
            } else if now == modes.old {
                let path = state.as_ref().map_or(&start.path, |state| &state.path);
                for other in step.others.iter().filter(|other| route.members.contains(*other)) {
                    if history.file_in_parent(other, &step.oid, path)?.is_none_or(|there| there.mode != modes.old) {
                        continue;
                    }
                    let Some(route) = history.route(&crossing.start, other)? else { continue };
                    found = find_mode(history, crossing, start, modes, &route, depth + 1)?;
                    if found.is_some() {
                        break;
                    }
                }
            }
        }
        previous = now;
    }
    Ok(found)
}

/// The same for the lines of a change. `states` are those of the file along the route.
pub fn find_change(
    history: &mut History, crossing: &Crossing, start: (&FileState, &Text), blocks: &Blocks, route: &Rc<Route>, states: &[Option<FileState>], depth: usize,
) -> Checked<Option<LeftOut>> {
    if depth >= DEEPEST {
        return Ok(None);
    }
    let mut had_new = blocks.has_new(start.1);
    let mut found = None;
    for (step, state) in route.steps.iter().zip(states) {
        history.check()?;
        let Some(state) = state else { return Ok(None) };
        let Some(text) = history.text(&state.oid)? else { return Ok(None) };
        let has_new = blocks.has_new(&text);
        if has_new {
            found = None;
        } else if had_new {
            found = None;
            let has_old = blocks.has_old(&text);
            if has_old && crossing.merges.contains_key(&step.oid) {
                found = Some(LeftOut { step: step.clone(), state: Some(state.clone()), route: route.clone() });
            } else if has_old {
                for other in step.others.iter().filter(|other| route.members.contains(*other)) {
                    let Some(there) = history.file_in_parent(other, &step.oid, &state.path)? else { continue };
                    if history.text(&there.oid)?.is_none_or(|text| blocks.has_new(&text)) {
                        continue;
                    }
                    let Some(route) = history.route(&crossing.start, other)? else { continue };
                    let states = history.trace(start.0, &route.steps)?;
                    found = find_change(history, crossing, start, blocks, &route, &states, depth + 1)?;
                    if found.is_some() {
                        break;
                    }
                }
            }
        }
        had_new = has_new;
    }
    Ok(found)
}

/// Whether the work itself took its permissions back in a later stretch, and not a merge with others.
pub fn is_mode_undone_by_own(history: &mut History, tip: (&str, &FileState), end: &str, later: &HashSet<String>, depth: usize) -> Checked<bool> {
    let new = &tip.1.mode;
    let Some(route) = (if depth < DEEPEST { history.route(tip.0, end)? } else { None }) else { return Ok(false) };
    let states = history.trace(tip.1, &route.steps)?;
    if states.last().and_then(Option::as_ref).is_none_or(|state| state.mode == *new) {
        return Ok(false);
    }
    let mut previous = new;
    let mut is_undone = false;
    for (step, state) in route.steps.iter().zip(&states) {
        let now = state.as_ref().map_or(previous, |state| &state.mode);
        if now == new {
            is_undone = false;
        } else if previous == new {
            let path = state.as_ref().map_or(&tip.1.path, |state| &state.path);
            is_undone = later.contains(&step.oid);
            let (mut from_own, mut from_others) = (false, false);
            for other in step.others.iter().filter(|_| is_undone) {
                if history.file_in_parent(other, &step.oid, path)?.is_none_or(|there| there.mode != *now) {
                    continue;
                }
                let is_own = route.members.contains(other) && is_mode_undone_by_own(history, tip, other, later, depth + 1)?;
                (from_own, from_others) = (from_own || is_own, from_others || !is_own);
            }
            is_undone = is_undone && (from_own || !from_others);
        }
        previous = now;
    }
    Ok(is_undone)
}

/// The same for the lines of a change.
pub fn is_change_undone_by_own(
    history: &mut History, tip: (&str, &FileState, &Text), blocks: &Blocks, end: &str, later: &HashSet<String>, depth: usize,
) -> Checked<bool> {
    let Some(route) = (if depth < DEEPEST { history.route(tip.0, end)? } else { None }) else { return Ok(false) };
    let states = history.trace(tip.1, &route.steps)?;
    let Some(Some(last)) = states.last() else { return Ok(false) };
    if history.text(&last.oid)?.is_none_or(|text| blocks.has_new(&text)) {
        return Ok(false);
    }
    let mut had_new = blocks.has_new(tip.2);
    let mut is_undone = false;
    for (step, state) in route.steps.iter().zip(&states) {
        let Some(state) = state else { return Ok(false) };
        let Some(text) = history.text(&state.oid)? else { return Ok(false) };
        let has_new = blocks.has_new(&text);
        if has_new {
            is_undone = false;
        } else if had_new {
            is_undone = later.contains(&step.oid);
            let (mut from_own, mut from_others) = (false, false);
            for other in step.others.iter().filter(|_| is_undone) {
                let Some(there) = history.file_in_parent(other, &step.oid, &state.path)? else { continue };
                let Some(text) = history.text(&there.oid)?.filter(|text| !blocks.has_new(text)) else { continue };
                if route.members.contains(other) {
                    let is_own = is_change_undone_by_own(history, tip, blocks, other, later, depth + 1)?;
                    (from_own, from_others) = (from_own || is_own, from_others || !is_own);
                } else {
                    from_others |= blocks.has_old(&text);
                }
            }
            is_undone = is_undone && (from_own || !from_others);
        }
        had_new = has_new;
    }
    Ok(is_undone)
}
