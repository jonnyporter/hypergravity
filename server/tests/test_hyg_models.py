"""What `hyg` does with models, over the real routes and with a site that stands in for huggingface.co."""

from __future__ import annotations

import io
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import httpx
import pytest

from hypergravity_server.config import ServerConfig
from hypergravity_server.db import Database
from hypergravity_server.hyg import commands, mac, screen
from hypergravity_server.hyg.__main__ import read
from hypergravity_server.localmodels import getting, helpers
from hypergravity_server.localmodels.getting import Getting
from hypergravity_server.localmodels.helpers import Known
from hypergravity_server.localmodels.library import Library
from hypergravity_server.localmodels.service import Installed, LocalModels
from hypergravity_server.main import create_app
from support.fake_hub import Site
from test_downloads import model, site  # noqa: F401
from test_local_models import lm, make_gguf

Type = Callable[..., Awaitable[str]]


class Keys:
    """A person who presses these keys, one for each question."""

    def __init__(self) -> None:
        self.keys: list[str] = []

    async def key(self, allowed: str) -> str:
        return self.keys.pop(0)


@pytest.fixture
def keys() -> list[str]:
    return []


@pytest.fixture
async def hyg(site: Site, tmp_path: Path, keys: list[str]) -> AsyncIterator[Type]:  # noqa: F811
    program = tmp_path / "llama-server"
    program.write_text("")
    installed = Installed(llama=program)
    library = Library(tmp_path / "settings", home=tmp_path / "home", env={}, use_spotlight=False,
                      engines=installed.for_library())
    models = LocalModels(library, installed, base_url="http://127.0.0.1:9")
    models.getting = Getting(library, library.engines, models.look, site=site.address)
    config = ServerConfig(
        token="t" * 32, port=18785, lm_studio_url="http://127.0.0.1:9", default_model="one",
        default_workspace=str(tmp_path), server_id="s",
    )
    app = create_app(config=config, db=Database(tmp_path / "s.db"), lmstudio=models,
                     enable_mdns=False, enable_wormhole=False)
    helper = mac.Mac("http://mac", "t" * 32)
    helper._http = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://mac", headers=helper._headers
    )

    async def typed(*argv: str) -> str:
        out = io.StringIO()
        _, args, command = read(list(argv))
        person = Keys()
        person.keys = keys
        desk = commands.Desk(helper, screen.Screen(out, io.StringIO()), person, args)  # type: ignore[arg-type]
        await command(desk)
        return out.getvalue()

    make_gguf(lm(tmp_path) / "maker/one/one.gguf", "qwen3")
    async with app.router.lifespan_context(app):
        await models.look()
        yield typed
        await helper._http.aclose()


async def test_a_model_from_the_first_look_to_the_trash(
    hyg: Type, site: Site, tmp_path: Path, keys: list[str], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    site.add("maker/small-GGUF", {"small-Q4_K_M.gguf": model(tmp_path)})
    assert "hyg get maker/small-GGUF" in await hyg("get", "small")
    assert await hyg("downloads") == "No downloads in progress.\n"
    assert await hyg("get", "https://huggingface.co/maker/small-GGUF") == "Small downloaded.\n"
    assert "on this Mac" in await hyg("get", "small")
    assert "Small" in await hyg("models") and "Small" in await hyg("downloads")
    went: list[Path] = []
    monkeypatch.setattr(getting, "move_to_trash", lambda path: went.append(path) or True)
    keys += ["n", "y"]
    from hypergravity_server.hyg.confirm import NotConfirmed

    with pytest.raises(NotConfirmed, match="Nothing changed"):
        await hyg("trash", "small")
    assert not went and keys == ["y"]
    assert await hyg("trash", "small") == "Moved Small to the Trash.\n" and len(went) == 1


async def test_the_helper_of_a_model(
    hyg: Type, site: Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    small = make_gguf(tmp_path / "made/One-DFlash.gguf", "dflash", chats="").read_bytes()
    known = Known("One", "gguf", "help/one", "0" * 40, "One-DFlash", len(small), 7, {"per_token": 100})
    monkeypatch.setattr(helpers, "_known", lambda: (known,))
    site.add("help/one", {"One-DFlash.gguf": small})
    assert "hyg get --helper one" in await hyg("models")
    assert await hyg("get", "--helper", "one") == "Helper model for One downloaded.\n"
    assert "--helper" not in await hyg("models")
    with pytest.raises(mac.HygProblem, match="already has a helper model"):
        await hyg("get", "--helper", "one")


async def test_what_hyg_says_when_it_can_not(hyg: Type, site: Site) -> None:  # noqa: F811
    for line, why in (
        (("trash", "nothing"), "No model on this computer"), (("downloads", "stop"), "pause, resume, or cancel"),
        (("downloads", "pause", "it"), "No matching download"), (("get", "nobody/nothing"), "."),
    ):
        with pytest.raises(mac.HygProblem, match=why):
            await hyg(*line)
