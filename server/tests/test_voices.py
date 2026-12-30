"""The voices of this Mac: how they come, speak, end, and go again. A stand-in speaks, behind the real fence."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import plistlib
import signal
import subprocess
import sys
import wave
from collections.abc import AsyncIterator, Callable
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from hypergravity_server.localmodels import downloads, fit
from hypergravity_server.localmodels.service import Installed
from hypergravity_server.voices import service, words
from hypergravity_server.voices.known import KOKORO, VOICES, Part, Source
from hypergravity_server.voices.routes import register_voice_routes
from hypergravity_server.voices.service import VoiceError, Voices
from tests.support.fake_hub import REVISION, Site

FAKE = Path(__file__).parent / "support/fake_voice.py"
REPO = "somebody/voices"
FILES = {"model.safetensors": b"m" * 300_000} | {f"voices/{v.id}.safetensors": v.id.encode() * 100 for v in VOICES}
Make = Callable[..., Voices]
ONLY_MAC = "These voices need MLX, which only a Mac has. Elsewhere they are unavailable."


def source_of(files: dict[str, bytes]) -> Source:
    return Source(REPO, REVISION, tuple(
        Part(Path(path).stem, path, len(data), hashlib.sha256(data).hexdigest(), len(data) // 2)
        for path, data in files.items()
    ))


@pytest.fixture
async def site(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Site]:
    monkeypatch.setattr(downloads, "_FIRST_PAUSE", 0.01)
    monkeypatch.setattr(downloads, "_PIECE", 10_000)
    monkeypatch.setattr(downloads, "free_on_disk", lambda path: 100 * 10**9)
    monkeypatch.setattr(fit, "is_plugged_in", lambda: False)
    async with Site() as made:
        made.add(REPO, FILES)
        yield made


@pytest.fixture
async def make(site: Site, tmp_path: Path) -> AsyncIterator[Make]:
    made: list[Voices] = []
    (tmp_path / "mlx").mkdir()

    def build(**more: Any) -> Voices:
        options = {"source": source_of(FILES), "site": site.address, "program": FAKE} | more
        made.append(Voices(tmp_path / "voices", Installed(mlx=tmp_path / "mlx"), **options))
        return made[-1]

    yield build
    for one in made:
        await one.close()


@pytest.fixture(scope="module")
def fence() -> None:
    """macOS puts no fence inside another one, so where the tests are behind one themselves, nothing here can speak."""
    if sys.platform != "darwin":
        pytest.skip(ONLY_MAC)
    tried = subprocess.run(["/usr/bin/sandbox-exec", "-p", "(version 1)(allow default)", "/usr/bin/true"], capture_output=True)
    if tried.returncode == 71 and b"sandbox_apply" in tried.stderr:
        pytest.skip("macOS allows no fence inside the one that these tests run in")


# For the tests in which the stand-in has to speak.
speaks = pytest.mark.usefixtures("fence")


# Much longer than any of it takes, for a Mac that has something else to do as well.
PATIENCE = 60


async def until(voices: Voices, *states: str) -> dict[str, Any]:
    async with asyncio.timeout(PATIENCE):
        while (about := voices.about())["state"] not in states:
            await asyncio.sleep(0.01)
    return about


async def ready(make: Make, **more: Any) -> Voices:
    voices = make(**more)
    await voices.start()
    await voices.get()
    await until(voices, "ready")
    return voices


def length(sound: bytes) -> int:
    with wave.open(BytesIO(sound)) as file:
        return file.getnframes()


async def gone(pid: int) -> None:
    async with asyncio.timeout(PATIENCE):
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            await asyncio.sleep(0.01)


# --- Coming and going --------------------------------------------------------------------------


@speaks
async def test_they_come_once_and_take_half_the_room(make: Make, tmp_path: Path, site: Site) -> None:
    voices = make()
    await voices.start()
    about = voices.about()
    assert (about["state"], about["why"], about["voice"], about["speed"]) == ("none", None, "af_heart", 1.0)
    assert about["download_bytes"] == sum(map(len, FILES.values()))
    with pytest.raises(VoiceError, match=words.NOT_HERE):
        await voices.speak("Hello")
    await voices.get()
    assert voices.about()["state"] == "coming"
    await until(voices, "ready")
    folder = tmp_path / "voices"
    # They can speak a moment before what was fetched is cleared away.
    async with asyncio.timeout(PATIENCE):
        while (folder / "coming").exists() or voices._child is not None:
            await asyncio.sleep(0.01)
    assert {p.name for p in folder.iterdir()} - {"downloads.json", "run"} == {Path(path).stem for path in FILES}
    assert (folder / "model").stat().st_size == 150_000 and voices._child is None
    asked = len(site.asked)
    await voices.get()
    assert len(site.asked) == asked and voices.about()["state"] == "ready"


async def test_the_real_files_are_fixed() -> None:
    assert len(KOKORO.parts) == len(VOICES) + 1 and len(KOKORO.revision) == 40
    assert all(len(part.sum) == 64 for part in KOKORO.parts) and len({part.sum for part in KOKORO.parts}) == 9
    assert {part.name for part in KOKORO.parts} == {"model", *(voice.id for voice in VOICES)}


@speaks
async def test_a_damaged_download_never_speaks(make: Make, site: Site, tmp_path: Path) -> None:
    site.faults = ["damaged"] * 9
    voices = make()
    await voices.start()
    await voices.get()
    about = await until(voices, "none")
    assert about["why"]
    # Once more, and now it comes as it should.
    site.faults = []
    await voices.get()
    await until(voices, "ready")


@speaks
async def test_what_cannot_be_packed_goes_and_says_so(make: Make, site: Site, tmp_path: Path) -> None:
    files = FILES | {"model.safetensors": b"cannot be packed"}
    site.add(REPO, files)
    voices = make(source=source_of(files))
    await voices.start()
    await voices.get()
    about = await until(voices, "none")
    assert about["why"] == words.NOT_PREPARED
    assert {p.name for p in (tmp_path / "voices").iterdir()} <= {"downloads.json", "run"}
    assert voices._child is None


@pytest.mark.skipif(sys.platform != "darwin", reason=ONLY_MAC)
async def test_stopping_removes_what_has_arrived(make: Make, site: Site, tmp_path: Path) -> None:
    site.faults = ["", "", "", "wait"]
    voices = make()
    await voices.start()
    await voices.get()
    async with asyncio.timeout(PATIENCE):
        while voices.about()["progress"] == 0:
            await asyncio.sleep(0.01)
    await voices.stop()
    assert voices.about()["state"] == "none" and voices.about()["why"] is None
    assert not (tmp_path / "voices/coming").exists()


@speaks
async def test_the_download_goes_on_after_the_helper_ended(make: Make, site: Site) -> None:
    site.faults = [""] * 8 + ["wait"]
    voices = make()
    await voices.start()
    await voices.get()
    async with asyncio.timeout(PATIENCE):
        while voices.about()["progress"] < 0.3:
            await asyncio.sleep(0.01)
    await voices.close()
    again = make()
    await again.start()
    assert again.about()["state"] in ("coming", "ready")
    await until(again, "ready")


@speaks
async def test_removing_leaves_only_the_choice(make: Make, tmp_path: Path) -> None:
    voices = await ready(make)
    await voices.choose("bm_george", 1.2)
    await voices.speak("Hello")
    assert voices._child is not None and (pid := voices._child.pid)
    await voices.remove()
    await gone(pid)
    about = voices.about()
    assert (about["state"], about["voice"], about["speed"]) == ("none", "bm_george", 1.2)
    assert not any((tmp_path / "voices" / part.name).exists() for part in KOKORO.parts)


async def test_without_the_engine_the_page_says_why(tmp_path: Path) -> None:
    voices = Voices(tmp_path / "voices", Installed())
    await voices.start()
    assert (voices.about()["state"], voices.about()["why"]) == ("unavailable", words.NOT_INCLUDED)
    await voices.get()
    assert voices.about()["state"] == "unavailable" and not (tmp_path / "voices").exists()
    with pytest.raises(VoiceError):
        await voices.speak("Hello")
    await voices.close()


# --- The choice ---------------------------------------------------------------------------------


@speaks
async def test_the_choice_stays(make: Make, tmp_path: Path) -> None:
    voices = make()
    await voices.start()
    await voices.choose("am_puck", 1.4)
    for voice, speed in (("nobody", 1.0), ("../model", 1.0), ("am_puck", 3.0), ("am_puck", 0.1), ("am_puck", float("nan"))):
        with pytest.raises(ValueError):
            await voices.choose(voice, speed)
    again = make()
    await again.start()
    assert (again.about()["voice"], again.about()["speed"]) == ("am_puck", 1.4)
    # No voice is the one of each device itself, so the Mac has nothing to say then.
    await again.choose("", 1.0)
    assert again.about()["voice"] == ""
    await again.get()
    await until(again, "ready")
    with pytest.raises(VoiceError, match=words.DEVICE_VOICE):
        await again.speak("Hello")
    assert length(await again.speak("Hello", "am_puck")) == 5000
    (tmp_path / "voices/choice.json").write_text(json.dumps({"voice": 7, "speed": "fast"}))
    odd = make()
    await odd.start()
    assert (odd.about()["voice"], odd.about()["speed"]) == ("af_heart", 1.0)


def test_every_voice_has_a_sample(tmp_path: Path) -> None:
    voices = Voices(tmp_path / "voices", Installed())
    for voice in VOICES:
        file = voices.sample(voice.id)
        assert file is not None and 10_000 < file.stat().st_size < 60_000 and file.read_bytes()[4:8] == b"ftyp"
    assert voices.sample("../service.py") is None and voices.sample("") is None


# --- Speaking -----------------------------------------------------------------------------------


@speaks
async def test_speaking(make: Make, tmp_path: Path) -> None:
    voices = await ready(make)
    assert length(await voices.speak("Hello")) == 5000
    assert length(await voices.speak("Hello", "bf_emma", 0.8)) == 6250
    await voices.choose("am_puck", 1.25)
    assert length(await voices.speak("Hello")) == 4000
    small = await voices.speak("Hello", small=True)
    assert small[4:8] == b"ftyp"
    child = voices._child
    assert child is not None and not list(child.own.iterdir())
    # A very long text is cut, and strange letters are no problem for the line between both.
    assert length(await voices.speak("a" * 5000, speed=1.0)) == service.MOST_TEXT * 1000
    assert length(await voices.speak("ä\n\u2028\"{}", speed=1.0)) == 6000
    assert voices._child is child


@speaks
async def test_it_ends_when_nobody_listens_any_more(make: Make, tmp_path: Path) -> None:
    voices = await ready(make, patience=0.2)
    await voices.speak("Hello")
    assert voices._child is not None and (pid := voices._child.pid)
    own = voices._child.own
    await gone(pid)
    async with asyncio.timeout(PATIENCE):
        while voices._child is not None or own.exists():
            await asyncio.sleep(0.01)
    assert length(await voices.speak("Hello")) == 5000


@speaks
async def test_a_new_one_takes_over_when_macos_ends_it(make: Make) -> None:
    voices = await ready(make)
    await voices.speak("Hello")
    assert voices._child is not None and (pid := voices._child.pid)
    os.kill(pid, signal.SIGKILL)
    assert length(await voices.speak("Hello")) == 5000
    assert voices._child is not None and voices._child.pid != pid


@speaks
async def test_one_that_fails_or_hangs_says_so(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    voices = await ready(make)
    with pytest.raises(VoiceError, match=words.STOPPED):
        await voices.speak("fail")
    assert length(await voices.speak("Hello")) == 5000
    monkeypatch.setattr(service, "_LONGEST", 0.3)
    with pytest.raises(VoiceError, match=words.STOPPED):
        await voices.speak("wait")
    monkeypatch.setattr(service, "_LONGEST", 20)
    assert length(await voices.speak("Hello")) == 5000


@speaks
async def test_nobody_gets_the_sound_of_another_one(make: Make) -> None:
    voices = await ready(make)
    task = asyncio.create_task(voices.speak("wait"))
    await asyncio.sleep(0.2)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    sounds = await asyncio.gather(*(voices.speak("a" * n) for n in range(1, 6)))
    assert [length(sound) for sound in sounds] == [1000, 2000, 3000, 4000, 5000]


@speaks
async def test_the_helper_can_end_while_it_speaks(make: Make, tmp_path: Path) -> None:
    voices = await ready(make)
    task = asyncio.create_task(voices.speak("wait"))
    await asyncio.sleep(0.2)
    assert voices._child is not None and (pid := voices._child.pid)
    own = voices._child.own
    async with asyncio.timeout(PATIENCE):
        await voices.close()
    await gone(pid)
    assert isinstance((await asyncio.gather(task, return_exceptions=True))[0], VoiceError)
    assert voices._child is None and not own.exists()


async def test_what_a_crash_left_behind_goes(make: Make, tmp_path: Path) -> None:
    left = tmp_path / "voices/run/99999999-abc"
    left.mkdir(parents=True)
    (left / "1.wav").write_bytes(b"old")
    await make().start()
    assert not left.exists()


# --- The calls ------------------------------------------------------------------------------------


@speaks
async def test_what_the_apps_ask_for(make: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    voices = make()
    await voices.start()
    app = FastAPI()
    app.state.voices, app.state.config = voices, SimpleNamespace(token="of-this-mac")
    register_voice_routes(app, lambda: None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app, client=("127.0.0.1", 5)), base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer of-this-mac"},
    ) as client:
        about = (await client.get("/api/voices")).json()
        assert about["state"] == "none" and len(about["voices"]) == 8
        assert about["voices"][0] == {"id": "af_heart", "name": "Heart", "english": "american", "person": "woman"}
        sample = await client.get("/api/voices/bf_emma/sample")
        assert (sample.status_code, sample.headers["content-type"]) == (200, "audio/mp4")
        assert (await client.get("/api/voices/nobody/sample")).status_code == 404
        early = await client.post("/api/voices/speak", json={"text": "Hello"})
        assert (early.status_code, early.json()["detail"]) == (409, words.NOT_HERE)

        assert (await client.post("/api/voices/download")).json()["state"] == "coming"
        await until(voices, "ready")
        assert (await client.put("/api/voices/choice", json={"voice": "nobody"})).status_code == 422
        assert (await client.put("/api/voices/choice", json={"voice": "am_puck", "speed": 9})).status_code == 422
        assert (await client.put("/api/voices/choice", json={"voice": "am_puck"})).json()["voice"] == "am_puck"
        sound = await client.post("/api/voices/speak", json={"text": "Hello", "speed": 1.25})
        assert (sound.headers["content-type"], length(sound.content)) == ("audio/wav", 4000)
        sound = await client.post("/api/voices/speak", json={"text": "Hello", "voice": "bf_emma", "small": True})
        assert sound.headers["content-type"] == "audio/mp4" and sound.content[4:8] == b"ftyp"
        for wrong in ({"text": ""}, {"text": "a" * 2001}, {"text": "Hello", "speed": 0.1}):
            assert (await client.post("/api/voices/speak", json=wrong)).status_code == 422

        assert (await client.delete("/api/voices")).json()["state"] == "none"
        monkeypatch.setattr(downloads, "free_on_disk", lambda path: 0)
        full = await client.post("/api/voices/download")
        assert full.status_code == 507 and full.json()["detail"]
        assert (await client.delete("/api/voices/download")).json()["state"] == "none"


@pytest.mark.parametrize(("region", "voice"), [
    ("en_US", "af_heart"), ("en_GB", "bf_emma"), ("en_AU@currency=EUR", "bf_emma"), ("de_DE", "af_heart"), (None, "af_heart"),
])
async def test_the_first_voice_fits_the_mac(
    make: Make, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, region: str | None, voice: str,
) -> None:
    """Heart reads until somebody chooses, and Emma on a Mac set to British English."""
    home = tmp_path / "home"
    (home / "Library/Preferences").mkdir(parents=True)
    if region:
        (home / "Library/Preferences/.GlobalPreferences.plist").write_bytes(plistlib.dumps({"AppleLocale": region}))
    monkeypatch.setattr(Path, "home", lambda: home)
    voices = make()
    await voices.start()
    assert voices.about()["voice"] == voice
    await voices.choose("am_puck", 1.0)
    again = make()
    await again.start()
    assert again.about()["voice"] == "am_puck"
