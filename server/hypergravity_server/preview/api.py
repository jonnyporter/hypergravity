"""HTTP and WebSocket routes for Preview, browser RPC, simulators, sign-in, and proof."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import os
import re
import signal
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import Any
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.requests import HTTPConnection
from fastapi.responses import JSONResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from starlette.websockets import WebSocketDisconnected
from pydantic import BaseModel, Field, StrictBool, ValidationError

from .. import words
from ..clients import ROUTE_LOCAL_NETWORK, ROUTE_RELAY, ROUTE_TAILSCALE, is_this_mac, route_of
from ..git_api import Session
from ..models import ProofSummary
from ..project_config import load_actions
from ..rights import allow, token_matches
from ..work_projects import UNVERIFIED_STARTED_PREFIX, Program, matches_launch
from .browser_tools import (
    BrowserCommandHub,
    browser_commands,
    is_origin_allowed,
    is_project_origin,
    origin_of_url,
    strip_sensitive_headers,
)
from .proof import (
    MAX_PROOF_ARTIFACT_BYTES,
    ProofKind,
    apply_proof_capture,
    delete_session as delete_proof_session,
    proof_summary,
    read_artifact,
    save_artifact,
    validate_artifact_id,
)
from .proxy import (
    PORT_REFUSED,
    ProxyRefused,
    blocked_ports,
    ports_for_programs,
    project_ports,
    proxy_http,
    proxy_websocket,
)
from .sign_in import InvalidSignInError, SignInUpdate, normalize_origin
from .simulators import (
    SimulatorBootRequest,
    SimulatorError,
    SimulatorInfo,
    SimulatorInputError,
    SimulatorService,
    SimulatorTapRequest,
    _validate_udid,
)

MAC_APP_HEADER = "X-HG-Mac-App"
_NO_STORE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
}
_NO_STORE_PATH_RE = re.compile(
    r"^/api/(?:preview/sign-in|sessions/[^/]+/(?:browser/result|proof(?:/[^/]+)?))$"
)
_MAX_PROOF_BODY_BYTES = 28 * 1024 * 1024
_MAX_BROWSER_RESULT_BYTES = 2 * 1024 * 1024
_MAX_BROWSER_RESULT_DEPTH = 32
_MAX_STREAM_FRAME_BYTES = 5 * 1024 * 1024
_STREAM_CAPTURE_TIMEOUT_SECONDS = 10.0
_STREAM_INTERVAL_BY_ROUTE: dict[str, float] = {
    ROUTE_RELAY: 0.5,
    ROUTE_TAILSCALE: 1.0 / 3.0,
    ROUTE_LOCAL_NETWORK: 0.25,
}
_DEFAULT_STREAM_INTERVAL = 0.25
_DATA_URL_RE = re.compile(r"^data:([^;,]+);base64,(.*)$", re.DOTALL | re.IGNORECASE)
_KIND_DATA_URL_MIMES: dict[str, frozenset[str]] = {
    "before": frozenset({"image/jpeg", "image/jpg"}),
    "after": frozenset({"image/jpeg", "image/jpg"}),
    "recording": frozenset({"video/mp4"}),
}
_BOUNDARY_PARAM_RE = re.compile(r';\s*boundary=(?:"([^"]+)"|([^;\s]+))', re.IGNORECASE)
_DISPOSITION_NAME_RE = re.compile(r';\s*name="([^"]*)"', re.IGNORECASE)
_WHITESPACE_BYTES_RE = re.compile(r"[\r\n\t ]+")


class BrowserResultRequest(BaseModel):
    request_id: str = Field(min_length=1, max_length=128)
    ok: StrictBool
    payload: Any = None


class ProofUploadJSON(BaseModel):
    kind: ProofKind
    tree: str | None = Field(default=None, max_length=256)
    data_url: str | None = None
    bytes: str | None = None
    source: str | None = Field(default=None, max_length=120)
    size: str | None = Field(default=None, max_length=40)
    had_sign_in: StrictBool = False


def _command_hub(connection: HTTPConnection) -> BrowserCommandHub:
    keeper = getattr(connection.app.state, "work", None)
    hub = getattr(keeper, "browser_commands", None)
    return hub if isinstance(hub, BrowserCommandHub) else browser_commands


def _simulators_of(connection: HTTPConnection) -> SimulatorService:
    service = getattr(connection.app.state, "simulators", None)
    if service is None:
        service = SimulatorService()
        connection.app.state.simulators = service
    return service


def _blocked_ports(connection: HTTPConnection) -> frozenset[int]:
    state = connection.app.state
    cfg = getattr(state, "config", None)
    lm = getattr(state, "lmstudio", None)
    helper_port = getattr(cfg, "port", None)
    lm_url = getattr(lm, "base_url", None) or getattr(cfg, "lm_studio_url", None)
    extra: list[int] = []
    ext_mcp = getattr(getattr(state, "work", None), "external_mcp", None)
    if ext_mcp is not None:
        status_fn = getattr(ext_mcp, "status", None)
        if callable(status_fn):
            with suppress(Exception):
                status = status_fn()
                if isinstance(status, dict):
                    ext_port = status.get("port")
                    if isinstance(ext_port, int) and not isinstance(ext_port, bool):
                        extra.append(ext_port)
        else:
            ext_port = getattr(ext_mcp, "port", None)
            if isinstance(ext_port, int) and not isinstance(ext_port, bool):
                extra.append(ext_port)
    return blocked_ports(helper_port=helper_port, lm_studio_url=lm_url, extra_blocked=extra)


def _is_remote(connection: HTTPConnection) -> bool:
    return "phone" in connection.scope or not is_this_mac(
        connection.client.host if connection.client else None
    )


def _parse_port(raw: str) -> int | None:
    if not raw or not raw.isascii() or not raw.isdigit():
        return None
    port = int(raw)
    return port if 1 <= port <= 65535 else None


class _PreviewHeaders:
    """Leave other streams intact. Rebuilding a response can mark a short read complete."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _NO_STORE_PATH_RE.fullmatch(scope["path"]):
            return await self.app(scope, receive, send)

        async def secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(_NO_STORE_HEADERS)
            await send(message)

        await self.app(scope, receive, secured)


def _apply_no_store(response: Response) -> None:
    for name, value in _NO_STORE_HEADERS.items():
        response.headers[name] = value


def _scrub_browser_payload(
    scrub: Callable[[str], str],
    scrub_image: Callable[[str], str],
    value: Any,
    *,
    key: str = "",
) -> Any:
    if isinstance(value, str):
        return scrub_image(value) if key == "image_data_url" else scrub(value)
    if isinstance(value, dict):
        return {
            (scrub(k) if isinstance(k, str) else k): _scrub_browser_payload(
                scrub, scrub_image, v, key=k if isinstance(k, str) else ""
            )
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_scrub_browser_payload(scrub, scrub_image, item) for item in value]
    if isinstance(value, tuple):
        return [_scrub_browser_payload(scrub, scrub_image, item) for item in value]
    return value


def _simulators_with_records(sims: list[SimulatorInfo], work: Any) -> list[SimulatorInfo]:
    record_owners = {
        rec.simulator_udid: sid
        for sid, rec in work.records.items()
        if rec.simulator_udid
    }
    out: list[SimulatorInfo] = []
    for sim in sims:
        owner = sim.in_use_by_session or record_owners.get(sim.udid)
        if owner and owner != sim.in_use_by_session:
            sim = sim.model_copy(update={"in_use_by_session": owner, "is_free": False})
        out.append(sim)
    return out


def _exceeds_depth(value: Any, max_depth: int) -> bool:
    stack: list[tuple[Any, int]] = [(value, 0)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            return True
        if isinstance(current, dict):
            for k, v in current.items():
                if isinstance(k, (dict, list, tuple)):
                    stack.append((k, depth + 1))
                if isinstance(v, (dict, list, tuple)):
                    stack.append((v, depth + 1))
        elif isinstance(current, (list, tuple)):
            for item in current:
                if isinstance(item, (dict, list, tuple)):
                    stack.append((item, depth + 1))
    return False


async def _read_limited_body(
    request: Request,
    limit: int,
    *,
    too_large_detail: str = "Proof file exceeds 20 MB.",  # words: draft
) -> bytes:
    raw_length = request.headers.get("content-length")
    if raw_length is not None:
        stripped = raw_length.strip()
        if stripped.isdigit() and int(stripped) > limit:
            raise HTTPException(
                status_code=413,
                detail=too_large_detail,
                headers=_NO_STORE_HEADERS,
            )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=413,
                detail=too_large_detail,
                headers=_NO_STORE_HEADERS,
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _decode_base64_strict(encoded: str) -> bytes:
    compact = _WHITESPACE_BYTES_RE.sub("", encoded)
    if not compact:
        raise HTTPException(
            status_code=400,
            detail="Proof file is empty.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    try:
        return base64.b64decode(compact, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(
            status_code=400,
            detail="Proof file isn’t valid base64.",  # words: draft
            headers=_NO_STORE_HEADERS,
        ) from exc


def _decode_data_url(kind: ProofKind, data_url: str) -> bytes:
    match = _DATA_URL_RE.fullmatch(data_url.strip())
    if match is None:
        raise HTTPException(
            status_code=400,
            detail="Proof data_url must be a base64 data URL.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    mime = match.group(1).strip().lower()
    if mime not in _KIND_DATA_URL_MIMES[kind]:
        raise HTTPException(
            status_code=400,
            detail="Proof data_url doesn’t match the proof kind.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    return _decode_base64_strict(match.group(2))


def _parse_bool_field(raw: str, default: bool = False) -> bool:
    value = raw.strip().lower()
    if not value:
        return default
    if value in ("true", "1"):
        return True
    if value in ("false", "0"):
        return False
    raise HTTPException(
        status_code=400,
        detail="Invalid had_sign_in value.",  # words: draft
        headers=_NO_STORE_HEADERS,
    )


def _parse_multipart_form(content_type: str, raw_body: bytes) -> dict[str, bytes]:
    """Parse raw `multipart/form-data` without altering binary bytes."""
    match = _BOUNDARY_PARAM_RE.search(content_type)
    if match is None:
        raise HTTPException(
            status_code=400,
            detail="Multipart upload is missing a boundary.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    boundary = match.group(1) if match.group(1) is not None else match.group(2)
    if not boundary or len(boundary) > 70 or "\r" in boundary or "\n" in boundary:
        raise HTTPException(
            status_code=400,
            detail="Invalid multipart boundary.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    delimiter = b"--" + boundary.encode("latin-1")
    sections = raw_body.split(delimiter)
    if len(sections) < 3:
        raise HTTPException(
            status_code=400,
            detail="Invalid multipart upload.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    fields: dict[str, bytes] = {}
    saw_closing = False
    for section in sections[1:]:
        if section.startswith(b"--"):
            saw_closing = True
            break
        if section.startswith(b"\r\n"):
            section = section[2:]
        else:
            raise HTTPException(
                status_code=400,
                detail="Invalid multipart part.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        header_blob, sep, body = section.partition(b"\r\n\r\n")
        if not sep:
            raise HTTPException(
                status_code=400,
                detail="Invalid multipart headers.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        if body.endswith(b"\r\n"):
            body = body[:-2]
        headers: dict[str, str] = {}
        for line in header_blob.decode("latin-1").split("\r\n"):
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            headers[name.strip().lower()] = value.strip()
        disposition = headers.get("content-disposition", "")
        if not disposition.lower().startswith("form-data"):
            continue
        name_match = _DISPOSITION_NAME_RE.search(disposition)
        if name_match is None:
            continue
        field_name = name_match.group(1)
        encoding = headers.get("content-transfer-encoding", "").lower()
        if encoding == "base64":
            try:
                encoded_text = body.decode("ascii", errors="strict")
            except UnicodeDecodeError as exc:
                raise HTTPException(
                    status_code=400,
                    detail="Proof file isn’t valid base64.",  # words: draft
                    headers=_NO_STORE_HEADERS,
                ) from exc
            body = _decode_base64_strict(encoded_text)
        fields[field_name] = body
    if not saw_closing:
        raise HTTPException(
            status_code=400,
            detail="Invalid multipart upload.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    return fields


def _decode_utf8_field(fields: dict[str, bytes], name: str, max_len: int | None = None) -> str | None:
    raw = fields.get(name)
    if raw is None:
        return None
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid UTF-8 in {name}.",  # words: draft
            headers=_NO_STORE_HEADERS,
        ) from exc
    if max_len is not None and len(value) > max_len:
        raise HTTPException(
            status_code=400,
            detail=f"Field {name} is too long.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    return value


async def _parse_proof_upload(
    request: Request,
) -> tuple[ProofKind, bytes, str | None, str | None, str | None, bool]:
    content_type = request.headers.get("content-type", "")
    media_type = content_type.split(";", 1)[0].strip().lower()
    raw_body = await _read_limited_body(request, _MAX_PROOF_BODY_BYTES)

    if media_type == "multipart/form-data":
        fields = _parse_multipart_form(content_type, raw_body)
        raw_kind = (_decode_utf8_field(fields, "kind", 32) or "").strip()
        if raw_kind not in ("before", "after", "recording"):
            raise HTTPException(
                status_code=400,
                detail="Proof kind must be before, after, or recording.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        kind: ProofKind = raw_kind  # type: ignore[assignment]
        tree = _decode_utf8_field(fields, "tree", 256) or None
        source = _decode_utf8_field(fields, "source", 120) or None
        size = _decode_utf8_field(fields, "size", 40) or None
        had_sign_in = _parse_bool_field(_decode_utf8_field(fields, "had_sign_in", 16) or "")
        data_url = _decode_utf8_field(fields, "data_url")
        has_url = data_url is not None and bool(data_url.strip())
        raw_file = fields.get("bytes")
        if raw_file is None:
            raw_file = fields.get("file")
        if raw_file is not None and has_url:
            raise HTTPException(
                status_code=400,
                detail="Send either proof bytes or data_url, not both.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        if has_url:
            assert data_url is not None
            data = _decode_data_url(kind, data_url)
        elif raw_file is not None:
            data = raw_file
        else:
            raise HTTPException(
                status_code=400,
                detail="Proof upload is missing image or recording bytes.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
    elif media_type in ("", "application/json"):
        try:
            parsed = json.loads(raw_body)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON proof upload.",  # words: draft
                headers=_NO_STORE_HEADERS,
            ) from exc
        if not isinstance(parsed, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON proof upload.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        try:
            body = ProofUploadJSON.model_validate(parsed)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(),
                headers=_NO_STORE_HEADERS,
            ) from exc
        has_url = body.data_url is not None and bool(body.data_url.strip())
        has_bytes = body.bytes is not None and bool(body.bytes.strip())
        if has_url == has_bytes:
            raise HTTPException(
                status_code=400,
                detail="Send either proof bytes or data_url, not both.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        kind = body.kind
        tree = body.tree or None
        source = body.source
        size = body.size
        had_sign_in = body.had_sign_in
        data = (
            _decode_data_url(kind, body.data_url)  # type: ignore[arg-type]
            if has_url
            else _decode_base64_strict(body.bytes)  # type: ignore[arg-type]
        )
    else:
        raise HTTPException(
            status_code=415,
            detail="Send proof as JSON or multipart/form-data.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )

    if not data:
        raise HTTPException(
            status_code=400,
            detail="Proof file is empty.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    if len(data) > MAX_PROOF_ARTIFACT_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Proof file exceeds 20 MB.",  # words: draft
            headers=_NO_STORE_HEADERS,
        )
    return kind, data, tree, source, size, had_sign_in


def _stream_interval(websocket: WebSocket) -> float:
    if "phone" not in websocket.scope:
        return _DEFAULT_STREAM_INTERVAL
    route = route_of(websocket.client.host if websocket.client else None)
    return _STREAM_INTERVAL_BY_ROUTE.get(route or "", _DEFAULT_STREAM_INTERVAL)


def _is_udid_taken_by_other(
    keeper: Any, sim_service: SimulatorService, udid: str, session_id: str
) -> bool:
    for sid, rec in keeper.records.items():
        if rec.simulator_udid == udid and sid != session_id:
            return True
    owner = sim_service._owners().get(udid)
    return owner is not None and owner != session_id


async def _capture_simulator_jpeg(sim_service: SimulatorService, udid: str) -> bytes | None:
    screenshot_fn = getattr(sim_service, "screenshot", None)
    if callable(screenshot_fn):
        result = await screenshot_fn(udid)
        return result if isinstance(result, bytes) and result.startswith(b"\xff\xd8\xff") else None
    try:
        clean_udid = _validate_udid(udid)
    except SimulatorInputError:
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "xcrun",
            "simctl",
            "io",
            clean_udid,
            "screenshot",
            "--type=jpeg",
            "-",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(
            proc.communicate(), timeout=_STREAM_CAPTURE_TIMEOUT_SECONDS
        )
    except TimeoutError:
        with suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        with suppress(BaseException):
            await proc.wait()
        return None
    except BaseException:
        with suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
        with suppress(BaseException):
            await proc.wait()
        raise
    if proc.returncode != 0 or not out or len(out) > _MAX_STREAM_FRAME_BYTES:
        return None
    return out if out.startswith(b"\xff\xd8\xff") else None


async def _action_preview(
    request: Request, project: str, session_id: str, programs: list[Program], ports: list[int]
) -> str | None:
    if not ports:
        return None
    rows = await request.app.state.db.list_running_actions(project)
    if not rows:
        return None
    config = await asyncio.to_thread(load_actions, project)
    actions = {item.id: item for item in config.actions if item.auto_open_preview}
    live = {program.pid: program for program in programs}
    for row in reversed(rows):
        action = actions.get(row.action_id)
        if not action or row.session_id not in (None, session_id):
            continue
        # Never navigate to a new URL from an edited project file.
        if not row.preview_url or row.preview_url != action.preview_url or row.command != action.command:
            continue
        program = live.get(row.pid)
        if not program or program.session not in (None, session_id) or program.project != project:
            continue
        if row.started_at.startswith(UNVERIFIED_STARTED_PREFIX):
            if not matches_launch(program, row.folder, row.started_at):
                continue
        elif program.started_at != row.started_at:
            continue
        if is_project_origin(row.preview_url, set(ports).intersection(program.ports)):
            return row.preview_url
    return None


def register_preview_routes(
    app: FastAPI,
    require_auth: Callable[..., Any],
    require_this_mac: Callable[..., Any],
    socket_is_allowed: Callable[[WebSocket], Awaitable[bool]],
) -> None:
    async def require_mac_app(request: Request) -> None:
        await require_this_mac(request)
        expected = getattr(request.app.state, "mac_app_secret", None)
        values = request.headers.getlist(MAC_APP_HEADER)
        if (
            not isinstance(expected, str)
            or not expected.strip()
            or len(values) != 1
            or not token_matches(values[0], expected)
        ):
            raise HTTPException(
                status_code=403,
                detail=words.MAC_ONLY,
                headers=_NO_STORE_HEADERS,
            )

    look_guards = [Depends(require_auth), allow("look")]
    all_guards = [Depends(require_auth), allow("all")]
    mac_app_guards = [
        Depends(require_auth),
        Depends(require_this_mac),
        Depends(require_mac_app),
        allow("mac_only"),
    ]

    app.add_middleware(_PreviewHeaders)

    @app.get("/api/sessions/{session_id}/preview", dependencies=look_guards)
    async def get_preview(session: Session, request: Request) -> dict[str, Any]:
        keeper = request.app.state.work
        project = keeper.project_of(session)
        try:
            programs = await keeper.projects.running([project])
            ports = ports_for_programs(
                programs,
                project,
                session_id=session.id,
                blocked=_blocked_ports(request),
            )
        except ProxyRefused:
            programs = []
            ports = []
        keeper.live(session.id).project_ports = list(ports)
        record = keeper.record_of(session.id)
        allowed = list(record.allowed_origins) if record is not None else []
        port: int | None = ports[0] if ports else None
        url: str | None = f"http://127.0.0.1:{port}" if port is not None else None
        saved_url = record.preview_url if record is not None else None
        if not saved_url:
            saved_url = await _action_preview(request, project, session.id, programs, ports)
        if saved_url:
            saved_origin = origin_of_url(saved_url)
            if saved_origin and is_origin_allowed(
                saved_origin, project_ports=ports, allowed_origins=allowed
            ):
                url = saved_url
                if is_project_origin(saved_origin, ports):
                    parsed = urlparse(saved_origin)
                    port = parsed.port if parsed.port is not None else 80
        return {
            "port": port,
            "url": url,
            "project_ports": ports,
            "allowed_origins": allowed,
            "simulator_udid": record.simulator_udid if record is not None else None,
            "has_mac_view": _command_hub(request).has_mac_view(session.id),
        }

    @app.post("/api/sessions/{session_id}/browser/result", dependencies=mac_app_guards)
    async def post_browser_result(
        session: Session,
        request: Request,
        response: Response,
    ) -> dict[str, bool]:
        _apply_no_store(response)
        raw_body = await _read_limited_body(
            request,
            _MAX_BROWSER_RESULT_BYTES,
            too_large_detail="Browser result exceeds 2 MB.",  # words: draft
        )
        try:
            parsed = json.loads(raw_body)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON browser result.",  # words: draft
                headers=_NO_STORE_HEADERS,
            ) from exc
        if not isinstance(parsed, dict):
            raise HTTPException(
                status_code=400,
                detail="Invalid JSON browser result.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        try:
            body = BrowserResultRequest.model_validate(parsed)
        except ValidationError as exc:
            raise HTTPException(
                status_code=422,
                detail=exc.errors(),
                headers=_NO_STORE_HEADERS,
            ) from exc
        if _exceeds_depth(body.payload, _MAX_BROWSER_RESULT_DEPTH):
            raise HTTPException(
                status_code=400,
                detail="Browser result is nested too deeply.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        hub = _command_hub(request)
        if not hub.has_pending(session.id, body.request_id):
            raise HTTPException(
                status_code=404,
                detail="Browser request not found.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        agent = request.app.state.agent
        keeper = request.app.state.work
        db = request.app.state.db
        record = keeper.record_of(session.id)
        candidates = (session.workspace_path, session.copy_of, record.project if record else None)
        folders = tuple(
            dict.fromkeys(folder for folder in candidates if folder and os.path.isdir(folder))
        )
        if not agent.nets.knows(session.id) and folders:
            try:
                await agent.nets.begin(session.id, *folders)
            except Exception as exc:
                if await db.get_session(session.id) is None:
                    agent.nets.forget(session.id)
                    raise HTTPException(
                        status_code=404,
                        detail="Session not found",
                        headers=_NO_STORE_HEADERS,
                    ) from exc
                raise HTTPException(
                    status_code=503,
                    detail="Couldn’t check preview result for secrets.",  # words: draft
                    headers=_NO_STORE_HEADERS,
                ) from exc
            if await db.get_session(session.id) is None:
                agent.nets.forget(session.id)
                raise HTTPException(
                    status_code=404,
                    detail="Session not found",
                    headers=_NO_STORE_HEADERS,
                )
        if not hub.has_pending(session.id, body.request_id):
            raise HTTPException(
                status_code=404,
                detail="Browser request not found.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        try:
            cleaned = strip_sensitive_headers(body.payload)
            scrubbed = _scrub_browser_payload(
                lambda text: str(agent.nets.out_of(session.id, text)),
                lambda url: str(agent.nets.out_of_image_data_url(session.id, url)),
                cleaned,
            )
        except RecursionError as exc:
            raise HTTPException(
                status_code=400,
                detail="Browser result is nested too deeply.",  # words: draft
                headers=_NO_STORE_HEADERS,
            ) from exc
        if not hub.resolve(session.id, body.request_id, ok=body.ok, payload=scrubbed):
            raise HTTPException(
                status_code=404,
                detail="Browser request not found.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        return {"ok": True}

    async def _handle_proxy_http(
        session: Session,
        port: str,
        path: str,
        request: Request,
    ) -> Response:
        port_num = _parse_port(port)
        if port_num is None:
            return JSONResponse(status_code=403, content={"detail": PORT_REFUSED})
        keeper = request.app.state.work
        return await proxy_http(
            request,
            port_num,
            path,
            projects=keeper.projects,
            project=keeper.project_of(session),
            session_id=session.id,
            blocked=_blocked_ports(request),
            client=getattr(request.app.state, "preview_proxy_client", None),
        )

    @app.api_route(
        "/api/sessions/{session_id}/preview/proxy/{port}/{path:path}",
        methods=["GET", "HEAD", "OPTIONS"],
        dependencies=look_guards,
    )
    async def proxy_preview_read(
        session: Session, port: str, path: str, request: Request
    ) -> Response:
        return await _handle_proxy_http(session, port, path, request)

    @app.api_route(
        "/api/sessions/{session_id}/preview/proxy/{port}/{path:path}",
        methods=["POST", "PUT", "PATCH", "DELETE"],
        dependencies=all_guards,
    )
    async def proxy_preview_write(
        session: Session, port: str, path: str, request: Request
    ) -> Response:
        return await _handle_proxy_http(session, port, path, request)

    @app.websocket(
        "/ws/sessions/{session_id}/preview/proxy/{port}/{path:path}",
        dependencies=[allow("all")],
    )
    async def proxy_preview_websocket(
        websocket: WebSocket, session_id: str, port: str, path: str
    ) -> None:
        if not await socket_is_allowed(websocket):
            return
        session = await websocket.app.state.db.get_session(session_id)
        if session is None:
            await websocket.close(code=4404)
            return
        port_num = _parse_port(port)
        if port_num is None:
            await websocket.close(code=4403, reason=PORT_REFUSED)
            return
        keeper = websocket.app.state.work
        await proxy_websocket(
            websocket,
            port_num,
            path,
            projects=keeper.projects,
            project=keeper.project_of(session),
            session_id=session.id,
            blocked=_blocked_ports(websocket),
        )

    @app.websocket("/ws/sessions/{session_id}/preview/stream", dependencies=[allow("look")])
    async def stream_preview_simulator(websocket: WebSocket, session_id: str) -> None:
        if not await socket_is_allowed(websocket):
            return
        session = await websocket.app.state.db.get_session(session_id)
        if session is None:
            await websocket.close(code=4404)
            return
        keeper = websocket.app.state.work
        sim_service = _simulators_of(websocket)
        record = keeper.record_of(session_id)
        requested_udid = websocket.query_params.get("udid")
        udid: str | None = record.simulator_udid if record is not None else None
        if requested_udid is not None:
            try:
                udid = _validate_udid(requested_udid)
            except SimulatorInputError:
                await websocket.close(code=4403, reason=words.NO_SIMULATOR)
                return
            if _is_udid_taken_by_other(keeper, sim_service, udid, session_id):
                await websocket.close(code=4403, reason=words.NO_SIMULATOR)
                return

        await websocket.accept()
        db = websocket.app.state.db
        send_lock = asyncio.Lock()
        interval = _stream_interval(websocket)
        paused = False
        wake = asyncio.Event()
        wake.set()
        done = asyncio.Event()

        async def _send_json(payload: dict[str, Any]) -> None:
            async with send_lock:
                await websocket.send_json(payload)

        async def _send_bytes(data: bytes) -> None:
            async with send_lock:
                await websocket.send_bytes(data)

        async def _close_gone() -> None:
            async with send_lock:
                with suppress(Exception):
                    await websocket.close(code=4404)

        async def _session_alive() -> bool:
            return not keeper.is_paused(session_id) and (await db.get_session(session_id)) is not None

        async def _reader() -> None:
            nonlocal paused, udid
            try:
                while True:
                    payload = await websocket.receive_json()
                    if not isinstance(payload, dict):
                        continue
                    msg_type = payload.get("type")
                    if msg_type == "ping":
                        await _send_json({"type": "pong"})
                    elif msg_type == "pause":
                        paused = True
                        wake.clear()
                    elif msg_type == "resume":
                        raw_next = payload.get("udid")
                        if isinstance(raw_next, str) and raw_next.strip():
                            try:
                                candidate = _validate_udid(raw_next)
                            except SimulatorInputError:
                                await _send_json(
                                    {"type": "error", "message": words.NO_SIMULATOR}
                                )
                                continue
                            if _is_udid_taken_by_other(keeper, sim_service, candidate, session_id):
                                await _send_json(
                                    {"type": "error", "message": words.NO_SIMULATOR}
                                )
                                continue
                            udid = candidate
                        paused = False
                        wake.set()
            except (WebSocketDisconnect, WebSocketDisconnected, asyncio.CancelledError):
                pass
            except Exception:
                pass
            finally:
                done.set()
                wake.set()

        reader_task = asyncio.create_task(_reader(), name=f"hg-sim-stream-{session_id}")
        sent_missing = False
        try:
            while not done.is_set():
                if not await _session_alive():
                    await _close_gone()
                    done.set()
                    break
                if paused:
                    try:
                        await asyncio.wait_for(wake.wait(), timeout=interval)
                    except TimeoutError:
                        continue
                    sent_missing = False
                    continue
                if not udid:
                    if not sent_missing:
                        await _send_json(
                            {"type": "status", "state": "idle", "message": words.NO_SIMULATOR}
                        )
                        sent_missing = True
                    paused = True
                    wake.clear()
                    continue
                frame = await _capture_simulator_jpeg(sim_service, udid)
                if done.is_set() or paused:
                    continue
                if not await _session_alive():
                    await _close_gone()
                    done.set()
                    break
                if frame is None:
                    await _send_json({"type": "error", "message": words.NO_SIMULATOR})
                    paused = True
                    wake.clear()
                    continue
                sent_missing = False
                await _send_bytes(frame)
                try:
                    await asyncio.wait_for(done.wait(), timeout=interval)
                except TimeoutError:
                    continue
        except (WebSocketDisconnect, ConnectionError, asyncio.CancelledError):
            pass
        finally:
            done.set()
            reader_task.cancel()
            with suppress(asyncio.CancelledError):
                await reader_task

    @app.get("/api/simulators", dependencies=look_guards)
    async def list_simulators(request: Request) -> dict[str, list[dict[str, Any]]]:
        service = _simulators_of(request)
        try:
            sims = await service.list_simulators()
        except SimulatorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        merged = _simulators_with_records(sims, request.app.state.work)
        return {"simulators": [sim.model_dump() for sim in merged]}

    @app.post("/api/simulators/boot", dependencies=all_guards)
    async def boot_simulator(body: SimulatorBootRequest, request: Request) -> dict[str, Any]:
        service = _simulators_of(request)
        try:
            result = await service.boot(body.udid, confirm_second=body.confirm_second)
        except SimulatorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return result.model_dump()

    @app.post("/api/simulators/{udid}/tap", dependencies=all_guards)
    async def tap_simulator(
        udid: str, body: SimulatorTapRequest, request: Request
    ) -> dict[str, bool]:
        service = _simulators_of(request)
        try:
            await service.tap(udid, body.x, body.y, text=body.text)
        except SimulatorError as exc:
            raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        return {"ok": True}

    @app.post("/api/preview/sign-in", dependencies=mac_app_guards)
    async def update_sign_in(
        body: SignInUpdate, request: Request, response: Response
    ) -> dict[str, Any]:
        _apply_no_store(response)
        keeper = request.app.state.work
        db = request.app.state.db
        cleaned_project = body.project.strip()
        if not cleaned_project or not os.path.isabs(cleaned_project) or any(
            ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned_project
        ):
            raise HTTPException(
                status_code=400,
                detail="Project path must be absolute.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        resolved_project = os.path.realpath(cleaned_project)
        ports: list[int] | None = None
        if body.session_id is not None:
            session = await db.get_session(body.session_id)
            if session is None:
                raise HTTPException(
                    status_code=404,
                    detail="Session not found",
                    headers=_NO_STORE_HEADERS,
                )
            if resolved_project != os.path.realpath(keeper.project_of(session)):
                raise HTTPException(
                    status_code=403,
                    detail="Session doesn’t belong to this project.",  # words: draft
                    headers=_NO_STORE_HEADERS,
                )
            if body.active:
                try:
                    ports = await project_ports(
                        keeper.projects,
                        keeper.project_of(session),
                        session_id=session.id,
                        blocked=_blocked_ports(request),
                    )
                except ProxyRefused:
                    ports = []
        elif body.active:
            try:
                ports = await project_ports(
                    keeper.projects,
                    resolved_project,
                    include_all_sessions=True,
                    blocked=_blocked_ports(request),
                )
            except ProxyRefused:
                ports = []
        try:
            origins = await keeper.sign_ins.update(body, project_ports=ports)
            norm_origin = normalize_origin(body.origin, project_ports=ports if body.active else None)
        except InvalidSignInError as exc:
            raise HTTPException(
                status_code=400,
                detail=str(exc),
                headers=_NO_STORE_HEADERS,
            ) from exc
        return {
            "project": resolved_project,
            "origin": norm_origin,
            "origins": origins,
            "active": body.active,
        }

    @app.get("/api/sessions/{session_id}/proof", dependencies=look_guards)
    async def get_proof(
        session: Session, request: Request, response: Response
    ) -> ProofSummary:
        _apply_no_store(response)
        summary = await request.app.state.work.checker.proof_for(session)
        return summary or ProofSummary()

    @app.post("/api/sessions/{session_id}/proof", dependencies=mac_app_guards)
    async def post_proof(
        session: Session, request: Request, response: Response
    ) -> ProofSummary:
        _apply_no_store(response)
        kind, data, tree, source, size, had_sign_in = await _parse_proof_upload(request)
        keeper = request.app.state.work
        db = request.app.state.db
        record = keeper.record_of(session.id)
        if record is None:
            await keeper.created(session)
            record = keeper.record_of(session.id)
        if record is None or keeper.is_paused(session.id):
            raise HTTPException(
                status_code=404,
                detail="Session not found",
                headers=_NO_STORE_HEADERS,
            )
        # The changes page has no Git tree for an ordinary folder.
        if tree is None and source in ("preview", "simulator"):
            tree = await keeper.checker.current_tree_for_proof(session, record)
        pinned: list[str] = []
        if record.proof is not None:
            if kind != "before" and record.proof.before_id:
                pinned.append(record.proof.before_id)
            if kind != "after" and record.proof.after_id:
                pinned.append(record.proof.after_id)
            if kind != "recording" and record.proof.recording_id:
                pinned.append(record.proof.recording_id)
        try:
            saved = await asyncio.to_thread(
                save_artifact,
                session.id,
                kind,
                data,
                pinned_ids=pinned,
            )
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=str(exc),
                headers=_NO_STORE_HEADERS,
            ) from exc

        try:
            server_sign_in = await keeper.sign_ins.has_active(keeper.project_of(session))
        except Exception:
            server_sign_in = True
        effective_had_sign_in = bool(had_sign_in or server_sign_in)

        if await db.get_session(session.id) is None:
            with suppress(ValueError, OSError):
                await asyncio.to_thread(delete_proof_session, session.id)
            raise HTTPException(
                status_code=404,
                detail="Session not found",
                headers=_NO_STORE_HEADERS,
            )
        if keeper.is_paused(session.id):
            await asyncio.to_thread(saved.path.unlink, missing_ok=True)
            raise HTTPException(
                status_code=404,
                detail="Session not found",
                headers=_NO_STORE_HEADERS,
            )
        current_record = keeper.record_of(session.id)
        if current_record is None:
            await asyncio.to_thread(saved.path.unlink, missing_ok=True)
            if await db.get_session(session.id) is None:
                with suppress(ValueError, OSError):
                    await asyncio.to_thread(delete_proof_session, session.id)
            raise HTTPException(
                status_code=404,
                detail="Session not found",
                headers=_NO_STORE_HEADERS,
            )
        updated = apply_proof_capture(
            current_record.proof,
            kind=kind,
            artifact_id=saved.artifact_id,
            tree=tree,
            source=source,
            size=size,
            had_sign_in=effective_had_sign_in,
        )
        current_record.proof = updated
        await keeper.save(session.id)
        keeper.tell(session.id)
        if kind == "before" or tree is None:
            return await keeper.checker.proof_for(session) or ProofSummary()
        summary = proof_summary(session.id, updated, current_tree=tree)
        return summary or ProofSummary()

    @app.get(
        "/api/sessions/{session_id}/proof/{artifact_id}",
        dependencies=look_guards,
    )
    async def get_proof_artifact(
        session: Session,
        artifact_id: str,
        request: Request,
    ) -> Response:
        try:
            safe_artifact = validate_artifact_id(artifact_id)
        except ValueError as exc:
            raise HTTPException(
                status_code=400,
                detail=str(exc),
                headers=_NO_STORE_HEADERS,
            ) from exc
        record = request.app.state.work.record_of(session.id)
        proof = record.proof if record is not None else None
        if proof is None or safe_artifact not in (
            proof.before_id,
            proof.after_id,
            proof.recording_id,
        ):
            raise HTTPException(
                status_code=404,
                detail="Proof file not found.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        if _is_remote(request) and proof.had_sign_in:
            raise HTTPException(
                status_code=403,
                detail=words.PROOF_MAC_ONLY,
                headers=_NO_STORE_HEADERS,
            )
        found = await asyncio.to_thread(read_artifact, session.id, safe_artifact)
        if found is None:
            raise HTTPException(
                status_code=404,
                detail="Proof file not found.",  # words: draft
                headers=_NO_STORE_HEADERS,
            )
        data, media_type = found
        return Response(content=data, media_type=media_type, headers=_NO_STORE_HEADERS)
