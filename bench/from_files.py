"""Measures offline how much of recorded model output could be guessed from project files.

    python bench/from_files.py --tokenizer <model folder> --project <folder> \
        --written <file.jsonl> [--most 7]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import stat
import sys
import time
from array import array
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "server"
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))

from hypergravity_server import project_text  # noqa: E402
from hypergravity_server.files.spots import Refused, Spot, held, parts_of, true_folder  # noqa: E402
from hypergravity_server.platform import at  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.drafts import MOST as ENGINE_MOST, Lookup  # noqa: E402

DEFAULT_MOST = 7
MIN_MATCH = 3
MAX_MATCH = 12
STRICT_MIN_MATCH = 6
KINDS = ("answer", "thought", "call")
SOURCES = ("a", "b", "c", "d", "e")
SOURCE_LABELS = {
    "a": "nothing",
    "b": "before",
    "c": "files",
    "d": "before+files",
    "e": "before+files (>=6)",
}

_GAP = -1
# Large enough that `project_text.base_of` keeps every readable project file instead of dropping for room.
_PROJECT_MOST = 10_000_000


class Encoder(Protocol):
    def encode(self, text: str) -> list[int]: ...


@dataclass(frozen=True)
class Step:
    before: str
    text: str
    kind: str


@dataclass
class Counts:
    tokens: int = 0
    steps: int = 0
    guessed_tokens: int = 0
    guesses: int = 0
    wrong_first: int = 0

    def add(self, other: Counts) -> None:
        self.tokens += other.tokens
        self.steps += other.steps
        self.guessed_tokens += other.guessed_tokens
        self.guesses += other.guesses
        self.wrong_first += other.wrong_first


@dataclass(frozen=True)
class Metric:
    tokens: int
    steps: int
    guessed_tokens: int
    guesses: int
    wrong_first: int
    tokens_per_step: float
    guessed_share: float
    wrong_first_share: float
    steps_saved_vs_b: int
    steps_saved_share_vs_b: float


@dataclass(frozen=True)
class IndexInfo:
    files: int
    tokens: int
    keys: int
    size_bytes: int
    build_seconds: float


@dataclass(frozen=True)
class Report:
    index: IndexInfo
    most: int
    by_kind: dict[str, dict[str, Metric]]
    total: dict[str, Metric]


class _Tokenizer:
    """Mirrors `mlx_worker.model.Tokenizer` without importing MLX or mutating `sys.meta_path`."""

    def __init__(self, folder: Path) -> None:
        from tokenizers import Tokenizer as Whole

        self._whole = Whole.from_file(str(folder / "tokenizer.json"))
        self._whole.no_truncation()
        self._whole.no_padding()

    def encode(self, text: str) -> list[int]:
        return list(self._whole.encode(text, add_special_tokens=False).ids)


def load_tokenizer(folder: Path) -> Encoder:
    """Loads `<folder>/tokenizer.json` the same way `mlx_worker.model.Tokenizer` does."""
    folder = Path(folder)
    if not (folder / "tokenizer.json").is_file():
        raise FileNotFoundError(f"tokenizer.json not found in {folder}")
    return _Tokenizer(folder)


def load_written(path: Path) -> list[Step]:
    """Reads JSONL step records (`before`, `text`, `kind`) from `path`."""
    steps: list[Step] = []
    # Text-mode iteration splits only on \n, \r\n and \r, keeping \u2028/\u2029/\x85 intact inside JSON strings.
    with Path(path).open(encoding="utf-8") as handle:
        for number, raw in enumerate(handle, 1):
            line = raw.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: invalid JSON: {exc}") from exc
            if not isinstance(item, dict):
                raise ValueError(f"{path}:{number}: expected a JSON object")
            for key in ("before", "text", "kind"):
                if key not in item or not isinstance(item[key], str):
                    raise ValueError(f"{path}:{number}: {key!r} must be a string")
            kind = item["kind"]
            if kind not in KINDS:
                raise ValueError(f"{path}:{number}: unknown kind {kind!r}")
            steps.append(Step(before=item["before"], text=item["text"], kind=kind))
    return steps


# --- Project file index ------------------------------------------------------------------------


class FileIndex:
    """Trigram index over tokenized project files, with gaps between files."""

    def __init__(
        self,
        paths: list[str],
        text: array,
        file_of: array,
        file_ends: list[int],
        after: dict[tuple[int, int, int], list[int]],
        token_count: int,
        build_seconds: float,
    ) -> None:
        self.paths = paths
        self._text = text
        self._file_of = file_of
        self._file_ends = file_ends
        self._after = after
        self.token_count = token_count
        self.build_seconds = build_seconds

    @classmethod
    def build(cls, files: Sequence[tuple[str, str]], encode: Callable[[str], list[int]]) -> FileIndex:
        began = time.perf_counter()
        paths: list[str] = []
        text = array("i")
        file_of = array("i")
        file_ends: list[int] = []
        after: dict[tuple[int, int, int], list[int]] = {}
        token_count = 0

        for rel, body in files:
            file_id = len(paths)
            paths.append(rel)
            tokens = encode(body)
            if tokens and text:
                text.append(_GAP)
                file_of.append(_GAP)
            start = len(text)
            if tokens:
                text.extend(tokens)
                file_of.extend([file_id] * len(tokens))
            stop = len(text)
            file_ends.append(stop)
            token_count += len(tokens)
            for end in range(start + MIN_MATCH, stop):
                key = (text[end - 3], text[end - 2], text[end - 1])
                after.setdefault(key, []).append(end)

        return cls(paths, text, file_of, file_ends, after, token_count, time.perf_counter() - began)

    @property
    def file_count(self) -> int:
        return len(self.paths)

    @property
    def key_count(self) -> int:
        return len(self._after)

    def size_bytes(self) -> int:
        """Approximate in-memory size of the index structures in bytes."""
        int_size = sys.getsizeof(0)
        total = (
            sys.getsizeof(self._text)
            + sys.getsizeof(self._file_of)
            + sys.getsizeof(self._file_ends)
            + len(self._file_ends) * int_size
            + sys.getsizeof(self.paths)
            + sum(sys.getsizeof(path) for path in self.paths)
            + sys.getsizeof(self._after)
        )
        for key, positions in self._after.items():
            total += sys.getsizeof(key) + sys.getsizeof(positions) + len(positions) * int_size
        return total

    def info(self) -> IndexInfo:
        return IndexInfo(
            files=self.file_count,
            tokens=self.token_count,
            keys=self.key_count,
            size_bytes=self.size_bytes(),
            build_seconds=self.build_seconds,
        )


def _read_project_file(root: str, rel: str) -> str | None:
    """Reads one regular local file under `root` without following symlinks or blocking on pipes."""
    try:
        parts = parts_of(root, rel)
    except Refused:
        return None
    if not parts:
        return None
    spot = Spot(root, "/".join(parts))
    max_bytes = project_text._MAX_FILE_BYTES
    try:
        with held(spot) as folder:
            seen = at.stat(spot.name, dir_fd=folder, follow_symlinks=False)
            if not stat.S_ISREG(seen.st_mode) or (getattr(seen, "st_flags", 0) & project_text._IS_ELSEWHERE):
                return None
            fd = at.open(spot.name, os.O_RDONLY | at.O_NONBLOCK | at.O_NOFOLLOW, dir_fd=folder)
            try:
                about = os.fstat(fd)
                if not stat.S_ISREG(about.st_mode) or (getattr(about, "st_flags", 0) & project_text._IS_ELSEWHERE):
                    return None
                if about.st_size > max_bytes:
                    return None
                pieces: list[bytes] = []
                left = max_bytes + 1
                while left > 0 and (piece := os.read(fd, min(left, 1 << 16))):
                    pieces.append(piece)
                    left -= len(piece)
                raw = b"".join(pieces)
            finally:
                os.close(fd)
    except (Refused, OSError):
        return None
    if len(raw) > max_bytes or b"\x00" in raw[: project_text._BINARY_SAMPLE]:
        return None
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _read_project_files(root: str, paths: Sequence[str]) -> list[tuple[str, str]]:
    files: list[tuple[str, str]] = []
    for rel in paths:
        text = _read_project_file(root, rel)
        if text is not None:
            files.append((rel, text))
    return files


async def _load_project_files_async(project: Path) -> list[tuple[str, str]]:
    root = await asyncio.to_thread(true_folder, str(project))
    base = await project_text.base_of(root, most=_PROJECT_MOST)
    return await asyncio.to_thread(_read_project_files, root, list(base.versions))


async def index_project_async(project: Path, encode: Callable[[str], list[int]]) -> FileIndex:
    """Indexes all project files selected by `project_text.base_of`."""
    began = time.perf_counter()
    files = await _load_project_files_async(project)
    index = FileIndex.build(files, encode)
    index.build_seconds = time.perf_counter() - began
    return index


def index_project(project: Path, encode: Callable[[str], list[int]]) -> FileIndex:
    """Synchronous entry point for `index_project_async`."""
    return asyncio.run(index_project_async(project, encode))


class FileMatcher:
    """Finds the longest match of the last 3 to 12 tokens in a `FileIndex`, preferring the last-used file."""

    def __init__(self, index: FileIndex, *, min_match: int = MIN_MATCH, max_match: int = MAX_MATCH) -> None:
        self._index = index
        self._min_match = min_match
        self._max_match = max_match
        self._said: list[int] = []
        self._last_used: list[int] = [0] * index.file_count
        self._cursor: list[int] = [-1] * index.file_count
        self._tick = 0

    def begin(self, before: Sequence[int]) -> None:
        self._said = list(before[-32:])

    def said(self, tokens: Sequence[int]) -> None:
        self._said.extend(tokens)

    def mark_used(self, file_id: int, next_pos: int) -> None:
        if 0 <= file_id < len(self._last_used):
            self._tick += 1
            self._last_used[file_id] = self._tick
            self._cursor[file_id] = next_pos

    def guess(self, most: int) -> tuple[list[int], int, int, int]:
        """Returns `(tokens, match_length, file_id, pos)`, or `([], 0, -1, -1)`."""
        said = self._said
        min_match = self._min_match
        if most <= 0 or len(said) < min_match:
            return [], 0, -1, -1
        index = self._index
        places = index._after.get((said[-3], said[-2], said[-1]))
        if not places:
            return [], 0, -1, -1

        text = index._text
        file_of = index._file_of
        last_used = self._last_used
        cursor = self._cursor
        max_len = min(self._max_match, len(said))

        best_at = -1
        best_len = 0
        best_rec = -1
        best_file = -1
        best_cur = False

        for at in places:
            fid = file_of[at]
            rec = last_used[fid]
            is_cur = at == cursor[fid]
            if best_len:
                can_tie = rec > best_rec or (rec == best_rec and is_cur and not best_cur)
                can_beat = best_len < max_len and at > best_len and text[at - 1 - best_len] == said[-1 - best_len]
                if not can_beat and not can_tie:
                    continue
                if not can_beat and (at < best_len or text[at - best_len] != said[-best_len]):
                    continue
            elif min_match > MIN_MATCH:
                if at < min_match or text[at - min_match] != said[-min_match]:
                    continue

            length = MIN_MATCH
            while length < max_len and at > length and text[at - 1 - length] == said[-1 - length]:
                length += 1
            if length < min_match:
                continue
            if length > best_len or (
                length == best_len and (rec > best_rec or (rec == best_rec and is_cur and not best_cur))
            ):
                best_at = at
                best_len = length
                best_rec = rec
                best_file = fid
                best_cur = is_cur

        if best_at < 0:
            return [], 0, -1, -1
        stop = min(best_at + most, index._file_ends[best_file])
        return list(text[best_at:stop]), best_len, best_file, best_at


# --- Simulation --------------------------------------------------------------------------------


def _run_step(
    text_tokens: Sequence[int],
    most: int,
    ask: Callable[[int], tuple[list[int], int, int]],
    on_taken: Callable[[Sequence[int], int, int, int], None],
) -> Counts:
    cap = min(most, ENGINE_MOST)
    total = len(text_tokens)
    counts = Counts(tokens=total)
    at = 0
    while at < total:
        # Leave room for the one extra verified token that every step produces, as `Writer` does.
        limit = min(cap, total - at - 1)
        guessed, file_id, pos = ask(limit) if limit > 0 else ([], -1, -1)
        right = 0
        if guessed:
            counts.guesses += 1
            while right < len(guessed) and guessed[right] == text_tokens[at + right]:
                right += 1
            if right == 0:
                counts.wrong_first += 1
        taken = text_tokens[at : at + right + 1]
        counts.steps += 1
        counts.guessed_tokens += right
        on_taken(taken, file_id, pos, right)
        at += len(taken)
    return counts


def _make_lookup(before_tokens: Sequence[int]) -> Lookup:
    lookup = Lookup()
    lookup.add(before_tokens)
    lookup.begin(before_tokens[-32:])
    return lookup


def _guess_lookup_min(conv: Lookup, most: int, min_match: int) -> tuple[list[int], int]:
    """Same search as `Lookup.guess`, skipping matches under `min_match` and moving `_at` only on a hit."""
    text, said = conv._text, conv._said
    if conv._sure:
        return (conv._up_to_gap(conv._at, most), 6) if 6 >= min_match else ([], 0)
    if most <= 0 or len(said) < min_match or len(said) < MIN_MATCH:
        return [], 0
    places = conv._after.get((said[-3], said[-2], said[-1]), ())
    best, best_length = 0, 0
    for at in [*places[-24:], conv._at]:
        if at >= len(text) or text[at] < 0:
            continue
        length = 0
        while length < 32 and length < len(said) and at > length and text[at - 1 - length] == said[-1 - length]:
            length += 1
        if length < min_match:
            continue
        if length + (8 if at == conv._at else 0) >= best_length + (8 if best == conv._at and best_length else 0):
            best, best_length = at, length
    if not best_length:
        return [], 0
    conv._at = best
    return conv._up_to_gap(best, most), best_length


def _measure_source(
    source: str,
    before_tokens: Sequence[int],
    text_tokens: Sequence[int],
    matcher: FileMatcher | None,
    most: int,
) -> Counts:
    if source == "a":
        return _run_step(text_tokens, most, lambda _: ([], -1, -1), lambda *_: None)

    if source == "b":
        conv = _make_lookup(before_tokens)
        return _run_step(
            text_tokens,
            most,
            lambda limit: (conv.guess(limit)[0], -1, -1),
            lambda taken, *_: conv.said(taken),
        )

    assert matcher is not None
    matcher.begin(before_tokens)

    if source == "c":
        def ask_c(limit: int) -> tuple[list[int], int, int]:
            found, _, fid, pos = matcher.guess(limit)
            return found, fid, pos

        def take_c(taken: Sequence[int], fid: int, pos: int, right: int) -> None:
            if fid >= 0 and right > 0:
                matcher.mark_used(fid, pos + len(taken))
            matcher.said(taken)

        return _run_step(text_tokens, most, ask_c, take_c)

    conv = _make_lookup(before_tokens)
    strict = source == "e"

    def ask_both(limit: int) -> tuple[list[int], int, int]:
        found, _ = _guess_lookup_min(conv, limit, STRICT_MIN_MATCH) if strict else conv.guess(limit)
        if found:
            return found, -1, -1
        found, _, fid, pos = matcher.guess(limit)
        if found:
            return found, fid, pos
        return [], -1, -1

    def take_both(taken: Sequence[int], fid: int, pos: int, right: int) -> None:
        conv.said(taken)
        if fid >= 0 and right > 0:
            matcher.mark_used(fid, pos + len(taken))
        matcher.said(taken)

    return _run_step(text_tokens, most, ask_both, take_both)


def _build_metric(counts: Counts, base_b: Counts) -> Metric:
    tok_per_step = counts.tokens / counts.steps if counts.steps else 0.0
    guessed_share = counts.guessed_tokens / counts.tokens if counts.tokens else 0.0
    wrong_first_share = counts.wrong_first / counts.guesses if counts.guesses else 0.0
    saved = base_b.steps - counts.steps
    saved_share = saved / base_b.steps if base_b.steps else 0.0
    return Metric(
        tokens=counts.tokens,
        steps=counts.steps,
        guessed_tokens=counts.guessed_tokens,
        guesses=counts.guesses,
        wrong_first=counts.wrong_first,
        tokens_per_step=tok_per_step,
        guessed_share=guessed_share,
        wrong_first_share=wrong_first_share,
        steps_saved_vs_b=saved,
        steps_saved_share_vs_b=saved_share,
    )


def measure(
    steps: Sequence[Step],
    index: FileIndex,
    encode: Callable[[str], list[int]],
    *,
    most: int = DEFAULT_MOST,
) -> Report:
    """Runs all five sources over `steps` and returns metrics per kind and overall."""
    if most < 1:
        raise ValueError("most must be at least 1")

    matchers: dict[str, FileMatcher | None] = {
        "a": None,
        "b": None,
        "c": FileMatcher(index, min_match=MIN_MATCH),
        "d": FileMatcher(index, min_match=MIN_MATCH),
        "e": FileMatcher(index, min_match=STRICT_MIN_MATCH),
    }
    by_kind_counts: dict[str, dict[str, Counts]] = {}
    total_counts: dict[str, Counts] = {source: Counts() for source in SOURCES}

    for step in steps:
        if step.kind not in KINDS:
            raise ValueError(f"unknown kind {step.kind!r}")
        before_tokens = encode(step.before)
        text_tokens = encode(step.text)
        kind_bucket = by_kind_counts.setdefault(step.kind, {source: Counts() for source in SOURCES})
        for source in SOURCES:
            part = _measure_source(source, before_tokens, text_tokens, matchers[source], most)
            kind_bucket[source].add(part)
            total_counts[source].add(part)

    ordered_kinds = [kind for kind in KINDS if kind in by_kind_counts]
    by_kind = {
        kind: {source: _build_metric(by_kind_counts[kind][source], by_kind_counts[kind]["b"]) for source in SOURCES}
        for kind in ordered_kinds
    }
    total = {source: _build_metric(total_counts[source], total_counts["b"]) for source in SOURCES}
    return Report(index=index.info(), most=min(most, ENGINE_MOST), by_kind=by_kind, total=total)


# --- Formatting and CLI ------------------------------------------------------------------------


def _format_bytes(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.2f} MB"


def _format_saved(metric: Metric) -> str:
    if metric.steps_saved_vs_b == 0:
        return "0 (0.0%)"
    return f"{metric.steps_saved_vs_b:+d} ({metric.steps_saved_share_vs_b * 100:+.1f}%)"


def format_report(report: Report) -> str:
    """Formats index stats and a Markdown table for each kind and overall."""
    idx = report.index
    lines = [
        f"Index: {idx.files} files, {idx.tokens:,} tokens, {idx.keys:,} keys, "
        f"{_format_bytes(idx.size_bytes)}, built in {idx.build_seconds:.3f} s",
        "",
        "| Kind | Source | Tokens | Steps | Tok/step | Guessed | Wrong 1st | Saved vs b |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    groups: list[tuple[str, dict[str, Metric]]] = [
        *((kind, report.by_kind[kind]) for kind in report.by_kind),
        ("all", report.total),
    ]
    for kind, metrics in groups:
        for source in SOURCES:
            m = metrics[source]
            lines.append(
                f"| {kind} | {source} {SOURCE_LABELS[source]} | {m.tokens} | {m.steps} | "
                f"{m.tokens_per_step:.2f} | {m.guessed_share * 100:.1f}% | "
                f"{m.wrong_first_share * 100:.1f}% | {_format_saved(m)} |"
            )
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Measure how much of recorded model output could be guessed from project files."
    )
    parser.add_argument("--tokenizer", type=Path, required=True, help="folder of the model with tokenizer.json")
    parser.add_argument("--project", type=Path, required=True, help="folder of the project to index")
    parser.add_argument("--written", type=Path, required=True, help="JSONL file with before, text and kind per step")
    parser.add_argument("--most", type=int, default=DEFAULT_MOST, help="max tokens guessed per step")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.most < 1:
        parser.error("--most must be at least 1")
    tokenizer = load_tokenizer(args.tokenizer)
    steps = load_written(args.written)
    index = index_project(args.project, tokenizer.encode)
    report = measure(steps, index, tokenizer.encode, most=args.most)
    print(format_report(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
