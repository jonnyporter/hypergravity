"""Models on this Mac: finding them, naming them, and knowing what fits."""

from __future__ import annotations

import json
import os
import struct
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from support.rights import closed

from hypergravity_server.config import GIB
from hypergravity_server.localmodels import families, find, fit, gguf, library, words
from hypergravity_server.localmodels.find import Found, Place

CHATS = "{% if tools %}{{ tools }}{% endif %}<think>{{ messages }}"
GB = 10**9


def _text(value: str) -> bytes:
    raw = value.encode()
    return struct.pack("<Q", len(raw)) + raw


def _value(value: Any) -> bytes:
    if isinstance(value, bool):
        return struct.pack("<I?", 7, value)
    if isinstance(value, int):
        return struct.pack("<IQ", 10, value)
    if isinstance(value, float):
        return struct.pack("<If", 6, value)
    if isinstance(value, str):
        return struct.pack("<I", 8) + _text(value)
    if value and isinstance(value[0], str):
        return struct.pack("<IIQ", 9, 8, len(value)) + b"".join(map(_text, value))
    if value and isinstance(value[0], bool):
        return struct.pack(f"<IIQ{len(value)}?", 9, 7, len(value), *value)
    return struct.pack(f"<IIQ{len(value)}I", 9, 4, len(value), *value)


def make_gguf(path: Path, family: str = "llama", chats: str = CHATS, **more: Any) -> Path:
    keys: dict[str, Any] = {
        "general.architecture": family,
        "tokenizer.ggml.tokens": ["a", "bc", ""] * 300,
        f"{family}.context_length": 32768,
        f"{family}.block_count": 2,
        f"{family}.embedding_length": 64,
        f"{family}.attention.head_count": 8,
        f"{family}.attention.head_count_kv": 4,
    }
    if chats:
        keys["tokenizer.chat_template"] = chats
    keys.update({k.replace("__", "."): v for k, v in more.items()})
    body = b"".join(_text(k) + _value(v) for k, v in keys.items())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"GGUF" + struct.pack("<IQQ", 3, 0, len(keys)) + body + b"\0" * 64)
    return path


def make_mlx(folder: Path, family: str = "qwen3", chats: str = CHATS, **config: Any) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    settings = {
        "model_type": family, "num_hidden_layers": 2, "hidden_size": 64, "head_dim": 8,
        "num_attention_heads": 8, "num_key_value_heads": 4, "max_position_embeddings": 40960,
        "quantization": {"bits": 4, "group_size": 64}, **config,
    }
    (folder / "config.json").write_text(json.dumps(settings))
    (folder / "tokenizer.json").write_text("{}")
    if chats:
        (folder / "chat_template.jinja").write_text(chats)
    (folder / "model.safetensors").write_bytes(b"\0" * 1000)
    return folder


def look(tmp_path: Path, **more: Any) -> library.Library:
    engines = library.Engines(mlx_families=frozenset({"qwen3", "gemma4"}))
    given = {"home": tmp_path / "home", "env": {}, "engines": engines, "use_spotlight": False}
    lib = library.Library(tmp_path / "settings", **{**given, **more})
    lib.look()
    return lib


def test_context_setting_survives_restart_and_recovers_from_bad_values(tmp_path: Path) -> None:
    for value, expected in [(262144, 262144), (0, 0), (1048577, 0), (-1, 0), ("8192", 0), (True, 0)]:
        look(tmp_path).change_settings({"default_context_length": value, "idle_minutes": 30})
        restored = look(tmp_path).settings
        assert restored["default_context_length"] == expected
        assert restored["idle_minutes"] == 30


def lm(tmp_path: Path) -> Path:
    return tmp_path / "home/.lmstudio/models"


# --- Headers -----------------------------------------------------------------------------------


def test_a_header_is_read_without_the_words_of_the_tokenizer(tmp_path: Path) -> None:
    keys = gguf.read_header(make_gguf(tmp_path / "a.gguf"))
    assert keys["general.architecture"] == "llama"
    assert keys["llama.block_count"] == 2
    assert "tokenizer.ggml.tokens" not in keys


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"GGUF",
        b"not a model at all, only some text",
        b"GGUF" + struct.pack("<IQQ", 99, 0, 1),
        b"GGUF" + struct.pack("<IQQ", 3, 0, 2**63),
        b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", 2**62),
        b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + _text("k") + struct.pack("<I", 77),
        b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + _text("k") + struct.pack("<IIQ", 9, 4, 2**60),
        b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + _text("k") + struct.pack("<IIQ", 9, 9, 4),
        b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + _text("k")
        + struct.pack("<IIQ", 9, 8, 3) + struct.pack("<Q", 2**64 - 9) * 3,
    ],
)
def test_a_broken_or_hostile_header_is_refused(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "x.gguf").write_bytes(data)
    with pytest.raises(gguf.NotGguf):
        gguf.read_header(tmp_path / "x.gguf")
    assert find.describe_gguf(tmp_path / "x.gguf") is None


def test_a_file_that_ends_in_the_middle_is_refused(tmp_path: Path) -> None:
    whole = make_gguf(tmp_path / "a.gguf").read_bytes()
    for end in range(0, len(whole) - 80, 97):
        (tmp_path / "b.gguf").write_bytes(whole[:end])
        with pytest.raises(gguf.NotGguf):
            gguf.read_header(tmp_path / "b.gguf")


# --- What a model is ---------------------------------------------------------------------------


def test_only_models_for_conversations_are_listed(tmp_path: Path) -> None:
    models = lm(tmp_path)
    make_gguf(models / "me/chat/chat-7B-Q4_K_M.gguf")
    make_gguf(models / "me/search/find-Q8_0.gguf", family="bert", chats="")
    make_gguf(models / "me/raw/base-Q4_K_M.gguf", chats="")
    make_mlx(models / "me/Talk-8B-4bit")
    make_mlx(models / "me/speech", family="qwen3_tts")
    make_mlx(models / "me/new", family="from_next_year")
    make_mlx(models / "me/reader-of-a-painter")
    (models / "me/reader-of-a-painter/tokenizer.json").unlink()
    lib = look(tmp_path)
    assert {e.id: e.why for e in lib.entries()} == {
        "chat-7b-q4_k_m": "", "base-q4_k_m": "no_words", "talk-8b-4bit": "", "new": "unknown",
    }
    assert lib.places()[0].left_out == 3
    chat = lib.get("chat-7b-q4_k_m")
    assert chat and (chat.found.params, chat.found.quant, chat.found.bits) == ("7B", "Q4_K_M", 4)
    assert chat.found.uses_tools and chat.found.thinks and chat.found.owners == ["LM Studio"]
    assert chat.found.publisher == "me" and chat.title == "Chat 7B"


def test_a_stopped_download_is_told(tmp_path: Path) -> None:
    models = lm(tmp_path)
    make_gguf(models / "me/big/big-00001-of-00003.gguf")
    make_gguf(models / "me/big/big-00003-of-00003.gguf")
    (models / "me/part").mkdir(parents=True)
    (models / "me/part/downloading_small-Q4_K_M.gguf.part").write_bytes(b"GG")
    folder = make_mlx(models / "me/mlx")
    (folder / "model.safetensors").rename(folder / "model-00001-of-00002.safetensors")
    shards = {"a": "model-00001-of-00002.safetensors", "b": "model-00002-of-00002.safetensors"}
    (folder / "model.safetensors.index.json").write_text(json.dumps({"weight_map": shards}))
    lib = look(tmp_path)
    assert {(e.why, e.found.missing) for e in lib.entries()} == {("incomplete", 1)}
    assert len(lib.entries()) == 3
    assert all(e.line == words.INCOMPLETE for e in lib.entries())
    # The rest arrives. Nothing about the description changed, and still it is seen.
    (folder / "model-00002-of-00002.safetensors").write_bytes(b"\0" * 1000)
    lib.look()
    assert [e.why for e in lib.entries() if e.found.form == "mlx"] == [""]


def test_one_file_reached_in_two_ways_is_one_model(tmp_path: Path) -> None:
    real = make_gguf(tmp_path / "elsewhere/one-Q4_K_M.gguf")
    for folder in ("a/b", "c/d"):
        (lm(tmp_path) / folder).mkdir(parents=True)
        (lm(tmp_path) / folder / "one-Q4_K_M.gguf").symlink_to(real)
    (lm(tmp_path) / "c/loop").symlink_to(lm(tmp_path))
    assert len(look(tmp_path).entries()) == 1


def test_the_part_that_sees_belongs_to_the_model_with_its_width(tmp_path: Path) -> None:
    models = lm(tmp_path) / "me/two"
    make_gguf(models / "sees-Q4_K_M.gguf")
    make_gguf(models / "blind-Q4_K_M.gguf", llama__embedding_length=128)
    sight = {"general__type": "mmproj", "clip__vision__projection_dim": 64}
    make_gguf(models / "mmproj-BF16.gguf", family="clip", chats="", **sight)
    make_gguf(models / "mmproj-F16.gguf", family="clip", chats="", **sight)
    lib = look(tmp_path)
    seen = {e.id: (e.found.sees_pictures, Path(e.found.eyes).name) for e in lib.entries()}
    assert seen == {"sees-q4_k_m": (True, "mmproj-F16.gguf"), "blind-q4_k_m": (False, "")}


@pytest.mark.parametrize(
    ("eyes", "width", "sees"),
    [
        # The name says whose it is, also where the width would be right for both.
        ("mmproj-llava-8B-F16", None, {"llava-8b"}),
        ("mmproj-llava-8B-F16", 64, {"llava-8b"}),
        ("llava-8B-mmproj-F16", 64, {"llava-8b"}),
        ("mmproj-gemma-3-8B-F16", 64, set()),
        # Without a name only the width can tell.
        ("mmproj-model-f16", 64, {"llava-8b", "qwen3-8b"}),
        ("mmproj-F16", None, set()),
    ],
)
def test_a_folder_with_models_of_all_kinds(tmp_path: Path, eyes: str, width: int | None, sees: set[str]) -> None:
    folder = lm(tmp_path) / "me/all"
    make_gguf(folder / "qwen3-8B-Q4_K_M.gguf", "qwen3")
    make_gguf(folder / "llava-8B-Q4_K_M.gguf", "llama")
    size = {"clip__vision__projection_dim": width} if width else {}
    make_gguf(folder / f"{eyes}.gguf", "clip", chats="", **size)
    seen = {e.id.removesuffix("-q4_k_m") for e in look(tmp_path).entries() if e.found.eyes}
    assert seen == sees


def test_one_strange_model_does_not_hide_the_others(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make_mlx(lm(tmp_path) / "maker/good")
    make_mlx(lm(tmp_path) / "maker/odd", quantization=None, quantization_config={"quant_method": []})
    assert {e.id: e.why for e in look(tmp_path).entries()} == {"good": "", "odd": "foreign"}
    describe = find.describe_folder

    def fails(folder: Path) -> find.Found | None:
        if folder.name == "odd":
            raise TypeError("nobody thought of that")
        return describe(folder)

    monkeypatch.setattr(find, "describe_folder", fails)
    (tmp_path / "settings/models.json").unlink()
    assert [e.id for e in look(tmp_path).entries()] == ["good"]


def test_models_without_a_maker(tmp_path: Path) -> None:
    """The oldest ones on huggingface.co have none. The folder of a version has a sum for its name."""
    store = tmp_path / "hub"
    make_mlx(store / "models--gpt2/snapshots/abc123")
    make_mlx(store / "models--maker--Small-1B/snapshots/def456")
    rows = {m.name: m for m in find.find_models([Place("Hugging Face", store)], use_spotlight=False)}
    assert {name: m.publisher for name, m in rows.items()} == {"gpt2": "", "Small-1B": "maker"}
    assert find.hub_repo(tmp_path) is None


def test_names_from_a_file_are_shown_in_one_line(tmp_path: Path) -> None:
    given = {"general__name": "Qwen3\u202e\x1b[31mFake\nLine", "general__size_label": "7B\u202e\x1b[0m" + "x" * 90}
    file = make_gguf(lm(tmp_path) / "maker/a/a.gguf", "qwen3", **given)
    entry = look(tmp_path).entries()[0]
    assert entry.title == "Qwen3 [31mFake Line" and entry.found.params == "7B [0m" + "x" * 14
    # A name that takes for ever to make shorter.
    begun = time.monotonic()
    make_gguf(file, "qwen3", general__name="a" + " 4" * 12000 + "-mlx" + "-bit" * 12000)
    assert len(look(tmp_path).entries()[0].title) <= 200 and time.monotonic() - begun < 1


def test_models_of_ollama_and_hugging_face_are_found_under_their_names(tmp_path: Path) -> None:
    home = tmp_path / "home"
    digest = "ab" * 32
    make_gguf(home / f".ollama/models/blobs/sha256-{digest}")
    listing = home / ".ollama/models/manifests/registry.ollama.ai/library/qwen3/8b"
    listing.parent.mkdir(parents=True)
    layer = {"mediaType": "application/vnd.ollama.image.model", "digest": f"sha256:{digest}"}
    hostile = {"mediaType": "application/vnd.ollama.image.model", "digest": "sha256:../../x"}
    listing.write_text(json.dumps({"layers": [layer, hostile, 7]}))
    repo = home / ".cache/huggingface/hub/models--mlx-community--Talk-4bit"
    make_mlx(repo / "snapshots/old")
    make_mlx(repo / "snapshots/new")
    (repo / "refs").mkdir()
    (repo / "refs/main").write_text("new")
    lib = look(tmp_path)
    assert {(e.id, e.found.owners[0], e.found.publisher) for e in lib.entries()} == {
        ("qwen3:8b", "Ollama", ""), ("talk-4bit", "Hugging Face", "mlx-community"),
    }
    assert lib.get("talk-4bit").found.path.endswith(os.sep + "new")  # type: ignore[union-attr]


# --- Names and places --------------------------------------------------------------------------


def test_names_of_lm_studio_keep_working_without_it(tmp_path: Path) -> None:
    file = make_gguf(lm(tmp_path) / "me/x/talk-7b-Q4_K_M.gguf")
    index = tmp_path / "home/.lmstudio/.internal/model-index-cache.json"
    index.parent.mkdir(parents=True)
    also = ["me/talk-7b", "talk-7b@q4_k_m"]
    model = {
        "defaultIdentifier": "talk-7b", "autoIdentifiers": also, "format": "gguf",
        "displayName": "Talk 7B", "selfFiles": [{"absPath": str(file)}],
    }
    index.write_text(json.dumps({"models": [model, "junk", {"defaultIdentifier": 3}]}))
    lib = look(tmp_path)
    assert [e.id for e in lib.entries()] == ["talk-7b"]
    index.unlink()
    lib = look(tmp_path)
    for name in ("talk-7b", "me/talk-7b", "talk-7b@q4_k_m", "talk-7b:2", "Talk_7B"):
        entry = lib.get(name)
        assert entry and entry.id == "talk-7b", name
    assert lib.get("talk-70b") is None and lib.get("") is None


def test_two_models_never_share_a_name_and_keep_theirs(tmp_path: Path) -> None:
    make_gguf(lm(tmp_path) / "one/x/same.gguf")
    lib = look(tmp_path)
    assert [e.id for e in lib.entries()] == ["same"]
    first = lib.entries()[0].found.path
    make_gguf(lm(tmp_path) / "another/x/same.gguf")
    make_gguf(lm(tmp_path) / "another/y/same.gguf")
    lib = look(tmp_path)
    assert lib.get("same").found.path == first  # type: ignore[union-attr]
    assert {e.id for e in lib.entries()} == {"same", "another/same", "same-2"}


def test_a_moved_model_keeps_its_name(tmp_path: Path) -> None:
    old = make_gguf(lm(tmp_path) / "me/x/first.gguf")
    lib = look(tmp_path)
    lib.entries()[0].names.append("from an old session")
    lib._save()
    old.rename(make_gguf(lm(tmp_path) / "you/z/other.gguf").with_name("first.gguf"))
    lib = look(tmp_path)
    assert lib.get("from an old session").found.publisher == "you"  # type: ignore[union-attr]


def test_a_missing_drive_and_a_refused_folder_are_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    drive = tmp_path / "drive"
    make_gguf(drive / "models/me/x/away.gguf")
    make_gguf(lm(tmp_path) / "me/x/here.gguf")
    lib = look(tmp_path)
    lib.add_place(drive / "models")
    assert {e.id for e in lib.look()} == {"away", "here"}

    monkeypatch.setattr(find, "drive_of", lambda p: "Drive" if str(p).startswith(str(drive)) else "")
    monkeypatch.setattr(library, "drive_of", find.drive_of)
    drive.rename(tmp_path / "unplugged")
    assert {e.id: e.why for e in lib.look()} == {"away": "drive_missing", "here": ""}
    assert lib.get("away").line == "Drive disconnected, Drive"  # type: ignore[union-attr]
    assert [p.state for p in lib.places() if p.kind == "added"] == ["drive_missing"]
    # It is remembered across a restart, and there again as soon as the drive is.
    assert look(tmp_path).get("away").why == "drive_missing"  # type: ignore[union-attr]
    (tmp_path / "unplugged").rename(drive)
    monkeypatch.undo()
    assert {e.why for e in lib.look()} == {""}

    with closed(lm(tmp_path)):
        assert {e.id: e.why for e in lib.look()} == {"away": "", "here": "no_access"}
        assert next(p for p in lib.places() if p.name == "LM Studio").state == "no_access"
    assert lib.forget_place(str(drive / "models"))
    assert {e.id for e in lib.look()} == {"here"}
    assert (drive / "models/me/x/away.gguf").exists()


def test_a_part_of_a_larger_model_is_no_chat_model(tmp_path: Path) -> None:
    music = tmp_path / "music/maker/song"
    make_mlx(music / "lm")
    make_mlx(tmp_path / "music/maker/chat")
    lib = look(tmp_path)
    lib.add_place(tmp_path / "music")
    assert {Path(e.found.path).name for e in lib.look()} == {"lm", "chat"}
    (music / "config.json").write_text('{"model": "song", "components": ["lm", "dit"]}')
    lib._notes.known.clear()
    assert {Path(e.found.path).name for e in lib.look()} == {"chat"}
    assert [p.left_out for p in lib.places() if p.kind == "added"] == [1]
    # Some makers have a description of their own, with the name of the part in it.
    (music / "config.json").write_text('{"model": "song", "lm": {"made_by": "somebody"}}')
    lib._notes.known.clear()
    assert {Path(e.found.path).name for e in lib.look()} == {"chat"}


def test_what_was_read_is_kept_until_the_file_changes(tmp_path: Path) -> None:
    file = make_gguf(lm(tmp_path) / "me/x/a-7B.gguf")
    places = find.known_places(tmp_path / "home", {})
    notes = find.Notes()
    for expected in (1, 1):
        find.find_models(places, notes=notes, use_spotlight=False)
        assert notes.read_now == expected
    make_gguf(file, family="qwen3")
    assert find.find_models(places, notes=notes, use_spotlight=False)[0].family == "qwen3"
    assert notes.read_now == 2


def test_new_models_go_where_the_others_are(tmp_path: Path) -> None:
    lib = look(tmp_path)
    assert lib.folder_for_new() == tmp_path / "settings/models"
    make_gguf(lm(tmp_path) / "me/x/a.gguf")
    lib.look()
    assert lib.folder_for_new() == lm(tmp_path)
    lib.change_settings({"folder": str(tmp_path / "mine"), "nonsense": 1})
    assert look(tmp_path).folder_for_new() == tmp_path / "mine"
    assert "nonsense" not in lib.settings


def test_a_broken_file_of_settings_is_no_trouble(tmp_path: Path) -> None:
    make_gguf(lm(tmp_path) / "me/x/a.gguf")
    look(tmp_path)
    for text in ("", "{", "[]", '{"models": [{"id": 1}], "settings": 3, "notes": [1]}'):
        (tmp_path / "settings/models.json").write_text(text)
        assert [e.id for e in look(tmp_path).entries()] == ["a"]


# --- Memory ------------------------------------------------------------------------------------


def test_memory_for_a_conversation_follows_the_layers(tmp_path: Path) -> None:
    file = make_gguf(
        tmp_path / "a.gguf", llama__block_count=6, llama__attention__sliding_window=1000,
        llama__attention__sliding_window_pattern=[True, True, True, True, True, False],
    )
    model = find.describe_gguf(file)
    assert model
    # 4 heads with 8 + 8 numbers of 2 bytes, in one layer for all and in five for the window.
    assert model.shape["per_token"] == 128
    assert fit.conversation_bytes(model, 10_000) == 128 * 10_000 + 5 * 128 * 1512
    folder = make_mlx(tmp_path / "b", family="qwen3_5", linear_num_key_heads=4,
                      num_hidden_layers=8, full_attention_interval=4)
    model = find.describe_folder(folder)
    assert model and model.shape["per_token"] == 2 * 128


def test_the_length_of_a_conversation_follows_the_free_memory() -> None:
    model = Found("x", "mlx", family="qwen3", size=18 * GB, context=262144,
                  shape={"per_token": 60_000, "windows": {}, "fixed": 0})
    much = fit.Room(limit=60 * GB, free=60 * GB)
    some = fit.Room(limit=30 * GB, free=24 * GB)
    little = fit.Room(limit=30 * GB, free=12 * GB)
    assert fit.longest(model, much) == 262144
    assert fit.longest(replace(model, context=0), much) == 131072
    assert fit.longest(model, much, preferred=96000) == 96000
    assert fit.longest(model, some, preferred=1048576) == 65536
    glimmer = replace(model, family="muse_glimmer", context=1048576, shape={"per_token": 12000})
    assert fit.longest(glimmer, much) == 1048576
    assert 0 < fit.longest(glimmer, some) < 1048576
    assert fit.longest(replace(glimmer, context=200000), much) == 200000
    assert fit.longest(model, some) == 65536
    # Other apps have to give memory back, so it is no longer than what an agent needs.
    given = fit.Room(limit=30 * GB, free=12 * GB, from_others=10 * GB)
    assert fit.longest(model, given) == 32768 and fit.fits(model, 32768, given) == "tight"
    # They can't give that much, or nobody knows. So it asks them for as little as possible.
    assert fit.longest(model, replace(given, from_others=8 * GB)) == 8192 == fit.longest(model, little)
    assert fit.longest(model, fit.Room(limit=18 * GB, free=18 * GB)) == 0
    assert 160_000 < fit.most_possible(model, some) < 180_000
    model.context = 4096
    assert fit.longest(model, much) == 4096


def test_working_memory_for_pairs_of_words_is_counted(tmp_path: Path) -> None:
    file = make_gguf(tmp_path / "a.gguf", "inkling2", inkling2__attention__head_count=[24, 24])
    model = find.describe_gguf(file)
    assert model and model.shape["pairs"]
    # Beside the same for every length llama-server asks for 201 MB with 32,768 tokens, 805 with 131,072.
    work = [fit.needed(model, many) - fit.conversation_bytes(model, many) for many in (0, 32768, 131072)]
    assert [round((more - work[0]) / 1e6) for more in work] == [0, 201, 805]
    model.shape = {"per_token": 1000}
    assert fit.needed(model, 65536) - fit.needed(model, 0) == 65_536_000


def test_the_families_and_figures_in_names() -> None:
    assert families.quant_of("Qwen3-8B-UD-IQ2_M") == "IQ2_M"
    assert families.quant_of("model", 15) == "Q4_K_M"
    assert families.params_of("gemma-4-E4B-it") == "E4B"
    assert families.params_of("Qwen3.5-35B-A3B-Q4_K_M") == "35B-A3B"
    assert families.other_job("nomic-bert") == "search" and not families.other_job("qwen35moe")
    source = os.environ.get("HYPERGRAVITY_LLAMA_SOURCE", "")
    if source:
        text = (Path(source) / "src/llama-arch.cpp").read_text()
        assert {f for f in families.LLAMA_FAMILIES if f'"{f}"' not in text} == set()


def test_places_that_were_never_there_are_not_listed(tmp_path: Path) -> None:
    assert find.known_places(tmp_path, {}) == []
    (tmp_path / "hub").mkdir()
    place = find.known_places(tmp_path, {"HF_HOME": str(tmp_path)})
    assert place == [Place("Hugging Face", tmp_path / "hub")]


def test_long_muse_glimmer_counts_packed_memory() -> None:
    shape = {"per_token": 13_312, "windows": {"2048": 39_936}, "fixed": 0}
    muse = Found("muse", "mlx", family="muse_glimmer", size=17_376_502_160, context=1_048_576, shape=shape)
    plain = Found("muse", "gguf", family="muse-glimmer", size=muse.size, context=1_048_576, shape=shape)
    other = Found("qwen", "mlx", family="qwen3", size=muse.size, context=1_048_576, shape=shape)

    assert fit.can_pack(muse)
    assert not fit.can_pack(plain) and not fit.can_pack(other)
    assert not fit.can_pack(replace(muse, form="gguf"))

    windows = 39_936 * (2048 + 2048)
    at_128k = 13_312 * 131_072 + windows
    assert fit.conversation_bytes(muse, 131_072) == at_128k
    assert fit.conversation_bytes(muse, 131_072) == fit.conversation_bytes(other, 131_072)

    for tokens in (262_144, 524_288, 1_048_576):
        expected = fit.PACK_OPEN * 13_312 + (tokens - fit.PACK_OPEN) * 13_312 * 130 // 256 + windows
        assert fit.conversation_bytes(muse, tokens) == expected
        assert fit.conversation_bytes(muse, tokens) < fit.conversation_bytes(other, tokens)

    # Longer conversations never count as smaller, including past 131,072 before packing pays off.
    points = [
        0, 1024, 4096, 65_536, 131_071, 131_072, 131_073, 132_096,
        163_840, 196_608, 216_178, 216_179, 262_144, 524_288, 1_048_576,
    ]
    for fn in (fit.conversation_bytes, fit.needed, fit.file_bytes):
        values = [fn(muse, tokens) for tokens in points]
        assert values == sorted(values)
    assert fit.conversation_bytes(muse, 131_073) == fit.conversation_bytes(muse, 216_178) == at_128k
    assert fit.conversation_bytes(muse, 216_179) > at_128k

    # On a 36 GB Mac (27 GiB limit) 1M fits packed for MLX Muse Glimmer, not unpacked.
    room = fit.Room(limit=27 * GIB, free=27 * GIB)
    assert fit.fits(muse, 1_048_576, room) == "yes"
    assert fit.most_possible(muse, room) == 1_048_576
    assert fit.fits(other, 1_048_576, room) == "no"
    assert fit.most_possible(other, room) < 1_048_576


def test_automatic_agent_length_keeps_room_for_the_next_request(monkeypatch: pytest.MonkeyPatch) -> None:
    model = Found("x", "mlx", size=20 * GB, uses_tools=True, shape={"per_token": 64 * 1024})
    monkeypatch.setattr(fit, "graphics_limit", lambda: 27 * GIB)
    monkeypatch.setattr(fit.sys, "platform", "darwin")
    monkeypatch.setattr(fit, "get_memory_telemetry", lambda: {"memory_used_gb": 28, "memory_available_gb": 8})
    room = fit.room_now()
    assert fit.needed(model, fit.USEFUL) > room.free + room.from_others
    assert fit.longest(model, room) == fit.USEFUL
    assert fit.fits(model, fit.USEFUL, room) == "tight"
    assert fit.length_with_helper(model, None, 0, room) == 0
    assert fit.longest(model, fit.room_now(given_back=20 * GIB)) > fit.USEFUL
    # The floor cannot override either hard limit.
    assert fit.longest(replace(model, context=16384), fit.room_now(20 * GIB)) == 16384
    assert fit.longest(model, fit.Room(fit.needed(model, 16384), 27 * GIB)) == 16384
    assert fit.longest(model, fit.Room(fit.needed(model, 8192) - 1, 27 * GIB)) == 0
