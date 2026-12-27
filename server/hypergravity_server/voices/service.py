"""Better voices for reading aloud, spoken on this Mac.

They are fetched once from huggingface.co, and what they read never leaves the Mac. The program that speaks
(`worker/`) runs behind the same fence as the programs for models. It starts with the first sentence and ends when
nothing was read for a while, so that it takes no memory in between.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import os
import plistlib
import shutil
import sys
from collections.abc import AsyncIterator
from contextlib import suppress
from functools import cached_property
from pathlib import Path
from typing import Any

from ..config import _write_private_file
from ..localmodels.downloads import ACTIVE, DONE, FAILED, RUNNING, Download, Downloads, Wanted
from ..localmodels.find import read_json
from ..localmodels.finish import finish
from ..localmodels.hub import SITE, Hub
from ..localmodels.library import Engines
from ..localmodels.process import Child, EngineStopped, left_behind
from ..localmodels.service import Installed
from . import words
from .known import KOKORO, VOICES, Source

logger = logging.getLogger(__name__)

_PROGRAM = Path(__file__).resolve().parent / "worker" / "start.py"
_SAMPLES = Path(__file__).resolve().parent / "samples"
# After so many seconds without a sentence the program ends.
_PATIENCE = 60.0
# A few sentences take less than a second, and the first ones on a slow Mac a little longer. After this it hangs.
_LONGEST = 60.0
MOST_TEXT = 2000
SLOWEST, FASTEST = 0.6, 1.8
_SETTINGS = Path("Library/Preferences/.GlobalPreferences.plist")
_BRITISH = {"en_GB", "en_IE", "en_AU", "en_NZ", "en_ZA", "en_IN"}


class VoiceError(Exception):
    """`str()` is what a person reads."""


def usual_voice(home: Path) -> str:
    """The one that reads until a person chooses: Heart, and on a Mac set to British English Emma."""
    with suppress(OSError, ValueError, KeyError):
        region = plistlib.loads((home / _SETTINGS).read_bytes())["AppleLocale"]
        if str(region).split("@")[0] in _BRITISH:
            return "bf_emma"
    return "af_heart"


class Voices:
    def __init__(
        self, folder: Path, engines: Installed, *, source: Source = KOKORO, site: str = SITE,
        program: Path = _PROGRAM, patience: float = _PATIENCE,
    ) -> None:
        self._folder = folder
        self._engines = engines
        self._source = source
        self._program = program
        self._patience = patience
        self._hub = Hub(Engines(), site=site)
        self._downloads = Downloads(self._hub, folder)
        self._downloads.arrived = self._prepare
        # Why they are not here although a person wanted them.
        self._why = ""
        self._choice: dict[str, Any] = {"voice": VOICES[0].id, "speed": 1.0}
        self._child: Child | None = None
        self._answers: AsyncIterator[str] | None = None
        self._numbers = itertools.count(1)
        # One order at a time.
        self._turn = asyncio.Lock()
        self._ending: asyncio.Task[None] | None = None
        self._is_closed = False

    async def start(self) -> None:
        kept = await asyncio.to_thread(read_json, self._folder / "choice.json")
        self._choice["voice"] = await asyncio.to_thread(usual_voice, Path.home())
        with suppress(ValueError):
            self._keep(kept.get("voice", self._choice["voice"]), kept.get("speed", 1.0))
        for left in await asyncio.to_thread(left_behind, self._folder / "run"):
            if left.parent == self._folder / "run":
                await asyncio.to_thread(shutil.rmtree, left, ignore_errors=True)
        await self._downloads.start()

    async def close(self) -> None:
        self._is_closed = True
        await self._downloads.close()
        await self._hub.close()
        if self._ending is not None:
            self._ending.cancel()
        if self._child is not None:
            # Whoever still waits for a sentence stops waiting.
            self._child.kill()
        async with self._turn:
            await self._end()

    # --- What the page shows ---

    def about(self) -> dict[str, Any]:
        coming, state, why, line = self._coming, "none", self._why, None
        if self._lacks:
            state, why = "unavailable", words.NEEDS_MACOS if self._lacks == "needs_macos" else words.NOT_INCLUDED
        elif self.is_here:
            state, why = "ready", ""
        elif coming is not None and coming.state in ACTIVE:
            state, why = "coming", ""
            # Of so little, a percentage says more than parts of a gigabyte.
            line = words.coming(int(100 * coming.done / coming.total)) if coming.state == RUNNING else coming.line
        elif coming is not None and coming.state == FAILED:
            why = coming.line
        return {
            "state": state, "why": why or None, **self._choice,
            "progress": min(1.0, coming.done / coming.total) if coming is not None else 0.0,
            "line": line,
            "download_bytes": sum(part.size for part in self._source.parts),
            "kept_bytes": sum(part.kept for part in self._source.parts),
            "voices": [voice._asdict() for voice in VOICES],
        }

    @property
    def is_here(self) -> bool:
        try:
            return all(os.stat(self._folder / part.name).st_size >= part.kept * 0.9 for part in self._source.parts)
        except OSError:
            return False

    @cached_property
    def _lacks(self) -> str:
        return self._engines.for_library().mlx

    @property
    def _coming(self) -> Download | None:
        return next((d for d in self._downloads.all if d.state != DONE), None)

    # --- What a person does there ---

    async def choose(self, voice: str, speed: float) -> None:
        """No voice at all is the one of each device's own system."""
        self._keep(voice, speed)
        self._make_folder()
        await asyncio.to_thread(_write_private_file, self._folder / "choice.json", json.dumps(self._choice) + "\n")

    def _keep(self, voice: Any, speed: Any) -> None:
        is_known = voice == "" or any(voice == one.id for one in VOICES)
        if not is_known or not isinstance(speed, int | float) or not SLOWEST <= speed <= FASTEST:
            raise ValueError("no such voice")
        self._choice = {"voice": voice, "speed": float(speed)}

    async def get(self) -> None:
        """Fetches the voices, or goes on with that."""
        if self._lacks or self.is_here:
            return
        self._why = ""
        if (there := self._coming) is not None:
            await self._downloads.resume(there)
            return
        self._make_folder()
        folder, source = self._folder / "coming", self._source
        await self._downloads.begin(Download(
            id="voices", repo=source.repo, variant="voices", title="", folder=str(folder),
            # The small ones first, so that something moves at once.
            files=[
                Wanted(source.repo, source.revision, part.path, part.size, f"sha256:{part.sum}", str(folder / part.name))
                for part in sorted(source.parts, key=lambda part: part.size)
            ],
        ))

    async def stop(self) -> None:
        """Stops fetching them, and removes what has arrived."""
        self._why = ""
        for download in list(self._downloads.all):
            await self._downloads.cancel(download)
        await asyncio.to_thread(shutil.rmtree, self._folder / "coming", ignore_errors=True)

    async def remove(self) -> None:
        await self.stop()
        async with self._turn:
            await self._end()
            await asyncio.to_thread(self._delete)

    def _delete(self) -> None:
        for part in self._source.parts:
            (self._folder / part.name).unlink(missing_ok=True)

    def _make_folder(self) -> None:
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)

    async def _prepare(self, download: Download) -> str:
        """Everything has arrived. It becomes half as large, and ready for use."""
        async with self._turn:
            try:
                await self._ask({"do": "pack", "files": {Path(f.place).name: f.place for f in download.files}})
                assert self._child is not None
                for part in self._source.parts:
                    await asyncio.to_thread(shutil.move, self._child.own / part.name, self._folder / part.name)
                if not self.is_here:
                    raise VoiceError("its files are too short")
            except (EngineStopped, VoiceError, OSError) as exc:
                logger.error("The voices have arrived but could not be made ready: %s", exc)
                await asyncio.to_thread(self._delete)
                self._why = words.NOT_PREPARED
            finally:
                await finish(self._end())
        await asyncio.to_thread(shutil.rmtree, self._folder / "coming", ignore_errors=True)
        return ""

    # --- Speaking ---

    def sample(self, voice: str) -> Path | None:
        """A few words of a voice, made before, for choosing one while none is here yet."""
        return _SAMPLES / f"{voice}.m4a" if any(voice == one.id for one in VOICES) else None

    async def speak(self, text: str, voice: str = "", speed: float | None = None, *, small: bool = False) -> bytes:
        """A sound file: as it is, or `small` for a phone that may be far away."""
        if self._lacks or not self.is_here:
            raise VoiceError(words.NOT_HERE)
        if not (voice := voice or self._choice["voice"]):
            raise VoiceError(words.DEVICE_VOICE)
        order = {
            "do": "speak", "text": text[:MOST_TEXT], "voice": voice, "speed": speed or self._choice["speed"],
        }
        async with self._turn:
            try:
                try:
                    number = await self._ask(order)
                except EngineStopped:
                    # Something ended it, for example macOS when it needed memory. A new one gets one try.
                    number = await self._ask(order)
                assert self._child is not None
                file = self._child.own / f"{number}.wav"
                try:
                    return await asyncio.to_thread((await _as_small(file) if small else file).read_bytes)
                finally:
                    for made in (file, file.with_suffix(".m4a")):
                        made.unlink(missing_ok=True)
            except (EngineStopped, OSError) as exc:
                raise VoiceError(words.STOPPED) from exc
            finally:
                self._end_later()

    async def _ask(self, order: dict[str, Any]) -> int:
        """Gives one order to the program and waits until it is done. The caller has the turn."""
        number = next(self._numbers)
        try:
            async with asyncio.timeout(_LONGEST):
                if self._child is None or not self._child.alive:
                    await self._begin()
                assert self._child is not None and self._answers is not None
                await self._child.write(json.dumps({**order, "id": number}) + "\n")
                async for line in self._answers:
                    answer = json.loads(line)
                    if answer["id"] == number:
                        if "error" in answer:
                            logger.error("The voice could not do it: %s", answer["error"])
                            raise VoiceError(words.STOPPED)
                        return number
        except TimeoutError:
            logger.error("The program that speaks hangs")
            await self._end()
            raise VoiceError(words.STOPPED) from None
        except asyncio.CancelledError:
            # Its answer would come to the next one who asks.
            if self._child is not None:
                self._child.kill()
            raise
        complaints = " | ".join(list(self._child.complaints)[-3:]) if self._child else ""
        logger.warning("The program that speaks has ended: %s", complaints)
        await self._end()
        raise EngineStopped(words.STOPPED)

    async def _begin(self) -> None:
        await self._end()
        if self._is_closed or self._engines.mlx is None:
            raise VoiceError(words.STOPPED)
        packages = Path(os.path.realpath(self._engines.mlx))
        options = {"packages": [str(packages)], "voices": str(self._folder)}
        self._make_folder()
        self._child = Child(
            Path(os.path.realpath(sys.executable)),
            lambda own: ["-I", "-B", str(self._program), json.dumps(options)],
            base=self._folder / "run",
            folders=[Path(sys.base_prefix), packages, self._program.parent, self._folder],
            user_folders="net.oovra.hypergravity.engine",
        )
        await self._child.start()
        self._answers = self._child.lines()

    async def _end(self) -> None:
        child, self._child, self._answers = self._child, None, None
        if child is not None:
            await child.end()

    def _end_later(self) -> None:
        if self._ending is not None:
            self._ending.cancel()

        async def end() -> None:
            await asyncio.sleep(self._patience)
            async with self._turn:
                self._ending = None
                await self._end()

        self._ending = None if self._is_closed else asyncio.create_task(end())


async def _as_small(file: Path) -> Path:
    small = file.with_suffix(".m4a")
    process = await asyncio.create_subprocess_exec(
        "/usr/bin/afconvert", "-f", "m4af", "-d", "aac", "-b", "64000", str(file), str(small),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    if await process.wait():
        raise VoiceError(words.STOPPED)
    return small
