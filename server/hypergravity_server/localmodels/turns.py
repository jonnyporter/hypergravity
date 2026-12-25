"""Who may use the loaded model. It writes one answer at a time.

A session in the middle of its work keeps the model while others wait. Otherwise the model would go
back and forth between two conversations with every step, or two models would push each other out of
memory. After a few minutes the others get their turn anyway.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import AsyncGenerator, AsyncIterator, Callable
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Turn:
    who: str
    model: str
    # Set by the one who had it: a tool runs now, and then it comes back for the next step.
    comes_back: bool = False


@dataclass
class _Waiting:
    turn: Turn
    called: asyncio.Future[None]


@dataclass(eq=False)
class _Stream:
    who: str
    events: AsyncGenerator[Any, None]
    owner: asyncio.Task[Any] | None = None
    ended: asyncio.Event = field(default_factory=asyncio.Event)


class Turns:
    # How long a session can keep the model while others wait.
    longest = 300.0

    def __init__(self, patience: Callable[[Turn, Turn], float]) -> None:
        """`patience` tells how many seconds the second one waits for the first to come back."""
        self._patience = patience
        self._now: Turn | None = None
        # The one in the middle of its work, and since when it has had the model without a break.
        self._last: Turn | None = None
        self._left_at = 0.0
        self._since = 0.0
        self._waiting: deque[_Waiting] = deque()
        self._timer: asyncio.TimerHandle | None = None
        self._streams: set[_Stream] = set()

    async def follow[T](self, who: str, events: AsyncGenerator[T, None]) -> AsyncIterator[T]:
        """A client may pause between words while it sends them to the phone."""
        stream = _Stream(who, events)
        self._streams.add(stream)
        try:
            async with aclosing(events):
                while stream in self._streams:
                    stream.owner = asyncio.current_task()
                    try:
                        event = await anext(events)
                    except StopAsyncIteration:
                        return
                    stream.owner = None
                    yield event
        finally:
            self._streams.discard(stream)
            stream.ended.set()

    async def stop(self, who: str | None = None) -> None:
        for stream in list(self._streams):
            if stream not in self._streams or (who is not None and stream.who != who):
                continue
            if stream.owner is not None:
                stream.owner.cancel()
                await stream.ended.wait()
            else:
                self._streams.discard(stream)
                await stream.events.aclose()
        if self._last and (who is None or self._last.who == who):
            self._last = None
        self._call_next()

    @property
    def is_taken(self) -> bool:
        return self._now is not None

    @property
    def others_wait(self) -> bool:
        return bool(self._waiting)

    def must_wait(self, who: str, model: str) -> bool:
        """Whether this one can't begin at once."""
        return self._now is not None or self._kept_from(Turn(who, model)) > 0 or (
            bool(self._waiting) and not self._is_back(who)
        )

    @asynccontextmanager
    async def take(self, who: str, model: str) -> AsyncIterator[Turn]:
        turn = Turn(who, model)
        if self.must_wait(who, model):
            waiting = _Waiting(turn, asyncio.get_running_loop().create_future())
            if self._is_back(who):
                self._waiting.appendleft(waiting)
            else:
                self._waiting.append(waiting)
            self._call_next()
            try:
                await waiting.called
            except asyncio.CancelledError:
                if waiting in self._waiting:
                    self._waiting.remove(waiting)
                    self._call_next()
                elif self._now is turn:
                    self._leave(turn)
                raise
        else:
            self._begin(turn)
        try:
            yield turn
        finally:
            self._leave(turn)

    def _is_back(self, who: str) -> bool:
        """Whether this is the session that the others are waiting for."""
        return self._last is not None and self._last.who == who and self._may_stay()

    def _may_stay(self) -> bool:
        return time.monotonic() - self._since < self.longest

    def _begin(self, turn: Turn) -> None:
        if self._last is None or self._last.who != turn.who:
            self._since = time.monotonic()
        self._now, self._last = turn, None

    def _leave(self, turn: Turn) -> None:
        self._now = None
        self._left_at = time.monotonic()
        self._last = turn if turn.comes_back else None
        self._call_next()

    def _kept_from(self, turn: Turn) -> float:
        """Seconds that this one still has to wait for the session that comes back."""
        last = self._last
        if last is None or last.who == turn.who or not self._may_stay():
            return 0.0
        until = min(self._since + self.longest, self._left_at + self._patience(last, turn))
        return max(0.0, until - time.monotonic())

    def _call_next(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        while self._now is None and self._waiting:
            next_one = min(self._waiting, key=lambda w: self._kept_from(w.turn))
            if (wait := self._kept_from(next_one.turn)) > 0:
                loop = asyncio.get_running_loop()
                self._timer = loop.call_later(wait, self._call_next)
                return
            self._waiting.remove(next_one)
            if not next_one.called.done():
                self._begin(next_one.turn)
                next_one.called.set_result(None)
