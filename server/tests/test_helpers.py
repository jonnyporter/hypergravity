"""Helper models: which belongs to which, when one comes along, and how it is fetched and goes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from hypergravity_server.config import GIB
from hypergravity_server.localmodels import fit, helpers, llama, words
from hypergravity_server.localmodels.find import Found, describe_gguf
from hypergravity_server.localmodels.getting import Asks, what_goes
from hypergravity_server.localmodels.helpers import Known
from hypergravity_server.localmodels.process import Helper
from hypergravity_server.localmodels.hub import HubError
from support.fake_hub import Site
from test_downloads import Desk, desk, model, site, until  # noqa: F401
from test_local_models import lm, look, make_gguf, make_mlx
from test_local_service import Make, ask, make  # noqa: F401

NAME = "One-DFlash2-Q4_K_M"


@pytest.fixture(autouse=True)
def known(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Known:
    size = make_gguf(tmp_path / f"made/{NAME}.gguf", "dflash", chats="").stat().st_size
    one = Known("One", "gguf", "help/One-DFlash2-GGUF", "0" * 40, NAME, size, 7, {"per_token": 100})
    monkeypatch.setattr(helpers, "_known", lambda: (one,))
    return one


def put_helper(tmp_path: Path) -> Path:
    return make_gguf(lm(tmp_path) / f"help/One-DFlash2-GGUF/{NAME}.gguf", "dflash", chats="")


@pytest.mark.parametrize(
    ("path", "more", "fits"),
    [
        ("maker/Big-27B-GGUF/Big-27B-Q4_K_M.gguf", {}, True),
        ("maker/mine/model.gguf", {"made_from": "Big 27B"}, True),
        ("maker/Big-27B-Instruct-heretic-GGUF/x.gguf", {}, True),
        ("maker/Big-2-27B/Big-2-27B.gguf", {}, False),
        ("maker/Big-270B/Big-270B.gguf", {}, False),
        ("maker/Big-27B/Big-27B.gguf", {"form": "mlx"}, False),
        # What it brings along is better than another one.
        ("maker/Big-27B/Big-27B.gguf", {"shape": {"guesses": 1}}, False),
    ],
)
def test_which_belongs_to_which(
    monkeypatch: pytest.MonkeyPatch, path: str, more: dict[str, Any], fits: bool
) -> None:
    big = Known("Big-27B", "gguf", "help/big", "0" * 40, "Big-27B-DFlash", 1000, 7)
    monkeypatch.setattr(helpers, "_known", lambda: (big,))
    found = Found(**{"path": f"/models/{path}", "form": "gguf"} | more)
    assert (helpers.known_for(found) == big) is fits


def ahead(path: Path, family: str = "gemma4-assistant", width: int = 64, **more: Any) -> Path:
    """What makers put beside a model."""
    return make_gguf(path, family, chats="", **{f"{family}__embedding_length_out": width}, **more)


@pytest.mark.parametrize(
    ("name", "family", "width", "kind"),
    [
        ("mtp-big-12B-Q8_0.gguf", "gemma4-assistant", 64, "draft-mtp"),
        ("MTP/mtp-big-12B.gguf", "gemma4-assistant", 64, "draft-mtp"),
        ("mtp-Big-12B-Q4_0.gguf", "gemma4", 64, "draft-mtp"),
        ("dflash-big-12B-Q8_0.gguf", "dflash", 64, "draft-dflash"),
        # For another model that lies in the same folder, or of another kind.
        ("mtp-big-31B.gguf", "gemma4-assistant", 64, ""),
        ("mtp-big-12B.gguf", "gemma4-assistant", 96, ""),
        ("mtp-big-12B.gguf", "qwen35", 64, ""),
        ("other/below/mtp-big-12B.gguf", "gemma4-assistant", 64, ""),
    ],
)
def test_one_that_its_maker_has_put_beside_the_model(
    tmp_path: Path, name: str, family: str, width: int, kind: str
) -> None:
    folder = lm(tmp_path) / "maker/big-12B-GGUF"
    make_gguf(folder / "big-12B-Q4_K_M.gguf", "gemma4")
    file = ahead(folder / name, family, width)
    library = look(tmp_path)
    assert [e.title for e in library.entries()] == ["Big 12B"]
    found = library.entries()[0].found
    helper = library.helper_for(found)
    assert (helper.kind if helper else "") == kind
    if helper:
        assert helper.path == str(file) and helper.ahead in (3, 7)
        # Both go to the Trash together, with their folder.
        assert what_goes(found, [], [], helper.found) == [folder]
        make_gguf(file.parent / "another.gguf", "gemma4")
        assert what_goes(found, [], [], helper.found) == [folder / "big-12B-Q4_K_M.gguf", file]


def test_one_of_another_model_is_left_alone(tmp_path: Path) -> None:
    folder = lm(tmp_path) / "me/all"
    make_gguf(folder / "qwen3-8B-Q4_K_M.gguf", "qwen3")
    ahead(folder / "dflash-llama-8B-Q4_K_M.gguf", "dflash")
    library = look(tmp_path)
    (entry,) = library.entries()
    assert library.helper_for(entry.found) is None
    # One for a model that this one was made from is right.
    make_gguf(folder / "qwen3-8B-Q4_K_M.gguf", "qwen3", general__base_model__0__name="Llama 8B Instruct")
    library.look()
    assert library.helper_for(library.entries()[0].found)
    # For MLX nobody puts them beside each other. There the model has to be known.
    make_mlx(lm(tmp_path) / "me/qwen3-8B-4bit")
    make_mlx(lm(tmp_path) / "me/mtp-qwen3-8B-4bit", architectures=["DraftModel"], block_size=4)
    library.look()
    entry_or_none = library.get("qwen3-8b-4bit")
    assert entry_or_none and library.helper_for(entry_or_none.found) is None


def test_a_part_of_a_model_needs_memory_for_that_part_only(tmp_path: Path) -> None:
    more = {"qwen35__nextn_predict_layers": 1, "qwen35__block_count": 9}
    whole = describe_gguf(make_gguf(tmp_path / "x-12B.gguf", "qwen35", **more))
    part = describe_gguf(make_gguf(tmp_path / "mtp-x-12B.gguf", "qwen35", **more))
    assert whole and part and whole.job == "chat" and part.job == "helper"
    assert whole.shape["per_token"] == 9 * part.shape["per_token"] > 0
    assert part.shape["for_width"] == 64 and "guesses" not in part.shape


def test_the_list_that_we_ship_is_whole() -> None:
    known = helpers.read_json(Path(helpers.__file__).with_name("helpers.json"))["helpers"]
    for item in known:
        one = Known(**item)
        assert len(one.revision) == 40 and one.size > 10**8 and one.ahead > 0 and one.shape


def test_the_mixture_helper_belongs_to_the_mlx_model(monkeypatch: pytest.MonkeyPatch) -> None:
    listed = helpers.read_json(Path(helpers.__file__).with_name("helpers.json"))["helpers"]
    monkeypatch.setattr(helpers, "_known", lambda: tuple(Known(**item) for item in listed))
    model = Found(path="/models/Qwen3.6-35B-A3B-4bit", form="mlx")
    known = helpers.known_for(model)
    assert known and known.licence == "Apache-2.0"
    assert known.found.shape["windows"] == {"2048": 24576}
    helper = helpers.for_model(model, [known.found])
    assert helper and helper.ahead == 3 and helper.size == 1052513456
    assert helpers.known_for(Found(path=model.path, form="gguf")) is None
    assert helpers.known_for(Found(path="/models/Qwen3.5-35B-A3B", form="mlx")) is None


def test_a_helper_never_takes_room_that_the_work_needs() -> None:
    found = Found(path="/big.gguf", form="gguf", size=10 * GIB, context=131072, shape={"per_token": 65536})
    helper = Found(path="/small.gguf", form="gguf", size=GIB, shape={"windows": {"2048": 20480}})
    alone, both = fit.needed(found, 32768), fit.needed(fit.together(found, helper), 32768)
    assert both > alone + GIB
    limit = 30 * GIB
    # Room for a longer conversation is given up for it, room for one of useful length is not.
    assert fit.length_with_helper(found, helper, 0, fit.Room(limit, both)) == 32768
    assert fit.length_with_helper(found, helper, 0, fit.Room(limit, both - 1)) == 0
    assert fit.longest(found, fit.Room(limit, both)) >= 32768
    assert fit.length_with_helper(found, helper, 65536, fit.Room(limit, both)) == 0
    assert fit.length_with_helper(found, helper, 8192, fit.Room(limit, both)) == 8192


async def test_it_comes_along_when_there_is_memory(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    file, models = put_helper(tmp_path), make()
    # Opt-in: off by default, even when the helper is already on disk.
    await ask(models)
    assert models._loaded and models._loaded.engine.helper is None
    row = next(m for m in await models.list_models() if m.id == "one")
    assert row.helper and row.helper.model_dump(exclude={"size_bytes"}) == {
        "state": "there", "used": False, "line": words.HELPER_OFF, "download_id": None,
    }
    # Turning helper models on unloads the helperless instance so the next turn pairs them.
    await models.change_settings({"use_helper_models": True})
    assert models._loaded is None
    await ask(models)
    assert models._loaded and models._loaded.engine.helper
    child = models._loaded.engine.child
    assert child and child._arguments(child.own)[-1] == str(file) and file in child._files
    rows = {m.id: m for m in await models.list_models()}
    assert set(rows) == {"one", "two"} and rows["two"].helper is None
    assert rows["one"].helper and rows["one"].helper.model_dump(exclude={"size_bytes"}) == {
        "state": "there", "used": True, "line": words.HELPER_USED, "download_id": None,
    }
    # Turning helper models back off unloads the paired instance.
    await models.change_settings({"use_helper_models": False})
    assert models._loaded is None
    await models.change_settings({"use_helper_models": True})
    # Too little is free for both.
    await models.unload_all()
    found = models.library.get("one").found  # type: ignore[union-attr]
    free = fit.needed(found, 32768)
    monkeypatch.setattr(fit, "room_now", lambda given_back=0: fit.Room(24 * GIB, free))
    await ask(models)
    assert models._loaded and models._loaded.engine.helper is None
    row = next(m for m in await models.list_models() if m.id == "one")
    assert row.helper and not row.helper.used and row.helper.line == words.HELPER_NO_ROOM


async def test_what_guesses_may_be_a_part_of_the_model(
    make: Make, tmp_path: Path  # noqa: F811
) -> None:
    models = make()
    await models.change_settings({"use_helper_models": True})
    file = make_gguf(lm(tmp_path) / "maker/one/one.gguf", "qwen35", qwen35__nextn_predict_layers=1)
    await models.look()
    assert (entry := models.library.get("one")) and entry.found.path == str(file)
    row = next(m for m in await models.list_models() if m.id == "one")
    assert row.helper and (row.helper.state, row.helper.used, row.helper.size_bytes) == ("built_in", True, 0)
    await ask(models)
    child = models._loaded and models._loaded.engine.child
    assert child
    arguments = child._arguments(child.own)
    assert arguments[arguments.index("--spec-type") + 1] == "ngram-mod,draft-mtp"
    assert "--spec-draft-model" not in arguments


@pytest.mark.parametrize(("family", "same"), [("gemma4", True), ("qwen35", False)])
def test_what_is_kept_is_of_use_with_another_helper(tmp_path: Path, family: str, same: bool) -> None:
    """Except where a state can't be taken back. It has room for the words that are guessed at once."""
    found = Found(path="/one.gguf", form="gguf", family=family, shape={"fixed": 0 if same else 1000})
    small = Helper("/small.gguf", "draft-dflash", GIB, 7)
    alone, with_it, inside = (
        llama.LlamaEngine(tmp_path / "llama-server", found, 8192, base=tmp_path, helper=helper).identity
        for helper in (None, small, Helper("", "draft-mtp", 0, 3))
    )
    assert (alone == with_it) is (alone == inside) is (with_it == inside) is same


@pytest.mark.parametrize("why", ["failed to load draft model", "ggml_metal: Insufficient Memory (kIOGPU"])
async def test_a_model_starts_without_a_helper_that_does_not_work(
    make: Make, tmp_path: Path, why: str  # noqa: F811
) -> None:
    put_helper(tmp_path)
    models = make(one={"no_helper": why})
    await models.change_settings({"use_helper_models": True})
    assert [e.kind for e in await ask(models)][-1] == "done"
    assert models._loaded and models._loaded.engine.helper is None
    row = next(m for m in await models.list_models() if m.id == "one")
    assert row.helper and not row.helper.used


async def test_it_is_fetched_with_its_model(site: Site, desk: Desk, tmp_path: Path) -> None:  # noqa: F811
    small = (tmp_path / f"made/{NAME}.gguf").read_bytes()
    site.add("maker/One-GGUF", {"one-Q4_K_M.gguf": model(tmp_path)})
    site.add("help/One-DFlash2-GGUF", {f"{NAME}.gguf": small, "other.gguf": b"no"})
    here = desk()
    # Off by default: downloading a model does not bundle its helper unless opted in.
    row_off = (await here.search("one-gguf"))["models"][0]
    assert row_off["helper_bytes"] is None and row_off["helper_line"] is None
    here.library.change_settings({"use_helper_models": True})
    row = (await here.search("one-gguf"))["models"][0]
    assert row["helper_bytes"] == len(small) and "helper model" in row["helper_line"]
    download = await here.get("maker/One-GGUF")
    await until(download, "done")
    assert download.total == row["size_bytes"] + len(small)
    entry = here.library.get(download.model_id)
    assert entry and "helper" not in entry.title.lower()
    helper = here.library.helper_for(entry.found)
    assert helper and Path(helper.path).as_posix().endswith(f"/models/help/One-DFlash2-GGUF/{NAME}.gguf")
    assert (await here.search("one-gguf"))["models"][0]["helper_bytes"] is None
    # Both go to the Trash together.
    with pytest.raises(Asks, match="helper model"):
        await here.trash(entry, confirmed=False)


async def test_one_from_the_same_place_comes_along(site: Site, desk: Desk, tmp_path: Path) -> None:  # noqa: F811
    big = make_gguf(tmp_path / "made/big.gguf", "gemma4").read_bytes()
    small = ahead(tmp_path / "made/small.gguf").read_bytes()
    site.add("maker/big-12B-GGUF", {
        "big-12B-Q4_K_M.gguf": big + b"x" * 200_000, "MTP/mtp-big-12B-F16.gguf": small + b"x" * 9000,
        "mtp-big-12B-Q8_0.gguf": small + b"x" * 5000, "MTP/mtp-big-12B-Q2_K.gguf": small,
    })
    site.add("maker/wrong-12B-GGUF", {
        "wrong-12B-Q4_K_M.gguf": big + b"x" * 200_000,
        "mtp-wrong-12B.gguf": ahead(tmp_path / "made/other.gguf", width=96).read_bytes(),
    })
    here = desk()
    here.library.change_settings({"use_helper_models": True})
    row, wrong = [(await here.search(name))["models"][0] for name in ("big-12b", "wrong-12b")]
    assert row["helper_bytes"] == len(small) + 5000 and len(row["variants"]) == 1
    assert wrong["helper_bytes"] is None
    download = await here.get("maker/big-12B-GGUF")
    await until(download, "done")
    names = {Path(f.place).name for f in download.files}
    assert names == {"big-12B-Q4_K_M.gguf", "mtp-big-12B-Q8_0.gguf"}
    assert len({Path(f.place).parent for f in download.files}) == 1
    entry = here.library.get(download.model_id)
    assert entry and here.library.helper_for(entry.found)


async def test_a_model_comes_without_it_when_the_helper_is_gone(site: Site, desk: Desk, tmp_path: Path) -> None:  # noqa: F811
    site.add("maker/One-GGUF", {"one-Q4_K_M.gguf": model(tmp_path)})
    download = await desk().get("maker/One-GGUF")
    await until(download, "done")
    assert len(download.files) == 1


async def test_it_is_fetched_for_a_model_that_is_here(site: Site, desk: Desk, tmp_path: Path) -> None:  # noqa: F811
    small = (tmp_path / f"made/{NAME}.gguf").read_bytes()
    site.add("help/One-DFlash2-GGUF", {f"{NAME}.gguf": small})
    make_gguf(lm(tmp_path) / "maker/one/one.gguf", "qwen3")
    make_gguf(lm(tmp_path) / "maker/two/two.gguf", "qwen3")
    here = desk()
    here.library.look()
    one, two = here.library.get("one"), here.library.get("two")
    assert one and two
    with pytest.raises(HubError, match=words.HELPER_NONE):
        await here.get_helper(two)
    site.go_on.clear()
    download = await here.get_helper(one)
    assert download.title == "Helper model for One" and download.row()["helper_of"] == "one"
    await here.downloads.cancel(download)
    assert not list(tmp_path.glob("settings/**/help")) and (lm(tmp_path) / "maker/one/one.gguf").exists()
    site.go_on.set()
    download = await here.get_helper(one)
    await until(download, "done")
    assert download.model_id == "one" and here.library.helper_for(one.found)
    with pytest.raises(HubError, match=words.HELPER_THERE):
        await here.get_helper(one)


async def test_a_helper_that_does_not_work_is_tried_only_once(
    make: Make, tmp_path: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    put_helper(tmp_path)
    models = make(one={"no_helper": "failed to load draft model"})
    await models.change_settings({"use_helper_models": True})
    for _ in range(2):
        await models.load_model_streaming("one", 0, lambda share, detail: None)
        await models.unload_all()
    assert caplog.text.count("does not start with its helper") == 1


async def test_helper_arrival_unloads_idle_loaded_model_so_next_use_pairs_them(
    make: Make, tmp_path: Path  # noqa: F811
) -> None:
    models = make()
    await ask(models)
    assert models._loaded and models._loaded.engine.helper is None
    await models.change_settings({"use_helper_models": True})
    # Helper is not on disk yet, so the loaded model stays loaded while downloading.
    assert models._loaded is not None
    put_helper(tmp_path)
    await models.look()
    await models._on_helper_arrived("one")
    assert models._loaded is None
    await ask(models)
    assert models._loaded and models._loaded.engine.helper is not None
