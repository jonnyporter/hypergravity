"""Stops what takes more of the processor than it may, also a loop that never ends."""

from __future__ import annotations

import ctypes
import signal
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager


def _stop(*_: object) -> None:
    raise TimeoutError


def expect_to_be_stopped() -> None:
    """To be called once, by a program that reads and does nothing else."""
    if hasattr(signal, "SIGPROF"):
        signal.signal(signal.SIGPROF, _stop)


@contextmanager
def at_most(seconds: float) -> Iterator[None]:
    """Raises a TimeoutError in what stands below after that many seconds of work. Nothing is counted with 0."""
    if not seconds:
        yield
    elif hasattr(signal, "setitimer"):
        try:
            signal.setitimer(signal.ITIMER_PROF, seconds)
            yield
        finally:
            signal.setitimer(signal.ITIMER_PROF, 0)
    else:
        yield from _watched(seconds)


def _watched(seconds: float) -> Iterator[None]:
    """Windows has no signal for this, so a thread looks at the time and has the error raised in the one that works."""
    worker, until = ctypes.c_ulong(threading.get_ident()), time.process_time() + seconds
    over, turn, was_told = threading.Event(), threading.Lock(), False

    def watch() -> None:
        nonlocal was_told
        while (left := until - time.process_time()) > 0:
            if over.wait(max(left, 0.02)):
                return
        with turn:
            if not over.is_set():
                was_told = True
                ctypes.pythonapi.PyThreadState_SetAsyncExc(worker, ctypes.py_object(TimeoutError))

    threading.Thread(target=watch, name="patience", daemon=True).start()
    try:
        yield
    finally:
        with turn:
            over.set()
        if was_told:  # It may not have come yet, and is for nobody else.
            ctypes.pythonapi.PyThreadState_SetAsyncExc(worker, None)
