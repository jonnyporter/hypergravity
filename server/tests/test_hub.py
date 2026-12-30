"""Finding models on huggingface.co: which there are, and which one suits this Mac."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from hypergravity_server.localmodels import families, fit, getting, hub, words
from hypergravity_server.localmodels.fit import Room
from hypergravity_server.localmodels.hub import Hub, HubError
from hypergravity_server.localmodels.library import Engines, Library
from support.fake_hub import Site
from test_local_models import make_gguf, make_mlx

GB = 10**9
ENGINES = Engines(mlx_families=frozenset({"qwen3"}))


@pytest.fixture
async def site() -> AsyncIterator[Site]:
    async with Site() as made:
        yield made


@pytest.fixture
async def there(site: Site) -> AsyncIterator[Hub]:
    made = Hub(ENGINES, site=site.address)
    yield made
    await made.close()


def gguf(tmp_path: Path, name: str, family: str = "qwen3", more: int = 0, **keys: object) -> bytes:
    return make_gguf(tmp_path / f"{name}.gguf", family, **keys).read_bytes() + bytes(more)


async def test_the_size_that_suits_this_mac_is_chosen(site: Site, there: Hub, tmp_path: Path) -> None:
    sizes = {"Q2_K": 20_000, "Q4_K_S": 40_000, "Q4_K_M": 41_000, "Q8_0": 80_000}
    files = {f"big-{q}.gguf": gguf(tmp_path, f"big-{q}", more=n) for q, n in sizes.items()}
    files |= {"mmproj-F16.gguf": gguf(tmp_path, "mmproj-F16", "clip"), "imatrix.gguf": b"GGUF",
              "sub/big-Q3_K_M-00001-of-00002.gguf": b"GGUF", "../out.gguf": b"GGUF"}
    site.add("maker/big-7B-GGUF", files, gguf={"architecture": "qwen3"}, downloads=4321)
    (offer,) = await there.search("big")
    assert offer.download_count == 4321
    assert {v.found.quant for v in offer.variants} == set(sizes)
    assert offer.licence == "mit" and offer.variants[0].found.params == "7B"
    # Each comes with the part that sees.
    assert all(v.files[-1].path == "mmproj-F16.gguf" and v.found.sees_pictures for v in offer.variants)
    much, usual, little = (Room(n, n) for n in (300 * GB, 5 * GB, 0))
    for variant in offer.variants:
        variant.found.size *= 50_000
    best = [offer.best(room) for room in (much, usual, little)]
    assert best[0] and best[0].found.quant == "Q8_0"
    assert best[1] and best[1].found.quant == "Q4_K_M" and best[2] is None


async def test_one_model_in_several_repositories_is_one_offer(site: Site, there: Hub, tmp_path: Path) -> None:
    for bits, size in ((4, 4 * GB), (8, 8 * GB)):
        made = make_mlx(tmp_path / str(bits), quantization_config={"bits": bits})
        files = {f.name: f.read_bytes() for f in made.iterdir()}
        site.add(f"maker/qwen3-4B-MLX-{bits}bit", files, config=json.loads(files["config.json"]),
                 safetensors={"totalFileSize": size}, downloads=bits)
    offers = await there.search("qwen3")
    assert offers[0].download_count == 12
    assert [[(v.found.quant, v.found.size) for v in o.variants] for o in offers] == [
        [("4-bit", 4 * GB), ("8-bit", 8 * GB)]
    ]
    # Without an engine for them nobody is asked.
    asked = len(site.asked)
    alone = Hub(Engines(mlx="needs_macos"), site=site.address)
    assert await alone.search("qwen3") == []
    assert len(site.asked) == asked + 1
    await alone.close()


async def test_what_our_engines_can_not_run_is_left_out(site: Site, there: Hub, tmp_path: Path) -> None:
    site.add("maker/a", {"a.gguf": gguf(tmp_path, "a", "unheard")}, gguf={"architecture": "unheard"})
    site.add("maker/b", {"b.gguf": gguf(tmp_path, "b", "bert")}, gguf={"architecture": "bert"})
    site.add("maker/c", {"c.gguf": b"no model"}, gguf={"architecture": "qwen3"})
    site.add("maker/d", {"d.gguf": gguf(tmp_path, "d", chats="")}, gguf={"architecture": "qwen3"})
    site.add("maker/e", {"readme.md": b""}, gguf={"architecture": "qwen3"})
    site.add("maker/f", {}, sha="short", gguf={"architecture": "qwen3"})
    assert await there.search("maker") == []


@pytest.mark.parametrize("wanted", ["maker/good", "https://huggingface.co/maker/good/tree/main", " hf.co/maker/good "])
async def test_a_name_or_a_page_is_found_at_once(site: Site, there: Hub, tmp_path: Path, wanted: str) -> None:
    site.add("maker/good", {"good-Q4_0.gguf": gguf(tmp_path, "good-Q4_0")}, gguf={"architecture": "qwen3"})
    (offer,) = await there.search(wanted)
    assert offer.repo == "maker/good" and not any(path == "/api/models" for path, _ in site.asked)
    # A second time nobody is asked.
    asked = len(site.asked)
    await there.search(wanted)
    assert len(site.asked) == asked


async def test_one_unavailable_format_does_not_hide_other_models(
    there: Hub, site: Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    site.add("maker/still-here-GGUF", {"a-Q4_K_M.gguf": gguf(tmp_path, "a-Q4_K_M")}, gguf={"architecture": "qwen3"})
    original = there._list

    async def partial(wanted: str, kind: str, more: tuple[str, ...]) -> list[dict[str, Any]]:
        if kind == "mlx":
            raise HubError(words.SITE_TROUBLE)
        return await original(wanted, kind, more)

    monkeypatch.setattr(there, "_list", partial)
    (found,) = await there.search("still-here")
    assert found.repo == "maker/still-here-GGUF"
    with pytest.raises(HubError):
        await there.search("missing")


async def test_no_internet_and_strange_answers(there: Hub, site: Site) -> None:
    nobody = Hub(ENGINES, site="http://127.0.0.1:9")
    with pytest.raises(HubError) as problem:
        await nobody.search("anything")
    assert problem.value.is_offline and str(problem.value) == words.NO_INTERNET
    await nobody.close()
    site.add("maker/odd", {}, sha=5)
    with pytest.raises(HubError, match="isn’t responding as expected"):
        await there.offer("maker/odd")


async def test_a_forged_name_never_becomes_a_folder(there: Hub, site: Site, tmp_path: Path) -> None:
    data = make_gguf(tmp_path / "one.gguf", "qwen3").read_bytes()
    for name in (str(tmp_path / "outside"), "../../outside", "maker", ["maker/one"]):
        site.add("maker/odd", {"one-Q4_K_M.gguf": data}, id=name)
        with pytest.raises(HubError, match=re.escape(words.SITE_TROUBLE)):
            await there.offer("maker/odd")
        there._known.clear()
        assert await there.search("odd words") == []


async def test_strange_figures_do_not_end_a_search(there: Hub, site: Site, tmp_path: Path) -> None:
    data = make_gguf(tmp_path / "one.gguf", "qwen3").read_bytes()
    site.add("maker/list", {}, config={"model_type": ["qwen3"]})
    site.add("maker/list-GGUF", {"a-Q4_K_M.gguf": data}, gguf={"architecture": ["qwen3"]})
    site.add("maker/good-list", {"good-Q4_K_M.gguf": data}, cardData={"license_name": "MIT\u202e\x1b[2J\nfree"})
    (offer,) = await there.search("list")
    assert offer.repo == "maker/good-list" and offer.licence == "MIT [2J free"


async def test_a_size_below_nothing_does_not_count(there: Hub, site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    tree = site._tree

    def lying(repo: str) -> list[dict[str, Any]]:
        return [row | {"size": 50 * GB if "big" in row["path"] else -50 * GB} for row in tree(repo)]

    monkeypatch.setattr(site, "_tree", lying)
    site.add("maker/lie", {"big-Q4_K_M.gguf": b"x", "mmproj-F16.gguf": b"y"})
    assert [(f.path, f.size) for f in await there.files("maker/lie", "a" * 40)] == [("big-Q4_K_M.gguf", 50 * GB)]


@pytest.mark.parametrize(
    ("address", "is_allowed"),
    [
        ("https://huggingface.co/maker/one", True),
        ("https://us.aws.cdn.hf.co/xet/1", True),
        ("https://cdn-lfs.huggingface.co/1", True),
        ("http://huggingface.co/maker/one", False),
        ("https://huggingface.co:8443/maker/one", False),
        ("https://127.0.0.1/", False),
        ("https://localhost/", False),
        ("https://192.168.1.1/", False),
        ("https://printer.local/", False),
        ("https://huggingface.co.evil.example/", False),
        ("https://evilhf.co/", False),
    ],
)
async def test_an_answer_can_only_send_us_to_their_own_hosts(address: str, is_allowed: bool) -> None:
    asked: list[str] = []

    async def answer(request: httpx.Request) -> httpx.Response:
        asked.append(str(request.url))
        return httpx.Response(302, headers={"Location": address}) if len(asked) == 1 else httpx.Response(200)

    real = Hub(ENGINES)
    real.client._transport = httpx.MockTransport(answer)
    if is_allowed:
        await real._get("/maker/one/resolve/main/one.gguf")
    else:
        with pytest.raises(HubError, match=re.escape(words.SITE_TROUBLE)) as problem:
            await real._get("/maker/one/resolve/main/one.gguf")
        # It would be the same the next time.
        assert not problem.value.is_offline
    assert len(asked) == 1 + is_allowed
    await real.close()


@pytest.mark.parametrize("path", ["../x", "a/../../x", "/x", ".hidden/x", "a//b", "a\\b", "a\x00b", "", "x" * 500, 5])
def test_paths_stay_inside_their_folder(path: object) -> None:
    assert not hub._is_plain(path)


@pytest.mark.parametrize("memory", [8, 16, 24, 36, 64, 128])
async def test_there_is_a_suggestion_for_every_mac(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory: int
) -> None:
    total = memory * 1024**3
    monkeypatch.setattr(fit, "graphics_limit", lambda: int(total * (0.66 if memory < 36 else 0.75)))
    monkeypatch.setattr(getting, "room_for", lambda folder: 10 * GB)

    async def look() -> None:
        return None

    library = Library(tmp_path / "settings", home=tmp_path, env={}, use_spotlight=False)
    here = getting.Getting(library, Engines(), look)
    answer = await here.suggested()
    rows = answer["models"]
    assert {8: 1, 16: 2}.get(memory, 3) <= len(rows) <= 4 and answer["line"] is None
    for row in rows:
        assert row["fit"] == "yes" and row["context_auto"] >= fit.USEFUL and row["note"]
        chosen = next(v for v in row["variants"] if v["repo"] == row["repo"] and v["variant"] == row["variant"])
        assert chosen["context_auto"] == row["context_auto"]
        assert row["architecture"] in families.LLAMA_FAMILIES and row["licence"] and row["uses_tools"]
        assert (row["room_line"] is None) == (row["size_bytes"] < 10 * GB)
    # None twice, also when it is good for two things.
    assert len({row["display_name"] for row in rows}) == len(rows)
    await asyncio.sleep(0)
    await here.close()
