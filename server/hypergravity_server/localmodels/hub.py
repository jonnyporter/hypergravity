"""Finds models on huggingface.co that this Mac can run, and knows which files each one needs.

A request holds the words somebody looks for, or the name of a model. Nothing about this Mac or the
person.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any, NamedTuple

import httpx

from . import families, fit, words
from .find import CHAT, Found, describe_folder, describe_keys, goes_by_name
from .gguf import NotGguf, read_beginning
from .helpers import Known, is_for
from .library import Engines, tidy

SITE = "https://huggingface.co"
_HEADERS = {"User-Agent": "Hypergravity", "Accept-Encoding": "identity"}
# For large files the site sends us on to other hosts of its own.
_HOSTS_RE = re.compile(r"(?:[\w-]+\.)*(?:huggingface\.co|hf\.co)", re.ASCII)
_NAME_RE = re.compile(r"[\w-][\w.-]{0,95}/[\w-][\w.-]{0,95}", re.ASCII)
_REVISION_RE = re.compile(r"[0-9a-f]{40}")
_PAGE_RE = re.compile(r"^(?:https?://)?(?:www\.)?(?:huggingface\.co|hf\.co)/([^/\s]+/[^/\s?#]+)")
_SHARD_RE = re.compile(r"-(\d{5})-of-(\d{5})$")
# How many repositories one search looks at more closely, and how many requests run at once.
_LOOK_AT = 16
_AT_ONCE = 12
# The figures about a model are in the first few thousand bytes of its file.
_BEGINNING = 128 * 1024
_MOST_ANSWER = 16 * 1024 * 1024
_KEEP_SECONDS = 600.0
_FIELDS = ("sha", "gated", "downloads", "cardData", "tags")
# What a folder for MLX needs. Programs are left out: a model never runs its own code here.
_MLX_FILE_RE = re.compile(r"[^/]+\.(?:safetensors|json|jinja|model|tiktoken|txt|md)|LICENSE[^/]*")
# Of variants with the same number of bits, those that makers recommend come first.
_ORDER = ("K_M", "K_XL", "K_L", "K_P", "K", "K_S", "NL", "XS", "0", "1")


class HubError(Exception):
    """`str()` is what a person reads. `is_offline` means that it may work later by itself."""

    def __init__(self, line: str, *, is_offline: bool = False, status: int = 0) -> None:
        super().__init__(line)
        self.is_offline = is_offline
        self.status = status


class RemoteFile(NamedTuple):
    path: str
    size: int
    # The sum of its content: "sha256:…" for large files, git's own "git:…" for small ones.
    sum: str


@dataclass
class Variant:
    """One size of a model: what it is, and the files to fetch."""

    repo: str
    revision: str
    name: str
    found: Found
    files: list[RemoteFile] = field(default_factory=list)
    # What guesses ahead for it, when its maker has put that into the same place.
    helper: Variant | None = None


@dataclass
class Offer:
    """A model that can be fetched, in one or several sizes."""

    repo: str
    title: str
    variants: list[Variant]
    licence: str = ""
    gated: bool = False
    download_count: int | None = None

    def best(self, room: fit.Room) -> Variant | None:
        """The size that suits this Mac."""
        return best_of(self.variants, room)


def best_of(variants: Iterable[Variant], room: fit.Room) -> Variant | None:
    """About four bits are what models lose little with. More only makes a large model slower, but
    it does a small one good. Less is for a Mac where nothing else fits."""

    def rank(variant: Variant) -> tuple[int, int, int, int]:
        found = variant.found
        bits = found.bits or 16
        is_small = found.size * 8 / bits <= room.limit * 0.2
        wished = 8 if is_small else 4
        way = next((i for i, end in enumerate(_ORDER) if found.quant.upper().endswith(f"_{end}")), len(_ORDER))
        does_fit = {"yes": 0, "tight": 1, "no": 2}[fit.fits(found, fit.USEFUL, room)]
        return does_fit, 0 if bits >= 4 else 1, int(abs(bits - wished)), way

    fitting = [v for v in variants if fit.longest(v.found, room)]
    return min(fitting, key=rank, default=None)


class Hub:
    def __init__(self, engines: Engines, *, site: str = SITE) -> None:
        self.engines = engines
        self.site = site
        self._client: httpx.AsyncClient | None = None
        self._at_once = asyncio.Semaphore(_AT_ONCE)
        self._known: dict[str, tuple[float, Any]] = {}

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    @property
    def client(self) -> httpx.AsyncClient:
        if self._client is None:

            async def only_safe(request: httpx.Request) -> None:
                # No answer can send us to another program on this Mac or in its network.
                is_theirs = _HOSTS_RE.fullmatch(request.url.host) and request.url.port in (None, 443)
                if self.site == SITE and not (request.url.scheme == "https" and is_theirs):
                    raise HubError(words.SITE_TROUBLE)

            self._client = httpx.AsyncClient(
                headers=_HEADERS, follow_redirects=True, max_redirects=5,
                timeout=httpx.Timeout(20.0), event_hooks={"request": [only_safe]},
                limits=httpx.Limits(max_connections=32),
            )
        return self._client

    # --- Asking the site ---

    async def _get(
        self, path: str, params: Any = None, *, headers: dict[str, str] | None = None
    ) -> bytes:
        try:
            async with self._at_once, self.client.stream(
                "GET", self.site + path, params=params, headers=headers or {}
            ) as answer:
                if answer.status_code >= 400:
                    raise refused(answer.status_code)
                data = bytearray()
                async for chunk in answer.aiter_bytes():
                    data += chunk
                    if len(data) > _MOST_ANSWER:
                        raise HubError(words.SITE_TROUBLE)
                return bytes(data)
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise HubError(words.NO_INTERNET, is_offline=True) from exc

    async def _json(self, path: str, params: Any = None) -> Any:
        key = path + str(params)
        at, value = self._known.get(key, (0.0, None))
        if value is None or time.monotonic() - at > _KEEP_SECONDS:
            try:
                value = json.loads(await self._get(path, params))
            except (ValueError, RecursionError) as exc:
                raise HubError(words.SITE_TROUBLE) from exc
            self._keep(key, value)
        return value

    def _keep(self, key: str, value: Any) -> None:
        self._known[key] = (time.monotonic(), value)
        while len(self._known) > 400:
            del self._known[next(iter(self._known))]

    def address(self, repo: str, revision: str, path: str) -> str:
        """Where a file is. The revision makes sure that it is always the same one."""
        return str(httpx.URL(f"{self.site}/{repo}/resolve/{revision}/").join(httpx.URL(path=path)))

    async def _beginning(self, repo: str, revision: str, file: str, most: int) -> bytes:
        key = f"{repo}@{revision}/{file}"
        if key in self._known:
            return bytes(self._known[key][1])
        path = self.address(repo, revision, file).removeprefix(self.site)
        data = await self._get(path, headers={"Range": f"bytes=0-{most - 1}"})
        self._keep(key, data[:most])
        return data[:most]

    # --- Models ---

    async def search(self, wanted: str) -> list[Offer]:
        """What there is for these words and can run here, the most used first."""
        wanted = wanted.strip()[:200]
        page = _PAGE_RE.match(wanted)
        name = page.group(1) if page else wanted
        if _NAME_RE.fullmatch(name):
            try:
                return [offer] if (offer := await self.offer(name)) else []
            except HubError as exc:
                if exc.status not in (401, 404):
                    raise
        asked = [
            self._list(wanted, kind, more)
            for kind, more, lacks in (
                ("gguf", ("gguf",), self.engines.llama),
                ("mlx", ("config", "safetensors"), self.engines.mlx),
            )
            if not lacks
        ]
        # A failed format query should not hide usable results in another format.
        answers = await asyncio.gather(*asked, return_exceptions=True)
        for result in answers:
            if isinstance(result, BaseException) and not isinstance(result, HubError):
                raise result
        groups = self._groups([info for infos in answers if isinstance(infos, list) for info in infos])
        looked = await asyncio.gather(
            *(self._describe(group) for group in groups[:_LOOK_AT]), return_exceptions=True
        )
        offers = [offer for offer in looked if isinstance(offer, Offer)]
        if not offers and (trouble := next((e for e in [*answers, *looked] if isinstance(e, HubError)), None)):
            raise trouble
        return offers

    async def _list(self, wanted: str, kind: str, more: tuple[str, ...]) -> list[dict[str, Any]]:
        params = [("filter", kind), ("sort", "downloads"), ("direction", "-1"), ("limit", "40")]
        params += [("search", wanted)] if wanted else [("pipeline_tag", "text-generation")]
        params += [("expand[]", name) for name in (*_FIELDS, *more)]
        listed = await self._json("/api/models", params)
        return [m for m in listed if self._could_run(m)] if isinstance(listed, list) else []

    def _could_run(self, info: Any) -> bool:
        """A first look, without any further request."""
        if not _is_sound(info):
            return False
        family = _dict(info.get("gguf")).get("architecture")
        if family is not None:
            return str(family) in families.LLAMA_FAMILIES
        family = _dict(info.get("config")).get("model_type")
        return family is None or str(family) in self.engines.mlx_families

    def _groups(self, infos: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
        """For MLX each size has a repository of its own. For a person they are one model."""
        groups: dict[str, list[dict[str, Any]]] = {}
        for info in infos:
            repo = str(info["id"])
            publisher, name = repo.split("/")
            key = repo if "gguf" in info else f"mlx {publisher}/{tidy(name)}"
            if all(info["id"] != other["id"] for other in groups.setdefault(key, [])):
                groups[key].append(info)
        return sorted(groups.values(), key=lambda g: -max(_whole(i.get("downloads")) for i in g))

    async def offer(self, repo: str) -> Offer | None:
        """One repository, asked for by its name."""
        params = [("expand[]", name) for name in (*_FIELDS, "gguf", "config", "safetensors")]
        info = await self._json(f"/api/models/{repo}", params)
        if not _is_sound(info):
            raise HubError(words.SITE_TROUBLE)
        if not info.get("gguf"):
            info.pop("gguf", None)
        return await self._describe([info])

    async def _describe(self, group: list[dict[str, Any]]) -> Offer | None:
        first = group[0]
        if "gguf" in first or "gguf" in _as_list(first.get("tags")):
            variants = await self._gguf_variants(first)
        else:
            variants = await self._mlx_variants(group)
        card = _dict(first.get("cardData"))
        licence = card.get("license_name") or card.get("license")
        return Offer(
            repo=str(first["id"]), title=tidy(str(first["id"])), variants=variants,
            licence=families.shown(licence, 60) if isinstance(licence, str) else "",
            gated=any(bool(info.get("gated")) for info in group),
            download_count=sum(_whole(info.get("downloads")) for info in group) or None,
        ) if variants else None

    async def files(self, repo: str, revision: str) -> list[RemoteFile]:
        listed = await self._json(f"/api/models/{repo}/tree/{revision}", [("recursive", "true")])
        files: list[RemoteFile] = []
        for row in listed if isinstance(listed, list) else []:
            row = _dict(row)
            path, size, large = row.get("path"), row.get("size"), _dict(row.get("lfs"))
            if row.get("type") != "file" or not _is_plain(path) or not isinstance(size, int) or size < 0:
                continue
            total = f"sha256:{large['oid']}" if large.get("oid") else f"git:{row.get('oid')}"
            files.append(RemoteFile(str(path), size, total))
        return files

    async def _gguf_variants(self, info: dict[str, Any]) -> list[Variant]:
        repo, revision = str(info["id"]), str(info["sha"])
        files = await self.files(repo, revision)
        wholes, eyes, ahead = _sizes_of(files)
        if not wholes:
            return []
        # What is in the file of one size is true for all.
        shortest = min(wholes.values(), key=lambda shards: sum(f.size for f in shards))
        try:
            data, helper = await asyncio.gather(
                self._beginning(repo, revision, shortest[0].path, _BEGINNING),
                self._helper_beside(repo, revision, ahead),
            )
            keys = read_beginning(data)
        except NotGguf:
            return []
        known = _dict(info.get("gguf"))
        if isinstance(known.get("chat_template"), str):
            keys["tokenizer.chat_template"] = known["chat_template"]
        variants: list[Variant] = []
        for name, shards in wholes.items():
            stem = PurePosixPath(name).name
            size = sum(f.size for f in shards)
            found = describe_keys({k: v for k, v in keys.items() if k != "general.file_type"},
                                  Path(f"{stem}.gguf"), size + (eyes.size if eyes else 0))
            if found.job != CHAT or found.why or found.family not in families.LLAMA_FAMILIES:
                return []
            found.sees_pictures = eyes is not None
            found.params = families.params_of(repo) or found.params
            its = None
            if helper and not found.shape.get("guesses") and is_for(helper.found, found):
                its = helper if goes_by_name(helper.found, found) else None
            files = [*shards, *([eyes] if eyes else [])]
            variants.append(Variant(repo, revision, name, found, files, its))
        return variants

    async def _helper_beside(self, repo: str, revision: str, files: list[RemoteFile]) -> Variant | None:
        """The best of these files that guess ahead. The model is of use without it, too."""
        there = []
        for file in files:
            name = PurePosixPath(file.path)
            quant = families.quant_of(name.stem, None)
            there.append((0 < families.bits_of(quant) < 4, "flash" not in name.name.lower(), file.size, file))
        if not there:
            return None
        file = min(there)[-1]
        try:
            keys = read_beginning(await self._beginning(repo, revision, file.path, _BEGINNING))
        except (NotGguf, HubError):
            return None
        path = PurePosixPath(file.path)
        return Variant(repo, revision, path.stem, describe_keys(keys, Path(path.name), file.size), [file])

    async def _mlx_variants(self, group: list[dict[str, Any]]) -> list[Variant]:
        first = await self._mlx_folder(group[0])
        if first is None or first.job != CHAT or first.why not in ("", "incomplete"):
            return []
        if first.family not in self.engines.mlx_families:
            return []
        variants: list[Variant] = []
        for info in group:
            name = str(info["id"]).split("/")[1]
            bits = _whole(_dict(_dict(info.get("config")).get("quantization_config")).get("bits"))
            if info is group[0]:
                bits = int(first.bits) or bits
            match = re.search(r"(\d+)[-_ ]?bit", name, re.IGNORECASE)
            bits = bits or (int(match.group(1)) if match else 0) or 16
            found = replace(
                first, path=name, files=[], why="", missing=0, size=_weights_of(info),
                bits=float(bits), quant=f"{bits}-bit", params=families.params_of(name) or first.params,
            )
            if found.size:
                variants.append(Variant(str(info["id"]), str(info["sha"]), name, found))
        return variants

    async def _mlx_folder(self, info: dict[str, Any]) -> Found | None:
        """The finder reads a folder, so it gets one with the small files that describe the model."""
        repo, revision = str(info["id"]), str(info["sha"])

        async def read(name: str) -> tuple[str, bytes]:
            try:
                return name, await self._beginning(repo, revision, name, _MOST_ANSWER)
            except HubError as exc:
                if exc.status in (401, 403, 404):
                    return name, b""
                raise

        texts = await asyncio.gather(*map(read, ("config.json", "chat_template.jinja", "tokenizer_config.json")))

        def describe() -> Found | None:
            with tempfile.TemporaryDirectory(prefix="hypergravity-") as folder:
                place = Path(folder) / repo.split("/")[1]
                place.mkdir()
                for name, text in texts:
                    if text:
                        (place / name).write_bytes(text)
                return describe_folder(place)

        return await asyncio.to_thread(describe)

    async def with_files(self, variant: Variant) -> Variant:
        """The same, with its files and their exact sizes."""
        if variant.files:
            return variant
        files = [
            f for f in await self.files(variant.repo, variant.revision)
            if _MLX_FILE_RE.fullmatch(f.path)
        ]
        size = sum(f.size for f in files if f.path.endswith(".safetensors"))
        return replace(variant, files=files, found=replace(variant.found, size=size))

    async def helper(self, known: Known) -> Variant:
        """A helper model with its files, exactly as we have measured it."""
        files = [
            f for f in await self.files(known.repo, known.revision)
            if (f.path == f"{known.name}.gguf" if known.form == "gguf" else _MLX_FILE_RE.fullmatch(f.path))
        ]
        if not files:
            raise HubError(words.WHY_GONE, status=404)
        return Variant(known.repo, known.revision, known.name, known.found, files)


def refused(status: int) -> HubError:
    if status in (401, 403):
        return HubError(words.GATED, status=status)
    # Too many questions, or trouble of its own. Both pass.
    return HubError(words.SITE_TROUBLE, is_offline=status == 429 or status >= 500, status=status)


def _sizes_of(
    files: list[RemoteFile],
) -> tuple[dict[str, list[RemoteFile]], RemoteFile | None, list[RemoteFile]]:
    """The whole models among the files, by name, the part that sees, and what guesses ahead."""
    wholes: dict[str, list[RemoteFile]] = {}
    counts: dict[str, int] = {}
    eyes: list[RemoteFile] = []
    ahead: list[RemoteFile] = []
    for file in sorted(files):
        stem = file.path.removesuffix(".gguf")
        if stem == file.path:
            continue
        name = PurePosixPath(stem).name.lower()
        if "mmproj" in name:
            eyes.append(file)
        elif families.AHEAD_RE.match(name):
            ahead.append(file)
        elif "imatrix" not in name and not families.other_job(re.split(r"[-_.]", name)[0]):
            if shard := _SHARD_RE.search(stem):
                stem = stem[: shard.start()]
                counts[stem] = int(shard.group(2))
            wholes.setdefault(stem, []).append(file)
    whole = {name: shards for name, shards in wholes.items() if len(shards) == counts.get(name, 1)}

    def rank(file: RemoteFile) -> int:
        name = file.path.lower()
        # Half of the usual precision is what it was trained with. Four bits see worse.
        return next((i for i, w in enumerate(("bf16", "f16", "q8", "f32")) if w in name), 4)

    return whole, min(eyes, key=rank, default=None), ahead


def _weights_of(info: dict[str, Any]) -> int:
    return _whole(_dict(info.get("safetensors")).get("totalFileSize"))


def _is_sound(info: Any) -> bool:
    """Whether the name and the version are what they look like. Folders are called after them."""
    return (
        isinstance(info, dict) and bool(_NAME_RE.fullmatch(str(info.get("id"))))
        and bool(_REVISION_RE.fullmatch(str(info.get("sha"))))
    )


def _is_plain(path: Any) -> bool:
    """A path that stays inside the folder it is put into, and hides nothing."""
    if not isinstance(path, str) or not path or len(path) > 400 or "\\" in path:
        return False
    return all(p and not p.startswith(".") and p.isprintable() for p in path.split("/"))


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _whole(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0
