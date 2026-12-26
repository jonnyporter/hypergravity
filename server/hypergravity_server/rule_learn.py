"""Local repeated-correction detector and rule-offer builder.

Collects short imperative user messages after assistant turns and line comments,
scrubs every candidate with freshly loaded project secrets, clusters across three
distinct sessions, enforces anti-nuisance rules, and stores offers in `rule_suggestions`
and dismissals in `rule_dismissals`. Never calls a model or writes instruction files.
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import math
import os
import re
import sqlite3
import uuid
import weakref
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from contextlib import suppress
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Literal

import aiosqlite

from . import words
from .db import Database
from .files import disk
from .files import text as texts
from .files.hiding import Values, has_secret, without_secrets
from .files.net import Nets, combine_values, get_global_values
from .files.spots import Refused
from .git_work import project_of
from .instructions import rule_lines
from .models import SessionSummary
from .rules_file import RuleFileError, RuleSecretError, rule_hash
from .rules_store import (
    MAX_INSTRUCTION_BYTES,
    RulesStore,
    _scrub_text,
    _serialize_scrubbed_json,
    resolve_instruction_target,
)
from .work_agreed import _fresh_values, _merge_net_values

MAX_CANDIDATE_CHARS = 240
MIN_SESSIONS = 3
SNOOZE_DAYS = 14
JACCARD_THRESHOLD = 0.6
MIN_SHARED_TOKENS = 2
CHAR_NGRAM_SIZE = 3
CHAR_COSINE_THRESHOLD = 0.72
EXISTING_LINE_JACCARD = 0.6
MAX_OFFERS_PER_LOCAL_DAY = 1
SUGGESTION_SOURCE = "correction"

CandidateKind = Literal["message", "line_comment"]

_CORRECTION_CUE_RE = re.compile(
    r"\b(?:use|don't|do\s+not|never|always|instead|prefer|keep|remove|switch\s+to)\b",
    re.IGNORECASE,
)
_NEGATED_RE = re.compile(r"\b(?:don't|do\s+not|never|avoid)\b", re.IGNORECASE)
_HIDDEN_MARKER_RE = re.compile(r"\(hidden:[^()]*\)")
_URL_RE = re.compile(r"\b[a-z][a-z0-9+.-]*://\S+", re.IGNORECASE)
_PATH_RE = re.compile(
    r"(?:^|(?<=\s))(?:~|\.{1,2})?/(?:[\w.-]+/)*[\w.-]*|(?:^|(?<=\s))[\w.-]+(?:/[\w.-]+)+",
    re.ASCII,
)
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BULLET_PREFIX_RE = re.compile(r"^(?:[-*+]|\d+\.)\s+")
_APOSTROPHE_RE = re.compile(r"(?<=\w)'(?=\w)")
_NON_WORD_RE = re.compile(r"[^\w\s]+")
_SIBILANT_ES_RE = re.compile(r"(?:ss|sh|ch|x|z)es$")

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "can",
        "could",
        "do",
        "for",
        "from",
        "here",
        "in",
        "into",
        "is",
        "it",
        "its",
        "just",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "own",
        "please",
        "should",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "this",
        "those",
        "to",
        "us",
        "very",
        "we",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)
_NO_STEM_WORDS: frozenset[str] = frozenset(
    {
        "always",
        "this",
        "thus",
        "plus",
        "focus",
        "status",
        "alias",
        "basis",
        "class",
        "pass",
        "less",
        "css",
        "is",
        "as",
        "us",
        "was",
        "has",
        "using",
    }
)
_DOUBLE_CONSONANTS = frozenset({"b", "d", "g", "m", "n", "p", "r", "t"})
# Directive cues are excluded from similarity so "Use single" and "Use double" stay distinct.
# "remove" remains a content token so "Remove X" never merges with "Keep X".
_PURE_CUE_WORDS: frozenset[str] = frozenset(
    {
        "always",
        "avoid",
        "dont",
        "instead",
        "keep",
        "never",
        "prefer",
        "switch",
        "use",
        "using",
    }
)
_SCAN_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)


@dataclass(frozen=True)
class CorrectionCandidate:
    """One scrubbed correction statement from a session message or line comment."""

    session_id: str
    session_title: str
    project_path: str
    source_id: str
    source_kind: CandidateKind
    created_at: str
    sentence: str
    canonical: str
    tokens: frozenset[str]
    negated: bool
    had_secret: bool = False


@dataclass(frozen=True)
class CorrectionCluster:
    """Similar corrections grouped within one project."""

    project_path: str
    fingerprint: str
    canonical: str
    tokens: frozenset[str]
    negated: bool
    sentence: str
    draft_content: str
    candidates: tuple[CorrectionCandidate, ...]
    session_ids: tuple[str, ...]

    def pattern_dict(self) -> dict[str, Any]:
        return {
            "canonical": self.canonical,
            "tokens": sorted(self.tokens),
            "negated": self.negated,
        }


@dataclass(frozen=True)
class OfferPreview:
    """Target file hash and unified diff preview for a proposed instruction line."""

    target: str
    exists: bool
    current_hash: str | None
    diff_preview: str


# ------------------------------------------------------------------ normalization and matching


def _normalize_quotes(text: str) -> str:
    return (
        text.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )


def _stem(word: str) -> str:
    if word in _NO_STEM_WORDS:
        return word
    if len(word) > 5 and word.endswith("ing"):
        base = word[:-3]
        if len(base) >= 3 and base[-1] == base[-2] and base[-1] in _DOUBLE_CONSONANTS:
            return base[:-1]
        return base
    if len(word) > 4 and word.endswith("ed"):
        base = word[:-2]
        if len(base) >= 3 and base[-1] == base[-2] and base[-1] in _DOUBLE_CONSONANTS:
            return base[:-1]
        return base
    if len(word) > 4 and _SIBILANT_ES_RE.search(word):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def is_correction_text(text: str) -> bool:
    """Return whether `text` is a short, non-question statement with a correction cue."""
    if not isinstance(text, str):
        return False
    cleaned = _normalize_quotes(text).strip()
    if not cleaned or len(cleaned) > MAX_CANDIDATE_CHARS or cleaned.endswith("?"):
        return False
    return _CORRECTION_CUE_RE.search(cleaned) is not None


def normalize_correction(text: str) -> tuple[str, frozenset[str], bool]:
    """Normalize text into `(canonical, tokens, negated)` for local clustering and dedup."""
    folded = _normalize_quotes(text)
    negated = _NEGATED_RE.search(folded) is not None
    cleaned = _HIDDEN_MARKER_RE.sub(" ", folded).lower()
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = cleaned.replace("`", " ")
    cleaned = _PATH_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\d+", " ", cleaned)
    cleaned = _APOSTROPHE_RE.sub("", cleaned)
    cleaned = cleaned.replace("_", " ")
    cleaned = _NON_WORD_RE.sub(" ", cleaned)

    tokens: set[str] = set()
    for raw in cleaned.split():
        if len(raw) < 2 or raw in _STOP_WORDS or raw in _PURE_CUE_WORDS:
            continue
        stemmed = _stem(raw)
        if len(stemmed) < 2 or stemmed in _STOP_WORDS or stemmed in _PURE_CUE_WORDS:
            continue
        tokens.add(stemmed)
    frozen = frozenset(tokens)
    return " ".join(sorted(frozen)), frozen, negated


def fingerprint_for(canonical: str, *, negated: bool = False) -> str:
    """Return a stable, non-reversible identifier for a normalized correction pattern."""
    key = f"neg:{canonical}" if negated else canonical
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def jaccard_similarity(a: AbstractSet[str], b: AbstractSet[str]) -> float:
    if not a or not b:
        return 0.0
    union = len(a | b)
    return len(a & b) / union if union else 0.0


def char_ngram_cosine(a: str, b: str, *, n: int = CHAR_NGRAM_SIZE) -> float:
    if n <= 0 or len(a) < n or len(b) < n:
        return 0.0
    counts_a = Counter(a[i : i + n] for i in range(len(a) - n + 1))
    counts_b = Counter(b[i : i + n] for i in range(len(b) - n + 1))
    dot = sum(count * counts_b.get(gram, 0) for gram, count in counts_a.items())
    if dot == 0:
        return 0.0
    norm_a = math.sqrt(sum(count * count for count in counts_a.values()))
    norm_b = math.sqrt(sum(count * count for count in counts_b.values()))
    denom = norm_a * norm_b
    return dot / denom if denom else 0.0


def patterns_match(
    canonical_a: str,
    tokens_a: AbstractSet[str],
    negated_a: bool | None,
    canonical_b: str,
    tokens_b: AbstractSet[str],
    negated_b: bool | None,
) -> bool:
    """Check whether two normalized patterns belong to the same correction cluster."""
    if not canonical_a or not canonical_b:
        return False
    if len(tokens_a) < MIN_SHARED_TOKENS or len(tokens_b) < MIN_SHARED_TOKENS:
        return False
    # Keep positive and negative rules apart so "Always X" never merges with "Never X".
    if negated_a is not None and negated_b is not None and negated_a != negated_b:
        return False
    if ("remove" in tokens_a) != ("remove" in tokens_b):
        return False
    if canonical_a == canonical_b:
        return True
    shared = len(tokens_a & tokens_b)
    if shared < MIN_SHARED_TOKENS:
        return False
    if jaccard_similarity(tokens_a, tokens_b) >= JACCARD_THRESHOLD:
        return True
    return char_ngram_cosine(canonical_a, canonical_b) >= CHAR_COSINE_THRESHOLD


def _tidy_sentence(text: str) -> str:
    collapsed = " ".join(text.split()).strip()
    collapsed = _BULLET_PREFIX_RE.sub("", collapsed).strip().rstrip(",;")
    if not collapsed:
        return ""
    if collapsed[-1] not in ".!:":
        collapsed = f"{collapsed}."
    return collapsed


def _parse_utc(timestamp: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _format_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_now(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    if now.tzinfo is None:
        return now.astimezone()
    return now


def _sort_timestamp(timestamp: str) -> float:
    parsed = _parse_utc(timestamp)
    return parsed.timestamp() if parsed is not None else 0.0


def _merge_values(target: Values, source: Values | None) -> None:
    if source is None:
        return
    if hasattr(source, "snapshot_with_version"):
        _, entries = source.snapshot_with_version()
    else:
        raw = getattr(source, "_names", None)
        entries = dict(raw) if isinstance(raw, dict) else {}
    if not entries:
        return
    before = len(target._names)
    for piece, name in entries.items():
        target._names.setdefault(piece, name)
    if len(target._names) > before:
        target._longest_first = sorted(target._names, key=len, reverse=True)


def _scrub_candidate_text(
    text: str,
    values: Values | None,
    nets: Nets | None,
    session_id: str,
) -> tuple[str, bool]:
    if not text:
        return "", False
    after_values = values.out_of(text) if values is not None else text
    after_net = str(nets.out_of(session_id, after_values)) if nets is not None else after_values
    cleaned = without_secrets(after_net)
    # Flag edits by `without_secrets` too so masked emails or tokens never become literal "..." rules.
    had_secret = (
        has_secret(text)
        or after_values != text
        or after_net != after_values
        or cleaned != after_net
        or "(hidden:" in cleaned
        or has_secret(cleaned)
    )
    return cleaned, had_secret


# ------------------------------------------------------------------ clustering and anti-nuisance


def cluster_candidates(candidates: Sequence[CorrectionCandidate]) -> list[CorrectionCluster]:
    """Group scrubbed candidates by project and similarity across deterministic representatives."""
    ordered = sorted(
        candidates,
        key=lambda item: (item.project_path, item.created_at, item.session_id, item.source_id),
    )
    groups: list[tuple[CorrectionCandidate, list[CorrectionCandidate]]] = []
    by_project: dict[str, list[tuple[CorrectionCandidate, list[CorrectionCandidate]]]] = {}
    for item in ordered:
        if len(item.tokens) < MIN_SHARED_TOKENS or not item.canonical:
            continue
        project_groups = by_project.setdefault(item.project_path, [])
        matched = next(
            (
                group
                for rep, group in project_groups
                if patterns_match(
                    rep.canonical,
                    rep.tokens,
                    rep.negated,
                    item.canonical,
                    item.tokens,
                    item.negated,
                )
            ),
            None,
        )
        if matched is not None:
            matched.append(item)
        else:
            entry = (item, [item])
            project_groups.append(entry)
            groups.append(entry)

    clusters: list[CorrectionCluster] = []
    for rep, items in groups:
        latest_by_session: dict[str, CorrectionCandidate] = {}
        for item in items:
            prior = latest_by_session.get(item.session_id)
            if (
                prior is None
                or (prior.had_secret and not item.had_secret)
                or (
                    prior.had_secret == item.had_secret
                    and (item.created_at, item.source_id) >= (prior.created_at, prior.source_id)
                )
            ):
                latest_by_session[item.session_id] = item
        chosen_candidates = tuple(
            sorted(latest_by_session.values(), key=lambda c: (c.created_at, c.session_id, c.source_id))
        )
        session_ids = tuple(c.session_id for c in chosen_candidates)
        clean_options = [c for c in reversed(items) if not c.had_secret and c.sentence]
        best = clean_options[0] if clean_options else items[-1]
        sentence = _tidy_sentence(best.sentence)
        draft = f"- {sentence}" if sentence else ""
        clusters.append(
            CorrectionCluster(
                project_path=rep.project_path,
                fingerprint=fingerprint_for(rep.canonical, negated=rep.negated),
                canonical=rep.canonical,
                tokens=rep.tokens,
                negated=rep.negated,
                sentence=sentence,
                draft_content=draft,
                candidates=chosen_candidates,
                session_ids=session_ids,
            )
        )
    return clusters


def matches_existing_rule(
    tokens: AbstractSet[str],
    negated: bool,
    existing_lines: Sequence[str],
) -> bool:
    """Return True if an existing `AGENTS.md` or `CLAUDE.md` line already expresses this rule."""
    if len(tokens) < MIN_SHARED_TOKENS:
        return False
    for line in existing_lines:
        _, line_tokens, line_negated = normalize_correction(line)
        if not line_tokens or line_negated != negated:
            continue
        if ("remove" in tokens) != ("remove" in line_tokens):
            continue
        if len(tokens & line_tokens) < MIN_SHARED_TOKENS:
            continue
        if jaccard_similarity(tokens, line_tokens) >= EXISTING_LINE_JACCARD:
            return True
    return False


def _parse_pattern(raw_pattern: Any) -> tuple[str, frozenset[str], bool | None] | None:
    if isinstance(raw_pattern, str):
        try:
            parsed = json.loads(raw_pattern)
        except ValueError:
            return None
    elif isinstance(raw_pattern, Mapping):
        parsed = raw_pattern
    else:
        return None
    if not isinstance(parsed, Mapping):
        return None
    raw_tokens = parsed.get("tokens")
    tokens: set[str] = set()
    if isinstance(raw_tokens, list):
        for entry in raw_tokens:
            if isinstance(entry, str):
                cleaned = _stem(entry.strip().lower())
                if len(cleaned) >= 2 and cleaned not in _STOP_WORDS and cleaned not in _PURE_CUE_WORDS:
                    tokens.add(cleaned)
    if not tokens:
        raw_canonical = parsed.get("canonical")
        if isinstance(raw_canonical, str) and raw_canonical.strip():
            for part in raw_canonical.strip().lower().split():
                cleaned = _stem(part)
                if len(cleaned) >= 2 and cleaned not in _STOP_WORDS and cleaned not in _PURE_CUE_WORDS:
                    tokens.add(cleaned)
    canonical = " ".join(sorted(tokens))
    if not canonical or not tokens:
        return None
    raw_negated = parsed.get("negated")
    negated = raw_negated if isinstance(raw_negated, bool) else None
    return canonical, frozenset(tokens), negated


def _extract_suggestion_pattern(suggestion: Mapping[str, Any]) -> tuple[str, frozenset[str], bool | None] | None:
    raw_evidence = suggestion.get("evidence_json")
    if isinstance(raw_evidence, str):
        try:
            evidence = json.loads(raw_evidence)
        except ValueError:
            evidence = None
    elif isinstance(raw_evidence, Mapping):
        evidence = raw_evidence
    else:
        evidence = None
    if isinstance(evidence, Mapping) and "pattern" in evidence:
        found = _parse_pattern(evidence.get("pattern"))
        if found is not None:
            return found
    sentence = suggestion.get("sentence")
    if isinstance(sentence, str) and sentence.strip():
        canonical, tokens, negated = normalize_correction(sentence)
        if canonical and tokens:
            return canonical, tokens, negated
    return None


def _dismissal_active(reason: str, snooze_until: Any, *, now_utc: datetime) -> bool:
    if reason == "never":
        return True
    if reason == "snooze":
        if not isinstance(snooze_until, str) or not snooze_until:
            return False
        until = _parse_utc(snooze_until)
        return until is not None and until > now_utc
    return False


def matches_dismissal(
    cluster: CorrectionCluster,
    dismissal: Mapping[str, Any],
    *,
    now_utc: datetime,
) -> bool:
    """Return True if an active permanent or snoozed dismissal covers `cluster`."""
    if str(dismissal.get("project_path") or "") != cluster.project_path:
        return False
    reason = str(dismissal.get("reason") or "")
    if not _dismissal_active(reason, dismissal.get("snooze_until"), now_utc=now_utc):
        return False
    fp = dismissal.get("fingerprint")
    if isinstance(fp, str) and fp and fp == cluster.fingerprint:
        return True
    pattern = _parse_pattern(dismissal.get("pattern_json"))
    if pattern is None:
        return False
    canonical, tokens, negated = pattern
    return patterns_match(
        cluster.canonical,
        cluster.tokens,
        cluster.negated,
        canonical,
        tokens,
        negated,
    )


def _matches_existing_suggestion(
    cluster: CorrectionCluster,
    suggestion: Mapping[str, Any],
    *,
    now_utc: datetime,
) -> bool:
    if str(suggestion.get("project_path") or "") != cluster.project_path:
        return False
    status = str(suggestion.get("status") or "")
    if status == "pending":
        pass
    elif status == "snoozed":
        if not _dismissal_active("snooze", suggestion.get("snooze_until"), now_utc=now_utc):
            return False
    else:
        return False
    fp = suggestion.get("fingerprint")
    if isinstance(fp, str) and fp and fp == cluster.fingerprint:
        return True
    pattern = _extract_suggestion_pattern(suggestion)
    if pattern is None:
        return False
    canonical, tokens, negated = pattern
    return patterns_match(
        cluster.canonical,
        cluster.tokens,
        cluster.negated,
        canonical,
        tokens,
        negated,
    )


def _offered_today(
    suggestions: Sequence[Mapping[str, Any]],
    *,
    today: date,
    tz: tzinfo | None,
    use_system_tz: bool,
) -> bool:
    count = 0
    for row in suggestions:
        raw = row.get("last_offered_at")
        if not isinstance(raw, str) or not raw:
            continue
        parsed = _parse_utc(raw)
        if parsed is None:
            continue
        # Use no-arg astimezone() for system local time so DST offsets match each stored instant.
        local_date = parsed.astimezone().date() if use_system_tz else parsed.astimezone(tz).date()
        if local_date == today:
            count += 1
            if count >= MAX_OFFERS_PER_LOCAL_DAY:
                return True
    return False


def offered_today(
    suggestions: Sequence[Mapping[str, Any]],
    *,
    now: datetime | None = None,
) -> bool:
    """Enforce at most one offer per local calendar day across all projects."""
    use_system_tz = now is None or now.tzinfo is None
    local_now = _local_now(now)
    return _offered_today(
        suggestions,
        today=local_now.date(),
        tz=local_now.tzinfo,
        use_system_tz=use_system_tz,
    )


# ------------------------------------------------------------------ preview and validation


def validate_offer_sentence(
    sentence: str,
    *,
    extra_values: Values | None = None,
) -> str:
    """Validate a proposed or edited rule line without masking secrets into placeholders."""
    if not isinstance(sentence, str) or not sentence.strip():
        raise RuleFileError("Instruction line cannot be empty.")
    if _CONTROL_RE.search(sentence) is not None:
        raise RuleFileError("Instruction line contains control characters.")
    if texts.unseen(sentence):
        raise RuleFileError("Instruction line contains hidden or bidirectional characters.")
    clean = texts.as_sent(sentence).rstrip("\n")
    if not clean.strip():
        raise RuleFileError("Instruction line cannot be empty.")
    if "\n" in clean:
        raise RuleFileError("Instruction line must stay on one line.")
    if has_secret(clean):
        raise RuleSecretError("Instruction line appears to contain a secret value.")
    values = combine_values(extra_values, get_global_values())
    if values is not None and values.out_of(clean) != clean:
        raise RuleSecretError("Instruction line appears to contain a secret value.")
    return clean


def format_diff_preview(
    before_text: str | None,
    new_line: str,
    target: str,
    *,
    exists: bool,
    scrub: Callable[[str], str] | None = None,
) -> str:
    """Build a unified diff preview for appending `new_line` to `target`."""
    if not exists or before_text is None:
        diff_lines = difflib.unified_diff(
            [],
            [new_line],
            fromfile="/dev/null",
            tofile=f"b/{target}",
            lineterm="",
            n=3,
        )
        return "\n".join(diff_lines)
    before_lines = before_text.splitlines()
    if scrub is not None:
        before_lines = [scrub(line) for line in before_lines]
    after_lines = [*before_lines, new_line]
    diff_lines = difflib.unified_diff(
        before_lines,
        after_lines,
        fromfile=f"a/{target}",
        tofile=f"b/{target}",
        lineterm="",
        n=3,
    )
    return "\n".join(diff_lines)


def build_offer_preview(
    project_path: str | Path,
    sentence: str,
    *,
    target: str | None = None,
    extra_values: Values | None = None,
) -> OfferPreview:
    """Resolve `AGENTS.md` (or `CLAUDE.md` fallback), hash disk bytes, and build `diff_preview`."""
    clean_line = validate_offer_sentence(sentence, extra_values=extra_values)
    spot, exists = resolve_instruction_target(project_path, target)
    if not exists:
        preview = format_diff_preview(None, clean_line, spot.path, exists=False)
        return OfferPreview(target=spot.path, exists=False, current_hash=None, diff_preview=preview)

    found = disk.read(spot, MAX_INSTRUCTION_BYTES)
    if found.data is None:
        raise Refused(413, words.FILE_TOO_LARGE)
    current_hash = rule_hash(found.data)
    try:
        existing_text, _ = texts.read(found.data)
    except texts.NotText as exc:
        raise RuleFileError("Instruction file cannot be read as text.") from exc
    values = combine_values(extra_values, get_global_values())

    def _scrub_line(line: str) -> str:
        cleaned = values.out_of(line) if values is not None else line
        return without_secrets(cleaned)

    preview = format_diff_preview(
        existing_text,
        clean_line,
        spot.path,
        exists=True,
        scrub=_scrub_line,
    )
    return OfferPreview(
        target=spot.path,
        exists=True,
        current_hash=current_hash,
        diff_preview=preview,
    )


def enrich_suggestion_preview(
    suggestion: Mapping[str, Any],
    *,
    extra_values: Values | None = None,
) -> dict[str, Any]:
    """Attach live `current_hash`, `exists`, and `diff_preview` to a stored suggestion row."""
    project_path = str(suggestion.get("project_path") or "")
    raw_target = suggestion.get("target")
    target = str(raw_target) if isinstance(raw_target, str) and raw_target else None
    line = str(suggestion.get("draft_content") or suggestion.get("sentence") or "")
    preview = build_offer_preview(
        project_path,
        line,
        target=target,
        extra_values=extra_values,
    )
    return {
        **dict(suggestion),
        "target": preview.target,
        "exists": preview.exists,
        "current_hash": preview.current_hash,
        "diff_preview": preview.diff_preview,
    }


# ------------------------------------------------------------------ database collection and offers


async def _resolve_project_path(
    session: SessionSummary,
    project_resolver: Callable[[SessionSummary], str] | None,
) -> str:
    if project_resolver is not None:
        return os.path.realpath(project_resolver(session))
    if session.project_path:
        return os.path.realpath(session.project_path)
    if session.copy_of:
        return os.path.realpath(session.copy_of)
    if session.workspace_path and os.path.isdir(session.workspace_path):
        return os.path.realpath(await project_of(session.workspace_path))
    return os.path.realpath(session.workspace_path)


def _scan_lock_for(db: Database) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    per_db = _SCAN_LOCKS.setdefault(loop, {})
    key = os.path.realpath(str(db.db_path))
    lock = per_db.get(key)
    if lock is None:
        lock = asyncio.Lock()
        per_db[key] = lock
    return lock


async def _collect_with_values(
    db: Database,
    *,
    project_path: str | None = None,
    nets: Nets | None = None,
    project_resolver: Callable[[SessionSummary], str] | None = None,
) -> tuple[list[CorrectionCandidate], dict[str, Values]]:
    wanted_project = os.path.realpath(project_path) if project_path is not None else None
    sessions = await db.list_sessions(include_archived=True, include_deleted=False)
    sessions_by_project: dict[str, list[SessionSummary]] = {}
    for session in sessions:
        proj = await _resolve_project_path(session, project_resolver)
        if wanted_project is not None and proj != wanted_project:
            continue
        sessions_by_project.setdefault(proj, []).append(session)

    candidates: list[CorrectionCandidate] = []
    values_by_project: dict[str, Values] = {}

    for proj, proj_sessions in sessions_by_project.items():
        # Merge every session's copy `.env` and `nets` values into one project map first so a secret
        # learned in a session without candidates is still scrubbed from all sibling sessions.
        folders = tuple(
            dict.fromkeys(
                path
                for session in proj_sessions
                for path in (proj, session.workspace_path, session.copy_of)
                if path and os.path.isdir(path)
            )
        )
        proj_values = await _fresh_values(folders) if folders else Values()
        _merge_values(proj_values, get_global_values())
        if nets is not None:
            for session in proj_sessions:
                _merge_net_values(proj_values, nets, session.id)
        values_by_project[proj] = proj_values

        for session in proj_sessions:
            messages, comments = await asyncio.gather(
                db.list_messages(session.id),
                db.list_line_comments(session.id, pending_only=False),
            )
            raw_items: list[tuple[str, CandidateKind, str, str]] = []
            saw_assistant = False
            for msg in messages:
                if msg.role == "assistant":
                    saw_assistant = True
                elif msg.role == "user" and saw_assistant and msg.asked is None:
                    if is_correction_text(msg.content):
                        raw_items.append((msg.id, "message", msg.created_at, msg.content))
            for comment in comments:
                if is_correction_text(comment.body):
                    raw_items.append((comment.id, "line_comment", comment.created_at, comment.body))
            if not raw_items:
                continue

            clean_title, _ = _scrub_candidate_text(session.title, proj_values, nets, session.id)
            for source_id, source_kind, created_at, raw_text in raw_items:
                scrubbed, had_secret = _scrub_candidate_text(raw_text, proj_values, nets, session.id)
                if not scrubbed.strip():
                    continue
                canonical, tokens, negated = normalize_correction(scrubbed)
                if len(tokens) < MIN_SHARED_TOKENS or not canonical:
                    continue
                candidates.append(
                    CorrectionCandidate(
                        session_id=session.id,
                        session_title=clean_title,
                        project_path=proj,
                        source_id=source_id,
                        source_kind=source_kind,
                        created_at=created_at,
                        sentence=scrubbed,
                        canonical=canonical,
                        tokens=tokens,
                        negated=negated,
                        had_secret=had_secret,
                    )
                )
    return candidates, values_by_project


async def collect_candidates(
    db: Database,
    *,
    project_path: str | None = None,
    nets: Nets | None = None,
    project_resolver: Callable[[SessionSummary], str] | None = None,
) -> list[CorrectionCandidate]:
    """Collect and scrub local correction candidates from user messages and line comments."""
    candidates, _ = await _collect_with_values(
        db,
        project_path=project_path,
        nets=nets,
        project_resolver=project_resolver,
    )
    return candidates


async def scan_and_offer(
    db: Database,
    store: RulesStore,
    *,
    project_path: str | None = None,
    nets: Nets | None = None,
    project_resolver: Callable[[SessionSummary], str] | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Detect repeated corrections and store at most one offer for the current local day."""
    async with _scan_lock_for(store.db):
        use_system_tz = now is None or now.tzinfo is None
        local_now = _local_now(now)
        today = local_now.date()
        tz = local_now.tzinfo
        now_utc = local_now.astimezone(timezone.utc)
        now_utc_str = _format_utc(now_utc)

        all_suggestions = await store.list_suggestions(status=None)
        if _offered_today(all_suggestions, today=today, tz=tz, use_system_tz=use_system_tz):
            return None

        candidates, values_by_project = await _collect_with_values(
            db,
            project_path=project_path,
            nets=nets,
            project_resolver=project_resolver,
        )
        clusters = [c for c in cluster_candidates(candidates) if len(c.session_ids) >= MIN_SESSIONS]
        if not clusters:
            return None

        clusters.sort(
            key=lambda c: (
                -len(c.session_ids),
                -max(_sort_timestamp(item.created_at) for item in c.candidates),
                c.project_path,
                c.fingerprint,
            )
        )
        dismissals = await store.list_dismissals()
        existing_lines_cache: dict[str, list[str]] = {}
        strict_project = project_path is not None

        for cluster in clusters:
            if all(item.had_secret for item in cluster.candidates):
                continue
            if not cluster.sentence or not cluster.draft_content:
                continue
            if any(matches_dismissal(cluster, row, now_utc=now_utc) for row in dismissals):
                continue
            if any(_matches_existing_suggestion(cluster, row, now_utc=now_utc) for row in all_suggestions):
                continue

            existing = existing_lines_cache.get(cluster.project_path)
            if existing is None:
                existing = rule_lines(cluster.project_path)
                existing_lines_cache[cluster.project_path] = existing
            if matches_existing_rule(cluster.tokens, cluster.negated, existing):
                continue

            proj_values = values_by_project.get(cluster.project_path)
            try:
                preview = build_offer_preview(
                    cluster.project_path,
                    cluster.draft_content,
                    extra_values=proj_values,
                )
            except RuleSecretError:
                continue
            except (Refused, RuleFileError):
                if strict_project:
                    raise
                continue

            evidence = {
                "sessions": list(cluster.session_ids),
                "sources": [
                    {
                        "session_id": item.session_id,
                        "title": item.session_title,
                        "at": item.created_at,
                        "kind": item.source_kind,
                    }
                    for item in cluster.candidates
                ],
                "pattern": cluster.pattern_dict(),
            }
            clean_sentence = _scrub_text(cluster.sentence, proj_values) or ""
            clean_draft = _scrub_text(cluster.draft_content, proj_values) or ""
            clean_evidence = _serialize_scrubbed_json(evidence, extra_values=proj_values) or "{}"

            async def _try_insert(
                cluster: CorrectionCluster = cluster,
                target: str = preview.target,
                clean_sentence: str = clean_sentence,
                clean_draft: str = clean_draft,
                clean_evidence: str = clean_evidence,
            ) -> tuple[str, dict[str, Any] | None]:
                async with store.db._connect(isolation_level=None) as conn:
                    conn.row_factory = aiosqlite.Row
                    await store.db._configure_conn(conn, synchronous="FULL")
                    await conn.execute("BEGIN IMMEDIATE")
                    try:
                        async with conn.execute(
                            "SELECT * FROM rule_suggestions ORDER BY created_at ASC, rowid ASC"
                        ) as cur:
                            current_suggestions = [dict(r) for r in await cur.fetchall()]
                        if _offered_today(
                            current_suggestions,
                            today=today,
                            tz=tz,
                            use_system_tz=use_system_tz,
                        ):
                            await conn.execute("ROLLBACK")
                            return "capped", None
                        async with conn.execute("SELECT * FROM rule_dismissals") as cur:
                            current_dismissals = [dict(r) for r in await cur.fetchall()]
                        if any(matches_dismissal(cluster, row, now_utc=now_utc) for row in current_dismissals):
                            await conn.execute("ROLLBACK")
                            return "skip", None
                        if any(
                            _matches_existing_suggestion(cluster, row, now_utc=now_utc)
                            for row in current_suggestions
                        ):
                            await conn.execute("ROLLBACK")
                            return "skip", None
                        sid = uuid.uuid4().hex
                        await conn.execute(
                            """
                            INSERT INTO rule_suggestions (
                                id, source, project_path, fingerprint, target, sentence,
                                draft_content, evidence_json, status, last_offered_at,
                                snooze_until, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, NULL, ?)
                            """,
                            (
                                sid,
                                SUGGESTION_SOURCE,
                                cluster.project_path,
                                cluster.fingerprint,
                                target,
                                clean_sentence,
                                clean_draft,
                                clean_evidence,
                                now_utc_str,
                                now_utc_str,
                            ),
                        )
                        async with conn.execute(
                            "SELECT * FROM rule_suggestions WHERE id = ?", (sid,)
                        ) as cur:
                            row = await cur.fetchone()
                        await conn.execute("COMMIT")
                        return "inserted", dict(row) if row is not None else None
                    except Exception:
                        with suppress(sqlite3.OperationalError):
                            await conn.execute("ROLLBACK")
                        raise

            outcome, created = await store.db._run_write(_try_insert)
            if outcome == "capped":
                return None
            if outcome == "skip" or created is None:
                continue
            return {
                **created,
                "target": preview.target,
                "exists": preview.exists,
                "current_hash": preview.current_hash,
                "diff_preview": preview.diff_preview,
            }
        return None


def _suggestion_fingerprint_and_pattern(
    suggestion: Mapping[str, Any],
) -> tuple[str | None, dict[str, Any]]:
    pattern = _extract_suggestion_pattern(suggestion)
    raw_fp = suggestion.get("fingerprint")
    fp = str(raw_fp) if isinstance(raw_fp, str) and raw_fp else None
    if pattern is not None:
        canonical, tokens, negated = pattern
        pattern_dict = {
            "canonical": canonical,
            "tokens": sorted(tokens),
            "negated": bool(negated) if negated is not None else False,
        }
        if fp is None:
            fp = fingerprint_for(canonical, negated=bool(negated))
        return fp, pattern_dict
    return fp, {}


async def snooze_offer(
    store: RulesStore,
    suggestion_id: str,
    *,
    now: datetime | None = None,
    days: int = SNOOZE_DAYS,
) -> dict[str, Any] | None:
    """Snooze a suggestion for `days` (default 14) without overwriting permanent dismissals."""
    now_utc = _local_now(now).astimezone(timezone.utc)
    now_utc_str = _format_utc(now_utc)
    snooze_until = _format_utc(now_utc + timedelta(days=days))

    async def _op() -> dict[str, Any] | None:
        async with store.db._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await store.db._configure_conn(conn, synchronous="FULL")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                async with conn.execute(
                    "SELECT * FROM rule_suggestions WHERE id = ?", (suggestion_id,)
                ) as cur:
                    row = await cur.fetchone()
                if row is None:
                    await conn.execute("ROLLBACK")
                    return None
                existing = dict(row)
                if str(existing.get("status") or "") == "dismissed":
                    await conn.execute("ROLLBACK")
                    return existing
                fp, pattern_dict = _suggestion_fingerprint_and_pattern(existing)
                if fp is not None:
                    async with conn.execute(
                        "SELECT reason FROM rule_dismissals WHERE project_path = ? AND fingerprint = ?",
                        (str(existing["project_path"]), fp),
                    ) as cur:
                        dismissal_row = await cur.fetchone()
                    if dismissal_row is not None and str(dismissal_row[0]) == "never":
                        await conn.execute("ROLLBACK")
                        return existing
                    clean_pattern = _serialize_scrubbed_json(pattern_dict) or "{}"
                    await conn.execute(
                        """
                        INSERT INTO rule_dismissals (
                            project_path, fingerprint, pattern_json, reason, snooze_until, created_at
                        ) VALUES (?, ?, ?, 'snooze', ?, ?)
                        ON CONFLICT (project_path, fingerprint) DO UPDATE SET
                            pattern_json = excluded.pattern_json,
                            reason = excluded.reason,
                            snooze_until = excluded.snooze_until,
                            created_at = excluded.created_at
                        WHERE rule_dismissals.reason != 'never'
                        """,
                        (str(existing["project_path"]), fp, clean_pattern, snooze_until, now_utc_str),
                    )
                await conn.execute(
                    "UPDATE rule_suggestions SET status = 'snoozed', snooze_until = ? "
                    "WHERE id = ? AND status != 'dismissed'",
                    (snooze_until, suggestion_id),
                )
                async with conn.execute(
                    "SELECT * FROM rule_suggestions WHERE id = ?", (suggestion_id,)
                ) as cur:
                    updated = await cur.fetchone()
                await conn.execute("COMMIT")
                return dict(updated) if updated is not None else None
            except Exception:
                with suppress(sqlite3.OperationalError):
                    await conn.execute("ROLLBACK")
                raise

    return await store.db._run_write(_op)


async def dismiss_offer_never(
    store: RulesStore,
    suggestion_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Permanently mute a suggestion's pattern for its project in `rule_dismissals`."""
    now_utc = _local_now(now).astimezone(timezone.utc)
    now_utc_str = _format_utc(now_utc)

    async def _op() -> dict[str, Any] | None:
        async with store.db._connect(isolation_level=None) as conn:
            conn.row_factory = aiosqlite.Row
            await store.db._configure_conn(conn, synchronous="FULL")
            await conn.execute("BEGIN IMMEDIATE")
            try:
                async with conn.execute(
                    "SELECT * FROM rule_suggestions WHERE id = ?", (suggestion_id,)
                ) as cur:
                    row = await cur.fetchone()
                if row is None:
                    await conn.execute("ROLLBACK")
                    return None
                existing = dict(row)
                fp, pattern_dict = _suggestion_fingerprint_and_pattern(existing)
                if fp is not None:
                    clean_pattern = _serialize_scrubbed_json(pattern_dict) or "{}"
                    await conn.execute(
                        """
                        INSERT INTO rule_dismissals (
                            project_path, fingerprint, pattern_json, reason, snooze_until, created_at
                        ) VALUES (?, ?, ?, 'never', NULL, ?)
                        ON CONFLICT (project_path, fingerprint) DO UPDATE SET
                            pattern_json = excluded.pattern_json,
                            reason = 'never',
                            snooze_until = NULL,
                            created_at = excluded.created_at
                        """,
                        (str(existing["project_path"]), fp, clean_pattern, now_utc_str),
                    )
                await conn.execute(
                    "UPDATE rule_suggestions SET status = 'dismissed', snooze_until = NULL WHERE id = ?",
                    (suggestion_id,),
                )
                async with conn.execute(
                    "SELECT * FROM rule_suggestions WHERE id = ?", (suggestion_id,)
                ) as cur:
                    updated = await cur.fetchone()
                await conn.execute("COMMIT")
                return dict(updated) if updated is not None else None
            except Exception:
                with suppress(sqlite3.OperationalError):
                    await conn.execute("ROLLBACK")
                raise

    return await store.db._run_write(_op)
