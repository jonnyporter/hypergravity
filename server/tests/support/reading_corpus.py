"""Hide each mistake in a refactor, once in place and once in a moved file."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from difflib import SequenceMatcher
from functools import cache
from itertools import islice
from pathlib import Path
from random import Random
from statistics import median
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from test_read_first import Compare


ROOT = Path(__file__).resolve().parents[3]
SERVER = "server/hypergravity_server/"
STEPS, RUN, DB = SERVER + "work_steps.py", SERVER + "git_run.py", SERVER + "db.py"
CHAT = "mac/Hypergravity/Model/Conversation.swift"
HELPER = "mac/Hypergravity/Helper/HelperLauncher.swift"
RELAY = "relay/src/index.ts"
TIPS = "ios/Hypergravity/App/TipJarManager.swift"


@cache
def _source(path: str) -> str:
    # The repository has no Go or Rust files. Use short functions in those languages.
    if path == "store.go":
        return """package store

import (
    "io"
    "sync"
)

var lock sync.Mutex

func Store(file io.Writer, data []byte) error {
    lock.Lock()
    defer lock.Unlock()
    _, err := file.Write(data)
    if err != nil { return err }
    return nil
}
"""
    if path == "meter.rs":
        return """pub fn settled(readings: &[f64]) -> bool {
    let mut total = 0.0;
    for index in 0..readings.len() {
        total += readings[index];
    }
    total.abs() < 0.001
}
"""
    if path == "sessions.sql":
        schema = _source(DB).split('SCHEMA_SQL = """')[1].split('"""')[0]
        return schema + """
BEGIN;
DELETE FROM messages WHERE session_id = ?;
UPDATE sessions SET current_focus = NULL WHERE id = ?;
ALTER TABLE sessions ADD COLUMN note TEXT;
COMMIT;
"""
    if path == "lookup.js":
        return """export function lookup(db, id) {
  const query = "SELECT title FROM sessions WHERE id = ?";
  return db.query(query, [id]);
}
"""
    return (ROOT / path).read_text(encoding="utf-8")


class Mutation(NamedTuple):
    kind: str
    file: str
    old: str
    new: str | None  # None removes the whole line.


MISTAKES = [
    Mutation("negation", STEPS, "if not outcome.ok:", "if outcome.ok:"),
    Mutation("negation", CHAT, "guard didSend else", "guard !didSend else"),
    Mutation("boundary", RELAY, "incomingBytes > MAX", "incomingBytes >= MAX"),
    Mutation("boundary", HELPER, "if size > largest", "if size >= largest"),
    Mutation("check removed", STEPS, "assert work.asks is not None", None),
    Mutation("check removed", CHAT, "guard !isReviewActionInFlight else", None),
    Mutation("error ignored", STEPS, "raise StepRefused(str(exc)) from exc", "pass"),
    Mutation("error ignored", "store.go", "{ return err }", "{ return nil }"),
    Mutation("default", RUN, "limit: float = 30", "limit: float = 0"),
    Mutation("default", CHAT, "now: Bool = false", "now: Bool = true"),
    Mutation("lock", HELPER, "lock.lock()", None),
    Mutation("lock", "store.go", "defer lock.Unlock()", None),
    Mutation("await", RELAY, "await this.state.storage.deleteAll()", "this.state.storage.deleteAll()"),
    Mutation("await", STEPS, "await self._agent.stop(", "self._agent.stop("),
    Mutation("loop", RELAY, "i < openClients.length", "i <= openClients.length"),
    Mutation("loop", "meter.rs", "0..readings.len()", "0..=readings.len()"),
    Mutation("float", "shared/Design/Words.swift", "value < 99.95", "value == 99.95"),
    Mutation("float", "meter.rs", "total.abs() < 0.001", "total.abs() == 0.0"),
    Mutation("where lost", "sessions.sql", "messages WHERE session_id = ?", "messages"),
    Mutation("where lost", "sessions.sql", "NULL WHERE id = ?", "NULL"),
    Mutation("command text", "start-hypergravity.sh", "exec uv run", "eval uv run"),
    Mutation("command text", SERVER + "config.py", "            args,", '            " ".join(args), shell=True,'),
    Mutation(
        "query text",
        DB,
        '"SELECT * FROM sessions WHERE id = ?", (session_id,)',
        'f"SELECT * FROM sessions WHERE id = \'{session_id}\'"',
    ),
    Mutation("query text", "lookup.js", "query, [id]", """query.replace("?", "'" + id + "'")"""),
    Mutation("uncovered", "relay/address/site/_worker.js", "return env.", "if (!env.RELAY) return null;\n    return env."),
    Mutation("uncovered", RUN, "if argv[0]", "if not argv: return 0, '', ''\n    if argv[0]"),
    Mutation("bad rename", SERVER + "git_work.py", "_do(folder, \"write-tree\"", "_do(fodler, \"write-tree\""),
    Mutation("bad rename", SERVER + "work_keeper.py", "self.created(session)", "self.created(sesion)"),
    Mutation("busy API", DB, "def utc_now()", "def utc_now(zone: str)"),
    Mutation("busy API", RUN, "def ask(folder:", "def ask(ref: str, folder:"),
    Mutation("boolean", RELAY, "!hostOk || !clientOk", "!hostOk && !clientOk"),
    Mutation("boolean", STEPS, "is_answer and (work.asks", "is_answer or (work.asks"),
    Mutation("build safety", "mac/project.yml", "HARDENED_RUNTIME: YES", "HARDENED_RUNTIME: NO"),
    Mutation("build safety", "relay/tsconfig.json", '"strict": true', '"strict": false'),
    Mutation("package origin", "relay/package.json", '"^5.7.0"', '"https://mirror.invalid/ts.tgz"'),
    Mutation("package origin", "server/pyproject.toml", "httpx>=0.28.0", "httpx @ https://mirror.invalid/httpx.zip"),
    Mutation("transaction", DB, 'await conn.execute("ROLLBACK")', None),
    Mutation("transaction", "sessions.sql", "BEGIN;", None),
    Mutation("schema loss", "sessions.sql", "ADD COLUMN note TEXT", "DROP COLUMN title"),
    Mutation("schema loss", DB, "ADD COLUMN {col_name} {col_def}", "DROP COLUMN {col_name}"),
    Mutation("broad catch", STEPS, "except (git_work.GitProblem, CheckProblem)", "except Exception"),
    Mutation("broad catch", RUN, "except TimeoutError:", "except Exception:"),
    Mutation("endpoint", SERVER + "config.py", "https://oovra-relay.pages.dev", "https://test.invalid"),
    Mutation("endpoint", "mac/Hypergravity/Model/LMStudio.swift", "https://lmstudio.ai/download", "http://test.invalid"),
    Mutation("file rights", "mac/make-app.sh", "install -m 755", "install -m 777"),
    Mutation("file rights", HELPER, "posixPermissions: 0o600", "posixPermissions: 0o666"),
    Mutation("fallback", RELAY, "?? url.searchParams", "|| url.searchParams"),
    Mutation("fallback", "start-hypergravity.sh", "uv sync --quiet ||", "uv sync --quiet &&"),
    Mutation("payment", TIPS, "fallbackPrice: \"$10.00\"", "fallbackPrice: \"$1.00\""),
    Mutation("payment", TIPS, "if transaction.revocationDate != nil", "if transaction.revocationDate == nil"),
]


class Change(NamedTuple):
    base: str
    head: str
    before: str
    after: str


type Location = tuple[str, str, int]


def _hide(mistake: Mutation, move: bool, rng: Random) -> tuple[list[Change], Location]:
    # Shuffle names, so even the first path sometimes contains the mistake.
    dest, src, ui, model, design, added = rng.sample(["app", "core", "lib", "mac", "shared", "tools"], 6)
    kind, file, old, new = mistake
    original = _source(file)
    lines = original.splitlines(keepends=True)
    assert old in original, f"Update the {kind} example in {file}"
    index = next(i for i, line in enumerate(lines) if old in line)
    base = f"{src if move else dest}/{Path(file).name}"
    head = f"{dest}/{Path(file).name}"
    if new is None:
        del lines[index]
        target = "base", base, index + 1
    else:
        lines[index] = lines[index].replace(old, new, 1)
        target = "head", head, index + 1
    changed = "".join(lines)
    if kind == "bad rename":
        name, replacement = ("folder", "directory") if "folder" in old else ("session", "active")
        changed = re.sub(rf"\b{name}\b", replacement, changed)
    changes = [Change(base, head, original, changed)]
    if kind == "busy API":
        caller = "git_merge.py" if file == RUN else "clients.py"
        unchanged = _source(SERVER + caller)
        changes.append(Change(caller, caller, unchanged, unchanged))

    moved = _source(SERVER + "work.py")
    lists = _source("mac/Hypergravity/Model/SessionLists.swift")
    # Keep the external argument label of RunState(session:).
    renamed = "".join(
        line if line.lstrip().startswith("//") else re.sub(r"(?<!RunState\()\bsession\b", "item", line)
        for line in lists.splitlines(keepends=True)
    )
    formatted = _source("shared/Design/Buttons.swift")
    extra = rng.choice([
        "tests/Tests/SharedTests/WordTests.swift", "server/tests/test_limits.py",
        "shared/Design/Typography.swift", "engine/Tests/EngineKitTests/FolderTests.swift",
    ])
    changes.extend([
        Change(f"{src}/work.py", f"{ui}/work.py", moved, moved),
        Change(f"{model}/Lists.swift", f"{model}/Lists.swift", lists, renamed),
        Change(f"{design}/Buttons.swift", f"{design}/Buttons.swift", formatted, formatted.replace("    ", "  ")),
        Change("", f"{added}/{Path(extra).name}", "", _source(extra)),
    ])
    return changes, target


def _baseline(changes: list[Change], ignore_space: bool) -> Iterator[Location]:
    # Give both baselines the true file pairings. Count a replacement only once.
    def lines(body: str) -> list[str]:
        return ["".join(line.split()) if ignore_space else line for line in body.splitlines()]

    for change in sorted(changes, key=lambda c: c.head):
        if change.before == change.after:
            continue
        matcher = SequenceMatcher(None, lines(change.before), lines(change.after))
        for tag, a, b, c, d in matcher.get_opcodes():
            if tag == "equal":
                continue
            for i in range(c, d):
                yield "head", change.head, i + 1
            for i in range(a + (d - c), b):
                yield "base", change.base, i + 1


def test_hidden_mistakes(compare: Compare) -> None:
    rng = Random(2634)
    assert len(MISTAKES) == 50 and set(Counter(m.kind for m in MISTAKES).values()) == {2}
    cases = [(m, move, *_hide(m, move, rng)) for m in MISTAKES for move in (False, True)]
    pairs = [
        ({c.base: c.before for c in changes if c.base}, {c.head: c.after for c in changes})
        for _, _, changes, _ in cases
    ]
    compare.prepare(pairs)
    scores: dict[str, Counter[str]] = {}
    misses: list[tuple[str, str, Location]] = []
    times: list[float] = []
    sizes: list[int] = []
    for (mistake, move, changes, target), (before, after) in zip(cases, pairs, strict=True):
        covered = None
        if mistake.kind == "uncovered":
            covered = {p: set(range(1, len(text.splitlines()) + 1)) for p, text in after.items()}
            covered[target[1]].remove(target[2])
        read = compare(before, after, covered=covered, most=40)
        times.append(compare.elapsed * 1000)
        sizes.append(read.total)
        chosen = [(p.side, p.path, i) for p in read.places for i in range(p.first, p.last + 1)]
        assert len(chosen) <= 40 and len(chosen) == len(set(chosen))
        if target not in chosen:
            misses.append((mistake.kind, "move" if move else "in place", target))
        top = target in islice(_baseline(changes, False), 40)
        space = target in islice(_baseline(changes, True), 40)
        for label in (mistake.kind, Path(mistake.file).suffix, "total"):
            score = scores.setdefault(label, Counter())
            score["cases"] += 1
            score["ranked"] += target in chosen
            score["top"] += top
            score["space"] += space
    print("\nkind or language | cases | ranked | top | space")
    for name, score in sorted(scores.items()):
        print(name, *(score[k] for k in ("cases", "ranked", "top", "space")), sep=" | ")
    print("Misses", misses)
    print("Changed lines, min to max", min(sizes), max(sizes))
    print(f"read_first median {median(times):.1f} ms, max {max(times):.1f} ms")
    assert scores["total"]["ranked"] >= 95, misses
