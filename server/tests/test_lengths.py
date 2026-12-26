"""Conversation lengths: what fits on this Mac, what it costs, and how `hyg` reads them."""

from __future__ import annotations

import io
import json
import shlex
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import pytest

from hypergravity_server.config import GIB
from hypergravity_server.hyg import commands, screen
from hypergravity_server.hyg.__main__ import HELP, read
from hypergravity_server.hyg.mac import HygProblem
from hypergravity_server.lmstudio import LMStudioClient, _items_from_rest, _model_from_item
from hypergravity_server.localmodels import fit, words
from hypergravity_server.localmodels.find import Found
from hypergravity_server.localmodels.library import Entry
from hypergravity_server.localmodels.listing import describe
from hypergravity_server.localmodels.process import EngineError, Helper
from hypergravity_server.localmodels.service import _length_for
from hypergravity_server.models import ContextMemory
from support.fake_lmstudio import FakeLMStudio, default_state

GB = 10**9
SUPPORT = Path(__file__).resolve().parent / "support"


def test_one_million_model_with_sliding_windows_on_smaller_mac() -> None:
    # Most layers use a 4096-token sliding window; only the full layers grow past it.
    model = Found(
        "/models/long-1m", "mlx", family="qwen3", size=18 * GB, context=1_048_576,
        shape={"per_token": 40_000, "windows": {"4096": 200_000}, "fixed": 0},
    )
    entry = Entry("long-1m", model, "Long 1M")
    room = fit.Room(limit=36 * GB, free=32 * GB)

    info = describe(entry, "mlx", room)
    assert info.context_max == 1_048_576
    assert info.context_auto and fit.USEFUL <= info.context_auto <= 131_072
    assert info.context_possible and 131_072 < info.context_possible < 1_048_576
    assert info.context_possible % 1024 == 0
    assert fit.fits(model, info.context_possible, room) != "no"
    assert fit.fits(model, info.context_possible + 1024, room) == "no"

    assert [p.tokens for p in info.context_memory] == [
        8192, 16384, 32768, 65536, 131072, 262144, 524288, 1_048_576,
    ]
    assert all(p.bytes == fit.needed(model, p.tokens) for p in info.context_memory)
    # Past the window, doubling from 8K to 16K grows only by the full-attention layers.
    assert info.context_memory[1].bytes - info.context_memory[0].bytes == 8192 * 40_000
    assert all(p.bytes <= room.limit for p in info.context_memory if p.tokens <= info.context_possible)
    assert all(p.bytes > room.limit for p in info.context_memory if p.tokens > info.context_possible)

    # Loading accepts context_possible and refuses the next step with the same limit.
    assert _length_for(entry, info.context_possible, room) == info.context_possible
    with pytest.raises(EngineError) as exc:
        _length_for(entry, info.context_possible + 1024, room)
    assert str(exc.value) == words.length_does_not_fit(
        entry.title, info.context_possible + 1024, info.context_possible
    )


@pytest.mark.parametrize(
    ("limit", "expected"),
    [
        (512, [512]),
        (4_096, [4_096]),
        (8_192, [8_192]),
        (40_960, [8_192, 16_384, 32_768, 40_960]),
        (1_000_000, [8_192, 16_384, 32_768, 65_536, 131_072, 262_144, 524_288, 1_000_000]),
    ],
)
def test_context_memory_steps_end_at_model_limit(limit: int, expected: list[int]) -> None:
    model = Found("/models/m", "mlx", family="qwen3", size=4 * GB, context=limit, shape={"per_token": 10_000})
    info = describe(Entry("m", model, "M"), "mlx", fit.Room(64 * GB, 60 * GB))
    assert info.context_possible == limit
    assert [p.tokens for p in info.context_memory] == expected
    assert all(p.bytes == fit.needed(model, p.tokens) for p in info.context_memory)


def test_model_that_names_no_limit() -> None:
    model = Found(
        "/models/open", "mlx", family="qwen3", size=4 * GB, context=0,
        shape={"per_token": 20_000, "windows": {}, "fixed": 0},
    )
    entry = Entry("open", model, "Open")
    plenty = fit.Room(limit=64 * GB, free=60 * GB)

    assert fit.longest(model, plenty) == 131_072
    assert fit.most_possible(model, plenty) == 1_048_576

    info = describe(entry, "mlx", plenty)
    assert info.context_max is None
    assert info.context_auto == 131_072
    assert info.context_possible == 1_048_576
    assert [p.tokens for p in info.context_memory] == [
        8192, 16384, 32768, 65536, 131072, 262144, 524288, 1_048_576,
    ]
    assert all(p.bytes == fit.needed(model, p.tokens) for p in info.context_memory)

    smaller = fit.Room(limit=12 * GB, free=10 * GB)
    possible = fit.most_possible(model, smaller)
    assert 131_072 < possible < 1_048_576
    assert fit.fits(model, possible, smaller) != "no"
    assert fit.fits(model, possible + 1024, smaller) == "no"


def test_model_that_does_not_fit_and_model_without_engine() -> None:
    model = Found(
        "/models/huge", "mlx", family="qwen3", size=40 * GB, context=131_072,
        shape={"per_token": 60_000, "windows": {}, "fixed": 0},
    )
    entry = Entry("huge", model, "Huge")
    room = fit.Room(limit=24 * GB, free=20 * GB)

    info = describe(entry, "mlx", room)
    assert info.state == "too_large"
    assert info.fits_in_memory is False
    assert info.context_max == 131_072
    assert info.context_auto is None
    assert info.context_possible is None
    assert [p.tokens for p in info.context_memory] == [8192, 16384, 32768, 65536, 131072]
    assert all(p.bytes == fit.needed(model, p.tokens) > room.limit for p in info.context_memory)

    # Fits at 4,096 tokens, but not at LEAST (8,192), so it is still marked too_large.
    borderline = Found(
        "/models/edge", "mlx", family="qwen3", size=20 * GB, context=131_072,
        shape={"per_token": 500_000, "windows": {}, "fixed": 0},
    )
    edge = describe(Entry("edge", borderline, "Edge"), "mlx", fit.Room(limit=24 * GB, free=24 * GB))
    assert fit.needed(borderline, 4096) <= 24 * GB < fit.needed(borderline, 8192)
    assert edge.state == "too_large"
    assert edge.fits_in_memory is False
    assert edge.context_auto is None
    assert edge.context_possible is None

    no_engine = describe(Entry("unknown", model, "Unknown", why="unknown"), "", room)
    assert no_engine.context_possible is None
    assert no_engine.context_memory == []


def test_model_with_helper_counts_helper_room() -> None:
    model = Found(
        "/big.gguf", "gguf", family="qwen3", size=10 * GIB, context=262_144,
        shape={"per_token": 65_536, "windows": {}, "fixed": 0},
    )
    helper_found = Found(
        "/small.gguf", "gguf", family="dflash", size=2 * GIB,
        shape={"per_token": 8_192, "windows": {}, "fixed": 0},
    )
    helper = Helper("/small.gguf", "draft-dflash", 2 * GIB, ahead=7, found=helper_found)
    entry = Entry("big", model, "Big")
    both = fit.together(model, helper_found)

    room = fit.Room(limit=24 * GIB, free=22 * GIB)
    alone = describe(entry, "llama", room)
    with_helper = describe(entry, "llama", room, helper=helper)
    assert with_helper.helper and with_helper.helper.used is True
    assert with_helper.context_possible == fit.most_possible(both, room)
    assert alone.context_possible and with_helper.context_possible < alone.context_possible
    assert with_helper.context_memory == [
        ContextMemory(tokens=t, bytes=fit.needed(both, t))
        for t in (8192, 16384, 32768, 65536, 131072, 262144)
    ]
    assert all(
        a.bytes < b.bytes
        for a, b in zip(alone.context_memory, with_helper.context_memory, strict=True)
    )

    # Without free memory for the helper, the helper stays out of the counts too.
    tight_room = fit.Room(limit=24 * GIB, free=12 * GIB, from_others=4 * GIB)
    without_room = describe(entry, "llama", tight_room, helper=helper)
    assert without_room.helper and without_room.helper.used is False
    assert without_room.context_possible == fit.most_possible(model, tight_room)
    assert without_room.context_memory == alone.context_memory

    # When loaded, counts follow whether the helper is actually in use.
    loaded_alone = describe(entry, "llama", room, loaded=True, helper=helper, helps=False)
    assert loaded_alone.helper and loaded_alone.helper.used is False
    assert loaded_alone.context_possible == fit.most_possible(model, room)
    assert loaded_alone.context_possible and loaded_alone.context_possible >= 180_000
    assert loaded_alone.context_memory == alone.context_memory

    loaded_with_helper = describe(entry, "llama", tight_room, loaded=True, helper=helper, helps=True)
    assert loaded_with_helper.helper and loaded_with_helper.helper.used is True
    assert loaded_with_helper.context_possible == fit.most_possible(both, tight_room)
    assert loaded_with_helper.context_memory == with_helper.context_memory

    # Built-in helpers count their working memory too.
    built_in = describe(entry, "llama", room, helper=Helper("", "draft-mtp", 0, ahead=3))
    assert built_in.helper and built_in.helper.state == "built_in" and built_in.helper.used is True
    assert built_in.context_memory[0].bytes == fit.needed(fit.together(model, None), 8192)

    # A model with no limit keeps an explicit wish above 128K when a helper fits.
    open_model = Found(
        "/open.gguf", "gguf", family="qwen3", size=4 * GIB, context=0,
        shape={"per_token": 16_384, "windows": {}, "fixed": 0},
    )
    assert fit.length_with_helper(open_model, helper_found, 262_144, fit.Room(64 * GIB, 64 * GIB)) == 262_144


async def test_lm_studio_models_only_carry_max_context_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    item = _model_from_item(
        {"modelKey": "long-lms", "displayName": "Long LMS", "sizeBytes": 10 * GB, "maxContextLength": 1_048_576},
        set(),
        36 * GIB,
    )
    assert item is not None
    assert item.context_max == 1_048_576
    assert item.context_auto is None
    assert item.context_possible is None
    assert item.context_memory == []

    for bad in (None, 0, -1, True, "131072"):
        raw: dict[str, Any] = {"modelKey": "no-limit", "sizeBytes": 4 * GB}
        if bad is not None:
            raw["maxContextLength"] = bad
        missing = _model_from_item(raw, set(), 36 * GIB)
        assert missing is not None and missing.context_max is None
        assert missing.context_possible is None and missing.context_memory == []

    rest = _items_from_rest({"models": [{"key": "rest-one", "max_context_length": 262_144}]})
    rest_model = _model_from_item(rest[0], set(), 36 * GIB)
    assert rest_model is not None and rest_model.context_max == 262_144

    state_path = tmp_path / "state.json"
    state = default_state()
    state["models"].append({
        "id": "million-mlx", "display_name": "Million MLX", "format": "mlx",
        "size_bytes": 12 * GB, "max_context_length": 1_048_576,
    })
    state["models"].append({
        "id": "unbounded-mlx", "display_name": "Unbounded MLX", "format": "mlx",
        "size_bytes": 4 * GB, "max_context_length": None,
    })
    state_path.write_text(json.dumps(state), encoding="utf-8")

    lms_wrapper = tmp_path / "lms"
    lms_wrapper.write_text(
        f"#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(SUPPORT / 'fake_lms.py'))} \"$@\"\n",
        encoding="utf-8",
    )
    lms_wrapper.chmod(0o755)
    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", str(lms_wrapper))
    monkeypatch.setenv("FAKE_LMS_STATE", str(state_path))
    monkeypatch.setenv("FAKE_LMS_DELAY", "0")

    with FakeLMStudio(state_path=state_path, port=0, delay=0.0) as server:
        client = LMStudioClient(base_url=server.url)
        by_id = {m.id: m for m in await client.list_models()}

    assert by_id["muse-glimmer-1.5-30b-mlx"].context_max == 131_072
    assert by_id["coder-small-8b"].context_max == 65_536
    assert by_id["million-mlx"].context_max == 1_048_576
    assert by_id["unbounded-mlx"].context_max is None
    for model in by_id.values():
        assert model.context_auto is None
        assert model.context_possible is None
        assert model.context_memory == []


async def test_lm_studio_cached_none_does_not_overwrite_max_context_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    v0_payload: list[dict[str, Any] | None] = [None]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/v0/models" and v0_payload[0] is not None:
                body = json.dumps(v0_payload[0]).encode()
                self.send_response(200)
            elif self.path == "/v1/models":
                body = json.dumps({"data": [{"id": "m1", "size_bytes": 5 * GB}]}).encode()
                self.send_response(200)
            else:
                body = b"{}"
                self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_: Any) -> None:
            return

    monkeypatch.setenv("HYPERGRAVITY_LMS_BIN", "none")
    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = LMStudioClient(base_url=f"http://127.0.0.1:{server.server_port}")
        first = await client.list_models()
        assert len(first) == 1 and first[0].context_max is None

        v0_payload[0] = {
            "data": [{"id": "m1", "size_bytes": 5 * GB, "max_context_length": 131_072}]
        }
        second = await client.list_models()
        assert len(second) == 1 and second[0].context_max == 131_072

        v0_payload[0] = None
        third = await client.list_models()
        assert len(third) == 1 and third[0].context_max == 131_072
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("auto", 0),
        ("AUTO", 0),
        (" Auto ", 0),
        ("0", 0),
        ("1", 1_024),
        ("64", 65_536),
        ("128", 131_072),
        ("1024", 1_048_576),
        ("4095", 4095 * 1024),
        ("4096", 4_096),
        ("8192", 8_192),
        ("1,024", 1_024),
        ("300000", 300_000),
        ("300,000", 300_000),
        ("1,048,576", 1_048_576),
        ("1K", 1_024),
        ("64K", 65_536),
        ("64k", 65_536),
        ("1.5K", 1_536),
        ("1M", 1_048_576),
        ("1m", 1_048_576),
        ("0.5M", 524_288),
        ("0.5m", 524_288),
        ("0.25M", 262_144),
    ],
)
def test_hyg_context_valid_spellings(raw: str, expected: int) -> None:
    assert commands.parse_context(raw) == expected
    name, args, _ = read(["load", "one", "--context", raw])
    assert name == "load" and args.context == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "big",
        "-64",
        "-1M",
        "+64",
        "0K",
        "0M",
        "0.0M",
        "0.5K",
        "0.001K",
        "0.0001M",
        "1,000",
        "1,023",
        "64G",
        "64KB",
        "1MB",
        "64.5",
        "300,00",
        "0,000",
        ",300",
        "300,",
        "64 K",
        "1.2.3M",
        "64K\n1M",
    ],
)
def test_hyg_context_invalid_spellings_are_refused(raw: str) -> None:
    with pytest.raises(HygProblem) as exc:
        read(["load", "one", f"--context={raw}"])
    line = str(exc.value)
    assert "\n" not in line
    assert "64K" in line and "1M" in line


@pytest.mark.parametrize("raw", ["-64", "-1M", "-64K", "-0.5M", "-1,000"])
def test_hyg_context_negative_separate_argument_is_refused(raw: str) -> None:
    with pytest.raises(HygProblem) as exc:
        read(["load", "one", "--context", raw])
    line = str(exc.value)
    assert "\n" not in line
    assert "64K" in line and "1M" in line


def test_hyg_help_fits_existing_columns() -> None:
    lines = HELP.splitlines()
    assert max(len(line) for line in lines) <= 78
    load_line = next(line for line in lines if line.startswith("  hyg load NAME"))
    models_line = next(line for line in lines if line.startswith("  hyg models"))
    assert load_line.index("--context") == models_line.index("list models")
    assert "64K" in load_line and "1M" in load_line and "auto" in load_line


async def test_hyg_load_sends_tokens_directly() -> None:
    posted: list[tuple[str, dict[str, Any]]] = []

    class StubMac:
        async def get(self, path: str, **_: Any) -> dict[str, Any]:
            if path == "/api/models":
                return {
                    "models": [{
                        "id": "one", "display_name": "One", "state": "ready",
                        "fits_in_memory": True, "line": "Fits in memory",
                    }]
                }
            return {"sessions": []}

        async def post(self, path: str, body: dict[str, Any] | None = None, **_: Any) -> dict[str, Any]:
            assert body is not None
            posted.append((path, body))
            return {
                "status": "loaded",
                "model_id": body["model_id"],
                "context_length": body["context_length"] or 65_536,
            }

    for raw, sent, shown in (
        (None, 0, "64K"),
        ("0", 0, "64K"),
        ("64", 65_536, "64K"),
        ("4096", 4_096, "4K"),
        ("1M", 1_048_576, "1M"),
        ("0.5M", 524_288, "512K"),
        ("300000", 300_000, "300,000"),
        ("300,000", 300_000, "300,000"),
        ("auto", 0, "64K"),
    ):
        posted.clear()
        out = io.StringIO()
        argv = ["load", "one"] if raw is None else ["load", "one", "--context", raw]
        _, args, command = read(argv)
        desk = commands.Desk(StubMac(), screen.Screen(out, io.StringIO()), None, args)  # type: ignore[arg-type]
        assert await command(desk) == 0
        assert posted == [("/api/models/load", {"model_id": "one", "context_length": sent})]
        assert out.getvalue() == f"One loaded. Conversation length: {shown}.\n"


def test_thirty_models_are_described_without_disk_access() -> None:
    room = fit.Room(limit=36 * GB, free=32 * GB)
    entries = [
        Entry(
            f"model-{i}",
            Found(
                f"/does-not-exist/model-{i}", "mlx", family="qwen3",
                size=(4 + i % 10) * GB, context=1_048_576 if i % 3 == 0 else 131_072,
                shape={"per_token": 40_000, "windows": {"4096": 120_000}, "fixed": 0},
            ),
            f"Model {i}",
        )
        for i in range(30)
    ]
    began = time.monotonic()
    rows = [describe(entry, "mlx", room) for entry in entries]
    took = time.monotonic() - began
    assert len(rows) == 30 and took < 0.2
    assert all(row.context_possible and row.context_memory for row in rows)
