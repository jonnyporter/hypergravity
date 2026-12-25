"""Every family that the MLX program knows, as a tiny model of random numbers.

They need MLX, see test_mlx_machine.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import machine as machines  # noqa: E402
from support.tiny_mlx import TINY, machine, words  # noqa: E402


LIMIT = 1e-3


@pytest.fixture(scope="module", params=TINY)
def tiny(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Any:
    mx.set_default_device(mx.cpu)
    return machine(tmp_path_factory.mktemp("tiny") / "model", request.param)


def plain(tiny: Any, tokens: list[int]) -> Any:
    """What the library says after all of these, read at once and with nothing kept."""
    if hasattr(tiny.words, "_rope_deltas"):
        tiny.words._rope_deltas = tiny.words._position_ids = None
    out = tiny.words(mx.array([tokens]), cache=tiny.words.make_cache()).logits[0]
    mx.eval(out)
    return out


def off(one: Any, other: Any) -> float:
    return float(mx.abs(one - other).max().item() / mx.abs(other).max().item())


def read(tiny: Any, state: Any, tokens: list[int]) -> Any:
    return tiny.read(state, tokens, lambda done: None)[-1]


def test_reading_in_pieces(tiny: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(machines, "AT_ONCE", 100)
    tokens, state = words(430), tiny.fresh()
    assert off(read(tiny, state, tokens), plain(tiny, tokens)[-1]) < LIMIT


def test_rows_that_are_taken_back(tiny: Any) -> None:
    tokens, state = words(300), tiny.fresh()
    read(tiny, state, tokens)
    for kept in (1, 3, 8, 2, 8, 5):
        rows = words(8, seed=len(tokens))
        state.try_rows(8)
        assert off(tiny.step(state, mx.array(rows)), plain(tiny, [*tokens, *rows])[-8:]) < LIMIT
        state.keep_rows(kept, 8)
        tokens += rows[:kept]
        assert state.length == len(tokens)


def test_marks_copies_and_files(tiny: Any, tmp_path: Path) -> None:
    tokens, state = words(500), tiny.fresh()
    read(tiny, state, tokens[:300])
    mark = state.mark()
    read(tiny, state, tokens[300:])
    other = words(60, seed=5)
    expected = plain(tiny, [*tokens[:300], *other])[-1]
    assert off(read(tiny, state.branch(mark, 300), other), expected) < LIMIT
    state.write(tmp_path / "kept.safetensors", {}, [mark, state.mark()])
    again = tiny.fresh()
    _, marks = again.read(tmp_path / "kept.safetensors")
    assert off(read(tiny, again, other), plain(tiny, [*tokens, *other])[-1]) < LIMIT
    for place, back in ((state, mark), (again, marks[0])):
        place.return_to(back)
        assert off(read(tiny, place, other), expected) < LIMIT
