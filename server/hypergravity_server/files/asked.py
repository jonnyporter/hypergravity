"""An agent asks the person for a key. The value goes into `.env`, and the agent hears only that it is there."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from .. import words
from . import env
from .finding import project_folder
from .keys import Keys
from .pages import Place
from .spots import Refused, plain
from .where import files_with_keys, made_from

if TYPE_CHECKING:
    from ..agent import AgentRunner

logger = logging.getLogger(__name__)


@dataclass
class _Pending:
    """One open question for a key. Never holds a value."""

    session_id: str
    name: str
    waiters: list[asyncio.Future[str]] = field(default_factory=list)
    card: dict[str, Any] | None = None
    id: str = ""
    path: str = ".env"
    workspace_path: str = ""
    opening: asyncio.Task[None] | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    done: bool = False
    cancelled: bool = False


class Asked:
    """Open requests from agents for keys, one card per name in each session."""

    def __init__(self, agent: AgentRunner, keys: Keys) -> None:
        self._agent = agent
        self._keys = keys
        self._cards: dict[str, _Pending] = {}
        self._by_session: dict[str, dict[str, _Pending]] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        self._agent.broadcaster.on_connect = self._on_connect

    def waiting(self, session_id: str) -> list[dict[str, Any]]:
        return [
            dict(pending.card)
            for pending in self._by_session.get(session_id, {}).values()
            if not pending.done and pending.card is not None
        ]

    def has_live_waiter(self, id: str) -> bool:
        pending = self._cards.get(id)
        return (
            pending is not None
            and not pending.done
            and pending.card is not None
            and any(not waiter.done() for waiter in pending.waiters)
        )

    def _on_connect(self, session_id: str) -> list[dict[str, Any]]:
        return [{"type": "secret_required", "secret": card} for card in self.waiting(session_id)]

    async def ask(self, session_id: str, name: str, why: str, who: str | None = None) -> str:
        """Asks the person for a value for `name` and returns only whether it is in the file now."""
        if not env.may_be_new(name) or env.is_risky(name):
            return self._agent.nets.out_of(session_id, "This name can’t be asked for.")

        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        existing = self._by_session.get(session_id, {}).get(name)
        if existing is not None and not existing.done:
            pending = existing
            pending.waiters.append(fut)
        else:
            pending = _Pending(session_id=session_id, name=name, waiters=[fut])
            self._by_session.setdefault(session_id, {})[name] = pending
            task = asyncio.create_task(self._open(pending, why, who))
            pending.opening = task
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        try:
            return self._agent.nets.out_of(session_id, await fut)
        except asyncio.CancelledError:
            cancelled_id: str | None = None
            if fut in pending.waiters:
                pending.waiters.remove(fut)
            if not pending.done and not pending.waiters:
                pending.done = True
                if pending.opening is not None and not pending.opening.done():
                    pending.opening.cancel()
                if pending.card is not None and not pending.cancelled:
                    pending.cancelled = True
                    cancelled_id = pending.id
                self._drop(pending)
            if cancelled_id is not None:
                await self._agent.broadcaster.broadcast(
                    session_id, {"type": "secret_cancelled", "id": cancelled_id}
                )
            raise

    async def _open(self, pending: _Pending, why: str, who: str | None) -> None:
        try:
            session = await self._agent.db.get_session(pending.session_id)
            if session is None:
                await self._fail(pending, "Session not found.")
                return
            place = Place(session.workspace_path, session)
            try:
                root = await asyncio.to_thread(project_folder, place)
            except Refused as exc:
                await self._fail(pending, exc.detail)
                return
            folders = [folder for folder in (session.workspace_path, session.copy_of) if folder]
            if not self._agent.nets.knows(pending.session_id):
                await self._agent.nets.begin(pending.session_id, *folders)
            seen_in = await self._keys.seen_in(session.workspace_path, pending.name)
            path = await _path_for(root, seen_in)
            # Scrub `why` so no known secret enters the card event.
            reason = self._agent.nets.out_of(pending.session_id, why.strip())
            card = {
                "id": str(uuid.uuid4()),
                "name": pending.name,
                "why": reason,
                "who": who,
                "path": path,
                "seen_in": seen_in,
            }
            async with pending.lock:
                if pending.done:
                    return
                pending.id = card["id"]
                pending.path = path
                pending.workspace_path = session.workspace_path
                pending.card = card
                self._cards[pending.id] = pending
                # Broadcast under the lock so `secret_cancelled` can never overtake `secret_required`.
                await self._agent.broadcaster.broadcast(
                    pending.session_id, {"type": "secret_required", "secret": dict(card)}
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Could not open request for %s: %s", pending.name, type(exc).__name__)
            await self._fail(pending, "Could not ask for this key.")

    async def _fail(self, pending: _Pending, message: str) -> None:
        async with pending.lock:
            if pending.done:
                return
            pending.done = True
            self._drop(pending)
            _resolve(pending, message)

    async def answer(self, id: str, value: str | None = None, *, refused: bool = False) -> None:
        """Writes the person's value into `.env` without sending it elsewhere, or declines the request."""
        pending = self._cards.get(id)
        if pending is None:
            raise Refused(404, words.NO_SUCH_SECRET)

        cancel_id: str | None = None
        stale_error: Refused | None = None
        async with pending.lock:
            if pending.done or self._cards.get(id) is not pending or pending.card is None:
                raise Refused(404, words.NO_SUCH_SECRET)
            if refused:
                pending.done = True
                self._drop(pending)
                _resolve(pending, "The person said no.")
                if not pending.cancelled:
                    pending.cancelled = True
                    cancel_id = pending.id
            else:
                clean = "" if value is None else env.as_given(pending.name, value)
                if not clean:
                    raise Refused(422, words.EMPTY_SECRET)
                session = await self._agent.db.get_session(pending.session_id)
                if pending.done:
                    raise Refused(404, words.NO_SUCH_SECRET)
                if session is None or session.workspace_path != pending.workspace_path:
                    pending.done = True
                    self._drop(pending)
                    _resolve(
                        pending,
                        "Session not found." if session is None else "Workspace changed before the person answered.",
                    )
                    if not pending.cancelled:
                        pending.cancelled = True
                        cancel_id = pending.id
                    stale_error = Refused(
                        404, "Session not found" if session is None else words.NO_SUCH_SECRET
                    )
                else:
                    place = Place(session.workspace_path, session)

                    def may(known: env.Env, name: str) -> bool:
                        if name not in known.last and not env.may_be_new(name):
                            raise Refused(400, words.NOT_A_NAME_FOR_KEYS)
                        return known.value(name) in (None, "", clean)

                    # Check and write atomically under Files.lock so an empty line is filled without
                    # overwriting a non-empty value written concurrently.
                    await self._keys._put_in(place, pending.path, {pending.name: clean}, [], may, ())
                    folders = [folder for folder in (session.workspace_path, session.copy_of) if folder]
                    await self._agent.nets.begin(pending.session_id, *folders)
                    pending.done = True
                    self._drop(pending)
                    _resolve(pending, f"It is in {pending.path} now.")
                    if not pending.cancelled:
                        pending.cancelled = True
                        cancel_id = pending.id

        if cancel_id is not None:
            await self._agent.broadcaster.broadcast(
                pending.session_id, {"type": "secret_cancelled", "id": cancel_id}
            )
        if stale_error is not None:
            raise stale_error

    def cancel_for_session(
        self, session_id: str, reason: str = "Stopped before the person answered."
    ) -> list[str]:
        """Synchronously cancels every currently open card of `session_id` and returns IDs to broadcast."""
        items = list(self._by_session.pop(session_id, {}).values())
        cancelled: list[str] = []
        for pending in items:
            if pending.done:
                continue
            pending.done = True
            if pending.opening is not None and not pending.opening.done():
                pending.opening.cancel()
            if pending.id:
                self._cards.pop(pending.id, None)
            if pending.card is not None and not pending.cancelled:
                pending.cancelled = True
                cancelled.append(pending.id)
            _resolve(pending, reason)
        return cancelled

    async def stop(self, session_id: str) -> None:
        """Takes away every open card of `session_id` when the run stops or ends."""
        for cancelled_id in self.cancel_for_session(session_id):
            await self._agent.broadcaster.broadcast(
                session_id, {"type": "secret_cancelled", "id": cancelled_id}
            )

    async def close(self) -> None:
        for session_id in list(self._by_session):
            await self.stop(session_id)
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _drop(self, pending: _Pending) -> None:
        if pending.id:
            self._cards.pop(pending.id, None)
        by_name = self._by_session.get(pending.session_id)
        if by_name is not None and by_name.get(pending.name) is pending:
            del by_name[pending.name]
            if not by_name:
                self._by_session.pop(pending.session_id, None)


def _resolve(pending: _Pending, message: str) -> None:
    for waiter in pending.waiters:
        if not waiter.done():
            waiter.set_result(message)


async def _path_for(root: str, seen_in: dict[str, Any] | None) -> str:
    """The `.env` file that belongs to the folder where the key is read, or `.env` at the top."""
    kept = await files_with_keys(root)
    by_plain: dict[str, str] = {}
    for path in kept.paths:
        by_plain.setdefault(plain(path), path)
    folder = os.path.dirname(seen_in["path"]) if seen_in else ""
    while True:
        folder_plain = plain(folder)
        made = [
            made
            for path in kept.examples
            if plain(os.path.dirname(path)) == folder_plain and (made := made_from(path))
        ]
        usual = [*(f"{folder}/{name}" if folder else name for name in (".env", ".env.local")), *made]
        if there := next((by_plain[key] for path in usual if (key := plain(path)) in by_plain), None):
            return there
        if made or not folder:
            return made[0] if made else ".env"
        folder = os.path.dirname(folder)
