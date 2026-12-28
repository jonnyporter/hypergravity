"""Which agents there are on this Mac, and which of them one can work with.

The programs belong to the person, who installs, updates and signs in to them whenever they like. So
what is known here gets old. As long as somebody looks at it, it is brought up to date by itself.
When nobody does, nothing is started.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import time
from collections.abc import Callable, Coroutine
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from .. import words
from ..config import _write_private_file, get_config_path
from ..pacing import Pacer
from ..db import AgentAccount, AgentAcp, AgentEndpoint, Database
from .acp import AcpAgent
from .adapters import ADAPTERS
from . import updates
from .checks import (
    AGENT_NAMES,
    AgentInfo,
    AgentModel,
    AgentUsage,
    EndpointProtocol,
    _numbers,
    antigravity_limits,
    claude_limits,
    codex_limits,
    check,
    missing,
)
from .claude_code import ClaudeCode
from .codex import Codex
from .endpoint_url import EndpointURLError, validate_endpoint_url
from .keychain import KeychainError, KeychainStore
from .process import AgentProblem
from .programs import (
    Place,
    account_env_for,
    env_prefix,
    find_old_app,
    find_places,
    forget_search_path,
    has_agents_override,
    marks_of,
    path_marks,
    search_path,
    surroundings,
)
from .setup import SIGN_IN, SignIns, Where
from .turn import AgentTurn, Ending

LOCAL_AGENT = "local"
_PROGRAMS = {spec.id: spec.program for spec in ADAPTERS.values()}

_FRESH_SECONDS = 600.0
_LIMITS_FRESH_SECONDS = 60.0
# These can say what is left of the plan without being given any work.
_TELL_LIMITS = frozenset({"claude", "codex", "antigravity"})
# The same while somebody looks at the list of agents. Who is not signed in may be doing that right
# now, in Terminal or in an app of the maker.
_FRESH_IN_VIEW = {"signed_out": 3.0, "problem": 20.0}
# A check that takes long is made less often.
_PAUSE_TIMES = 5
# Avoid re-running the login shell on repeated requests for an absent agent.
_MISS_REFRESH_SECONDS = 30.0
_PROBE_CONCURRENCY = 4


class Driver(Protocol):
    ref: str | None

    async def open(self) -> None: ...
    async def prompt(self, text: str, images: list[str]) -> Ending: ...
    async def close(self) -> None: ...


@dataclass
class _Known:
    """What is known about one agent, and how old that is."""

    info: AgentInfo
    # The copy of its program to work with.
    place: Place | None = None
    marks: tuple[Any, ...] = ()
    waiting_for_app: bool = False
    checked_at: float | None = None
    limits_at: float | None = None
    limits: asyncio.Task[None] | None = None
    took: float = 0.0
    check: asyncio.Task[None] | None = None
    saved_plan: str | None = None
    saved_fingerprint: str | None = None
    generation: int = 0
    account_env: dict[str, str] | None = None
    program_path: str | None = None
    acp_args: tuple[str, ...] | None = None
    keychain_ref: str | None = None

    @property
    def is_checked_now(self) -> bool:
        return self.check is not None and not self.check.done()

    def is_older_than(self, seconds: float) -> bool:
        return self.checked_at is None or time.monotonic() - self.checked_at > seconds


def _endpoint_models(endpoint: AgentEndpoint) -> list[AgentModel]:
    seen: dict[str, None] = {}
    for raw in (endpoint.default_model, *endpoint.extra_models):
        model_id = raw.strip()
        if model_id:
            seen.setdefault(model_id, None)
    return [AgentModel(id=model_id, name=model_id) for model_id in seen]


class AgentCatalog:
    def __init__(
        self, pacer: Pacer | None = None, *, keychain: KeychainStore | None = None
    ) -> None:
        self.pacer = (
            pacer if pacer is not None else Pacer(get_config_path().parent / "pacing" / "plans.json")
        )
        self._accounts_file: Path | None = (
            self.pacer._file.with_name("accounts.json") if self.pacer._file is not None else None
        )
        self._accounts = self._load_accounts()
        now = time.time()
        self.offers: dict[str, updates.Offer] = {}
        self.updating: dict[str, Callable[[], bool]] = {}
        self._known = {
            spec.id: self._make_known(spec, now)
            for spec in ADAPTERS.values()
            if spec.always_shown
        }
        self._tasks: set[asyncio.Task[None]] = set()
        self._sign_ins = SignIns(done=self.recheck)
        self._probe_limit = asyncio.Semaphore(_PROBE_CONCURRENCY)
        self._keychain = keychain
        self._path_refreshed_at: float | None = None

    def _make_known(self, spec: Any, now: float) -> _Known:
        account = self._accounts.get(spec.id) or {}
        return _Known(
            AgentInfo(
                id=spec.id,
                name=spec.name,
                usage=[AgentUsage(**row) for row in self.pacer.readings(spec.id, now)],
                usage_at=self.pacer.seen_at(spec.id),
                update_command=spec.update_command,
                supports_helpers=spec.supports_helpers,
            ),
            saved_plan=account.get("plan"),
            saved_fingerprint=account.get("fingerprint"),
        )

    def _load_accounts(self) -> dict[str, dict[str, str | None]]:
        if self._accounts_file is None or not self._accounts_file.exists():
            return {}
        try:
            raw = json.loads(self._accounts_file.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        loaded: dict[str, dict[str, str | None]] = {}
        for agent_id, row in raw.items():
            if not isinstance(agent_id, str) or not isinstance(row, dict):
                continue
            plan = row.get("plan")
            fingerprint = row.get("fingerprint")
            loaded[agent_id] = {
                "plan": plan if isinstance(plan, str) else None,
                "fingerprint": fingerprint if isinstance(fingerprint, str) else None,
            }
        return loaded

    def _set_account(self, id: str, plan: str | None, fingerprint: str | None) -> None:
        if plan is None and fingerprint is None:
            self._accounts.pop(id, None)
        else:
            self._accounts[id] = {"plan": plan, "fingerprint": fingerprint}

    def _save_accounts(self) -> None:
        if self._accounts_file is None:
            return
        try:
            if self._accounts:
                _write_private_file(self._accounts_file, json.dumps(self._accounts, indent=1) + "\n")
            else:
                self._accounts_file.unlink(missing_ok=True)
        except OSError:
            pass

    def _ensure_keychain(self) -> KeychainStore | None:
        if self._keychain is None:
            with suppress(KeychainError):
                self._keychain = KeychainStore()
        return self._keychain

    def _has_endpoint_key(self, keychain_ref: str) -> bool:
        store = self._ensure_keychain()
        if store is None:
            return False
        try:
            return store.has(keychain_ref)
        except (KeychainError, ValueError):
            return False

    def _endpoint_info(self, endpoint: AgentEndpoint, *, has_key: bool | None = None) -> AgentInfo:
        key_saved = self._has_endpoint_key(endpoint.keychain_ref) if has_key is None else has_key
        try:
            safe_url: str | None = validate_endpoint_url(endpoint.base_url)
        except EndpointURLError:
            safe_url = None
        protocol: EndpointProtocol | None = (
            endpoint.protocol if endpoint.protocol in ("openai", "anthropic") else None
        )
        ready = key_saved and safe_url is not None and protocol is not None
        return AgentInfo(
            id=endpoint.id,
            name=endpoint.name,
            kind="api",
            state="ready" if ready else "problem",
            detail=None if ready else words.ENDPOINT_NOT_CONFIGURED if key_saved else words.ENDPOINT_MISSING_KEY,
            protocol=protocol,
            base_url=safe_url,
            has_key=key_saved,
            default_model=endpoint.default_model,
            models=_endpoint_models(endpoint),
        )

    def _env_for(self, known: _Known, path: str) -> dict[str, str]:
        if known.info.kind == "account":
            return {**surroundings(path, isolated=True), **(known.account_env or {})}
        return surroundings(path)

    def _check_custom_id(self, id: str, kind: str) -> None:
        if id == LOCAL_AGENT or id in ADAPTERS:
            raise ValueError(f"Agent ID is reserved: {id}")
        old = self._known.get(id)
        if old is not None and old.info.kind != kind:
            raise ValueError(f"Agent ID already belongs to another kind: {id}")

    def _replace_known(self, id: str, new: _Known) -> None:
        old = self._known.get(id)
        self._known[id] = new
        if old is None:
            return
        if old.check is not None:
            old.check.cancel()
        if old.info.kind != new.info.kind or old.account_env != new.account_env:
            self._sign_ins.drop(id)
            if old.info.kind == "account":
                self._forget_account_state(id)

    def _forget_account_state(self, id: str) -> None:
        self.pacer.forget(id)
        had_account = id in self._accounts
        self._set_account(id, None, None)
        if had_account:
            self._save_accounts()

    async def load(self, db: Database, *, keychain: KeychainStore | None = None) -> None:
        """Load persisted accounts, custom ACP agents, and custom endpoints from SQLite."""
        if keychain is not None:
            self._keychain = keychain
        for account in await db.list_agent_accounts():
            try:
                self.add_account(account, restore_saved=True)
            except ValueError:
                continue
        for acp in await db.list_agent_acp():
            try:
                self.add_acp(acp)
            except ValueError:
                continue
        endpoints = await db.list_agent_endpoints()
        if endpoints:
            self._ensure_keychain()
        for endpoint in endpoints:
            has_key = await asyncio.to_thread(self._has_endpoint_key, endpoint.keychain_ref)
            try:
                self.upsert_endpoint(endpoint, has_key=has_key)
            except ValueError:
                continue

    def add_account(self, account: AgentAccount, *, restore_saved: bool = False) -> AgentInfo:
        """Register an isolated account entry for probing and sign-in."""
        self._check_custom_id(account.id, "account")
        spec = ADAPTERS.get(account.kind)
        if spec is None or spec.account_env is None:
            raise ValueError(f"Unsupported account kind: {account.kind}")
        env_vars = account_env_for(account.kind, account.env_dir)
        old = self._known.get(account.id)
        use_saved = restore_saved and (
            old is None or (old.info.kind == "account" and old.account_env == env_vars)
        )
        saved = self._accounts.get(account.id) if use_saved else None
        usage = (
            [AgentUsage(**row) for row in self.pacer.readings(account.id, time.time())]
            if use_saved
            else []
        )
        info = AgentInfo(
            id=account.id,
            name=spec.name,
            kind="account",
            parent_id=account.kind,
            label=account.label,
            usage=usage,
            update_command=spec.update_command,
            supports_helpers=spec.supports_helpers,
        )
        self._replace_known(
            account.id,
            _Known(
                info,
                saved_plan=saved.get("plan") if saved else None,
                saved_fingerprint=saved.get("fingerprint") if saved else None,
                account_env=env_vars,
            ),
        )
        return info

    def add_acp(self, acp: AgentAcp) -> AgentInfo:
        """Register a custom ACP agent entry for probing."""
        self._check_custom_id(acp.id, "acp")
        info = AgentInfo(
            id=acp.id,
            name=acp.name,
            kind="acp",
        )
        self._replace_known(
            acp.id,
            _Known(
                info,
                program_path=acp.command,
                acp_args=tuple(acp.args),
            ),
        )
        return info

    def upsert_endpoint(
        self, endpoint: AgentEndpoint, *, has_key: bool | None = None
    ) -> AgentInfo:
        """Register or update a custom HTTP endpoint entry without probing it."""
        self._check_custom_id(endpoint.id, "api")
        info = self._endpoint_info(endpoint, has_key=has_key)
        self._replace_known(endpoint.id, _Known(info, checked_at=time.monotonic(), keychain_ref=endpoint.keychain_ref))
        return info

    async def _remove_known(self, id: str, kind: str) -> bool:
        known = self._known.get(id)
        if known is None or known.info.kind != kind:
            return False
        self._known.pop(id, None)
        if kind == "account":
            self._forget_account_state(id)
        sign_in_task = self._sign_ins.task_of(id)
        self._sign_ins.drop(id)
        if known.check is not None:
            known.check.cancel()
            await asyncio.gather(known.check, return_exceptions=True)
        if sign_in_task is not None:
            await self._sign_ins.stop_task(id, sign_in_task)
        return True

    async def remove_account(self, id: str) -> bool:
        return await self._remove_known(id, "account")

    async def remove_acp(self, id: str) -> bool:
        return await self._remove_known(id, "acp")

    async def remove_endpoint(self, id: str) -> bool:
        return await self._remove_known(id, "api")

    def _refresh_search_path(self) -> bool:
        if has_agents_override():
            return False
        now = time.monotonic()
        if (
            self._path_refreshed_at is not None
            and now - self._path_refreshed_at < _MISS_REFRESH_SECONDS
        ):
            return False
        self._path_refreshed_at = now
        forget_search_path()
        return True

    # What there is

    async def _discover(self, path: str | None = None) -> None:
        """Adds allowlisted optional built-in agents found on the search path."""
        if path is None:
            path = await search_path()
        now = time.time()
        for spec in ADAPTERS.values():
            if spec.always_shown or spec.id in self._known:
                continue
            if find_places(spec.program, path):
                self._known[spec.id] = self._make_known(spec, now)

    async def _ensure_known(self, id: str) -> _Known | None:
        """Discovers an installed optional built-in agent when it is not known yet."""
        known = self._known.get(id)
        if known is None and id in ADAPTERS:
            await self._discover()
            known = self._known.get(id)
            if known is None and self._refresh_search_path():
                await self._discover()
                known = self._known.get(id)
        return known

    async def knows(self, id: str) -> bool:
        """Whether an agent with this id is known, discovering installed built-ins on demand."""
        return await self._ensure_known(id) is not None

    async def release(self, id: str) -> updates.Offer | None:
        if id not in updates.SUPPORTED:
            return None
        known = await self._checked(id)
        if not known.place or known.place.app or not known.info.version:
            return None
        self.offers.pop(id, None)
        offer = await updates.check(id, ADAPTERS[id].program, known.place.program, known.info.version, await search_path())
        if offer and updates.version(offer.latest) > updates.version(offer.current):
            self.offers[id] = offer
        return offer

    def offers_model(self, agent_id: str, model_id: str) -> bool:
        return any(
            info.id == agent_id and info.state == "ready"
            and (model_id == info.default_model or any(model.id == model_id for model in info.models))
            for info in self.infos()
        )

    def infos(self) -> list[AgentInfo]:
        """What is known now. Checks again in the background when that is old."""
        for id, known in list(self._known.items()):
            if known.info.kind != "api" and known.is_older_than(_FRESH_SECONDS):
                self._begin(id)
        return [info for id in list(self._known) if (info := self._info(id)) is not None]

    async def look(self, *, again: bool = False, in_view: bool = False) -> list[AgentInfo]:
        """The same for a person. What was installed, updated or removed since is noticed at once.
        `in_view` says that they have the list of agents open."""
        if again:
            self._path_refreshed_at = time.monotonic()
            forget_search_path()
        path = await search_path()
        await self._discover(path)
        if again:
            for id, known in list(self._known.items()):
                # Pressed twice, the first check goes on. Otherwise it would never come to an end.
                if known.info.kind != "api" and not known.is_checked_now:
                    self.recheck(id)
        self.infos()
        for id, known in list(self._known.items()):
            if known.info.kind == "api" or known.is_checked_now:
                continue
            if await self._has_changed(id, path):
                self.recheck(id)
            elif in_view and (fresh := _FRESH_IN_VIEW.get("signed_out" if known.waiting_for_app else known.info.state)):
                if known.is_older_than(max(fresh, known.took * _PAUSE_TIMES)):
                    self._begin(id)
        if in_view:
            # Plans are used elsewhere, too: in the apps of the makers, in Terminal, on another Mac.
            for id in list(self._known):
                self.refresh_limits(id)
        return [info for id in list(self._known) if (info := self._info(id)) is not None]

    async def settled(self) -> list[AgentInfo]:
        """The same, once everything is checked."""
        await self._discover()
        self.infos()
        while pending := set(self._tasks):
            await asyncio.wait(pending)
        return [info for id in list(self._known) if (info := self._info(id)) is not None]

    def recheck(self, id: str) -> None:
        """Something has happened to it, so what is known no longer counts. Only one that was ready
        is taken for ready until something else is found."""
        known = self._known.get(id)
        if known is None or known.info.kind == "api":
            return
        if known.check is not None:
            known.check.cancel()
            known.check = None
        if known.info.state != "ready":
            known.info = AgentInfo(
                id=id,
                name=known.info.name,
                usage=known.info.usage,
                usage_at=known.info.usage_at,
                kind=known.info.kind,
                parent_id=known.info.parent_id,
                label=known.info.label,
                protocol=known.info.protocol,
                base_url=known.info.base_url,
                has_key=known.info.has_key,
                update_command=known.info.update_command,
                supports_helpers=known.info.supports_helpers,
            )
        self._begin(id)

    async def close(self) -> None:
        await self._sign_ins.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)

    def _info(self, id: str) -> AgentInfo | None:
        known = self._known.get(id)
        if known is None:
            return None
        reads = known.limits is not None and not known.limits.done()
        return known.info.model_copy(update={"sign_in": self._sign_ins.of(id), "reads_usage": reads})

    async def _has_changed(self, id: str, path: str | None = None) -> bool:
        known = self._known.get(id)
        if known is None or known.info.kind == "api":
            return False
        if known.info.kind == "acp":
            return path_marks(known.program_path or "") != known.marks
        program = _PROGRAMS.get(known.info.parent_id or id)
        if program is None:
            return False
        if path is None:
            path = await search_path()
        if self._known.get(id) is not known:
            return True
        return marks_of(program, path) != known.marks

    def _start(self, work: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _begin(self, id: str) -> None:
        known = self._known.get(id)
        if known is not None and known.info.kind != "api" and not known.is_checked_now:
            known.check = self._start(self._check(id))

    async def _check(self, id: str) -> None:
        """The first copy that can be used is taken, also when nobody is signed in to it yet."""
        known = self._known.get(id)
        if known is None or known.info.kind == "api":
            return
        if known.info.kind == "acp":
            program_path = known.program_path or ""
            path = await search_path()
            async with self._probe_limit:
                if self._known.get(id) is not known:
                    return
                began = time.monotonic()
                env = self._env_for(known, path)
                marks = path_marks(program_path)
                if Path(program_path).is_file() and os.access(program_path, os.X_OK):
                    place: Place | None = Place(program_path)
                    info = await check(
                        id,
                        place,
                        env,
                        kind="acp",
                        name=known.info.name,
                        acp_args=known.acp_args,
                        version_optional=True,
                    )
                else:
                    info, place = missing(id, None, kind="acp", name=known.info.name), None
                if self._known.get(id) is not known:
                    return
                known.info, known.place, known.marks = info, place, marks
                known.checked_at = time.monotonic()
                known.took = known.checked_at - began
            return
        spec_id = known.info.parent_id or id
        name = _PROGRAMS.get(spec_id)
        if name is None:
            return
        path = await search_path()
        async with self._probe_limit:
            if self._known.get(id) is not known:
                return
            began = time.monotonic()
            env, marks = self._env_for(known, path), marks_of(name, path)
            info = missing(
                id,
                find_old_app(name),
                parent_id=known.info.parent_id,
                label=known.info.label,
                kind=known.info.kind,
            )
            place = None
            waiting = False
            for other in find_places(name, path):
                found = await check(
                    id,
                    other,
                    env,
                    parent_id=known.info.parent_id,
                    label=known.info.label,
                    kind=known.info.kind,
                    account_env=known.account_env,
                )
                if id in updates.SUPPORTED and not other.app and found.version:
                    found.can_check_update = True
                if found.state == "ready":
                    info, place = found, other
                    break
                if found.state == "signed_out" and other.app:
                    waiting = True
                if place is None or (found.state == "signed_out" and info.state != "signed_out"):
                    info, place = found, other
            known.waiting_for_app = waiting
            if self._known.get(id) is not known:
                return
            fresh_usage = list(info.usage)
            plan_changed = (
                known.saved_plan is not None
                and info.plan is not None
                and info.plan != known.saved_plan
            )
            account_changed = (
                known.saved_fingerprint is not None
                and info._account_fingerprint is not None
                and info._account_fingerprint != known.saved_fingerprint
            )
            if info.state == "signed_out" or plan_changed or account_changed or (known.place and known.place != place):  # Whoever signs in next may be somebody else.
                self.pacer.forget(id)
                known.generation += 1
                known.limits_at = None
                if info.state == "signed_out":
                    known.saved_plan = None
                    known.saved_fingerprint = None
                else:
                    known.saved_plan = info.plan
                    known.saved_fingerprint = info._account_fingerprint
                self._set_account(id, known.saved_plan, known.saved_fingerprint)
                self._save_accounts()
            else:
                now_ts = time.time()
                kept_usage = [u for u in known.info.usage if not u.resets_at or u.resets_at > now_ts]
                if not fresh_usage:
                    info.usage, info.usage_at = kept_usage, known.info.usage_at
                if info.plan is not None or info._account_fingerprint is not None:
                    next_plan = info.plan if info.plan is not None else known.saved_plan
                    next_fp = (
                        info._account_fingerprint
                        if info._account_fingerprint is not None
                        else known.saved_fingerprint
                    )
                    if (next_plan, next_fp) != (known.saved_plan, known.saved_fingerprint):
                        known.saved_plan = next_plan
                        known.saved_fingerprint = next_fp
                        self._set_account(id, next_plan, next_fp)
                        self._save_accounts()
            known.info, known.place, known.marks = info, place, marks
            known.checked_at = time.monotonic()
            known.took = known.checked_at - began
            if info.state == "ready":
                if fresh_usage:
                    known.limits_at, info.usage_at = time.monotonic(), time.time()
                    self.pacer.saw(id, [u.model_dump() for u in fresh_usage], info.usage_at)
                self._sign_ins.drop(id)
                # Codex has just said it, or could not.
                if spec_id != "codex":
                    self.refresh_limits(id, force=True)

    def refresh_limits(self, id: str, *, force: bool = False) -> None:
        """Asks again what is left of a plan, in the background and at most once a minute."""
        known = self._known.get(id)
        if known is None or (known.info.parent_id or id) not in _TELL_LIMITS:
            return
        if known.info.state != "ready" or known.place is None:
            return
        if known.limits is not None and not known.limits.done():
            return
        now = time.monotonic()
        if not force and known.limits_at is not None and now - known.limits_at < _LIMITS_FRESH_SECONDS:
            return
        known.limits_at = now
        known.limits = self._start(self._read_limits(id, known, known.place, known.generation))

    async def _read_limits(self, id: str, known: _Known, place: Place, generation: int) -> None:
        ask = {"claude": claude_limits, "codex": codex_limits, "antigravity": antigravity_limits}
        env = self._env_for(known, await search_path())
        found = await ask[known.info.parent_id or id](known.info, place, env)
        # Somebody else may have signed in since.
        if not found or self._known.get(id) is not known or known.generation != generation:
            return
        known.info.usage, known.info.usage_at = found, time.time()
        # When the limit of one model is reached, the plan still has something for all others.
        whole = [u.model_dump() for u in found if not u.is_for_one_model]
        self.pacer.saw(id, whole, known.info.usage_at)

    async def _checked(self, id: str, *, even_ready: bool = False) -> _Known:
        """What is true at this moment, for something that is to be done with it."""
        known = await self._ensure_known(id)
        if known is None:
            if spec := ADAPTERS.get(id):
                raise AgentProblem(words.not_on_this_mac(spec.name))
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        if known.info.kind == "api":
            return known
        if known.info.state == "missing":
            self._refresh_search_path()
        changed = False
        if not even_ready and known.info.state == "ready":
            changed = await self._has_changed(id)
        current = self._known.get(id)
        if current is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        if current.info.kind == "api":
            return current
        if current is not known or even_ready or current.info.state != "ready" or changed:
            self._begin(id)
        while (
            (current := self._known.get(id)) is not None
            and current.check is not None
            and not current.check.done()
        ):
            await asyncio.wait({current.check})
        known = self._known.get(id)
        if known is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        return known

    # Signing in

    async def sign_in(self, id: str, on: Where) -> AgentInfo:
        """Starts the maker's own way. If that is not possible, it raises an `AgentProblem` that
        says why."""
        # Somebody may have signed out in Terminal a moment ago.
        known = await self._checked(id, even_ready=True)
        info = known.info
        if info.state == "ready":
            raise AgentProblem(words.already_signed_in(info.name))
        if known.place is None or info.state != "signed_out" or not info.sign_in_on:
            raise AgentProblem(info.detail or words.does_not_answer(info.name))
        if on not in info.sign_in_on:
            raise AgentProblem(words.only_on_the_mac(info.name))
        path = await search_path()
        current = self._known.get(id)
        if current is not known or current.place is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        env = self._env_for(current, path)
        started = await self._sign_ins.start(
            id,
            current.place.program,
            env,
            on,
            way_id=current.info.parent_id or id,
            still_current=lambda: self._known.get(id) is current,
        )
        if started is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        latest_known = self._known.get(id)
        if (
            latest_known is None
            or latest_known.info.kind != current.info.kind
            or latest_known.account_env != current.account_env
        ):
            await self._sign_ins.stop_task(id, started)
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        latest = self._info(id)
        if latest is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        return latest

    async def questions(self, id: str) -> tuple[str, str, str]:
        """Name, command and path of one whose sign-in asks questions of its own. It is the
        program that was looked at, whatever else has its name."""
        known = await self._checked(id, even_ready=True)
        info = known.info
        if info.state == "ready":
            raise AgentProblem(words.already_signed_in(info.name))
        if known.place is None or info.state != "signed_out" or not info.sign_in_asks:
            raise AgentProblem(info.detail or words.does_not_answer(info.name))
        command = shlex.join([known.place.program, *SIGN_IN[info.parent_id or id]])
        if known.account_env:
            command = f"{env_prefix(known.account_env)} {command}"
        return info.name, command, await search_path()

    async def stop_signing_in(self, id: str) -> AgentInfo:
        if self._known.get(id) is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        await self._sign_ins.stop(id)
        info = self._info(id)
        if info is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        return info

    # Working

    def fast_description(self, id: str, model: str) -> str | None:
        info = self._info(id)
        if not info or (info.parent_id or id) != "codex":
            return None
        chosen = model if model not in ("", "default") else info.default_model
        return next((m.fast_description for m in info.models if m.id == chosen), None)

    def efforts_of(self, id: str, model_id: str) -> list[str] | None:
        """Levels of a model of this agent, or `None` when they are not known yet."""
        known = self._known.get(id)
        if known is None or known.info.state != "ready":
            return None
        info = known.info
        if words.TELLS_NO_MODELS in info.notes:
            return None
        wanted = model_id if model_id not in ("", "default") else "default"
        model = next((m for m in info.models if m.id == wanted), None)
        if model is None and wanted == "default":
            model = next((m for m in info.models if m.id == info.default_model), None)
        return list(model.efforts) if model is not None else None

    async def driver(self, id: str, turn: AgentTurn, ref: str | None, *, preparing: bool = False) -> Driver:
        known = await self._checked(id)
        if known.info.kind == "api":
            # run_agent handles HTTP sessions before asking for a program driver.
            raise AgentProblem(known.info.detail or words.ENDPOINT_NOT_READY)
        name = known.info.name
        if known.info.state == "signed_out":
            raise AgentProblem(words.sign_in_first(name))
        if known.info.state != "ready" or known.place is None:
            raise AgentProblem(known.info.detail or words.does_not_answer(name))
        path = await search_path()
        current = self._known.get(id)
        if current is not known or current.place is None:
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        busy = self.updating.get(current.info.parent_id or id)
        if busy and busy():
            raise AgentProblem(words.AGENT_NOT_AVAILABLE)
        program, env = current.place.program, self._env_for(current, path)
        spec = ADAPTERS.get(current.info.parent_id or id)
        if not (os.path.isfile(program) and os.access(program, os.X_OK)):
            # Desktop apps such as Claude swap their bundled binary slot at runtime; re-discover instead of reusing a dead path.
            fresh = find_places(spec.program, path) if spec is not None else []
            if fresh:
                current.place = fresh[0]
                program = fresh[0].program
        if isinstance(turn, AgentTurn):
            env.update(await turn.widget_environment())
            turn.program_version = (program, current.generation, current.marks, current.acp_args)

        generation = current.generation

        def note(usage: list[dict[str, Any]]) -> None:
            if not usage or self._known.get(id) is not current or current.generation != generation or current.info.state != "ready":
                return
            named = {u["name"] for u in usage}
            # A turn says nothing about the limits of other models.
            others = [u for u in current.info.usage if u.is_for_one_model and u.name not in named]
            current.info.usage = [*(AgentUsage(**u) for u in usage), *others]
            current.info.usage_at = time.time()
            self.pacer.saw(id, usage, current.info.usage_at)

        def note_limit(until: float | None) -> None:
            if self._known.get(id) is not current or current.generation != generation:
                return
            self.pacer.said_no(id, until, time.time())

        def efforts_of(model_id: str) -> list[str] | None:
            return self.efforts_of(id, model_id)

        def then_refresh(driver: Driver) -> Driver:
            """What the turn has used is known as soon as it is over."""
            if preparing:
                return driver
            close = driver.close

            async def close_and_refresh() -> None:
                await close()
                self.refresh_limits(id)

            driver.close = close_and_refresh  # type: ignore[method-assign]
            return driver

        if isinstance(turn, AgentTurn) and turn.use_prepared:
            if waiting := await turn._runner.early.take(turn, env, ref):
                if id == "antigravity":
                    self.refresh_limits(id)
                return then_refresh(waiting)

        spec = ADAPTERS.get(current.info.parent_id or id)
        if spec is not None and spec.driver_kind == "claude":
            return then_refresh(ClaudeCode(program, env, turn, ref, note, efforts_of, note_limit=note_limit))
        if spec is not None and spec.driver_kind == "codex":
            return then_refresh(Codex(program, env, turn, ref, note, efforts_of, note_limit=note_limit))
        if spec and spec.driver_kind in ("pi", "muse"):
            from .native import Native

            return Native(program, env, turn, muse=spec.id == "muse", profiles=_numbers(current.info) >= (1, 4, 6))
        acp_args = (
            current.acp_args
            if current.acp_args is not None
            else (spec.acp_args if spec is not None else ("acp",))
        )
        acp = AcpAgent(
            [program, *acp_args], name, words.sign_in_first(name), env, turn, ref, efforts_of,
            fx_version=_numbers(current.info) if spec and spec.id == "fx" else None,
            apps=(current.info.parent_id or id) == "antigravity",
            provider=current.info.parent_id or id,
        )
        if (current.info.parent_id or id) == "antigravity":
            if not preparing:
                self.refresh_limits(id)
            return then_refresh(acp)
        return acp
