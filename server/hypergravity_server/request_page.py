"""Build a self-contained pull request review page from true session facts."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import git_run, git_work
from .asked.judge import Changed, in_order
from .asked.pack import files_mark, said_in, words_mark
from .files import pages as files_pages
from .files.hiding import Values, looks_secret
from .files.net import get_global_values
from .git_run import GitProblem
from .hosts import ADAPTERS
from .hosts.base import clean_url
from .models import SessionSummary
from .platform import is_elsewhere
from .preview.proof import read_artifact
from .reading.folds import mechanical
from .reading.types import Reading
from .tests_guard.compare import _CODE as _TEST_CODE_EXTS
from .tests_guard.compare import _HELPS as _TEST_DIR_RE
from .tests_guard.compare import _collected as _is_collected_test
from .tests_guard.compare import _is_test
from .work import GuardFinding, ProofRecord, ReadFirst, WorkRecord, active_guard_findings
from .work_agreed import _fresh_values, _merge_net_values
from .work_checks import _git_bytes, _heap_paths, _is_candidate_test_path
from .work_details import project_name
from .work_review import _ephemeral_tree, _redact_review_secrets, _workspace_prefix, run_read_first

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .db import Database
    from .work_asked import WorkAsked
    from .work_keeper import WorkKeeper

logger = logging.getLogger(__name__)

MAX_LINES = 20_000
MAX_LOOK_BYTES = 6 * 1024 * 1024
_READ_FIRST_LINE_CAP = 6_000
# A file that is only in the cloud (SF_DATALESS); reading it would trigger a download.
_IS_ELSEWHERE = 0x40000000
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
_PLAIN_PATH_RE = re.compile(r"^[A-Za-z0-9._/@+=-]+$")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: ?(.*))?$")
_PRIVATE_KEY_START_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_PRIVATE_KEY_END_RE = re.compile(r"-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_FACTS_MARKER = '<script type="application/json" id="facts">__FACTS__</script>'
_CSP_MARKER = 'content="__CSP__"'
_STYLE_RE = re.compile(r"<style>(.*?)</style>", re.DOTALL)
_SCRIPT_RE = re.compile(r"<script>(.*?)</script>", re.DOTALL)

_DOC_EXTS = frozenset({
    ".md", ".mdx", ".markdown", ".rst", ".txt", ".adoc", ".org", ".rtf",
    ".pdf", ".docx", ".doc", ".odt",
})
_DOC_NAMES = frozenset({
    "readme", "license", "licence", "changelog", "changes", "contributing",
    "notice", "authors", "copying", "security",
})
_SETTINGS_EXTS = frozenset({
    ".json", ".jsonc", ".json5", ".yaml", ".yml", ".toml", ".ini", ".cfg",
    ".conf", ".properties", ".plist", ".xcconfig", ".editorconfig",
})
_SETTINGS_NAMES = frozenset({
    ".gitignore", ".gitattributes", ".gitmodules", ".dockerignore", ".editorconfig",
    ".npmrc", ".nvmrc", ".python-version", ".node-version", ".tool-versions",
    ".browserslistrc", ".prettierrc", ".eslintrc", ".babelrc",
    "makefile", "dockerfile", "cmakelists.txt", "procfile", "justfile",
    "vagrantfile", "gemfile", "podfile", "brewfile", "package.swift",
    "project.pbxproj", "go.mod",
})
_MADE_SUFFIXES = (".gen.ts", ".gen.tsx", ".gen.js", ".gen.py", ".generated.ts", ".generated.py")


@dataclass
class _Entry:
    status: str
    old_path: str | None
    path: str
    added: int
    removed: int
    is_binary: bool


def _sha256_b64(text: str) -> str:
    return base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode("ascii")


@cache
def _template() -> tuple[str, str, str]:
    """Load `pages/request.html` once and compute its exact inline CSP hashes."""
    html = (Path(__file__).with_name("pages") / "request.html").read_text(encoding="utf-8")
    styles = _STYLE_RE.findall(html)
    scripts = _SCRIPT_RE.findall(html)
    if len(styles) != 1 or len(scripts) != 1:
        raise RuntimeError("request.html must contain exactly one <style> and one <script> block.")
    if html.count(_CSP_MARKER) != 1 or html.count(_FACTS_MARKER) != 1:
        raise RuntimeError("request.html is missing its single CSP or facts placeholder.")
    policy = (
        "default-src 'none'; "
        "img-src data:; "
        f"style-src 'sha256-{_sha256_b64(styles[0])}'; "
        f"script-src 'sha256-{_sha256_b64(scripts[0])}'; "
        "base-uri 'none'; "
        "form-action 'none'"
    )
    rendered = html.replace(_CSP_MARKER, f'content="{policy}"', 1)
    before, after = rendered.split(_FACTS_MARKER, 1)
    return (
        before + '<script type="application/json" id="facts">',
        "</script>" + after,
        policy,
    )


def content_security_policy() -> str:
    """Return the Content-Security-Policy shared by the page meta tag and HTTP header."""
    return _template()[2]


def safe_filename(project: str, branch: str) -> str:
    """Return an ASCII attachment filename built from project and branch."""
    parts = []
    for raw in (project, branch):
        cleaned = _SAFE_NAME_RE.sub("-", raw.strip()).strip("-._")
        if cleaned:
            parts.append(cleaned)
    stem = "-".join(parts)[:80].strip("-._") or "pull-request"
    return f"{stem}.html"


def page_of(facts: Mapping[str, Any], words: Mapping[str, str]) -> str:
    """Embed `facts` and `words` inside the single `<script id="facts">` block."""
    prefix, suffix, _ = _template()
    payload = {**facts, "words": {k: str(v) for k, v in words.items()}}
    encoded = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    return f"{prefix}{encoded}{suffix}"


def _file_kind(status: str) -> str:
    code = status[:1].upper()
    if code in ("A", "C"):
        return "added"
    if code == "D":
        return "removed"
    if code == "R":
        return "renamed"
    return "changed"


def _head_lines(workspace_path: str, rel_path: str, limit: int = 6) -> tuple[str, ...]:
    full = os.path.join(workspace_path, rel_path)
    try:
        st = os.lstat(full)
        if not stat.S_ISREG(st.st_mode) or is_elsewhere(st):
            return ()
        with open(full, "rb") as handle:
            chunk = handle.read(4096)
        if b"\x00" in chunk:
            return ()
        return tuple(chunk.decode("utf-8", "replace").split("\n")[:limit])
    except OSError:
        return ()


def _read_head_lines_batch(workspace_path: str, paths: list[str]) -> dict[str, tuple[str, ...]]:
    return {path: _head_lines(workspace_path, path) for path in paths}


def _what_from_path(path: str) -> str | None:
    """Return `what` from path rules alone when file contents cannot change the answer."""
    norm = unicodedata.normalize("NFC", path)
    if looks_secret(norm):
        return "settings"
    if files_pages.kind_of(norm) == "picture":
        return "picture"
    lower = norm.lower()
    name = lower.rsplit("/", 1)[-1]
    if mechanical(norm, ()) or name.endswith(_MADE_SUFFIXES):
        return "made"
    if _TEST_DIR_RE.search(norm) or _is_candidate_test_path(norm):
        return None
    _, ext = os.path.splitext(name)
    stem = name.split(".", 1)[0]
    if ext in _DOC_EXTS or stem in _DOC_NAMES or lower.startswith(("docs/", "doc/")) or "/docs/" in lower:
        return "docs"
    if (
        ext in _SETTINGS_EXTS
        or name in _SETTINGS_NAMES
        or name.startswith(("dockerfile.", "tsconfig.", ".env"))
        or lower.startswith(".github/")
        or "/.github/" in lower
    ):
        return "settings"
    return None


def _classify_what(path: str, sample_lines: tuple[str, ...]) -> str:
    """Classify a changed file into code, test, docs, settings, made, or picture."""
    norm = unicodedata.normalize("NFC", path)
    if looks_secret(norm):
        return "settings"
    if files_pages.kind_of(norm) == "picture":
        return "picture"
    lower = norm.lower()
    name = lower.rsplit("/", 1)[-1]
    if mechanical(norm, sample_lines) or name.endswith(_MADE_SUFFIXES):
        return "made"
    if _TEST_DIR_RE.search(norm) or _is_candidate_test_path(norm):
        ext = name.rsplit(".", 1)[-1] if "." in name else ""
        if ext in _TEST_CODE_EXTS and not _TEST_DIR_RE.search(norm):
            if _is_collected_test(norm) or _is_test(norm, "\n".join(sample_lines)):
                return "test"
        elif ext != "sh" or name.endswith(".bats"):
            return "test"
    _, ext = os.path.splitext(name)
    stem = name.split(".", 1)[0]
    if ext in _DOC_EXTS or stem in _DOC_NAMES or lower.startswith(("docs/", "doc/")) or "/docs/" in lower:
        return "docs"
    if (
        ext in _SETTINGS_EXTS
        or name in _SETTINGS_NAMES
        or name.startswith(("dockerfile.", "tsconfig.", ".env"))
        or lower.startswith(".github/")
        or "/.github/" in lower
    ):
        return "settings"
    return "code"


def _test_finding_kind(kind: str) -> str:
    if kind in ("test_removed", "check_removed", "removed"):
        return "removed"
    if kind in ("test_skipped", "skipped"):
        return "skipped"
    return "weaker"


def _note_kind(kind: str) -> str:
    cleaned = kind.strip().lower()
    if cleaned in ("risk", "bug", "gap", "test", "question", "idea", "note"):
        return cleaned
    return "note"


def _parse_patches(text: str, *, single: bool = False) -> dict[str, list[dict[str, Any]]]:
    """Parse unified diff output without splitting on Unicode line separators."""
    result: dict[str, list[dict[str, Any]]] = {}
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    current_header: str | None = "" if single else None
    hunks: list[dict[str, Any]] = []
    in_hunk = False
    old_left = 0
    new_left = 0
    current_lines: list[list[str]] = []

    for line in lines:
        if in_hunk:
            if line.startswith(" "):
                current_lines.append([" ", line[1:]])
                old_left -= 1
                new_left -= 1
            elif line.startswith("-"):
                current_lines.append(["-", line[1:]])
                old_left -= 1
            elif line.startswith("+"):
                current_lines.append(["+", line[1:]])
                new_left -= 1
            elif line.startswith("\\"):
                continue
            elif line == "" and old_left > 0 and new_left > 0:
                current_lines.append([" ", ""])
                old_left -= 1
                new_left -= 1
            else:
                in_hunk = False
            if in_hunk and old_left <= 0 and new_left <= 0:
                in_hunk = False
            if in_hunk:
                continue
            if line.startswith((" ", "-", "+", "\\")) or line == "":
                continue
        if not single and line.startswith("diff --git "):
            if current_header is not None:
                result[current_header] = hunks
            current_header = line
            hunks = []
        elif match := _HUNK_RE.match(line):
            old_start = int(match[1])
            old_left = 1 if match[2] is None else int(match[2])
            new_start = int(match[3])
            new_left = 1 if match[4] is None else int(match[4])
            heading = (match[5] or "").strip()
            current_lines = []
            hunks.append({
                "old": old_start,
                "new": new_start,
                "heading": heading,
                "lines": current_lines,
            })
            in_hunk = old_left > 0 or new_left > 0

    if current_header is not None:
        result[current_header] = hunks
    return result


def _parse_name_status(raw: bytes) -> list[tuple[str, str | None, str]]:
    parts = raw.split(b"\0")
    entries: list[tuple[str, str | None, str]] = []
    index = 0
    while index < len(parts):
        status = os.fsdecode(parts[index])
        index += 1
        if not status:
            continue
        if status[0] in ("R", "C"):
            if index + 1 >= len(parts):
                break
            old_path = os.fsdecode(parts[index])
            new_path = os.fsdecode(parts[index + 1])
            index += 2
            entries.append((status, old_path, new_path))
        else:
            if index >= len(parts):
                break
            new_path = os.fsdecode(parts[index])
            index += 1
            entries.append((status, None, new_path))
    return entries


def _parse_numstat(raw: bytes) -> dict[str, tuple[int, int, bool]]:
    parts = raw.split(b"\0")
    stats: dict[str, tuple[int, int, bool]] = {}
    index = 0
    while index < len(parts):
        item = os.fsdecode(parts[index])
        index += 1
        if not item:
            continue
        added_raw, _, rest = item.partition("\t")
        removed_raw, _, maybe_path = rest.partition("\t")
        is_binary = added_raw == "-" or removed_raw == "-"
        added = 0 if is_binary else int(added_raw or 0)
        removed = 0 if is_binary else int(removed_raw or 0)
        if maybe_path == "":
            if index + 1 >= len(parts):
                break
            index += 1
            new_path = os.fsdecode(parts[index])
            index += 1
        else:
            new_path = maybe_path
        stats[new_path] = (added, removed, is_binary)
    return stats


def _is_plain_path(path: str) -> bool:
    return bool(_PLAIN_PATH_RE.fullmatch(path))


async def _verify_ref(top: str, ref: str) -> str | None:
    if not ref or ref.startswith("-") or "\n" in ref or "\0" in ref:
        return None
    return await git_run.ask(top, "rev-parse", "--verify", "--quiet", f"{ref}^{{tree}}")


async def _base_ref(
    top: str,
    head_oid: str | None,
    branch: str,
    target: str,
    record: WorkRecord | None,
) -> str:
    if head_oid is None:
        return _EMPTY_TREE
    if record is not None and record.facts is not None and record.facts.base:
        if await _verify_ref(top, record.facts.base):
            return record.facts.base
    if record is not None and record.is_copy and record.start:
        if await _verify_ref(top, record.start):
            return record.start
    if branch and target and branch != target:
        merge_base = await git_run.ask(top, "merge-base", target, "HEAD")
        if merge_base:
            return merge_base
    if record is not None and record.start and record.start != head_oid:
        if await _verify_ref(top, record.start):
            return record.start
    return "HEAD"


def _scrub_hunk_lines(lines: list[list[str]], scrub: Callable[[str], str]) -> list[list[str]]:
    if not lines:
        return []
    texts = [pair[1] for pair in lines]
    joined = "\n".join(texts)
    has_pem = _PRIVATE_KEY_START_RE.search(joined) is not None
    if not has_pem and scrub(joined) == joined:
        return lines
    cleaned: list[list[str]] = []
    in_key = False
    for sign, text in lines:
        if has_pem:
            if _PRIVATE_KEY_START_RE.search(text):
                in_key = _PRIVATE_KEY_END_RE.search(text) is None
                cleaned.append([sign, "..."])
                continue
            if in_key:
                if _PRIVATE_KEY_END_RE.search(text):
                    in_key = False
                cleaned.append([sign, "..."])
                continue
        cleaned.append([sign, scrub(text)])
    return cleaned


async def _build_scrubber(
    session: SessionSummary,
    record: WorkRecord | None,
    agent: AgentRunner,
) -> Callable[[str], str]:
    """Build a read-only scrubber matching the one used before diffs leave the Mac."""
    candidates = (session.workspace_path, session.copy_of, record.project if record else None)
    folders = tuple(dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder)))
    merged = await _fresh_values(folders) if folders else Values()
    _merge_net_values(merged, agent.nets, session.id)
    if shared := get_global_values():
        merged.merge(shared)

    def scrub(text: str) -> str:
        if not text:
            return text
        cleaned = merged.out_of(text)
        cleaned = str(agent.nets.out_of(session.id, cleaned))
        return _redact_review_secrets(cleaned)

    return scrub


async def _collect_git_files(
    session: SessionSummary,
    record: WorkRecord | None,
) -> tuple[str | None, str, str, str, str, list[dict[str, Any]]]:
    """Collect changed files and hunks from Git using an ephemeral index."""
    ws = session.workspace_path
    if not ws or not os.path.isdir(ws):
        return None, "", "", "", "", []
    top, ws_prefix = await _workspace_prefix(ws)
    if top is None:
        return None, "", "", "", "", []

    head_oid, git_branch, git_main, git_dir = await asyncio.gather(
        git_run.ask(top, "rev-parse", "--verify", "--quiet", "HEAD"),
        git_run.ask(top, "symbolic-ref", "--short", "HEAD"),
        git_work._main_branch(top),
        git_run.ask(top, "rev-parse", "--path-format=absolute", "--git-dir"),
    )
    branch = (
        (record.facts.branch if record is not None and record.facts is not None and record.facts.branch else None)
        or git_branch
        or ""
    )
    target = (
        (record.facts.target if record is not None and record.facts is not None and record.facts.target else None)
        or (record.target if record is not None and record.target else None)
        or git_main
        or ""
    )
    into = target if target and target != branch else ""
    base = await _base_ref(top, head_oid, branch, target, record)

    with tempfile.TemporaryDirectory(prefix="hg-page-") as scratch:
        index_path = os.path.join(scratch, "index")
        live_index = os.path.join(git_dir, "index") if git_dir else ""
        if live_index and os.path.isfile(live_index):
            await asyncio.to_thread(shutil.copy2, live_index, index_path)
        env = {
            "GIT_INDEX_FILE": index_path,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "core.hooksPath",
            "GIT_CONFIG_VALUE_0": "/dev/null",
        }
        untracked_raw = await _git_bytes(
            ws, ["ls-files", "--others", "--exclude-standard", "-z", "--", "."], env=env
        )
        untracked = [
            os.fsdecode(raw)
            for raw in untracked_raw.split(b"\0")
            if raw and not raw.endswith(b"/")
        ]
        if untracked:
            heaps = await asyncio.to_thread(_heap_paths, untracked, ws)
            if heaps:
                untracked = [path for path in untracked if path not in heaps]

        untracked_secret: list[str] = []
        untracked_visible: list[str] = []
        for path in untracked:
            if looks_secret(unicodedata.normalize("NFC", path)):
                untracked_secret.append(path)
            else:
                untracked_visible.append(path)

        if untracked_visible:
            await _git_bytes(
                ws,
                ["add", "--intent-to-add", "--pathspec-from-file=-", "--pathspec-file-nul"],
                given=b"\0".join(os.fsencode(path) for path in untracked_visible) + b"\0",
                env=env,
            )

        diff_common = ["--no-ext-diff", "--no-textconv", "--no-color", "--relative", "-M"]
        ns_raw, stat_raw = await asyncio.gather(
            _git_bytes(ws, ["diff", *diff_common, "--name-status", "-z", base, "--", "."], env=env),
            _git_bytes(ws, ["diff", *diff_common, "--numstat", "-z", base, "--", "."], env=env),
        )
        ns_entries = _parse_name_status(ns_raw)
        stats = _parse_numstat(stat_raw)

        entries: list[_Entry] = []
        seen_paths: set[str] = set()
        for status, old_p, new_p in ns_entries:
            added, removed, is_binary = stats.get(new_p, (0, 0, False))
            entries.append(_Entry(status, old_p, new_p, added, removed, is_binary))
            seen_paths.add(new_p)

        for secret_path in untracked_secret:
            if secret_path not in seen_paths:
                entries.append(_Entry("A", None, secret_path, 0, 0, False))
                seen_paths.add(secret_path)

        # Include secret files touched by this session even if moved to `.git/info/exclude`.
        if record is not None and record.touched:
            seen_nfc = {unicodedata.normalize("NFC", p) for p in seen_paths}
            ws_prefix_nfc = unicodedata.normalize("NFC", ws_prefix)
            for touched in record.touched:
                touched_nfc = unicodedata.normalize("NFC", touched)
                if ws_prefix_nfc:
                    if not touched_nfc.startswith(ws_prefix_nfc):
                        continue
                    rel = touched_nfc[len(ws_prefix_nfc) :]
                else:
                    rel = touched_nfc
                if rel and rel not in seen_nfc and looks_secret(rel):
                    if os.path.isfile(os.path.join(ws, rel)):
                        entries.append(_Entry("A", None, rel, 0, 0, False))
                        seen_paths.add(rel)
                        seen_nfc.add(rel)

        # Scope to session-owned files in a shared folder once the keeper tracks ownership.
        if record is not None and not record.is_copy and record.root is not None:
            owned = {unicodedata.normalize("NFC", p) for p in record.touched}
            entries = [
                entry for entry in entries
                if unicodedata.normalize("NFC", ws_prefix + entry.path) in owned
                or (
                    entry.old_path is not None
                    and unicodedata.normalize("NFC", ws_prefix + entry.old_path) in owned
                )
            ]

        if not entries:
            return top, ws_prefix, branch, into, base, []

        # Partition entries so secret, binary, and clear over-budget files skip `git diff -p`.
        estimated_used = 0
        need_patch: list[_Entry] = []
        pre_folded: set[str] = set()
        secret_paths: set[str] = set()
        binary_paths: set[str] = set()
        picture_paths: set[str] = set()

        for entry in entries:
            norm_path = unicodedata.normalize("NFC", entry.path)
            norm_old = unicodedata.normalize("NFC", entry.old_path) if entry.old_path else None
            is_secret = looks_secret(norm_path) or (norm_old is not None and looks_secret(norm_old))
            if is_secret:
                secret_paths.add(entry.path)
                continue
            is_picture = files_pages.kind_of(norm_path) == "picture"
            if is_picture:
                picture_paths.add(entry.path)
                continue
            if entry.is_binary:
                binary_paths.add(entry.path)
                continue
            changed_lines = entry.added + entry.removed
            if changed_lines == 0:
                continue
            if estimated_used + changed_lines > MAX_LINES:
                pre_folded.add(entry.path)
                continue
            estimated_used += changed_lines
            need_patch.append(entry)

        # Fetch patches in batches for plain paths, individually for unusual names.
        diff_patch = [
            "-c", "core.quotePath=false",
            "-c", "diff.noprefix=false",
            "-c", "diff.mnemonicPrefix=false",
            "diff", *diff_common,
            "--src-prefix=a/", "--dst-prefix=b/",
            "-U3", "-p", base, "--",
        ]
        hunks_by_path: dict[str, list[dict[str, Any]]] = {}
        plain_entries = [
            entry for entry in need_patch
            if _is_plain_path(entry.path) and (entry.old_path is None or _is_plain_path(entry.old_path))
        ]
        special_entries = [entry for entry in need_patch if entry not in plain_entries]

        for start in range(0, len(plain_entries), 100):
            batch = plain_entries[start : start + 100]
            pathspecs: list[str] = []
            for entry in batch:
                if entry.old_path is not None:
                    pathspecs.append(entry.old_path)
                pathspecs.append(entry.path)
            patch_raw = await _git_bytes(ws, [*diff_patch, *pathspecs], env=env)
            parsed = _parse_patches(patch_raw.decode("utf-8", "replace"), single=False)
            for entry in batch:
                old_name = entry.old_path or entry.path
                header = f"diff --git a/{old_name} b/{entry.path}"
                if header in parsed:
                    hunks_by_path[entry.path] = parsed[header]
                elif entry.added + entry.removed > 0:
                    special_entries.append(entry)
                else:
                    hunks_by_path[entry.path] = []

        for entry in special_entries:
            pathspecs = [entry.old_path, entry.path] if entry.old_path is not None else [entry.path]
            patch_raw = await _git_bytes(ws, [*diff_patch, *pathspecs], env=env)
            parsed = _parse_patches(patch_raw.decode("utf-8", "replace"), single=True)
            hunks_by_path[entry.path] = parsed.get("", [])

    # Read file headers off the event loop only when path rules cannot classify the file alone.
    what_by_path: dict[str, str] = {}
    paths_needing_head: list[str] = []
    for entry in entries:
        if entry.path in secret_paths or entry.path in picture_paths or entry.path in binary_paths:
            continue
        quick = _what_from_path(entry.path)
        if quick is not None:
            what_by_path[entry.path] = quick
        elif _file_kind(entry.status) != "removed":
            paths_needing_head.append(entry.path)
    heads_by_path = (
        await asyncio.to_thread(_read_head_lines_batch, ws, paths_needing_head)
        if paths_needing_head
        else {}
    )

    # Enforce the exact 20,000 hunk-line budget and assemble file records.
    used_lines = 0
    files: list[dict[str, Any]] = []
    for entry in entries:
        kind = _file_kind(entry.status)
        if entry.path in secret_paths:
            files.append({
                "path": entry.path,
                "old_path": entry.old_path,
                "kind": kind,
                "added": 0,
                "removed": 0,
                "what": "settings",
                "folded": True,
                "folded_reason": "secret",
                "hunks": [],
            })
            continue
        if entry.path in picture_paths:
            files.append({
                "path": entry.path,
                "old_path": entry.old_path,
                "kind": kind,
                "added": 0,
                "removed": 0,
                "what": "picture",
                "folded": True,
                "folded_reason": "not_text",
                "hunks": [],
            })
            continue
        if entry.path in binary_paths:
            files.append({
                "path": entry.path,
                "old_path": entry.old_path,
                "kind": kind,
                "added": 0,
                "removed": 0,
                "what": _classify_what(entry.path, ()),
                "folded": True,
                "folded_reason": "not_text",
                "hunks": [],
            })
            continue

        what = what_by_path.get(entry.path) or _classify_what(entry.path, heads_by_path.get(entry.path, ()))
        if entry.path in pre_folded:
            files.append({
                "path": entry.path,
                "old_path": entry.old_path,
                "kind": kind,
                "added": entry.added,
                "removed": entry.removed,
                "what": what,
                "folded": True,
                "folded_reason": "limit",
                "hunks": [],
            })
            continue

        hunks = hunks_by_path.get(entry.path, [])
        hunk_line_count = sum(len(h["lines"]) for h in hunks)
        if hunk_line_count > 0 and used_lines + hunk_line_count > MAX_LINES:
            files.append({
                "path": entry.path,
                "old_path": entry.old_path,
                "kind": kind,
                "added": entry.added,
                "removed": entry.removed,
                "what": what,
                "folded": True,
                "folded_reason": "limit",
                "hunks": [],
            })
            continue

        used_lines += hunk_line_count
        files.append({
            "path": entry.path,
            "old_path": entry.old_path,
            "kind": kind,
            "added": entry.added,
            "removed": entry.removed,
            "what": what,
            "folded": False,
            "folded_reason": None,
            "hunks": hunks,
        })

    return top, ws_prefix, branch, into, base, files


def _strip_prefix(ws_prefix: str, path: str) -> str:
    if not ws_prefix:
        return path
    norm_prefix = unicodedata.normalize("NFC", ws_prefix)
    norm_path = unicodedata.normalize("NFC", path)
    if norm_path.startswith(norm_prefix):
        return norm_path[len(norm_prefix) :]
    return path


def _in_workspace(ws_prefix: str, path: str) -> str | None:
    if not ws_prefix:
        return path
    norm_prefix = unicodedata.normalize("NFC", ws_prefix)
    norm_path = unicodedata.normalize("NFC", path)
    if not norm_path.startswith(norm_prefix):
        return None
    return norm_path[len(norm_prefix) :]


def _request_info(
    record: WorkRecord | None,
    keeper: WorkKeeper,
    session: SessionSummary,
    scrub: Callable[[str], str],
) -> dict[str, Any] | None:
    if record is None or record.request is None:
        return None
    req = record.request
    url = clean_url(scrub(req.url)) if req.url else ""
    host_kind = git_work._host_of(git_work._plain_remote(url)) if url else None
    if host_kind is None:
        project_path = record.project or keeper.project_of(session)
        host_kind = keeper._chosen.of(project_path).host_kind if project_path else None
    host_name = git_work._HOST_NAME.get(host_kind) if host_kind else None
    if host_name is None and host_kind and host_kind in ADAPTERS:
        host_name = ADAPTERS[host_kind].name
    return {
        "number": req.number,
        "url": url or None,
        "host": scrub(host_name) if host_name else None,
        "state": req.state,
    }


def _looks_info(
    session_id: str,
    proof: ProofRecord | None,
    scrub: Callable[[str], str],
) -> list[dict[str, Any]]:
    """Encode before/after proof images as `data:` URLs up to 6 MB total, newest first."""
    if proof is None or not proof.has_proof or proof.had_sign_in:
        return []
    remaining = MAX_LOOK_BYTES
    encoded: dict[str, str | None] = {"after": None, "before": None}

    # Newest capture first (`after` precedes `before`).
    for key, artifact_id in (("after", proof.after_id), ("before", proof.before_id)):
        if not artifact_id:
            continue
        try:
            loaded = read_artifact(session_id, artifact_id)
        except (OSError, ValueError):
            continue
        if loaded is None:
            continue
        raw_bytes, media_type = loaded
        if not media_type.startswith("image/"):
            continue
        data_url = f"data:{media_type};base64,{base64.b64encode(raw_bytes).decode('ascii')}"
        size_bytes = len(data_url.encode("ascii"))
        if size_bytes <= remaining:
            encoded[key] = data_url
            remaining -= size_bytes

    if encoded["after"] is None and encoded["before"] is None:
        return []
    return [{
        "title": scrub(proof.source) if proof.source else "",
        "size": scrub(proof.size) if proof.size else "",
        "before": encoded["before"],
        "after": encoded["after"],
    }]


async def _read_first_info(
    session: SessionSummary,
    record: WorkRecord | None,
    *,
    top: str | None,
    ws_prefix: str,
    base: str,
    current_tree: str | None,
    files: list[dict[str, Any]],
    scrub: Callable[[str], str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if not current_tree:
        return [], []
    renamed_old_to_new: dict[str, str] = {}
    for item in files:
        if item["old_path"]:
            renamed_old_to_new[unicodedata.normalize("NFC", item["old_path"])] = item["path"]

    rf: ReadFirst | Reading | None = None
    if record is not None and record.read_first is not None:
        cached = record.read_first
        if cached.tree == current_tree and (not base or not cached.base or cached.base == base):
            rf = cached
    if rf is None and top is not None and base:
        total_lines = sum(f["added"] + f["removed"] for f in files)
        if 0 < total_lines <= _READ_FIRST_LINE_CAP:
            only: list[str] = []
            for item in files:
                if item["folded"] or item["what"] == "picture":
                    continue
                only.append(ws_prefix + item["path"])
                if item["old_path"] and not looks_secret(unicodedata.normalize("NFC", item["old_path"])):
                    only.append(ws_prefix + item["old_path"])
            if only:
                try:
                    rf = await run_read_first(Path(top), base, current_tree, only=only, ignore=looks_secret)
                except (OSError, TimeoutError, GitProblem, subprocess.SubprocessError) as exc:
                    logger.info("read_first skipped for %s: %s", session.id, type(exc).__name__)

    if rf is None:
        return [], []
    first_items: list[dict[str, Any]] = []
    for place in rf.places:
        if looks_secret(unicodedata.normalize("NFC", place.path)):
            continue
        rel = _in_workspace(ws_prefix, place.path)
        if rel is None:
            continue
        mapped = renamed_old_to_new.get(unicodedata.normalize("NFC", rel), rel)
        first_items.append({
            "path": scrub(mapped),
            "first": place.first,
            "last": place.last,
            "side": place.side,
            "reason": scrub(place.reason),
        })

    touch_items: list[dict[str, Any]] = []
    for touch in rf.touches:
        if looks_secret(unicodedata.normalize("NFC", touch.path)):
            continue
        rel = _in_workspace(ws_prefix, touch.path)
        if rel is None:
            continue
        rel_nfc = unicodedata.normalize("NFC", rel)
        if touch.kind == "deleted" and rel_nfc in renamed_old_to_new:
            continue
        mapped = renamed_old_to_new.get(rel_nfc, rel)
        touch_items.append({
            "kind": touch.kind,
            "path": scrub(mapped),
            "line": touch.line,
            "detail": scrub(touch.detail),
            "callers": [scrub(_strip_prefix(ws_prefix, caller)) for caller in touch.callers],
        })
    return first_items, touch_items


async def _asked_info(
    session: SessionSummary,
    record: WorkRecord | None,
    db: Database,
    asked_service: WorkAsked | None,
    scrub: Callable[[str], str],
) -> list[dict[str, Any]]:
    if record is None or record.asked is None or record.asked.state != "done" or record.asked.is_stale:
        return []
    check = record.asked
    if asked_service is None:
        return []
    try:
        messages = await db.list_messages(session.id)
        said = said_in(messages, record.agreed, scrub)
        last_user = max((i for i, m in enumerate(messages) if m.role == "user"), default=-1)
        reply = next(
            (m.content for m in reversed(messages[last_user + 1 :]) if m.role == "assistant" and m.content.strip()),
            "",
        )
        raw_changes = await asked_service._changes(session, record, messages)
        changes = [
            Changed(c.path, c.status, scrub(c.text), c.binary, c.lines)
            for c in raw_changes
            if not looks_secret(c.path)
        ]
    except Exception as exc:
        logger.info("Could not verify asked state for %s: %s", session.id, type(exc).__name__)
        return []
    if (files_mark(changes, scrub(reply.strip())), words_mark(said)) != (
        check.files_mark,
        check.words_mark,
    ):
        return []
    return [
        {
            "quote": scrub(point.quote),
            "answer": point.answer,
            "note": scrub(point.note),
            "path": scrub(point.path) if point.path else None,
            "line": point.line,
        }
        for point in in_order(check.points)
        if not point.set_aside
    ]


def _checks_info(
    record: WorkRecord | None,
    current_tree: str | None,
    scrub: Callable[[str], str],
) -> list[dict[str, Any]]:
    if not current_tree or record is None or record.facts is None or not record.facts.results:
        return []
    if record.facts.tree != current_tree:
        return []
    items = []
    for result in record.facts.results:
        if result.tree and result.tree != current_tree:
            continue
        items.append({
            "name": scrub(result.name),
            "state": result.state,
            "passed": result.passed,
            "failed": result.failed,
            "skipped": result.skipped,
            "seconds": round(result.seconds, 1),
            "first_failure": scrub(result.first_failure) if result.first_failure else None,
        })
    return items


def _tests_info(
    record: WorkRecord | None,
    current_tree: str | None,
    ws_prefix: str,
    scrub: Callable[[str], str],
) -> list[dict[str, Any]]:
    if not current_tree or record is None:
        return []
    findings: list[GuardFinding]
    if record.facts is not None and record.facts.tree == current_tree:
        findings = active_guard_findings(record)
    elif record.guard_tree == current_tree:
        findings = list(record.guard_findings)
    else:
        findings = []
    items: list[dict[str, Any]] = []
    for finding in findings:
        if looks_secret(unicodedata.normalize("NFC", finding.path)):
            continue
        rel = _in_workspace(ws_prefix, finding.path)
        if rel is None:
            continue
        items.append({
            "path": scrub(rel),
            "name": scrub(finding.name),
            "kind": _test_finding_kind(finding.kind),
            "before": scrub(finding.before),
            "after": scrub(finding.after),
            "line": finding.after_line or finding.before_line,
        })
    return items


async def _notes_info(
    session: SessionSummary,
    record: WorkRecord | None,
    db: Database,
    current_tree: str | None,
    scrub: Callable[[str], str],
) -> tuple[str, list[dict[str, Any]]]:
    summary = ""
    notes: list[dict[str, Any]] = []
    if record is not None and record.review is not None and record.review.state == "done":
        stale = bool(
            record.review.is_stale
            or not current_tree
            or not record.review.tree
            or record.review.tree != current_tree
        )
        if not stale:
            summary = scrub(record.review.summary.strip())
            for note in record.review.notes:
                if looks_secret(unicodedata.normalize("NFC", note.path)):
                    continue
                notes.append({
                    "path": scrub(note.path),
                    "line": note.line,
                    "kind": _note_kind(note.kind),
                    "text": scrub(note.text),
                })

    for comment in await db.list_line_comments(session.id, pending_only=True):
        if looks_secret(unicodedata.normalize("NFC", comment.path)):
            continue
        notes.append({
            "path": scrub(comment.path),
            "line": comment.line,
            "kind": "question",
            "text": scrub(comment.body),
        })
    return summary, notes


async def facts_of(
    session: SessionSummary,
    *,
    db: Database,
    keeper: WorkKeeper,
    agent: AgentRunner,
    asked: WorkAsked | None = None,
) -> dict[str, Any]:
    """Gather all review page facts from the app's existing sources and scrub every text."""
    record = keeper.record_of(session.id)

    top, ws_prefix, branch, into, base, raw_files = await _collect_git_files(session, record)
    scrub = await _build_scrubber(session, record, agent)

    current_tree: str | None = None
    if top is not None:
        has_tree_state = record is not None and (
            record.review is not None
            or bool(record.guard_findings)
            or (record.facts is not None and bool(record.facts.results))
            or record.read_first is not None
        )
        needs_read_first = bool(raw_files) and sum(f["added"] + f["removed"] for f in raw_files) <= _READ_FIRST_LINE_CAP
        if has_tree_state or needs_read_first:
            current_tree = await _ephemeral_tree(session.workspace_path)

    files = [
        {
            "path": scrub(entry["path"]),
            "old_path": scrub(entry["old_path"]) if entry["old_path"] is not None else None,
            "kind": entry["kind"],
            "added": entry["added"],
            "removed": entry["removed"],
            "what": entry["what"],
            "folded": entry["folded"],
            "folded_reason": entry["folded_reason"],
            "hunks": [
                {
                    "old": hunk["old"],
                    "new": hunk["new"],
                    "heading": scrub(hunk["heading"]),
                    "lines": _scrub_hunk_lines(hunk["lines"], scrub),
                }
                for hunk in entry["hunks"]
            ],
        }
        for entry in raw_files
    ]

    first_items, touch_items = await _read_first_info(
        session,
        record,
        top=top,
        ws_prefix=ws_prefix,
        base=base,
        current_tree=current_tree,
        files=raw_files,
        scrub=scrub,
    )
    asked_items = await _asked_info(session, record, db, asked, scrub)
    checks_items = _checks_info(record, current_tree, scrub)
    tests_items = _tests_info(record, current_tree, ws_prefix, scrub)
    review_summary, notes_items = await _notes_info(session, record, db, current_tree, scrub)
    looks_items = await asyncio.to_thread(_looks_info, session.id, record.proof if record else None, scrub)
    request_item = _request_info(record, keeper, session, scrub)

    agreed_goal = (
        scrub(record.agreed.goal.strip())
        if record is not None and record.agreed is not None and record.agreed.goal.strip()
        else ""
    )

    return {
        "version": 1,
        "title": scrub(session.display_title()),
        "about": review_summary or agreed_goal,
        "project": scrub(project_name(session)),
        "branch": scrub(branch),
        "into": scrub(into),
        "request": request_item,
        "made_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "asked": asked_items,
        "story": [],
        "first": first_items,
        "touches": touch_items,
        "checks": checks_items,
        "looks": looks_items,
        "tests": tests_items,
        "notes": notes_items,
        "files": files,
    }
