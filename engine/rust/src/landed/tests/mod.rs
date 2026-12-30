//! The cases of the Mac, with the same answers.

mod arrival;
mod check;
mod decision;
mod folder;
mod history;
mod matrix;
mod scenarios;
mod title;

use super::facts::facts;
use super::history::{history, History};
use super::model::{FolderFacts, WorkRange};
use super::piece::{piece, PieceDetail, Wanted};
use super::pieces::{picture, Picture};
use super::reader::Reader;
use super::source::{Report, Source};
use super::survey;
use crate::checkpoints::Checkpoints;
use crate::error::Result;
use crate::git::read_folder;
use crate::git::worktrees::worktrees;
use crate::store::{Store, Trigger};
use crate::testing::{flush_left, Fixture};
use std::path::Path;
use std::time::{Duration, Instant};

/// Commits are ten minutes apart and start five days ago.
const WORDS: &str = r#"
B=$(dirname "$PWD")
[[ -f $B/clock ]] || print $(( $(date +%s) - 432000 )) > $B/clock
tick() { local c=$(( $(<$B/clock) + 600 )); print $c > $B/clock; export GIT_AUTHOR_DATE="@$c +0000" GIT_COMMITTER_DATE="@$c +0000"; }
commit() { tick; git add -A; git commit -q -m "$1"; }
merge() { tick; git merge -q --no-ff -m "Merge branch '$1'" $1 >/dev/null; }
squash() { tick; git merge -q --squash $1 >/dev/null; git commit -q -m "$2"; }
# Fails when nothing changed, so that a case cannot pass because its edit did not happen.
sub() { cp "$2" $B/before; perl -0pi -e "$1" "$2"; ! cmp -s "$2" $B/before; }
agent() { git -C $B/demo-repo worktree add -q -b $1 $B/$1 ${2:-main}; cd $B/$1; }
at() { cd $B/$1; }
main() { cd $B/demo-repo; }
# Changes that several cases use.
add_rate_limit() {
    sub 's/(    func logout)/    func isRateLimited(user: String, attempts: Int) -> Bool {\n        let limit = attemptsAllowed(for: user)\n        return attempts > limit\n    }\n\n$1/' src/auth.swift
}
add_discount() {
    sub 's/(def load)/def discount(items, percent):\n    amount = total(items) * percent \/ 100\n    return round(amount, 2)\n\n$1/' "${1:-src/cart.py}"
}
add_refund() {
    print -rl -- 'from cart import total' '' 'def refund(order):' '    value = total(order["items"])' '    order["state"] = "refunded"' '    return value' > src/refund.py
}
change_expiry() { sub 's/3600/7200/' src/auth.swift; }
"#;

const START: &str = r#"
git init -q -b main .
mkdir -p src docs scripts assets
cat > src/auth.swift <<'X'
import Foundation

struct Session {
    let token: String
    let expires: Date
}

final class AuthService {
    private var sessions: [String: Session] = [:]

    func login(user: String, password: String) throws -> Session {
        guard password.count > 3 else { throw AuthError.weakPassword }
        let session = Session(token: UUID().uuidString, expires: Date().addingTimeInterval(3600))
        sessions[user] = session
        return session
    }

    func logout(user: String) {
        sessions[user] = nil
    }

    func legacyCheck(user: String) -> Bool {
        let known = sessions.keys.contains(user)
        return known
    }
}

enum AuthError: Error {
    case weakPassword
}
X
cat > src/cart.py <<'X'
import json
import os

TAX = 0.06

def total(items):
    result = 0
    for item in items:
        result += item["price"] * item["count"]
    return result

def with_tax(items):
    return total(items) * (1 + TAX)

def load(path):
    with open(path) as handle:
        return json.load(handle)

def save(path, items):
    with open(path, "w") as handle:
        json.dump(items, handle)
X
cat > src/api.js <<'X'
import { request } from "./http";

export function getUser(id) {
  return request("/users/" + id);
}

export function listOrders(user) {
  return request("/orders?user=" + user);
}

export function ping() {
  return request("/ping");
}
X
cat > config.json <<'X'
{
  "name": "demo",
  "timeout": 30,
  "retries": 3,
  "cacheSeconds": 60,
  "logLevel": "info"
}
X
cat > docs/guide.md <<'X'
# Guide

Install the tool and run it.

## Setup

Copy the sample file and edit it.

## Usage

Start with the ping command.
X
print -r -- '#!/bin/sh' > scripts/deploy.sh; print -r -- 'echo deploying the service' >> scripts/deploy.sh
head -c 3000 /dev/zero | tr '\0' '\1' > assets/logo.bin; printf '\0\0\0' >> assets/logo.bin
commit 'Start the project'
"#;

struct Setup {
    // Closed before the folder with its database goes.
    store: Store,
    fixture: Fixture,
}

impl Setup {
    fn new(script: &str) -> Setup {
        Setup::with(START, script)
    }

    fn with(start: &str, script: &str) -> Setup {
        let fixture = Fixture::new("landed", "demo-repo", WORDS);
        let store = Store::open(&fixture.base.path().join("store")).expect("there is a store");
        let setup = Setup { store, fixture };
        setup.run(&format!("{start}\n{}", flush_left(script)));
        setup
    }

    fn run(&self, script: &str) -> String {
        self.fixture.run("demo-repo", script)
    }

    fn path(&self, folder: &str) -> String {
        self.fixture.path(folder)
    }

    fn commit(&self, name: &str) -> String {
        self.run(&format!("git rev-parse '{name}'"))
    }

    fn keep(&self, folder: &str) {
        let worktree = read_folder(&self.path(folder)).unwrap().worktree;
        Checkpoints { store: &self.store }.capture(&worktree, Trigger::Manual, Some("Before lunch"), &[]).unwrap();
    }

    fn check(&self, target: Option<&str>) -> Result<Report> {
        // Enough also on a computer that has a lot of other work.
        self.check_within(target, 300.0)
    }

    fn check_within(&self, target: Option<&str>, seconds: f64) -> Result<Report> {
        survey::check(worktrees(&self.path("demo-repo"))?, target, seconds, &self.store)
    }

    fn history(&self, report: &Report) -> History {
        let place = self.path("demo-repo");
        history(&Reader::new(Path::new(&place), Instant::now() + Duration::from_secs(300)), report).unwrap()
    }

    fn try_facts(&self, folder: &str, target: Option<&str>, range: &WorkRange) -> Result<FolderFacts> {
        facts(&read_folder(&self.path(folder))?, target, range, false, 300.0)
    }

    fn facts(&self, folder: &str) -> FolderFacts {
        self.try_facts(folder, None, &WorkRange::default()).unwrap()
    }

    fn facts_of(&self, folder: &str, range: &WorkRange) -> FolderFacts {
        self.try_facts(folder, None, range).unwrap()
    }

    fn piece(&self, id: &str) -> Result<PieceDetail> {
        piece(&Wanted { id, target: None, start: None, seconds: 300.0 }, worktrees(&self.path("demo-repo"))?, &self.store)
    }

    fn picture(&self, folder: &str) -> Picture {
        picture(&self.path(folder), None, 300.0, &self.store).unwrap()
    }
}

fn since(start: &str) -> WorkRange {
    WorkRange { start: Some(start.to_string()), ..WorkRange::default() }
}

fn only(start: Option<&str>, paths: &[&str]) -> WorkRange {
    WorkRange { start: start.map(str::to_string), paths: Some(paths.iter().map(|path| path.to_string()).collect()), tip: None }
}

fn source<'a>(report: &'a Report, name: &str) -> &'a Source {
    report.sources.iter().find(|source| source.name == name).unwrap_or_else(|| panic!("no source {name}"))
}

fn paths(facts: &FolderFacts) -> Vec<&str> {
    facts.files.iter().map(|file| file.path.as_str()).collect()
}
