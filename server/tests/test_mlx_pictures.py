"""Pictures in every family that can see, with tiny models of random numbers.

They need MLX, see test_mlx_machine.py.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import pytest

mx = pytest.importorskip("mlx.core")

from hypergravity_server.localmodels.mlx_worker.networks import open_networks  # noqa: E402

open_networks()

from hypergravity_server.localmodels.mlx_worker import machine as machines  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.pictures import eyes_of  # noqa: E402
from hypergravity_server.localmodels.mlx_worker.prompt import Template, Unreadable, whole  # noqa: E402
from support.tiny_mlx import SEEN, TINY, machine, words  # noqa: E402

LIMIT = 1e-3
SEEING = [family for family, config in TINY.items() if "vision_config" in config]


def picture(width: int, height: int, seed: int = 0, form: str = "PNG", mode: str = "RGB") -> str:
    import numpy as np
    from PIL import Image

    dice = np.random.default_rng(seed)
    small = Image.fromarray(dice.integers(0, 256, (7, 9, len(mode)), np.uint8), mode)
    file = io.BytesIO()
    small.resize((width, height), Image.Resampling.BICUBIC).save(file, form)
    return f"data:image/{form.lower()};base64," + base64.b64encode(file.getvalue()).decode()


def says(*parts: str) -> dict[str, Any]:
    return {
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": part}}
            if part.startswith("data:")
            else {"type": "text", "text": part}
            for part in parts
        ],
    }


CHAT = Template(
    "{% for m in messages %}{% if m.content is string %}{{ m.content }}{% else %}{% for p in m.content %}"
    "{{ '<see>' if p.type == 'image' else p.text }}{% endfor %}{% endif %}|{% endfor %}",
    {},
    "<see>",
)


@pytest.fixture(scope="module", params=SEEING)
def tiny(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Any:
    mx.set_default_device(mx.cpu)
    found = machine(tmp_path_factory.mktemp("tiny") / "model", request.param)
    marks = {"<|image_start|>": 291, "<|image_end|>": 292}
    config = {**TINY[request.param], "boi_token_id": 291, "eoi_token_id": 292}
    if request.param == "gemma":
        config["text_config"] = {**config["text_config"], "use_bidirectional_attention": "vision"}
    # Small enough for the tests.
    settings = {"max_soft_tokens": 40, "min_pixels": 1024}
    found.eyes = eyes_of(found.network, config, settings, marks.get, lambda token: "<see>")
    assert found.eyes and found.eyes.name == "<see>"
    return found


def tokens_of(tiny: Any, *messages: dict[str, Any]) -> list[int]:
    text = CHAT.text(tiny.eyes.look(list(messages)), None, {})
    return tiny.eyes.encode(text, lambda text: words(len(text), seed=len(text)))


def read(tiny: Any, state: Any, tokens: list[int]) -> Any:
    return tiny.read(state, tokens, lambda done: None)[-1]


def off(one: Any, other: Any) -> float:
    return float(mx.abs(one - other).max().item() / mx.abs(other).max().item())


def test_weights_can_load_while_the_window_is_being_captured(tiny: Any) -> None:
    tokens = tokens_of(tiny, says("See ", picture(128, 96)))
    tiny.eyes.prepare()
    tiny.eyes.prepare()
    assert read(tiny, tiny.fresh(), tokens) is not None


def test_pieces_steps_and_files(tiny: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def talk(seed: int) -> list[int]:
        return tokens_of(
            tiny, says("What is it? " * 6, picture(150, 100, seed), "and " * 9, picture(90, 200, 2), "Tell. " * 7)
        )

    tokens, others = talk(1), talk(3)
    seen = [place for place, token in enumerate(tokens) if token < 0]
    assert len({tokens[place] for place in seen}) == len(seen) > 20
    assert len(others) == len(tokens) and others != tokens
    other = read(tiny, tiny.fresh(), others)

    assert talk(1) == tokens
    at_once = tiny.fresh()
    expected = read(tiny, at_once, tokens)
    begins = [here for before, here in zip([-9, *seen], seen, strict=False) if here > before + 1]
    assert [spot.begin for spot in at_once.spots] == begins and len(begins) == 2
    # The picture is what it answers to.
    assert off(other, expected) > 5 * LIMIT
    monkeypatch.setattr(machines, "AT_ONCE", 45)
    in_pieces = tiny.fresh()
    assert off(read(tiny, in_pieces, tokens), expected) < LIMIT
    assert in_pieces.spots == at_once.spots

    more = words(40, seed=5)
    expected = read(tiny, tiny.fresh(), [*tokens, *more])
    mark = in_pieces.mark()
    in_pieces.write(tmp_path / "kept.safetensors", {}, [mark])
    again, copy = tiny.fresh(), in_pieces.branch(mark, in_pieces.length)
    again.read(tmp_path / "kept.safetensors")
    for state in (in_pieces, copy, again):
        assert state.spots == at_once.spots
        for at in range(0, 40, 8):
            last = tiny.step(state, mx.array(more[at : at + 8]))[-1]
        assert off(last, expected) < LIMIT


def test_the_same_as_the_library(tiny: Any) -> None:
    """Which gets a picture right that stands at the beginning of a conversation."""
    tokens = tokens_of(tiny, says("Look at " * 3, picture(130, 90, 4), "please. " * 4))
    ids, given, spots = tiny.eyes.meaning(tokens, lambda: None)
    assert len(spots) == 1 and int((ids == SEEN).sum()) == spots[0].rows * spots[0].columns
    if hasattr(tiny.words, "_rope_deltas"):
        # It finds a picture by the token that the template writes before it.
        before = [296 if place == spots[0].begin - 1 else token for place, token in enumerate(ids[0].tolist())]
        grid = mx.array([[1, 2 * spots[0].rows, 2 * spots[0].columns]])
        given["position_ids"], _ = tiny.words.get_rope_index(mx.array([before]), grid)
        state = tiny.fresh()
        state.spots = spots
        assert given["position_ids"].tolist() == state.positions(len(tokens)).tolist()
    theirs = tiny.words(ids, cache=tiny.words.make_cache(), **given).logits[0, -1]
    assert off(read(tiny, tiny.fresh(), tokens), theirs) < LIMIT


def test_stopping_while_it_looks(tiny: Any) -> None:
    class Enough(Exception):
        pass

    def told(done: int) -> None:
        raise Enough

    tokens, state = tokens_of(tiny, says("Look: ", picture(130, 90, 6))), tiny.fresh()
    with pytest.raises(Enough):
        tiny.read(state, tokens, told)
    assert state.length == 0 and not state.spots


def test_kinds_of_files(tiny: Any) -> None:
    for form, mode in (("JPEG", "RGB"), ("WEBP", "RGB"), ("PNG", "RGBA"), ("PNG", "LA")):
        tokens = tokens_of(tiny, says(picture(64, 80, 7, form, mode)))
        assert read(tiny, tiny.fresh(), tokens) is not None
    for wrong in ("data:image/png;base64,aGVsbG8=", "data:image/png;base64,???", "https://example.com/a.png"):
        with pytest.raises(Unreadable):
            tiny.eyes.look([{"role": "user", "content": [{"type": "image_url", "image_url": {"url": wrong}}]}])


def test_a_place_inside_a_picture() -> None:
    tokens = [5, 6, -(7 * 65536 + 2), -(7 * 65536 + 3), -(7 * 65536 + 4), 8]
    assert [whole(tokens, place) for place in range(7)] == [0, 1, 2, 2, 2, 5, 6]
