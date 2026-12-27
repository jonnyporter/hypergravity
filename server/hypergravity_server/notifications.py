"""Push notification delivery, presence suppression, deduplication, coalescing, and rate caps.

Plaintext work details are scrubbed against `.env` values and secret patterns before
they leave this module, then sealed end to end with PushBox v1 for each paired phone.
Direct `liveactivity` updates carry counts and phase only.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Protocol

import httpx
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
from pydantic import BaseModel, Field

from . import i18n, words
from .config import ServerConfig, decode_key
from .db import Database, utc_now
from .devices import Devices
from .files.hiding import Values, without_secrets
from .files.net import combine_values, get_global_values
from .glance import (
    MAX_PUSH_LIMITS,
    WidgetScrubber,
    build_top_dict,
    collect_limits,
    is_later_active,
    scrub_text,
)
from .models import SessionSummary, Work
from .night_store import _scrub_text_with, load_project_values
from .push_crypto import collapse_id, seal_box
from .relay import HEALTH_PROBE_TIMEOUT, resolve_push_url
from .work_details import line_of, project_name

if TYPE_CHECKING:
    from .agent import AgentRunner
    from .work_keeper import WorkKeeper

logger = logging.getLogger("hypergravity.notifications")

PRESENCE_TTL_SECONDS = 60
COALESCE_SECONDS = 2.0
SESSION_CAP_SECONDS = 15.0
DEVICE_MIN_WINDOW = 60.0
DEVICE_HOUR_WINDOW = 3600.0
DEVICE_PER_MIN = 6
DEVICE_PER_HOUR = 30
LIVE_CAP_SECONDS = 15.0
CLEAR_COALESCE_SECONDS = 1.0
CLEAR_CAP_SECONDS = 5.0
EVENT_RETENTION_DAYS = 7
_PRUNE_INTERVAL_SECONDS = 3600.0
_MAX_PENDING_DISMISS = 100
_MAX_APNS_PAYLOAD_BYTES = 4096
# Leave small headroom below APNs's 4,096-byte cap so packed payloads stay accepted.
_APNS_PAYLOAD_BUDGET = _MAX_APNS_PAYLOAD_BYTES - 128
_PUSH_BOX_OVERHEAD_BYTES = 1 + 32 + 16  # version + epk + AES-GCM tag
_APNS_ALERT_WRAPPER_BYTES = len(
    json.dumps(
        {
            "aps": {
                "mutable-content": 1,
                "alert": {"title": "Hypergravity", "body": "Open to view update."},
                "sound": "default",
            },
            "box": "",
        },
        separators=(",", ":"),
    ).encode("utf-8")
)
_APNS_BACKGROUND_WRAPPER_BYTES = len(
    json.dumps({"aps": {"content-available": 1}, "box": ""}, separators=(",", ":")).encode("utf-8")
)
OVERRIDE_REPROBE_SECONDS = 30.0
_ALERT_TTL_SECONDS = 3600
_SILENT_TTL_SECONDS = 300
_TITLE_LIMIT = 48

IMMEDIATE_WHYS = frozenset({"approval", "question", "secret", "lost"})
_ASK_PREFIXES = ("approval:", "question:", "secret:")
_APNS_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{64,512}$")
_LIVE_TOKEN_RE = re.compile(r"^[0-9a-fA-F]{2,512}$")


class PushRelay(Protocol):
    @property
    def connected(self) -> bool: ...

    @property
    def url(self) -> str | None: ...

    @property
    def apns_configured(self) -> bool: ...

    @property
    def apns_probed(self) -> bool: ...

    @property
    def host_auth(self) -> str: ...

    async def probe_health(self) -> bool: ...

    async def reconnect(self, timeout: float = 10.0) -> bool: ...


class PushRegistrationRequest(BaseModel):
    locale: str | None = Field(default=None, max_length=128)
    apns_token: str | None = None
    live_activity_token: str | None = None
    live_activity_start_token: str | None = None
    environment: Literal["production", "sandbox"] = "production"
    level: Literal["needs_you", "also_ready", "off"] = "needs_you"


class PresenceRequest(BaseModel):
    active: bool
    session_id: str | None = Field(default=None, max_length=128)
    idle_seconds: float | None = Field(default=None, ge=0)


@dataclass
class _Presence:
    active: bool
    session_id: str | None
    idle_seconds: float | None
    updated_at: float


@dataclass
class _PendingAlert:
    event_id: str
    state: str
    why: str
    task: asyncio.Task[None] | None = None


@dataclass
class _OverflowItem:
    event_id: str
    session_id: str
    state: str


@dataclass
class _LiveSnapshot:
    needs_you: int
    working: int
    ready: int
    phase: Literal["needs_you", "working", "ready", "idle"]
    started_at_iso: str | None
    started_at_unix: int | None
    top_session: SessionSummary | None
    top_work: Work | None


def _clean_token(raw: str | None, pattern: re.Pattern[str], name: str) -> str | None:
    if raw is None:
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    if not pattern.fullmatch(stripped):
        raise ValueError(f"Invalid {name}.")
    return stripped.lower()


def _has_any_token(row: dict[str, Any]) -> bool:
    return bool(row.get("apns_token") or row.get("live_activity_token") or row.get("live_activity_start_token"))


def _parse_iso(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(UTC)
    except ValueError:
        return None


def _has_push_override() -> bool:
    return bool(os.environ.get("HYPERGRAVITY_PUSH_URL", "").strip())


class Notifications:
    def __init__(
        self,
        *,
        config: ServerConfig,
        db: Database,
        agent: AgentRunner,
        work: WorkKeeper,
        devices: Devices,
        relay: PushRelay,
        scrubber: WidgetScrubber | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._config = config
        self._db = db
        self._agent = agent
        self._work = work
        self._devices_book = devices
        self._relay = relay
        self._scrubber = scrubber if scrubber is not None else WidgetScrubber(db, work=work, agent=agent)
        self._clock = clock
        self._wall_clock = wall_clock

        self._devices: dict[str, dict[str, Any]] = {}
        self._presence: dict[str, _Presence] = {}
        self._pending_coalesce: dict[str, _PendingAlert] = {}
        self._session_retries: dict[str, _PendingAlert] = {}
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._in_flight_events: set[str] = set()
        self._last_session_alert: dict[str, float] = {}

        self._sent_min: dict[str, deque[tuple[float, object]]] = {}
        self._sent_hour: dict[str, deque[tuple[float, object]]] = {}
        self._overflow: dict[str, list[_OverflowItem]] = {}
        self._overflow_tasks: dict[str, asyncio.Task[None]] = {}
        self._unseen_overflow_events: set[str] = set()
        self._summary_covers: dict[str, tuple[str, set[str]]] = {}
        self._summary_seq = 0

        self._pending_dismiss: dict[str, list[str]] = {}
        self._pending_clear_session: dict[str, str] = {}
        self._clear_tasks: dict[str, asyncio.Task[None]] = {}
        self._last_clear_push: dict[str, float] = {}

        self._live_active: dict[str, bool] = {}
        self._last_live_push: dict[str, tuple[float, str]] = {}
        self._live_tasks: dict[str, asyncio.Task[None]] = {}
        self._live_lock = asyncio.Lock()

        self._override_apns_configured = False
        self._override_apns_probed = False
        self._last_override_probe = float("-inf")
        self._last_prune = float("-inf")
        self._client: httpx.AsyncClient | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self._closed = False

        work.notifications = self
        devices.on_push_status = self.push_device_ids
        devices.on_remove = self._handle_device_removed

    # ------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        self._closed = False
        self._client = httpx.AsyncClient(timeout=10.0, follow_redirects=False)
        rows = await self._db.list_device_pushes()
        self._devices = {
            str(row["device_id"]): row
            for row in rows
            if str(row["device_id"]) in self._config.devices
        }
        for row in rows:
            dev_id = str(row["device_id"])
            if dev_id not in self._config.devices:
                await self._db.clear_device_push(dev_id)
            elif row.get("live_activity_token"):
                self._live_active[dev_id] = True
        await self._prune_events()
        if _has_push_override():
            await self.probe_health()

    async def close(self) -> None:
        self._closed = True
        all_tasks: list[asyncio.Task[Any]] = list(self._tasks)
        for pending in (*self._pending_coalesce.values(), *self._session_retries.values()):
            if pending.task is not None:
                all_tasks.append(pending.task)
        all_tasks.extend(self._overflow_tasks.values())
        all_tasks.extend(self._clear_tasks.values())
        all_tasks.extend(self._live_tasks.values())
        for task in all_tasks:
            task.cancel()
        if all_tasks:
            await asyncio.gather(*all_tasks, return_exceptions=True)
        self._pending_coalesce.clear()
        self._session_retries.clear()
        self._overflow_tasks.clear()
        self._clear_tasks.clear()
        self._live_tasks.clear()
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _spawn(self, coro: Any) -> asyncio.Task[None]:
        async def run() -> None:
            try:
                await coro
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Notification task failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        # Close coroutines cancelled before their first step to avoid unawaited warnings.
        task.add_done_callback(lambda _: coro.close())
        return task

    # ------------------------------------------------- status & registration

    def push_device_ids(self) -> set[str]:
        return {
            dev_id
            for dev_id, row in self._devices.items()
            if dev_id in self._config.devices and row.get("level") != "off" and _has_any_token(row)
        }

    def push_device_count(self) -> int:
        return len(self.push_device_ids())

    def should_track(self) -> bool:
        return bool(self.push_device_ids()) or self._mac_presence_recent()

    def _is_apns_configured(self) -> bool:
        if _has_push_override():
            return self._override_apns_configured
        return self._relay.apns_configured

    def _is_apns_probed(self) -> bool:
        if _has_push_override():
            return self._override_apns_probed
        return self._relay.apns_probed

    def is_push_ready(self) -> bool:
        if _has_push_override():
            return self._override_apns_configured
        return bool(
            self._config.wormhole_url is not None
            and self._relay.connected
            and self._relay.apns_configured
        )

    async def _ensure_push_ready(self) -> bool:
        if _has_push_override() and (
            not self._override_apns_probed
            or (
                not self._override_apns_configured
                and (self._clock() - self._last_override_probe) >= OVERRIDE_REPROBE_SECONDS
            )
        ):
            await self.probe_health()
        return self.is_push_ready()

    async def probe_health(self) -> bool:
        if not _has_push_override():
            return await self._relay.probe_health()
        _, health_url = resolve_push_url(self._relay.url, self._config.wormhole_room_id)
        if not health_url:
            self._override_apns_configured = False
            self._override_apns_probed = True
            self._last_override_probe = self._clock()
            return False
        client = self._client
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(timeout=HEALTH_PROBE_TIMEOUT, follow_redirects=False)
        try:
            response = await client.get(health_url)
            if response.status_code == 200:
                data = response.json()
                self._override_apns_configured = bool(isinstance(data, dict) and data.get("apns_configured"))
            else:
                self._override_apns_configured = False
        except (httpx.HTTPError, ValueError, OSError) as exc:
            logger.debug("Push override health probe failed: %s", type(exc).__name__)
            self._override_apns_configured = False
        finally:
            if owns_client:
                await client.aclose()
        self._override_apns_probed = True
        self._last_override_probe = self._clock()
        return self._override_apns_configured

    async def register(self, device_id: str, body: PushRegistrationRequest) -> dict[str, Any]:
        existing = self._devices.get(device_id) or await self._db.get_device_push(device_id)
        fields = body.model_fields_set

        apns_token = (
            _clean_token(body.apns_token, _APNS_TOKEN_RE, "apns_token")
            if "apns_token" in fields
            else (existing.get("apns_token") if existing else None)
        )
        live_token = (
            _clean_token(body.live_activity_token, _LIVE_TOKEN_RE, "live_activity_token")
            if "live_activity_token" in fields
            else (existing.get("live_activity_token") if existing else None)
        )
        start_token = (
            _clean_token(body.live_activity_start_token, _LIVE_TOKEN_RE, "live_activity_start_token")
            if "live_activity_start_token" in fields
            else (existing.get("live_activity_start_token") if existing else None)
        )
        environment = (
            body.environment
            if "environment" in fields
            else (str(existing["environment"]) if existing and existing.get("environment") else body.environment)
        )
        level = (
            body.level
            if "level" in fields
            else (str(existing["level"]) if existing and existing.get("level") else body.level)
        )
        row = await self._db.upsert_device_push(
            device_id,
            apns_token=apns_token,
            live_activity_token=live_token,
            live_activity_start_token=start_token,
            environment=environment,
            level=level,
            locale=i18n.language(body.locale or (existing or {}).get("locale") or i18n.CURRENT_LOCALE.get()),
        )
        self._devices[device_id] = row
        if "live_activity_token" in fields and live_token is None:
            self._live_active[device_id] = False
            self._last_live_push.pop(device_id, None)
        elif live_token and (existing is None or existing.get("live_activity_token") != live_token):
            self._live_active[device_id] = True
        if _has_push_override():
            await self._ensure_push_ready()
        elif not self._relay.apns_probed and self._relay.connected:
            await self.probe_health()
        return {
            "push_ready": self.is_push_ready(),
            "relay_enabled": self._config.wormhole_url is not None,
            "relay_connected": self._relay.connected,
            "apns_configured": self._is_apns_configured(),
            "level": row["level"],
        }

    async def clear_device(self, device_id: str) -> None:
        self._drop_device_state(device_id)
        await self._db.clear_device_push(device_id)

    async def clear_all_devices(self) -> None:
        for dev_id in list(self._devices):
            self._drop_device_state(dev_id)
        self._devices.clear()
        self._presence = {k: v for k, v in self._presence.items() if k == "mac"}
        await self._db.clear_all_device_pushes()

    def _handle_device_removed(self, device_id: str) -> None:
        self._drop_device_state(device_id)
        if not self._closed:
            try:
                asyncio.get_running_loop()
                self._spawn(self._db.clear_device_push(device_id))
            except RuntimeError:
                pass

    def _drop_device_state(self, device_id: str) -> None:
        self._devices.pop(device_id, None)
        self._presence.pop(device_id, None)
        self._sent_min.pop(device_id, None)
        self._sent_hour.pop(device_id, None)
        self._overflow.pop(device_id, None)
        for summary_id in [
            sid for sid, (owner, _) in self._summary_covers.items() if owner == device_id
        ]:
            self._summary_covers.pop(summary_id, None)
        self._pending_dismiss.pop(device_id, None)
        self._pending_clear_session.pop(device_id, None)
        self._last_clear_push.pop(device_id, None)
        self._live_active.pop(device_id, None)
        self._last_live_push.pop(device_id, None)
        for mapping in (self._overflow_tasks, self._clear_tasks, self._live_tasks):
            if task := mapping.pop(device_id, None):
                task.cancel()

    # -------------------------------------------------------------- presence

    def report_presence(
        self,
        who: str,
        *,
        active: bool,
        session_id: str | None = None,
        idle_seconds: float | None = None,
    ) -> None:
        self._presence[who] = _Presence(
            active=active,
            session_id=session_id,
            idle_seconds=idle_seconds,
            updated_at=self._clock(),
        )

    def _mac_presence_recent(self) -> bool:
        entry = self._presence.get("mac")
        return entry is not None and (self._clock() - entry.updated_at) < PRESENCE_TTL_SECONDS

    def is_mac_active(self) -> bool:
        entry = self._presence.get("mac")
        if entry is None or not entry.active:
            return False
        if (self._clock() - entry.updated_at) >= PRESENCE_TTL_SECONDS:
            return False
        return entry.idle_seconds is None or entry.idle_seconds < PRESENCE_TTL_SECONDS

    def is_device_active(self, device_id: str) -> bool:
        entry = self._presence.get(device_id)
        if entry is None or not entry.active:
            return False
        return (self._clock() - entry.updated_at) < PRESENCE_TTL_SECONDS

    # ------------------------------------------------------------- scrubbing

    async def scrub(self, session_id: str, session: SessionSummary | None, text: str) -> str:
        """Scrub `.env` values via `files_with_keys`, session nets, and secret patterns."""
        if not text:
            return text
        if session is None:
            return without_secrets(str(self._agent.nets.out_of(session_id, text)))
        values = await self._scrubber.values_for(session_id=session.id)
        return scrub_text(values, text)

    async def _scrub_night_text(
        self,
        text: str,
        *,
        project_folders: Sequence[str],
        session_ids: Sequence[str],
        scrub: Callable[[str], str] | None = None,
    ) -> str:
        if not text:
            return text
        clean_folders = list(dict.fromkeys(os.path.realpath(p) for p in project_folders if p and os.path.isdir(p)))
        clean_sids = list(dict.fromkeys(str(s) for s in session_ids if s))
        if clean_folders:
            for sid in clean_sids:
                await self._agent.nets.begin(sid, *clean_folders)
        project_values = await load_project_values(*clean_folders) if clean_folders else None
        net_values: list[Values] = []
        net_map = getattr(self._agent.nets, "_of", None)
        if isinstance(net_map, Mapping):
            for sid in clean_sids:
                net = net_map.get(sid)
                if net is None:
                    continue
                look = getattr(net, "look", None)
                if callable(look):
                    look()
                vals = getattr(net, "values", None)
                if isinstance(vals, Values):
                    net_values.append(vals)
        combined = combine_values(project_values, *net_values, get_global_values())
        cleaned = _scrub_text_with(text, combined, nets=self._agent.nets, session_ids=clean_sids)
        if scrub is not None:
            cleaned = _scrub_text_with(scrub(cleaned), combined, nets=self._agent.nets, session_ids=clean_sids)
        return cleaned

    async def notify_night_report(
        self,
        *,
        shift_id: str,
        ready_count: int,
        needs_you_count: int,
        not_done_count: int,
        stop_reason: str | None = None,
        paused: bool = False,
        event_key: str | None = None,
        project_folders: Sequence[str] = (),
        session_ids: Sequence[str] = (),
        scrub: Callable[[str], str] | None = None,
    ) -> bool:
        """Send one scrubbed, deduplicated `night_report` alert on shift end or disk/battery pause."""
        if self._closed or self.is_mac_active():
            return False
        if event_key:
            event_id = event_key
        elif paused:
            pause_sig = f"{stop_reason or ''}|{int(ready_count)}|{int(needs_you_count)}|{int(not_done_count)}"
            digest = hashlib.sha256(pause_sig.encode("utf-8")).hexdigest()[:12]
            event_id = f"night_report:{shift_id}:paused:{digest}"
        else:
            event_id = f"night_report:{shift_id}:done"
        if event_id in self._in_flight_events:
            return False
        self._in_flight_events.add(event_id)
        try:
            eligible = self._eligible_alert_devices("needs_you")
            if not eligible or not await self._ensure_push_ready():
                return False
            now = self._clock()
            if (now - self._last_prune) >= _PRUNE_INTERVAL_SECONDS:
                await self._prune_events()
                self._last_prune = now
            is_new = await self._db.record_notification_event(
                event_id, f"night:{shift_id}", "night_report", utc_now()
            )
            if not is_new:
                return False
            any_sent = False
            try:
                clean_reason = (
                    await self._scrub_night_text(
                        stop_reason,
                        project_folders=project_folders,
                        session_ids=session_ids,
                        scrub=scrub,
                    )
                    if stop_reason
                    else None
                )
                snapshot = await self._snapshot()
                live_dict = _alert_live(snapshot)
                send_now = self._clock()
                for row in eligible:
                    dev_id = str(row["device_id"])
                    if self.is_mac_active() or self.is_device_active(dev_id):
                        continue
                    with i18n.locale(row.get("locale")):
                        body = await self._scrub_night_text(
                            words.night_report_alert(
                                ready_count,
                                needs_you_count,
                                not_done_count,
                                stop_reason=i18n.label(clean_reason, i18n.recipe(stop_reason, clean_reason)) if clean_reason else None,
                            ),
                            project_folders=project_folders,
                            session_ids=session_ids,
                            scrub=scrub,
                        )
                    slot = self._reserve_device_alert(dev_id, send_now)
                    if slot is None:
                        continue
                    payload: dict[str, Any] = {
                        "v": 1,
                        "kind": "night_report",
                        "event_id": event_id,
                        "shift_id": shift_id,
                        "session_id": f"night:{shift_id}",
                        "title": "Hypergravity",
                        "project": "",
                        "body": body,
                        "why": "night_report",
                        "asks_id": None,
                        "at_stake": bool(needs_you_count > 0 or paused),
                        "fits_banner": False,
                        "may_always": False,
                        "badge": snapshot.needs_you,
                        "quiet": False,
                        "dismiss_ids": [],
                        "live": live_dict,
                    }
                    dismiss_ids = _pack_dismiss_ids(
                        payload, list(self._pending_dismiss.get(dev_id, ())), "alert"
                    )
                    ok = await self._send_box(
                        row,
                        payload,
                        push_type="alert",
                        priority=10,
                        collapse_scope=event_id,
                        ttl=_ALERT_TTL_SECONDS,
                    )
                    if ok:
                        any_sent = True
                        self._clear_sent_dismiss(dev_id, dismiss_ids)
                        if self._pending_dismiss.get(dev_id):
                            self._schedule_clear(dev_id)
                    else:
                        self._refund_device_alert(dev_id, slot)
            finally:
                if not any_sent:
                    await self._db.delete_notification_event(event_id)
            return any_sent
        finally:
            self._in_flight_events.discard(event_id)

    # ------------------------------------------------------------ work hooks

    def _session_lock(self, session_id: str) -> asyncio.Lock:
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
        return lock

    async def on_work(self, session: SessionSummary, work: Work) -> None:
        if self._closed:
            return
        async with self._session_lock(session.id):
            keep = {work.event_id} if work.event_id else set()
            resolved = await self._db.resolve_session_notification_events(session.id, keep_event_ids=keep)
            if resolved:
                self._after_resolved(resolved, session_id=session.id)
            self._cancel_stale_pending(session.id, work.event_id)
            # What came of an agent that helps another one stands in the session that asked. Only its questions ring.
            rings = session.helper_of is None or work.why in IMMEDIATE_WHYS
            if work.event_id is not None and work.state in ("needs_you", "ready") and rings:
                if work.why in IMMEDIATE_WHYS:
                    self._spawn(self._dispatch_event(session.id, work.event_id, work.state, work.why))
                else:
                    pending = self._pending_coalesce.get(session.id)
                    if pending is None or pending.event_id != work.event_id:
                        if pending is not None and pending.task is not None:
                            pending.task.cancel()
                        entry = _PendingAlert(event_id=work.event_id, state=work.state, why=work.why)
                        self._pending_coalesce[session.id] = entry
                        entry.task = self._spawn(self._run_coalesced(session.id, entry))
        self._spawn(self._schedule_live_updates())

    async def on_events_resolved(
        self, event_ids: list[str], *, session_id: str | None = None
    ) -> None:
        if self._closed or not event_ids:
            return
        if session_id is not None:
            async with self._session_lock(session_id):
                resolved = await self._db.resolve_notification_events(event_ids)
                if resolved:
                    self._after_resolved(resolved, session_id=session_id)
        else:
            resolved = await self._db.resolve_notification_events(event_ids)
            if resolved:
                self._after_resolved(resolved, session_id=None)
        self._spawn(self._schedule_live_updates())

    async def on_session_seen(self, session_id: str) -> None:
        if self._closed:
            return
        async with self._session_lock(session_id):
            self._cancel_stale_pending(session_id, None)
            resolved = await self._db.resolve_session_notification_events(session_id)
            if resolved:
                self._after_resolved(resolved, session_id=session_id)
        if resolved:
            self._spawn(self._schedule_live_updates())

    async def on_run_started(self, session_id: str) -> None:
        if self._closed:
            return
        async with self._session_lock(session_id):
            self._cancel_stale_pending(session_id, None)
            resolved = await self._db.resolve_session_notification_events(session_id)
            if resolved:
                self._after_resolved(resolved, session_id=session_id)
        self._spawn(self._schedule_live_updates())

    async def on_session_deleted(self, session_id: str) -> None:
        if self._closed:
            return
        async with self._session_lock(session_id):
            self._cancel_stale_pending(session_id, None)
            self._last_session_alert.pop(session_id, None)
            resolved = await self._db.resolve_session_notification_events(session_id)
            if resolved:
                self._after_resolved(resolved, session_id=session_id)
        self._spawn(self._schedule_live_updates())

    def _enqueue_dismiss(self, dev_id: str, event_ids: list[str], *, session_id: str | None) -> None:
        row = self._devices.get(dev_id)
        if row is None or not row.get("apns_token") or dev_id not in self.push_device_ids():
            return
        bucket = self._pending_dismiss.setdefault(dev_id, [])
        for eid in event_ids:
            if eid not in bucket:
                bucket.append(eid)
        if len(bucket) > _MAX_PENDING_DISMISS:
            del bucket[:-_MAX_PENDING_DISMISS]
        prev = self._pending_clear_session.get(dev_id)
        target = session_id or "clear"
        self._pending_clear_session[dev_id] = target if prev in (None, target) else "clear"
        self._schedule_clear(dev_id)

    def _resolve_summaries(self, resolved_ids: list[str]) -> dict[str, list[str]]:
        resolved = set(resolved_ids)
        done: dict[str, list[str]] = {}
        for summary_id, (owner, remaining) in list(self._summary_covers.items()):
            remaining.difference_update(resolved)
            if not remaining:
                self._summary_covers.pop(summary_id, None)
                done.setdefault(owner, []).append(summary_id)
        return done

    def _after_resolved(self, resolved_ids: list[str], *, session_id: str | None) -> None:
        if session_id is not None and any(eid.startswith(_ASK_PREFIXES) for eid in resolved_ids):
            self._last_session_alert.pop(session_id, None)
        for dev_id in self.push_device_ids():
            self._enqueue_dismiss(dev_id, resolved_ids, session_id=session_id)
        for owner, summary_ids in self._resolve_summaries(resolved_ids).items():
            self._enqueue_dismiss(owner, summary_ids, session_id="clear")

    def _cancel_stale_pending(self, session_id: str, keep_event_id: str | None) -> None:
        for mapping in (self._pending_coalesce, self._session_retries):
            pending = mapping.get(session_id)
            if pending is not None and pending.event_id != keep_event_id:
                mapping.pop(session_id, None)
                if pending.task is not None:
                    pending.task.cancel()

    # ---------------------------------------------------- alert dispatching

    async def _run_coalesced(self, session_id: str, entry: _PendingAlert) -> None:
        await asyncio.sleep(COALESCE_SECONDS)
        if self._pending_coalesce.get(session_id) is entry:
            self._pending_coalesce.pop(session_id, None)
        await self._dispatch_event(session_id, entry.event_id, entry.state, entry.why)

    async def _run_session_retry(self, session_id: str, entry: _PendingAlert, wait: float) -> None:
        await asyncio.sleep(max(0.0, wait))
        if self._session_retries.get(session_id) is entry:
            self._session_retries.pop(session_id, None)
        await self._dispatch_event(session_id, entry.event_id, entry.state, entry.why)

    async def _dispatch_event(
        self, session_id: str, event_id: str, state: str, why: str
    ) -> None:
        if self._closed or event_id in self._in_flight_events:
            return
        self._in_flight_events.add(event_id)
        try:
            session = await self._db.get_session(session_id)
            if session is None:
                return
            work = self._work.work_for(self._agent.with_status(session))
            if work.event_id != event_id or work.state not in ("needs_you", "ready"):
                return

            now = self._clock()
            last_session = self._last_session_alert.get(session_id)
            if last_session is not None and (now - last_session) < SESSION_CAP_SECONDS:
                existing = self._session_retries.get(session_id)
                if existing is not None and existing.event_id == event_id:
                    return
                if existing is not None and existing.task is not None:
                    existing.task.cancel()
                entry = _PendingAlert(event_id=event_id, state=work.state, why=work.why)
                self._session_retries[session_id] = entry
                entry.task = self._spawn(
                    self._run_session_retry(session_id, entry, SESSION_CAP_SECONDS - (now - last_session))
                )
                return

            if self.is_mac_active():
                return

            eligible = self._eligible_alert_devices(work.state)
            if not eligible or not await self._ensure_push_ready():
                return

            if (now - self._last_prune) >= _PRUNE_INTERVAL_SECONDS:
                await self._prune_events()
                self._last_prune = now

            is_new = await self._db.record_notification_event(event_id, session_id, work.why, utc_now())
            if not is_new:
                return

            any_sent = False
            queued_overflow = False
            should_delete_dedup = True
            try:
                project = await self.scrub(session_id, session, project_name(session))
                snapshot = await self._snapshot()
                live_dict = _alert_live(snapshot)
                glance_limits = collect_limits(
                    self._agent.agents, now=self._wall_clock(), limit=MAX_PUSH_LIMITS
                )

                send_now = self._clock()
                for row in eligible:
                    dev_id = str(row["device_id"])
                    with i18n.locale(row.get("locale")):
                        title = line_of(await self.scrub(session_id, session, session.display_title()), _TITLE_LIMIT)
                        shown = self._work.work_for(self._agent.with_status(session))
                        body = await self.scrub(session_id, session, shown.line)
                        asks = shown.asks
                        at_stake = asks.at_stake if asks is not None else False
                        fits = bool(asks is not None and asks.fits_banner and body == shown.line)
                        may_always = bool(
                            asks is not None and asks.kind == "approval" and not at_stake and fits
                            and any(step.do == "always_allow" for step in shown.also)
                        )
                        top = snapshot.top_session
                        glance_top = await self._build_push_top(
                            top, self._work.work_for(self._agent.with_status(top)) if top else None,
                            known=(session_id, event_id, title, project, body),
                        )
                    async with self._session_lock(session_id):
                        fresh_session = await self._db.get_session(session_id)
                        unresolved = (
                            await self._db.list_unresolved_notification_events(session_id)
                            if fresh_session is not None
                            else []
                        )
                        if fresh_session is None or event_id not in unresolved:
                            should_delete_dedup = False
                            break
                        if self.is_mac_active() or self.is_device_active(dev_id):
                            continue
                        slot = (
                            None
                            if self._overflow.get(dev_id)
                            else self._reserve_device_alert(dev_id, send_now)
                        )
                        if slot is None:
                            self._overflow.setdefault(dev_id, []).append(
                                _OverflowItem(event_id=event_id, session_id=session_id, state=work.state)
                            )
                            self._schedule_overflow(dev_id)
                            queued_overflow = True
                            continue
                        payload: dict[str, Any] = {
                            "v": 1,
                            "kind": "alert",
                            "event_id": event_id,
                            "session_id": session_id,
                            "title": title,
                            "project": project,
                            "body": body,
                            "why": work.why,
                            "asks_id": asks.id if asks is not None else None,
                            "at_stake": at_stake,
                            "fits_banner": fits,
                            "may_always": may_always,
                            "badge": snapshot.needs_you,
                            "quiet": False,
                            "dismiss_ids": [],
                            "live": live_dict,
                        }
                        _pack_glance_fields(
                            payload, top=glance_top, limits=glance_limits, push_type="alert"
                        )
                        dismiss_ids = _pack_dismiss_ids(
                            payload, list(self._pending_dismiss.get(dev_id, ())), "alert"
                        )
                    ok = await self._send_box(
                        row,
                        payload,
                        push_type="alert",
                        priority=10,
                        collapse_scope=event_id,
                        ttl=_ALERT_TTL_SECONDS,
                    )
                    if ok:
                        any_sent = True
                        self._clear_sent_dismiss(dev_id, dismiss_ids)
                        if self._pending_dismiss.get(dev_id):
                            self._schedule_clear(dev_id)
                    else:
                        self._refund_device_alert(dev_id, slot)

                if should_delete_dedup and not any_sent and queued_overflow:
                    self._unseen_overflow_events.add(event_id)
                if any_sent or queued_overflow:
                    self._last_session_alert[session_id] = self._clock()
            finally:
                if should_delete_dedup and not any_sent and not queued_overflow:
                    await self._db.delete_notification_event(event_id)
        finally:
            self._in_flight_events.discard(event_id)

    def _eligible_alert_devices(self, state: str) -> list[dict[str, Any]]:
        eligible: list[dict[str, Any]] = []
        for dev_id, row in self._devices.items():
            if dev_id not in self._config.devices or not row.get("apns_token"):
                continue
            level = row.get("level")
            if level == "off":
                continue
            if state == "ready" and level != "also_ready":
                continue
            if self.is_device_active(dev_id):
                continue
            eligible.append(row)
        return eligible

    def _prune_device_windows(
        self, dev_id: str, now: float
    ) -> tuple[deque[tuple[float, object]], deque[tuple[float, object]]]:
        mins = self._sent_min.setdefault(dev_id, deque())
        hours = self._sent_hour.setdefault(dev_id, deque())
        while mins and (now - mins[0][0]) >= DEVICE_MIN_WINDOW:
            mins.popleft()
        while hours and (now - hours[0][0]) >= DEVICE_HOUR_WINDOW:
            hours.popleft()
        return mins, hours

    def _reserve_device_alert(self, dev_id: str, now: float) -> object | None:
        mins, hours = self._prune_device_windows(dev_id, now)
        if len(mins) >= DEVICE_PER_MIN or len(hours) >= DEVICE_PER_HOUR:
            return None
        slot = object()
        mins.append((now, slot))
        hours.append((now, slot))
        return slot

    def _refund_device_alert(self, dev_id: str, slot: object) -> None:
        for mapping in (self._sent_min, self._sent_hour):
            dq = mapping.get(dev_id)
            if dq is not None:
                mapping[dev_id] = deque(entry for entry in dq if entry[1] is not slot)

    def _next_device_slot_delay(self, dev_id: str, now: float) -> float:
        mins, hours = self._prune_device_windows(dev_id, now)
        wait = 0.0
        if len(mins) >= DEVICE_PER_MIN:
            wait = max(wait, DEVICE_MIN_WINDOW - (now - mins[0][0]))
        if len(hours) >= DEVICE_PER_HOUR:
            wait = max(wait, DEVICE_HOUR_WINDOW - (now - hours[0][0]))
        return wait

    async def _release_unsent_overflow(self, items: list[_OverflowItem]) -> None:
        if not items or not self._unseen_overflow_events:
            return
        still_queued = {
            item.event_id
            for bucket in self._overflow.values()
            for item in bucket
        }
        unresolved_by_session: dict[str, set[str]] = {}
        for item in items:
            if item.event_id not in self._unseen_overflow_events or item.event_id in still_queued:
                continue
            if item.session_id not in unresolved_by_session:
                unresolved_by_session[item.session_id] = set(
                    await self._db.list_unresolved_notification_events(item.session_id)
                )
            if item.event_id in unresolved_by_session[item.session_id]:
                await self._db.delete_notification_event(item.event_id)
            self._unseen_overflow_events.discard(item.event_id)

    def _schedule_overflow(self, dev_id: str, *, min_delay: float = 0.0) -> None:
        if dev_id in self._overflow_tasks and not self._overflow_tasks[dev_id].done():
            return
        delay = max(min_delay, self._next_device_slot_delay(dev_id, self._clock()))
        self._overflow_tasks[dev_id] = self._spawn(self._flush_overflow(dev_id, delay))

    async def _flush_overflow(self, dev_id: str, delay: float) -> None:
        await asyncio.sleep(delay)
        self._overflow_tasks.pop(dev_id, None)
        if self._closed:
            return
        items = self._overflow.pop(dev_id, [])
        row = self._devices.get(dev_id)
        if not items:
            return
        if row is None or not row.get("apns_token") or row.get("level") == "off":
            await self._release_unsent_overflow(items)
            return
        if self.is_mac_active() or self.is_device_active(dev_id):
            await self._release_unsent_overflow(items)
            return
        if not await self._ensure_push_ready():
            self._overflow[dev_id] = items + self._overflow.get(dev_id, [])
            self._schedule_overflow(dev_id, min_delay=DEVICE_MIN_WINDOW)
            return

        need_items: list[_OverflowItem] = []
        ready_items: list[_OverflowItem] = []
        dropped_items: list[_OverflowItem] = []
        need_sessions: set[str] = set()
        ready_sessions: set[str] = set()
        unresolved_by_session: dict[str, set[str]] = {}
        for item in items:
            if item.session_id not in unresolved_by_session:
                unresolved_by_session[item.session_id] = set(
                    await self._db.list_unresolved_notification_events(item.session_id)
                )
            if item.event_id not in unresolved_by_session[item.session_id]:
                dropped_items.append(item)
                continue
            if item.state == "needs_you":
                need_items.append(item)
                need_sessions.add(item.session_id)
            elif row.get("level") == "also_ready":
                ready_items.append(item)
                ready_sessions.add(item.session_id)
            else:
                dropped_items.append(item)

        if dropped_items:
            await self._release_unsent_overflow(dropped_items)

        live_items = need_items + ready_items
        if not live_items:
            return

        slot = self._reserve_device_alert(dev_id, self._clock())
        if slot is None:
            self._overflow[dev_id] = live_items + self._overflow.get(dev_id, [])
            self._schedule_overflow(dev_id)
            return

        if need_items:
            covered_items = need_items
            deferred_items = ready_items
            with i18n.locale(row.get("locale")):
                body = words.many_need_you(len(need_sessions))
            first_session = sorted(need_sessions)[0]
            why = "summary_needs_you"
        else:
            covered_items = ready_items
            deferred_items = []
            with i18n.locale(row.get("locale")):
                body = words.many_ready(len(ready_sessions))
            first_session = sorted(ready_sessions)[0]
            why = "summary_ready"

        snapshot = await self._snapshot()
        self._summary_seq += 1
        event_id = f"summary:{dev_id}:{int(self._wall_clock())}:{self._summary_seq}"
        payload: dict[str, Any] = {
            "v": 1,
            "kind": "alert",
            "event_id": event_id,
            "session_id": first_session,
            "title": "Hypergravity",
            "project": "",
            "body": body,
            "why": why,
            "asks_id": None,
            "at_stake": True,
            "fits_banner": False,
            "may_always": False,
            "badge": snapshot.needs_you,
            "quiet": False,
            "dismiss_ids": [],
            "live": _alert_live(snapshot),
        }
        # Summary alerts omit `top` so receivers never overwrite a specific top session.
        glance_limits = collect_limits(
            self._agent.agents, now=self._wall_clock(), limit=MAX_PUSH_LIMITS
        )
        _pack_glance_fields(payload, top=None, limits=glance_limits, push_type="alert")
        dismiss_ids = _pack_dismiss_ids(
            payload, list(self._pending_dismiss.get(dev_id, ())), "alert"
        )
        ok = await self._send_box(
            row,
            payload,
            push_type="alert",
            priority=10,
            collapse_scope=event_id,
            ttl=_ALERT_TTL_SECONDS,
        )
        if ok:
            covered_ids = {item.event_id for item in covered_items}
            self._unseen_overflow_events.difference_update(covered_ids)
            self._summary_covers[event_id] = (dev_id, covered_ids)
            self._clear_sent_dismiss(dev_id, dismiss_ids)
            if deferred_items:
                self._overflow[dev_id] = deferred_items + self._overflow.get(dev_id, [])
                self._schedule_overflow(dev_id)
            if self._pending_dismiss.get(dev_id):
                self._schedule_clear(dev_id)
        else:
            self._refund_device_alert(dev_id, slot)
            self._overflow[dev_id] = live_items + self._overflow.get(dev_id, [])
            self._schedule_overflow(dev_id, min_delay=DEVICE_MIN_WINDOW)

    # ------------------------------------------------------- silent clear

    def _clear_sent_dismiss(self, dev_id: str, sent_ids: list[str]) -> None:
        if not sent_ids:
            return
        sent = set(sent_ids)
        bucket = self._pending_dismiss.get(dev_id)
        if bucket is None:
            return
        remaining = [eid for eid in bucket if eid not in sent]
        if remaining:
            self._pending_dismiss[dev_id] = remaining
        else:
            self._pending_dismiss.pop(dev_id, None)
            self._pending_clear_session.pop(dev_id, None)
            if task := self._clear_tasks.pop(dev_id, None):
                task.cancel()

    def _drop_excess_dismiss(self, dev_id: str, attempted_ids: list[str]) -> None:
        if not attempted_ids:
            return
        drop_count = max(1, (len(attempted_ids) + 1) // 2)
        to_drop = set(attempted_ids[:drop_count])
        bucket = self._pending_dismiss.get(dev_id)
        if bucket is None:
            return
        remaining = [eid for eid in bucket if eid not in to_drop]
        if remaining:
            self._pending_dismiss[dev_id] = remaining
        else:
            self._pending_dismiss.pop(dev_id, None)
            self._pending_clear_session.pop(dev_id, None)
            if task := self._clear_tasks.pop(dev_id, None):
                task.cancel()

    def _schedule_clear(self, dev_id: str) -> None:
        if dev_id in self._clear_tasks and not self._clear_tasks[dev_id].done():
            return
        now = self._clock()
        last = self._last_clear_push.get(dev_id)
        cap_wait = CLEAR_CAP_SECONDS - (now - last) if last is not None else 0.0
        delay = max(CLEAR_COALESCE_SECONDS, cap_wait)
        self._clear_tasks[dev_id] = self._spawn(self._flush_clear(dev_id, delay))

    async def _flush_clear(self, dev_id: str, delay: float) -> None:
        await asyncio.sleep(delay)
        self._clear_tasks.pop(dev_id, None)
        if self._closed:
            return
        row = self._devices.get(dev_id)
        if row is None or not row.get("apns_token") or row.get("level") == "off":
            self._pending_dismiss.pop(dev_id, None)
            self._pending_clear_session.pop(dev_id, None)
            return
        candidates = list(self._pending_dismiss.get(dev_id, ()))
        session_scope = self._pending_clear_session.get(dev_id, "clear")
        if not candidates or not await self._ensure_push_ready():
            return
        with i18n.locale(row.get("locale")):
            snapshot = await self._snapshot()
            live = _alert_live(snapshot)
            known_top: tuple[str, str | None, str, str | None, str] | None = None
            if snapshot.top_session is not None and snapshot.top_work is not None:
                top_id = snapshot.top_session.id
                top_title = line_of(await self.scrub(top_id, snapshot.top_session, snapshot.top_session.display_title()), _TITLE_LIMIT)
                top_body = await self.scrub(top_id, snapshot.top_session, snapshot.top_work.line)
                live["title"] = top_title
                live["body"] = top_body
                known_top = (top_id, snapshot.top_work.event_id, top_title, None, top_body)
            glance_top = await self._build_push_top(
                snapshot.top_session,
                snapshot.top_work,
                known=known_top,
            )
        glance_limits = collect_limits(
            self._agent.agents, now=self._wall_clock(), limit=MAX_PUSH_LIMITS
        )
        payload: dict[str, Any] = {
            "v": 1,
            "kind": "clear",
            "dismiss_ids": [],
            "badge": snapshot.needs_you,
            "live": live,
        }
        _pack_glance_fields(payload, top=glance_top, limits=glance_limits, push_type="background")
        dismiss_ids = _pack_dismiss_ids(payload, candidates, "background")
        if not dismiss_ids:
            payload.pop("limits", None)
            dismiss_ids = _pack_dismiss_ids(payload, candidates, "background")
        if not dismiss_ids:
            payload.pop("top", None)
            dismiss_ids = _pack_dismiss_ids(payload, candidates, "background")
        if not dismiss_ids:
            self._clear_sent_dismiss(dev_id, candidates[:1])
            if self._pending_dismiss.get(dev_id):
                self._schedule_clear(dev_id)
            return
        ok = await self._send_box(
            row,
            payload,
            push_type="background",
            priority=5,
            collapse_scope=session_scope,
            ttl=_SILENT_TTL_SECONDS,
        )
        if ok:
            self._last_clear_push[dev_id] = self._clock()
            self._clear_sent_dismiss(dev_id, dismiss_ids)
            if self._pending_dismiss.get(dev_id):
                self._schedule_clear(dev_id)

    # ------------------------------------------------------- live activity

    async def _schedule_live_updates(self) -> None:
        if self._closed or not self.push_device_ids():
            return
        async with self._live_lock:
            snapshot = await self._snapshot()
            now = self._clock()
            for dev_id in self.push_device_ids():
                row = self._devices.get(dev_id)
                if row is None or not (row.get("live_activity_token") or row.get("live_activity_start_token")):
                    continue
                event, token_field = self._live_event_for(dev_id, row, snapshot)
                if event is None or token_field is None:
                    continue
                last = self._last_live_push.get(dev_id)
                immediate = snapshot.phase in ("needs_you", "idle") and (
                    last is None or last[1] != snapshot.phase
                )
                if immediate or last is None or (now - last[0]) >= LIVE_CAP_SECONDS:
                    if task := self._live_tasks.pop(dev_id, None):
                        task.cancel()
                    await self._send_live_activity(row, snapshot, event, token_field)
                elif dev_id not in self._live_tasks or self._live_tasks[dev_id].done():
                    wait = LIVE_CAP_SECONDS - (now - last[0])
                    self._live_tasks[dev_id] = self._spawn(self._flush_live(dev_id, wait))

    async def _flush_live(self, dev_id: str, delay: float) -> None:
        await asyncio.sleep(max(0.0, delay))
        self._live_tasks.pop(dev_id, None)
        if self._closed:
            return
        async with self._live_lock:
            row = self._devices.get(dev_id)
            if row is None or row.get("level") == "off" or dev_id not in self._config.devices:
                return
            snapshot = await self._snapshot()
            event, token_field = self._live_event_for(dev_id, row, snapshot)
            if event is not None and token_field is not None:
                await self._send_live_activity(row, snapshot, event, token_field)

    def _live_event_for(
        self, dev_id: str, row: dict[str, Any], snapshot: _LiveSnapshot
    ) -> tuple[str | None, str | None]:
        active_now = (snapshot.needs_you + snapshot.working + snapshot.ready) > 0
        was_active = self._live_active.get(dev_id, False)
        if row.get("live_activity_token"):
            if active_now:
                return "update", "live_activity_token"
            if was_active:
                return "end", "live_activity_token"
            return None, None
        if not active_now:
            self._live_active[dev_id] = False
            self._last_live_push.pop(dev_id, None)
            return None, None
        if row.get("live_activity_start_token") and not was_active:
            return "start", "live_activity_start_token"
        return None, None

    async def _send_live_activity(
        self,
        row: dict[str, Any],
        snapshot: _LiveSnapshot,
        live_event: str,
        token_field: str,
    ) -> None:
        dev_id = str(row["device_id"])
        token = row.get(token_field)
        device = self._config.devices.get(dev_id)
        if not token or device is None or not await self._ensure_push_ready():
            return
        # Counts and phase only: Apple skips the NSE on liveactivity pushes.
        live_state: dict[str, Any] = {
            "needs_you": snapshot.needs_you,
            "working": snapshot.working,
            "ready": snapshot.ready,
            "phase": snapshot.phase,
            "updated_at": int(self._wall_clock()),
        }
        if snapshot.started_at_unix is not None:
            live_state["started_at"] = snapshot.started_at_unix
        priority = 10 if snapshot.phase == "needs_you" or live_event == "start" else 5
        secret = decode_key(device["secret"])
        body = {
            "apns_token": token,
            "environment": row.get("environment") or "production",
            "push_type": "liveactivity",
            "live_event": live_event,
            "priority": priority,
            "collapse_id": collapse_id(secret, "live"),
            "expiration": int(self._wall_clock()) + _SILENT_TTL_SECONDS,
            "box": None,
            "live_state": live_state,
        }
        ok = await self._post_push(dev_id, token_field, body)
        if ok:
            self._last_live_push[dev_id] = (self._clock(), snapshot.phase)
            if live_event == "start":
                self._live_active[dev_id] = True
            elif live_event == "end":
                self._live_active[dev_id] = False

    # ------------------------------------------------------------- snapshots

    async def _build_push_top(
        self,
        session: SessionSummary | None,
        work: Work | None,
        *,
        known: tuple[str, str | None, str, str | None, str] | None = None,
    ) -> dict[str, Any] | None:
        if session is None or work is None:
            return None
        if (
            known is not None
            and known[0] == session.id
            and known[1] is not None
            and known[1] == work.event_id
        ):
            _, _, title, project, line = known
            if project is None:
                project = await self.scrub(session.id, session, project_name(session))
        else:
            title = await self.scrub(session.id, session, session.display_title())
            project = await self.scrub(session.id, session, project_name(session))
            line = await self.scrub(session.id, session, work.line)
        return build_top_dict(session, work, title=title, project=project, line=line)

    async def _snapshot(self) -> _LiveSnapshot:
        sessions = await self._db.list_sessions(include_archived=False)
        now_dt = datetime.fromtimestamp(self._wall_clock(), UTC)
        needs_you = working = ready = 0
        earliest: datetime | None = None
        top_pair: tuple[SessionSummary, Work] | None = None
        for session in sessions:
            if session.archived_at is not None or is_later_active(session.later_until, now_dt):
                continue
            live_session = self._agent.with_status(session)
            work = self._work.work_for(live_session)
            if work.state == "needs_you":
                needs_you += 1
            elif work.state == "working":
                working += 1
            elif work.state == "ready":
                ready += 1
            else:
                continue
            if top_pair is None or work.order < top_pair[1].order:
                top_pair = (live_session, work)
            stamp = _parse_iso(live_session.active_started_at or live_session.updated_at)
            if stamp is not None and (earliest is None or stamp < earliest):
                earliest = stamp
        phase: Literal["needs_you", "working", "ready", "idle"]
        if needs_you:
            phase = "needs_you"
        elif working:
            phase = "working"
        elif ready:
            phase = "ready"
        else:
            phase = "idle"
        return _LiveSnapshot(
            needs_you=needs_you,
            working=working,
            ready=ready,
            phase=phase,
            started_at_iso=earliest.strftime("%Y-%m-%dT%H:%M:%SZ") if earliest else None,
            started_at_unix=int(earliest.timestamp()) if earliest else None,
            top_session=top_pair[0] if top_pair else None,
            top_work=top_pair[1] if top_pair else None,
        )

    # ------------------------------------------------------------ relay POST

    async def _send_box(
        self,
        row: dict[str, Any],
        payload: dict[str, Any],
        *,
        push_type: str,
        priority: int,
        collapse_scope: str,
        ttl: int,
    ) -> bool:
        dev_id = str(row["device_id"])
        token = row.get("apns_token")
        device = self._config.devices.get(dev_id)
        if not token or device is None:
            return False
        mac_priv = X25519PrivateKey.from_private_bytes(decode_key(self._config.mac_key))
        phone_pub = decode_key(device["key"])
        secret = decode_key(device["secret"])
        box = seal_box(payload, mac_priv=mac_priv, phone_pub=phone_pub, secret=secret)
        body = {
            "apns_token": token,
            "environment": row.get("environment") or "production",
            "push_type": push_type,
            "live_event": None,
            "priority": priority,
            "collapse_id": collapse_id(secret, collapse_scope),
            "expiration": int(self._wall_clock()) + ttl,
            "box": box,
            "live_state": None,
        }
        ok, status = await self._post_push_with_status(dev_id, "apns_token", body)
        if status == 413 and payload.get("dismiss_ids"):
            self._drop_excess_dismiss(dev_id, list(payload["dismiss_ids"]))
            if self._pending_dismiss.get(dev_id):
                self._schedule_clear(dev_id)
        return ok

    async def _post_push(
        self, dev_id: str, token_field: str, body: dict[str, Any]
    ) -> bool:
        ok, _ = await self._post_push_with_status(dev_id, token_field, body)
        return ok

    async def _post_push_with_status(
        self, dev_id: str, token_field: str, body: dict[str, Any]
    ) -> tuple[bool, int]:
        push_url, _ = resolve_push_url(self._relay.url, self._config.wormhole_room_id)
        if not push_url or not await self._ensure_push_ready():
            return False, 0
        client = self._client
        if client is None:
            return False, 0
        headers = {
            "X-Wormhole-Host-Auth": self._relay.host_auth,
            "Content-Type": "application/json",
        }
        for attempt in range(2):
            try:
                response = await client.post(push_url, json=body, headers=headers)
            except (httpx.HTTPError, OSError) as exc:
                logger.warning("Push delivery failed: %s", type(exc).__name__)
                return False, 0
            if 200 <= response.status_code < 300:
                return True, response.status_code
            if response.status_code == 410:
                await self._clear_token(dev_id, token_field, str(body["apns_token"]))
                return False, 410
            if response.status_code == 503:
                if _has_push_override():
                    self._override_apns_configured = False
                    self._override_apns_probed = False
                return False, 503
            if response.status_code == 404 and attempt == 0 and _is_room_not_ready(response):
                if await self._relay.reconnect():
                    push_url, _ = resolve_push_url(self._relay.url, self._config.wormhole_room_id)
                    if not push_url:
                        return False, 0
                    headers["X-Wormhole-Host-Auth"] = self._relay.host_auth
                    continue
                return False, 404
            logger.warning("Relay rejected push with HTTP %s", response.status_code)
            return False, response.status_code
        return False, 0

    async def _clear_token(
        self, dev_id: str, token_field: str, expected_token: str | None = None
    ) -> None:
        cleared = await self._db.clear_device_push_token(
            dev_id, token_field, expected_token=expected_token
        )
        if not cleared:
            return
        row = self._devices.get(dev_id)
        if row is not None and (expected_token is None or row.get(token_field) == expected_token):
            row[token_field] = None
            if token_field in ("live_activity_token", "live_activity_start_token"):
                self._live_active[dev_id] = False

    async def _prune_events(self) -> None:
        cutoff = (datetime.now(UTC) - timedelta(days=EVENT_RETENTION_DAYS)).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
        await self._db.prune_notification_events(cutoff)


def _estimated_apns_bytes(payload: dict[str, Any], push_type: str) -> int:
    plaintext_len = len(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    box_len = ((plaintext_len + _PUSH_BOX_OVERHEAD_BYTES) * 4 + 2) // 3
    wrapper = _APNS_ALERT_WRAPPER_BYTES if push_type == "alert" else _APNS_BACKGROUND_WRAPPER_BYTES
    return wrapper + box_len


def _pack_glance_fields(
    payload: dict[str, Any],
    *,
    top: dict[str, Any] | None,
    limits: list[dict[str, Any]],
    push_type: str,
) -> None:
    """Attach optional `top` and `limits`, dropping `limits` first then `top` to fit APNs."""
    if top is not None:
        payload["top"] = top
    if limits:
        payload["limits"] = limits[:MAX_PUSH_LIMITS]
    if _estimated_apns_bytes(payload, push_type) > _APNS_PAYLOAD_BUDGET:
        payload.pop("limits", None)
    if _estimated_apns_bytes(payload, push_type) > _APNS_PAYLOAD_BUDGET:
        payload.pop("top", None)


def _pack_dismiss_ids(
    payload: dict[str, Any], candidates: list[str], push_type: str
) -> list[str]:
    packed: list[str] = []
    payload["dismiss_ids"] = packed
    for eid in candidates:
        packed.append(eid)
        if _estimated_apns_bytes(payload, push_type) > _APNS_PAYLOAD_BUDGET:
            packed.pop()
            break
    return list(packed)


def _alert_live(snapshot: _LiveSnapshot) -> dict[str, Any]:
    live: dict[str, Any] = {
        "needs_you": snapshot.needs_you,
        "working": snapshot.working,
        "ready": snapshot.ready,
    }
    if snapshot.started_at_iso is not None:
        live["started_at"] = snapshot.started_at_iso
    return live


def _is_room_not_ready(response: httpx.Response) -> bool:
    try:
        data = response.json()
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("status") == "room_not_ready"
