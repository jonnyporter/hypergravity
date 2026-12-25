"""LM Studio CLI and OpenAI-compatible streaming client with load/inference coordination."""

from __future__ import annotations

import asyncio
import codecs
import inspect
import json
import os
import re
import shutil
import subprocess
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar

import httpx

from .config import get_total_memory_bytes, is_local_lm_studio_url
from .models import ModelInfo

PREFERRED_MODEL_ORDER = {
    "muse-glimmer-1.5-30b-mlx": 0,
    "muse-glimmer-1.5-30b-abliterated-qad-mlx": 1,
}

T = TypeVar("T")

# How often it is checked that LM Studio is still there while nothing comes from it.
CHECK_EVERY_SECONDS = 15.0

ProgressCallback = Callable[[float, str], Awaitable[None] | None]

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_PERCENT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_PARAMS_FALLBACK_RE = re.compile(
    r"\b(\d+(?:\.\d+)?[bBmM](?:[-_][aA]\d+(?:\.\d+)?[bBmM])?)\b"
)


@dataclass
class AccumulatedToolCall:
    id: str
    name: str
    arguments_json: str


@dataclass
class StreamEvent:
    kind: Literal["reasoning_delta", "content_delta", "tool_draft", "tool_calls", "done"]
    # For a `tool_draft`, its arguments as far as they are written.
    text: str = ""
    tool_name: str = ""
    tool_calls: list[AccumulatedToolCall] = field(default_factory=list)
    finish_reason: str | None = None


@dataclass
class LoadedModelInstance:
    model_id: str
    identifier: str
    context_length: int | None = None


def find_lms_binary() -> str | None:
    """Locate the current user's LM Studio CLI without hardcoded user paths.

    HYPERGRAVITY_LMS_BIN names another program, or turns the CLI off with "none".
    """
    override = os.environ.get("HYPERGRAVITY_LMS_BIN", "").strip()
    if override:
        return override if Path(override).is_file() else None
    candidates = [
        shutil.which("lms"),
        str(Path.home() / ".lmstudio" / "bin" / "lms"),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return candidate
    return None


def start_local_server(
    lm_studio_url: str,
) -> Literal["running", "started", "remote", "missing", "failed"]:
    """Start LM Studio's server through its command line tool, if it runs on this Mac."""
    if not is_local_lm_studio_url(lm_studio_url):
        return "remote"
    try:
        if httpx.get(f"{lm_studio_url}/v1/models", timeout=2.0).status_code == 200:
            return "running"
    except httpx.HTTPError:
        pass
    lms_bin = find_lms_binary()
    if not lms_bin:
        return "missing"
    try:
        proc = subprocess.run(
            [lms_bin, "server", "start"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=20.0,
        )
    except (OSError, subprocess.SubprocessError):
        return "failed"
    return "started" if proc.returncode == 0 else "failed"


def _is_abliterated(model_id: str, display_name: str) -> bool:
    haystack = f"{model_id} {display_name}".lower()
    return any(
        kw in haystack
        for kw in ("abliterat", "uncensored", "heretic", "obliterat")
    )


def _detect_quant_format(
    fmt: str | None, model_id: str, path: str | None, display_name: str
) -> str:
    fmt_l = (fmt or "").lower()
    haystack = f"{model_id} {path or ''} {display_name}".lower()
    if fmt_l == "gguf" or ".gguf" in haystack or "gguf" in haystack:
        return "GGUF"
    if fmt_l in ("safetensors", "mlx") or "mlx" in haystack:
        return "MLX"
    return "GGUF"


def _extract_params_label(
    raw_params: Any, display_name: str, model_id: str
) -> str:
    if isinstance(raw_params, str) and raw_params.strip():
        return raw_params.strip()
    for text in (display_name, model_id):
        m = _PARAMS_FALLBACK_RE.search(text)
        if m:
            return m.group(1).upper().replace("_", "-")
    return ""


def _fits_in_memory(size_bytes: int, total_mem_bytes: int) -> bool:
    if size_bytes <= 0:
        return True
    # ~78% of unified memory (~28 GiB on a 36 GiB Mac) leaves headroom for macOS + KV cache.
    budget = int(total_mem_bytes * 0.78)
    return size_bytes <= budget


def _model_sort_key(model: ModelInfo) -> tuple[int, int, str]:
    loaded_rank = 0 if model.loaded else 1
    mid = model.id.lower()
    if mid in PREFERRED_MODEL_ORDER:
        priority = PREFERRED_MODEL_ORDER[mid]
    elif "muse-glimmer" in mid or "muse_glimmer" in model.architecture.lower():
        priority = 2
    else:
        priority = 3
    return (loaded_rank, priority, model.display_name.lower())


def parse_load_progress_line(line: str) -> tuple[float | None, str]:
    """Strip ANSI codes from an `lms load` line and extract percentage progress (0..1)."""
    clean = _ANSI_RE.sub("", line).strip()
    if not clean:
        return None, ""
    match = _PERCENT_RE.search(clean)
    if match:
        pct = float(match.group(1))
        progress = min(1.0, max(0.0, pct / 100.0))
        return progress, clean
    return None, clean


def _extract_context_length(item: dict[str, Any]) -> int | None:
    """Extract an instance's effective loaded context length from LM Studio metadata."""
    for key in (
        "contextLength",
        "context_length",
        "loadedContextLength",
        "loaded_context_length",
    ):
        val = item.get(key)
        if isinstance(val, int) and val > 0:
            return val
    for nested_key in ("config", "loadConfig", "load_config"):
        nested = item.get(nested_key)
        if isinstance(nested, dict):
            for key in ("contextLength", "context_length"):
                val = nested.get(key)
                if isinstance(val, int) and val > 0:
                    return val
    return None


def _items_from_rest(payload: Any) -> list[dict[str, Any]]:
    """LM Studio's own web list (`/api/v1/models`), written the way `lms ls --json` does."""
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return []
    items: list[dict[str, Any]] = []
    for model in models:
        if not isinstance(model, dict) or not model.get("key"):
            continue
        capabilities = model.get("capabilities")
        instances = model.get("loaded_instances")
        items.append(
            {
                "modelKey": str(model["key"]),
                "type": model.get("type"),
                "displayName": model.get("display_name"),
                "architecture": model.get("architecture"),
                "sizeBytes": model.get("size_bytes"),
                "paramsString": model.get("params_string"),
                "format": model.get("format"),
                "vision": bool(
                    isinstance(capabilities, dict) and capabilities.get("vision")
                ),
                "instances": instances if isinstance(instances, list) else [],
            }
        )
    return items


def _model_from_item(
    item: dict[str, Any], loaded: set[str], total_mem_bytes: int
) -> ModelInfo | None:
    """One entry of `lms ls --json`. `None` for something that can't hold a conversation."""
    if item.get("type") in ("embedding", "embeddings"):
        return None
    model_id = str(item.get("modelKey") or item.get("id") or item.get("path") or "")
    if not model_id:
        return None
    display_name = str(item.get("displayName") or model_id)
    size_bytes = int(item.get("sizeBytes") or 0)
    return ModelInfo(
        id=model_id,
        display_name=display_name,
        architecture=str(item.get("architecture") or "unknown"),
        params_label=_extract_params_label(
            item.get("paramsString"), display_name, model_id
        ),
        quant_format=_detect_quant_format(
            item.get("format"), model_id, item.get("path"), display_name
        ),
        size_bytes=size_bytes,
        loaded=any(lm == model_id or lm.startswith(f"{model_id}:") for lm in loaded),
        is_abliterated=_is_abliterated(model_id, display_name),
        is_vision=bool(item.get("vision", False)),
        fits_in_memory=_fits_in_memory(size_bytes, total_mem_bytes),
    )


def _instance_matches_model(inst: LoadedModelInstance, model_id: str) -> bool:
    return (
        inst.model_id == model_id
        or inst.identifier == model_id
        or inst.identifier.startswith(f"{model_id}:")
        or inst.model_id.startswith(f"{model_id}:")
    )


async def _invoke_progress(
    cb: ProgressCallback | None, progress: float, detail: str
) -> None:
    if cb is None:
        return
    res = cb(progress, detail)
    if inspect.isawaitable(res):
        await res


def _dispatch_sse_records(data_lines: list[str]) -> list[str]:
    """Decode one blank-line-delimited SSE data block per WHATWG SSE framing.

    Joins multiline `data:` lines with `\\n`. If that joined payload is not a single
    JSON object or `[DONE]` (for example, a non-compliant producer that omitted blank
    lines between complete single-line JSON events), falls back to splitting only if
    every individual line is a valid JSON object or `[DONE]`. Otherwise raises.
    """
    if not data_lines:
        return []
    joined = "\n".join(data_lines)
    stripped = joined.strip()
    if stripped == "[DONE]":
        return ["[DONE]"]
    try:
        json.loads(joined)
        return [joined]
    except json.JSONDecodeError:
        if len(data_lines) > 1:
            individual: list[str] = []
            all_valid = True
            for part in data_lines:
                part_s = part.strip()
                if not part_s:
                    continue
                if part_s == "[DONE]":
                    individual.append("[DONE]")
                    continue
                try:
                    json.loads(part_s)
                    individual.append(part_s)
                except json.JSONDecodeError:
                    all_valid = False
                    break
            if all_valid and individual:
                return individual
        raise RuntimeError(f"Malformed SSE JSON payload: {joined[:200]}")


class LMStudioClient:
    def __init__(self, base_url: str = "http://127.0.0.1:1234") -> None:
        self.base_url = base_url.rstrip("/")
        self.check_every = CHECK_EVERY_SECONDS
        self._op_lock = asyncio.Lock()
        self._lease_cond = asyncio.Condition()
        self._active_inferences = 0
        self._pending_model_change = False
        self._tracked_contexts: dict[str, int] = {}
        self._load_process: asyncio.subprocess.Process | None = None
        self._load_cancelled = False
        self.loading: dict[str, object] | None = None
        # The last full entry of each model, for when only a list without sizes can be had.
        self._known_items: dict[str, dict[str, Any]] = {}

    def cancel_load(self) -> bool:
        """Stop the model that is being loaded. Returns whether there was one to stop."""
        process = self._load_process
        if process is None or process.returncode is not None:
            return False
        self._load_cancelled = True
        process.kill()
        return True

    @asynccontextmanager
    async def inference_lease(self) -> AsyncIterator[None]:
        """Hold a shared lease while streaming inference so model loads cannot unload mid-turn."""
        async with self._lease_cond:
            while self._pending_model_change:
                await self._lease_cond.wait()
            self._active_inferences += 1
        try:
            yield
        finally:
            async with self._lease_cond:
                self._active_inferences = max(0, self._active_inferences - 1)
                if self._active_inferences == 0:
                    self._lease_cond.notify_all()

    @asynccontextmanager
    async def _exclusive_model_op(self) -> AsyncIterator[None]:
        """Serialize model loads/unloads and wait for active inference streams to complete."""
        async with self._op_lock:
            async with self._lease_cond:
                self._pending_model_change = True
                try:
                    while self._active_inferences > 0:
                        await self._lease_cond.wait()
                except BaseException:
                    self._pending_model_change = False
                    self._lease_cond.notify_all()
                    raise
            try:
                yield
            finally:
                async with self._lease_cond:
                    self._pending_model_change = False
                    self._lease_cond.notify_all()

    def _require_local_cli(self) -> str:
        if not is_local_lm_studio_url(self.base_url):
            raise RuntimeError(
                f"Local `lms` CLI management is disabled for remote LM Studio URL: {self.base_url}"
            )
        lms_bin = find_lms_binary()
        if not lms_bin:
            raise FileNotFoundError("LM Studio CLI (`lms`) not found")
        return lms_bin

    async def _run_lms(
        self, args: list[str], timeout: float = 180.0
    ) -> tuple[int, str, str]:
        lms_bin = self._require_local_cli()
        proc = await asyncio.create_subprocess_exec(
            lms_bin,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_b, stderr_b = await asyncio.wait_for(
                proc.communicate(), timeout=timeout
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"lms {' '.join(args)} timed out after {timeout}s")
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise

        return (
            proc.returncode or 0,
            stdout_b.decode("utf-8", errors="replace"),
            stderr_b.decode("utf-8", errors="replace"),
        )

    async def is_online(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.5) as client:
                resp = await client.get(f"{self.base_url}/v1/models")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    async def get_loaded_instances(self) -> list[LoadedModelInstance]:
        """Return currently loaded model instances with verified effective context lengths."""
        if is_local_lm_studio_url(self.base_url):
            try:
                rc, out, _ = await self._run_lms(["ps", "--json"], timeout=5.0)
                if rc == 0 and out.strip():
                    items = json.loads(out)
                    if isinstance(items, list):
                        instances: list[LoadedModelInstance] = []
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            identifier = str(
                                item.get("identifier")
                                or item.get("modelKey")
                                or item.get("id")
                                or ""
                            )
                            model_id = str(
                                item.get("modelKey")
                                or item.get("id")
                                or identifier
                            )
                            if not identifier:
                                continue
                            ctx = _extract_context_length(item)
                            if ctx is None:
                                ctx = self._tracked_contexts.get(model_id) or self._tracked_contexts.get(identifier)
                            instances.append(
                                LoadedModelInstance(
                                    model_id=model_id,
                                    identifier=identifier,
                                    context_length=ctx,
                                )
                            )
                        return instances
            except (OSError, TimeoutError, ValueError, RuntimeError):
                pass

        rest_items = await self._fetch_rest_items()
        if rest_items is not None:
            return [
                LoadedModelInstance(
                    model_id=item["modelKey"],
                    identifier=str(inst["id"]),
                    context_length=_extract_context_length(inst)
                    or self._tracked_contexts.get(item["modelKey"]),
                )
                for item in rest_items
                for inst in item["instances"]
                if isinstance(inst, dict) and inst.get("id")
            ]

        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.get(f"{self.base_url}/api/v0/models")
                if resp.status_code == 200:
                    payload = resp.json()
                    data = payload.get("data", []) if isinstance(payload, dict) else []
                    instances = []
                    for item in data:
                        if (
                            isinstance(item, dict)
                            and item.get("state") == "loaded"
                            and item.get("id")
                        ):
                            mid = str(item["id"])
                            ctx = _extract_context_length(item)
                            if ctx is None:
                                ctx = self._tracked_contexts.get(mid)
                            instances.append(
                                LoadedModelInstance(
                                    model_id=mid,
                                    identifier=mid,
                                    context_length=ctx,
                                )
                            )
                    return instances
        except (httpx.HTTPError, ValueError):
            pass

        return []

    async def _fetch_rest_items(self) -> list[dict[str, Any]] | None:
        """The list over HTTP, with names and sizes. `None` where LM Studio is too old for it."""
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(f"{self.base_url}/api/v1/models")
                if resp.status_code != 200:
                    return None
                return _items_from_rest(resp.json()) or None
        except (httpx.HTTPError, ValueError):
            return None

    async def _fetch_plain_items(self) -> list[dict[str, Any]]:
        """The oldest lists. They have no sizes and no names, so what is known fills them in."""
        items: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(f"{self.base_url}/api/v0/models")
                if resp.status_code != 200:
                    resp = await client.get(f"{self.base_url}/v1/models")
                if resp.status_code != 200:
                    return []
                payload = resp.json()
        except (httpx.HTTPError, ValueError):
            return []
        data = payload.get("data", []) if isinstance(payload, dict) else []
        for raw in data:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            model_id = str(raw["id"])
            if "embedding" in model_id.lower() or raw.get("type") == "embeddings":
                continue
            items.append(
                {
                    "modelKey": model_id,
                    "architecture": raw.get("architecture") or raw.get("arch"),
                    "sizeBytes": raw.get("size_bytes"),
                    "format": raw.get("compatibility_type"),
                    "vision": bool(raw.get("vision"))
                    or raw.get("type") == "vlm"
                    or "vision" in model_id.lower()
                    or "glimmer" in model_id.lower(),
                    "isLoaded": raw.get("state") == "loaded",
                    **self._known_items.get(model_id, {}),
                }
            )
        return items

    async def get_loaded_models(self) -> list[str]:
        instances = await self.get_loaded_instances()
        seen: list[str] = []
        for inst in instances:
            key = inst.identifier or inst.model_id
            if key and key not in seen:
                seen.append(key)
        return seen

    async def is_model_loaded(
        self, model_id: str, context_length: int | None = None
    ) -> bool:
        instances = await self.get_loaded_instances()
        if len(instances) != 1:
            return False
        inst = instances[0]
        if not _instance_matches_model(inst, model_id):
            return False
        if context_length is not None:
            return inst.context_length == context_length
        return True

    async def _fetch_cli_items(self) -> list[dict[str, Any]] | None:
        if not is_local_lm_studio_url(self.base_url):
            return None
        try:
            rc, out, _ = await self._run_lms(["ls", "--json"], timeout=6.0)
            raw = json.loads(out) if rc == 0 and out.strip() else None
        except (OSError, TimeoutError, ValueError, RuntimeError):
            return None
        if not isinstance(raw, list):
            return None
        return [item for item in raw if isinstance(item, dict)]

    async def list_models(self) -> list[ModelInfo]:
        loaded = set(await self.get_loaded_models())
        total_mem_bytes = get_total_memory_bytes()

        items = await self._fetch_cli_items()
        if items is None:
            items = await self._fetch_rest_items()
        if items is None:
            items = await self._fetch_plain_items()
            loaded |= {str(item["modelKey"]) for item in items if item.get("isLoaded")}

        models: list[ModelInfo] = []
        for item in items:
            model = _model_from_item(item, loaded, total_mem_bytes)
            if model is None:
                continue
            models.append(model)
            if model.size_bytes > 0:
                known = {k: v for k, v in item.items() if k not in ("instances", "isLoaded")}
                self._known_items[model.id] = known

        models.sort(key=_model_sort_key)
        return models

    async def _unload_all_unlocked(self) -> None:
        rc, out, err = await self._run_lms(["unload", "--all"], timeout=60.0)
        if rc != 0:
            detail = (err or out).strip()
            if "no models" not in detail.lower():
                raise RuntimeError(f"Failed to unload models: {detail}")
        self._tracked_contexts.clear()

    async def unload_all(self) -> None:
        async with self._exclusive_model_op():
            await self._unload_all_unlocked()

    async def load_model_streaming(
        self,
        model_id: str,
        context_length: int = 32768,
        progress_cb: ProgressCallback | None = None,
    ) -> None:
        async def report(progress: float, detail: str) -> None:
            self.loading = {
                "model_id": model_id,
                "context_length": context_length,
                "progress": progress,
            }
            await _invoke_progress(progress_cb, progress, detail)

        async with self._exclusive_model_op():
            try:
                await self._load_unlocked(model_id, context_length, report)
            finally:
                self.loading = None
                self._load_process = None

    async def _load_unlocked(
        self, model_id: str, context_length: int, progress_cb: ProgressCallback
    ) -> None:
        instances = await self.get_loaded_instances()
        exact_match = (
            len(instances) == 1
            and _instance_matches_model(instances[0], model_id)
            and instances[0].context_length == context_length
        )
        if exact_match:
            await _invoke_progress(progress_cb, 1.0, f"{model_id} is ready")
            return

        if instances:
            await _invoke_progress(progress_cb, 0.02, "Unloading previous model...")
            # Do NOT swallow unload errors: abort instead of loading a second model.
            await self._unload_all_unlocked()

        lms_bin = self._require_local_cli()
        await _invoke_progress(progress_cb, 0.05, f"Loading {model_id}...")

        proc = await asyncio.create_subprocess_exec(
            lms_bin,
            "load",
            model_id,
            "--context-length",
            str(context_length),
            "-y",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self._load_cancelled = False
        self._load_process = proc

        collected_lines: list[str] = []
        last_progress = 0.05

        async def _consume(stream: asyncio.StreamReader | None) -> None:
            nonlocal last_progress
            if stream is None:
                return
            decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
            buf = ""
            while True:
                chunk = await stream.read(512)
                if not chunk:
                    break
                buf += decoder.decode(chunk)
                while "\r" in buf or "\n" in buf:
                    idx_r = buf.find("\r")
                    idx_n = buf.find("\n")
                    candidates = [i for i in (idx_r, idx_n) if i != -1]
                    split_at = min(candidates)
                    raw_line = buf[:split_at]
                    buf = buf[split_at + 1 :]
                    progress, clean = parse_load_progress_line(raw_line)
                    if clean:
                        collected_lines.append(clean)
                    if progress is not None:
                        last_progress = max(last_progress, progress)
                        await _invoke_progress(progress_cb, last_progress, clean)
            rem = buf + decoder.decode(b"", final=True)
            if rem.strip():
                progress, clean = parse_load_progress_line(rem)
                if clean:
                    collected_lines.append(clean)
                if progress is not None:
                    last_progress = max(last_progress, progress)
                    await _invoke_progress(progress_cb, last_progress, clean)

        try:
            await asyncio.wait_for(
                asyncio.gather(
                    _consume(proc.stdout),
                    _consume(proc.stderr),
                    proc.wait(),
                ),
                timeout=240.0,
            )
        except asyncio.TimeoutError:
            proc.kill()
            await proc.wait()
            raise TimeoutError(f"Loading model '{model_id}' timed out after 240s")
        except asyncio.CancelledError:
            proc.kill()
            await proc.wait()
            raise

        if self._load_cancelled:
            raise RuntimeError("Loading was stopped.")
        if (proc.returncode or 0) != 0:
            detail = " ".join(collected_lines[-5:]).strip()
            raise RuntimeError(f"Failed to load model '{model_id}': {detail}")

        self._tracked_contexts = {model_id: int(context_length)}
        await _invoke_progress(progress_cb, 1.0, f"Loaded {model_id}")

    async def load_model(self, model_id: str, context_length: int = 32768) -> None:
        await self.load_model_streaming(model_id, context_length=context_length)

    async def _patiently(self, work: Awaitable[T]) -> T:
        """Waits as long as the model needs, but not for a LM Studio that is gone."""
        task = asyncio.ensure_future(work)
        missed = 0
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=self.check_every)
                if done:
                    return task.result()
                missed = 0 if await self.is_online() else missed + 1
                if missed >= 3:
                    raise RuntimeError("LM Studio stopped answering.")
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    @asynccontextmanager
    async def _answer_to(
        self, client: httpx.AsyncClient, request: httpx.Request
    ) -> AsyncIterator[httpx.Response]:
        response = await self._patiently(client.send(request, stream=True))
        try:
            yield response
        finally:
            await response.aclose()

    async def _lines_of(self, response: httpx.Response) -> AsyncIterator[str]:
        lines = response.aiter_lines()
        while (line := await self._patiently(anext(lines, None))) is not None:
            yield line

    async def stream_chat_completion(
        self,
        *,
        model_id: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.7,
    ) -> AsyncIterator[StreamEvent]:
        body: dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        # No limit for reading: a long conversation can take many minutes before the first word.
        # `_patiently` makes sure meanwhile that LM Studio is still there.
        timeout = httpx.Timeout(connect=10.0, read=None, write=60.0, pool=10.0)
        tool_buffers: dict[int, dict[str, str]] = {}
        finish_reason: str | None = None
        saw_done = False

        def _process_payload(data_str: str) -> tuple[bool, list[StreamEvent]]:
            nonlocal finish_reason, saw_done
            if data_str == "[DONE]":
                saw_done = True
                return True, []

            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"Malformed SSE JSON record: {exc}") from exc

            if not isinstance(chunk, dict):
                raise RuntimeError("Malformed SSE JSON record: expected object")

            if "error" in chunk and chunk["error"] is not None:
                err_obj = chunk["error"]
                if isinstance(err_obj, dict):
                    err_msg = str(err_obj.get("message") or err_obj)
                else:
                    err_msg = str(err_obj)
                raise RuntimeError(f"LM Studio stream error: {err_msg}")

            emitted: list[StreamEvent] = []
            choices = chunk.get("choices") or []
            if not choices:
                return False, emitted
            choice = choices[0]
            if not isinstance(choice, dict):
                return False, emitted

            if choice.get("finish_reason") is not None:
                finish_reason = str(choice["finish_reason"])

            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                return False, emitted

            reasoning = delta.get("reasoning_content")
            if reasoning is None:
                reasoning = delta.get("reasoning")
            if isinstance(reasoning, str) and reasoning:
                emitted.append(StreamEvent(kind="reasoning_delta", text=reasoning))

            content = delta.get("content")
            if isinstance(content, str) and content:
                emitted.append(StreamEvent(kind="content_delta", text=content))

            raw_tool_calls = delta.get("tool_calls")
            if isinstance(raw_tool_calls, list):
                for tc_delta in raw_tool_calls:
                    if not isinstance(tc_delta, dict):
                        continue
                    raw_idx = tc_delta.get("index")
                    if raw_idx is None:
                        if not tool_buffers:
                            idx = 0
                        else:
                            idx = max(tool_buffers.keys())
                    else:
                        idx = int(raw_idx)

                    buf = tool_buffers.setdefault(
                        idx,
                        {"id": "", "name": "", "arguments": ""},
                    )
                    if tc_delta.get("id"):
                        new_id = str(tc_delta["id"])
                        if buf["id"] and buf["id"] != new_id:
                            raise RuntimeError(
                                f"Conflicting tool call IDs for index {idx}: {buf['id']} vs {new_id}"
                            )
                        buf["id"] = new_id
                    fn = tc_delta.get("function")
                    if isinstance(fn, dict):
                        if fn.get("name"):
                            buf["name"] += str(fn["name"])
                        if fn.get("arguments") is not None:
                            buf["arguments"] += str(fn["arguments"])
                    emitted.append(
                        StreamEvent(
                            kind="tool_draft", tool_name=buf["name"], text=buf["arguments"]
                        )
                    )

            return False, emitted

        async with self.inference_lease():
            async with httpx.AsyncClient(timeout=timeout) as client:
                async with self._answer_to(
                    client,
                    client.build_request(
                        "POST",
                        f"{self.base_url}/v1/chat/completions",
                        json=body,
                        headers={"Accept": "text/event-stream"},
                    ),
                ) as response:
                    if response.status_code >= 400:
                        err_text = (await response.aread()).decode(
                            "utf-8", errors="replace"
                        )
                        raise RuntimeError(
                            f"LM Studio returned HTTP {response.status_code}: {err_text[:500]}"
                        )

                    data_lines: list[str] = []
                    stop_stream = False
                    async for raw_line in self._lines_of(response):
                        if raw_line == "":
                            if data_lines:
                                records = _dispatch_sse_records(data_lines)
                                data_lines = []
                                for rec in records:
                                    is_done, events = _process_payload(rec)
                                    for ev in events:
                                        yield ev
                                    if is_done:
                                        stop_stream = True
                                        break
                            if stop_stream:
                                break
                            continue

                        if raw_line.startswith(":"):
                            continue
                        if raw_line.startswith("data:"):
                            payload_part = raw_line[len("data:") :]
                            if payload_part.startswith(" "):
                                payload_part = payload_part[1:]
                            data_lines.append(payload_part)

                    # Flush any trailing unterminated SSE record only to detect error/DONE,
                    # not to mask premature EOF without finish_reason.
                    if not stop_stream and data_lines:
                        records = _dispatch_sse_records(data_lines)
                        for rec in records:
                            is_done, events = _process_payload(rec)
                            for ev in events:
                                yield ev
                            if is_done:
                                break

        if not saw_done and finish_reason is None:
            raise RuntimeError(
                "LM Studio stream ended prematurely without completion marker or finish_reason."
            )

        assembled: list[AccumulatedToolCall] = []
        if tool_buffers:
            if finish_reason not in ("tool_calls", "stop"):
                raise RuntimeError(
                    f"Incomplete tool call stream (finish_reason={finish_reason!r}); refusing to dispatch partial tool calls."
                )
            seen_ids: set[str] = set()
            for idx in sorted(tool_buffers.keys()):
                buf = tool_buffers[idx]
                if not buf["name"].strip():
                    raise RuntimeError(
                        f"Incomplete tool call at index {idx}: missing function name."
                    )
                raw_args = buf["arguments"].strip() or "{}"
                try:
                    parsed_args = json.loads(raw_args)
                except json.JSONDecodeError as exc:
                    raise RuntimeError(
                        f"Malformed tool call JSON for '{buf['name']}': {exc}"
                    ) from exc
                if not isinstance(parsed_args, dict):
                    raise RuntimeError(
                        f"Tool call arguments for '{buf['name']}' must be a JSON object."
                    )
                tc_id = buf["id"] or f"call_{uuid.uuid4().hex[:12]}"
                if tc_id in seen_ids:
                    tc_id = f"{tc_id}_{uuid.uuid4().hex[:6]}"
                seen_ids.add(tc_id)
                assembled.append(
                    AccumulatedToolCall(
                        id=tc_id,
                        name=buf["name"].strip(),
                        arguments_json=json.dumps(parsed_args),
                    )
                )

        if assembled:
            yield StreamEvent(kind="tool_calls", tool_calls=assembled)

        yield StreamEvent(kind="done", finish_reason=finish_reason)
