"""Getting models and getting rid of them: what suits this Mac, what there is on huggingface.co,
the downloads, and the Trash.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from ..models import ModelHelper, ModelInfo
from . import drives, fit, helpers, words
from .downloads import DONE, Download, Downloads, room_for
from .find import Found, hub_repo, read_json
from .hub import SITE, Hub, HubError, Offer, Variant
from .library import Engines, Entry, Library
from .mac import move_to_trash

logger = logging.getLogger(__name__)

# How many a person without a model is shown. More would only make it harder to choose.
_SUGGEST = 4
# Which engine a suggestion is for where both can run it.
_RATHER = "mlx"
# A file in the folder of a model that is larger than this may be something else that matters.
_SMALL_BESIDE = 50 * 10**6
# What makers put beside the weights. Everything else may belong to the person.
_BESIDE_RE = re.compile(
    r"(?:readme|licen[cs]e|notice|usage_policy|config|generation_config|tokenizer|special_tokens_map"
    r"|added_tokens|chat_template|(?:pre|video_pre)?processor_config|preprocessor_config|merges|vocab"
    r"|params|imatrix)[\w.-]*|[\w.-]+\.safetensors\.index\.json|\.gitattributes",
    re.IGNORECASE,
)
_PARTS_OF_MLX = (".safetensors", ".json", ".jinja", ".model", ".tiktoken")
# What the tools of Hugging Face make in the folder for one model.
_IN_CACHE = frozenset({"blobs", "refs", "snapshots", "trees", ".no_exist", ".DS_Store"})


class Asks(Exception):
    """A person has to say yes first. `str()` is the question."""

    def __init__(self, question: str, apps: list[str]) -> None:
        super().__init__(question)
        self.apps = apps


class Getting:
    def __init__(
        self, library: Library, engines: Engines, look: Callable[[], Awaitable[None]],
        *, site: str = SITE,
    ) -> None:
        self.library = library
        self.engines = engines
        self.hub = Hub(engines, site=site)
        self.downloads = Downloads(self.hub, library.folder)
        self.downloads.arrived = self._arrived
        self.downloads.needed = self._needed
        self._look = look
        self.helper_arrived: Callable[[str], Awaitable[None]] | None = None

    async def start(self) -> None:
        await self.downloads.start()

    async def close(self) -> None:
        await self.downloads.close()
        await self.hub.close()

    # --- What there is ---

    async def search(self, wanted: str) -> dict[str, Any]:
        """Models that run on this Mac, and a line when there is nothing to show."""
        try:
            offers = await self.hub.search(wanted)
        except HubError as exc:
            return {"models": [], "line": str(exc), "retryable": True}
        room = await asyncio.to_thread(fit.room_usual)
        rows = await asyncio.to_thread(self._rows, offers, room)
        line = None
        if not rows:
            line = words.nothing_fits(wanted) if offers else words.nothing_found(wanted)
        return {"models": rows, "line": line, "retryable": False}

    async def suggested(self) -> dict[str, Any]:
        """The strongest for each use that works well here. Known without asking anybody."""
        room = await asyncio.to_thread(fit.room_usual)
        rows = await asyncio.to_thread(self._suggest, room)
        return {"models": rows, "line": None if rows else words.NOTHING_TO_SUGGEST, "retryable": False}

    def _suggest(self, room: fit.Room) -> list[dict[str, Any]]:
        known = read_json(Path(__file__).with_name("suggested.json")).get("models") or []
        chosen: list[tuple[Offer, Variant, str]] = []
        notes: set[str] = set()
        for item in known:
            if item["note"] in notes or any(o.title == item["title"] for o, _, _ in chosen):
                continue
            variants = [
                Variant(v["repo"], "", v["name"], Found.from_dict(v["found"]))
                for v in item["variants"] if self._runs(v["found"])
            ]
            variants = [v for v in variants if v.found.form == _RATHER] or variants
            offer = Offer(
                repo="", title=item["title"], variants=variants, licence=item["licence"],
                gated=bool(item.get("gated")),
            )
            best = offer.best(room)
            if best and fit.fits(best.found, fit.USEFUL, room) == "yes":
                offer.repo = best.repo
                notes.add(item["note"])
                chosen.append((offer, best, words.SUGGESTED.get(item["note"], "")))
        return self._rows_of(chosen[:_SUGGEST], room)

    def _runs(self, found: dict[str, Any]) -> bool:
        if found["form"] == "gguf":
            return not self.engines.llama or (
                not self.engines.perigee_hip and found.get("family") in ("muse-glimmer", "muse_glimmer")
            )
        return not self.engines.mlx and found["family"] in self.engines.mlx_families

    def _rows(self, offers: list[Offer], room: fit.Room) -> list[dict[str, Any]]:
        return self._rows_of([(o, v, "") for o in offers if (v := o.best(room))], room)

    def _rows_of(self, chosen: list[tuple[Offer, Variant, str]], room: fit.Room) -> list[dict[str, Any]]:
        if not chosen:
            return []
        free = room_for(self.library.folder_for_new())
        return [self._row(*one, room, free) for one in chosen]

    def _row(
        self, offer: Offer, variant: Variant, note: str, room: fit.Room, free: int
    ) -> dict[str, Any]:
        found = variant.found
        here = next((e for e in self.library.entries() if _is_same(e.found, variant)), None)
        coming = self.downloads.of(variant.repo, variant.name)
        helper = self._missing_helper(variant, room)
        more = helper.found.size if helper else 0
        return {
            "repo": variant.repo, "display_name": offer.title, "publisher": variant.repo.split("/")[0],
            "download_count": offer.download_count,
            "architecture": found.family, "params_label": found.params,
            **_size(variant, room),
            "engine": "llama" if found.form == "gguf" else "mlx",
            "variants": [_size(v, room) for v in offer.variants],
            "is_vision": found.sees_pictures,
            "uses_tools": found.uses_tools, "thinks": found.thinks,
            "licence": offer.licence or None,
            "licence_line": words.licence(offer.licence) if offer.licence else words.NO_LICENCE,
            "gated": offer.gated, "gated_line": words.GATED if offer.gated else None,
            "page": f"{SITE}/{variant.repo}",
            "have": "yes" if here and not here.why else "downloading" if coming else "no",
            "model_id": here.id if here and not here.why else None,
            "download_id": coming.id if coming else None,
            "room_line": words.no_room(found.size + more, free)
            if not here and found.size + more > free else None,
            "helper_bytes": more or None, "helper_line": words.helper_along(more) if more else None,
            "note": note or None,
        }

    # --- Downloads ---

    async def get(self, repo: str, name: str | None = None) -> Download:
        """Begins to fetch a model, or goes on with it. Raises HubError and NoRoom."""
        offer = await self.hub.offer(repo)
        if offer is None:
            raise HubError(words.nothing_fits(repo))
        if offer.gated:
            raise HubError(words.GATED, status=401)
        variant = next((v for v in offer.variants if v.name == name), None)
        if name is None:
            variant = offer.best(await asyncio.to_thread(fit.room_usual))
        if variant is None:
            raise HubError(words.nothing_fits(repo) if name is None else words.WHY_GONE, status=404)
        folder = await asyncio.to_thread(self.library.folder_for_new)
        helper = await self._helper_along(variant)
        return await self.downloads.add(offer, variant, folder, helper=helper)

    async def _helper_along(self, variant: Variant) -> Variant | None:
        """The model works without its helper too, so trouble with that one stops nothing."""
        room = await asyncio.to_thread(fit.room_usual)
        coming = self._missing_helper(variant, room)
        if coming is None or isinstance(coming, Variant):
            return coming
        try:
            return await self.hub.helper(coming)
        except HubError as exc:
            logger.info("A helper model can't be fetched: %s", exc)
            return None

    def _missing_helper(self, variant: Variant, room: fit.Room) -> helpers.Known | Variant | None:
        """The helper of a model on offer, when opted in, of use on this Mac, and not there yet.
        First the one that we have measured, then the one that its maker has put beside it."""
        if not self.library.settings.get("use_helper_models", False):
            return None
        coming = helpers.known_for(variant.found, variant.repo) or variant.helper
        if coming is None or self.library.helper_for(variant.found, variant.repo):
            return None
        return coming if fit.length_with_helper(variant.found, coming.found, 0, room) else None

    async def get_helper(self, entry: Entry) -> Download:
        """Fetches the helper of a model that is here already. Raises HubError and NoRoom."""
        known = helpers.known_for(entry.found)
        there = await asyncio.to_thread(self.library.helper_for, entry.found)
        if known is None or there is not None:
            raise HubError(words.HELPER_THERE if there else words.HELPER_NONE, status=404)
        variant = await self.hub.helper(known)
        offer = Offer(repo=known.repo, title=words.helper_title(entry.title), variants=[variant])
        folder = await asyncio.to_thread(self.library.folder_for_new)
        return await self.downloads.add(offer, variant, folder, helper_of=entry.id)

    async def _arrived(self, download: Download) -> str:
        """The name of the model that a download has become."""
        await self._look()
        if download.helper_of:
            if self.helper_arrived is not None:
                await self.helper_arrived(download.helper_of)
            return download.helper_of
        folder = Path(download.folder)
        here = [e for e in self.library.entries() if _is_in(e.found.path, folder)]
        files = {f.place for f in download.files}
        return next((e.id for e in here if e.found.path in files), here[0].id if here else "")

    def _needed(self, download: Download) -> set[str]:
        """The files of all other models on this Mac, and of their helpers."""
        own = {path for f in download.files for path in (f.place, str(Path(f.place).parent))}
        needed: set[str] = set()
        for entry in self.library.entries():
            if entry.why != "incomplete" and entry.found.path not in own:
                helper = self.library.helper_for(entry.found)
                needed |= {*entry.found.files, entry.found.eyes, helper.path if helper else ""}
        return needed

    def add_downloads(self, models: list[ModelInfo]) -> None:
        """What is being fetched is in the list too. The finder only sees its first part."""
        for download in self.downloads.all:
            if download.state == DONE:
                continue
            row = download.row()
            if download.helper_of:
                for model in models:
                    if model.id == download.helper_of and model.helper:
                        model.helper = ModelHelper(
                            state="downloading", size_bytes=download.total, line=row["line"],
                            download_id=download.id,
                        )
                continue
            places = [Path(f.place) for f in download.files]
            parts = {str(path) for place in places for path in (place, place.parent)}
            models[:] = [
                m for m in models
                if not (m.state == "incomplete" and m.folder in parts)
            ]
            models.append(ModelInfo(
                id=f"download:{download.id}", display_name=download.title, architecture=download.family,
                params_label=download.params, quant_format=download.quant,
                size_bytes=download.total, state="downloading", line=row["line"],
                progress=row["progress"], download_id=download.id, folder=download.folder,
                publisher=download.repo.split("/")[0], repo=download.repo,
            ))

    # --- The Trash ---

    async def trash(self, entry: Entry, *, confirmed: bool) -> None:
        """Moves it to the Trash. Raises Asks while nobody has said yes, OSError when it fails."""
        found = entry.found
        if "Ollama" in found.owners:
            # Its files have no names of their own, and Ollama keeps a list of them.
            raise PermissionError(words.TRASH_IN_OLLAMA)
        others = [e.found for e in self.library.entries() if e is not entry]
        helper = await asyncio.to_thread(self._helper_of_only, found, others)
        if not confirmed:
            apps, more = found.owners, helper.size if helper else 0
            question = (
                words.ask_trash_shared(entry.title, apps[0], found.size, more) if apps
                else words.ask_trash(entry.title, found.size, more)
            )
            raise Asks(question, apps)
        places = [p.folder for p in self.library.places()]
        going = await asyncio.to_thread(drives.ask, found.path, what_goes, found, others, places, helper)
        gone = [await asyncio.to_thread(drives.ask, path, _to_trash, path) for path in going]
        await self._look()
        if not gone or not all(gone):
            raise OSError(words.TRASH_FAILED)

    def _helper_of_only(self, found: Found, others: list[Found]) -> Found | None:
        """Its helper, when no other model uses that one."""
        helper = self.library.helper_for(found)
        if helper is None or helper.found is None:
            return None
        used = {h.path for other in others if (h := self.library.helper_for(other))}
        return helper.found if helper.path not in used else None


def _size(variant: Variant, room: fit.Room) -> dict[str, Any]:
    return {
        "repo": variant.repo, "variant": variant.name, "quant_format": variant.found.quant,
        "size_bytes": variant.found.size, "fit": fit.fits(variant.found, fit.LEAST, room),
        "context_auto": fit.longest(variant.found, room) or None,
    }


def _is_same(here: Found, variant: Variant) -> bool:
    """Whether a model on this Mac is the one on offer, wherever it came from."""
    there = variant.found
    if here.form != there.form or not here.size:
        return False
    size, name = here.size, Path(here.path).name
    if here.form == "gguf":
        # There the part that sees is counted too.
        eyes = sum(f.size for f in variant.files if "mmproj" in f.path.lower())
        return name.lower() == Path(there.path).name.lower() and _alike(size, there.size - eyes)
    if repo := hub_repo(Path(here.path)):
        name = repo[1]
    return name.lower() == variant.repo.split("/")[1].lower() and _alike(size, there.size)


def _alike(one: int, other: int) -> bool:
    return abs(one - other) <= max(one, other) // 50


def _is_in(path: str, folder: Path) -> bool:
    return Path(path) == folder or Path(path).is_relative_to(folder)


def _to_trash(path: Path) -> bool:
    try:
        return move_to_trash(path)
    except (OSError, AttributeError) as exc:
        logger.warning("A model could not be moved to the Trash: %s", exc)
        return False


def what_goes(
    found: Found, others: list[Found], places: list[Path], helper: Found | None = None
) -> list[Path]:
    """The files of a model and its helper, and nothing else. The whole folder, when nothing else is
    in it, so that it can be put back in one piece. A link goes itself, never what it leads to."""
    path = Path(found.path)
    if helper is not None and (found.form == "mlx" or not _is_in(helper.path, path.parent)):
        return what_goes(found, others, places) + what_goes(helper, others, places)
    going = (
        _of_mlx(path, others, places) if found.form == "mlx" else _of_gguf(found, others, places, helper)
    )
    cache = next((p for p in path.parents if p.name.startswith("models--")), None)
    return going if cache is None else _with_content(cache, going)


def _of_gguf(found: Found, others: list[Found], places: list[Path], helper: Found | None) -> list[Path]:
    used = {f for other in others for f in (other.path, other.eyes, *other.files) if f}
    files = [Path(f) for f in found.files or [found.path]] + ([Path(helper.path)] if helper else [])
    if found.eyes and found.eyes not in used:
        files.append(Path(found.eyes))
    folder = Path(found.path).parent
    if folder not in places and _is_alone(folder, files, used):
        return [folder]
    return [f for f in files if os.path.lexists(f)]


def _with_content(cache: Path, going: list[Path]) -> list[Path]:
    """The cache of Hugging Face has a folder for each version, with links to the content, which lies
    beside under its sum. What no other version needs goes along."""
    links = {f for f in (cache / "snapshots").rglob("*") if f.is_symlink() or f.is_file()}
    mine = {f for f in links if any(_is_in(str(f), path) for path in going)}
    if links == mine and all(inside.name in _IN_CACHE for inside in cache.iterdir()):
        return [cache]
    theirs, blobs = {f.resolve() for f in links - mine}, (cache / "blobs").resolve()
    content = {f.resolve() for f in mine if f.is_symlink()} - theirs
    return going + sorted(f for f in content if f.parent == blobs and f.exists())


def _of_mlx(path: Path, others: list[Found], places: list[Path]) -> list[Path]:
    """The folder of an MLX model, or only the files of the model when there is more in it."""
    used = {file for other in others for file in (*other.files, other.path)}
    try:
        there = [inside for inside in path.iterdir() if inside.is_file() and str(inside) not in used]
    except OSError:
        return [path]
    if path not in places and _is_alone(path, [f for f in there if f.suffix in _PARTS_OF_MLX], used):
        return [path]
    return [f for f in there if f.suffix == ".safetensors" or _BESIDE_RE.fullmatch(f.name)]


def _is_alone(folder: Path, files: list[Path], used: set[str]) -> bool:
    """Whether a folder holds only these files, and small ones that describe them."""
    if any(_is_in(f, folder) for f in used):
        return False
    try:
        for inside in folder.iterdir():
            # macOS leaves files of its own, on drives from other computers one beside each file.
            if inside in files or inside.name == ".DS_Store" or inside.name.startswith("._"):
                continue
            if any(inside in f.parents for f in files) and _is_alone(inside, files, used):
                continue
            if inside.is_dir() or not _BESIDE_RE.fullmatch(inside.name):
                return False
            if inside.stat().st_size > _SMALL_BESIDE:
                return False
    except OSError:
        return False
    return True
