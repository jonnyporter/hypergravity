"""Answers one line for each request, as `docs-helper` does on the Mac: the same requests, answers, limits and reasons."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

from .objects import Document, Locked, TooLarge, Unreadable, text_of
from .pages import text_on
from .seeing import CannotSee, read_picture

_LARGEST_FILE = 250 * 1024 * 1024
_LONGEST_LINE = 16_384
_LONGEST_TEXT = 32_768
_MOST_AT_ONCE = 50
# Fewer letters than this and the page is a scan.
_HARDLY_ANY = 20
_FIRST_LOOK, _NEXT_LOOK = 180.0, 30.0


class Failure(Exception):
    """`invalid`, `unreadable`, `encrypted`, `limit`, `ocr` or `timeout`."""


def _contents(path: str) -> bytes:
    try:
        info = os.lstat(path)
        if not stat.S_ISREG(info.st_mode) or not info.st_size:
            raise Failure("unreadable")
        if info.st_size > _LARGEST_FILE:
            raise Failure("limit")
        return Path(path).read_bytes()
    except (OSError, ValueError) as exc:
        raise Failure("unreadable") from exc


class Work:
    def __init__(self) -> None:
        self._is_cold = True

    def answer(self, line: bytes) -> dict[str, Any]:
        try:
            asked = json.loads(line) if len(line) <= _LONGEST_LINE else None
        except ValueError:
            asked = None
        number = asked.get("id") if isinstance(asked, dict) else None
        if type(number) is not int:
            return {"id": 0, "why": "invalid"}
        try:
            return {"id": number, "ok": self._do(number, asked)}
        except Failure as why:
            return {"id": number, "why": str(why)}
        except Locked:
            return {"id": number, "why": "encrypted"}
        except (TooLarge, MemoryError):
            return {"id": number, "why": "limit"}
        except TimeoutError:
            return {"id": number, "why": "timeout"}
        except (Unreadable, ValueError, ArithmeticError, LookupError, TypeError, AttributeError, RecursionError):
            # Anybody can write such a file. One of them never ends the program.
            return {"id": number, "why": "unreadable"}

    def _do(self, number: int, asked: dict[str, Any]) -> dict[str, Any]:
        what, path = asked.get("do"), asked.get("path")
        if what not in ("pdf_info", "pdf_pages", "ocr_image") or not isinstance(path, str) or "\0" in path:
            raise Failure("invalid")
        if what == "ocr_image":
            _contents(path)
            return {"text": self._see(number, asked, path, None)}
        try:
            whole = Document.read(_contents(path))
        except Locked:
            if what == "pdf_info":
                return {"pages": 0, "encrypted": True}
            raise
        pages = whole.pages()
        if not pages:
            raise Failure("unreadable")
        if what == "pdf_info":
            title = text_of(whole.get(whole.look(whole.about.get("Info")), "Title"))
            return {"pages": len(pages), "encrypted": False, "title": title[:1024]}
        first = asked.get("start") or 1
        last = asked.get("end") or first
        if type(first) is not int or type(last) is not int or not 0 < first <= len(pages) or last < first:
            raise Failure("invalid")
        if last - first >= _MOST_AT_ONCE:
            raise Failure("limit")
        return {
            "pages": [self._page(number, asked, path, whole, pages, one) for one in range(first, min(last, len(pages)) + 1)],
            "total": len(pages),
        }

    def _page(
        self, number: int, asked: dict[str, Any], path: str, whole: Document, pages: list[dict[str, Any]], one: int
    ) -> dict[str, Any]:
        try:
            text = text_on(whole, pages[one - 1])
        except (Unreadable, ValueError, ArithmeticError, LookupError, TypeError, AttributeError, RecursionError):
            text = ""
        is_seen = asked.get("ocr") is True or len(text.strip()) < _HARDLY_ANY
        if is_seen:
            try:
                text = self._see(number, asked, path, one) or text
            except CannotSee:
                # A Linux without those programs. A page with a few letters is still a page.
                if asked.get("ocr") is True and not text.strip():
                    raise Failure("ocr") from None
                is_seen = False
        return {"page": one, "text": text[:_LONGEST_TEXT], "used_ocr": is_seen}

    def _see(self, number: int, asked: dict[str, Any], path: str, page: int | None) -> str:
        if asked.get("progress") is True:
            say({"id": number, "ocr_page": page or 1})
        patience, self._is_cold = _FIRST_LOOK if self._is_cold else _NEXT_LOOK, False
        try:
            return read_picture(path, page, patience=patience)
        except CannotSee:
            if page is None:
                raise Failure("ocr") from None
            raise


def say(answer: dict[str, Any]) -> None:
    sys.stdout.buffer.write(json.dumps(answer, ensure_ascii=True).encode() + b"\n")
    sys.stdout.buffer.flush()


def main() -> None:
    sys.setrecursionlimit(4000)
    work = Work()
    while line := sys.stdin.buffer.readline(_LONGEST_LINE + 2):
        whole = line
        while len(whole) > _LONGEST_LINE and not whole.endswith(b"\n") and whole:
            whole = sys.stdin.buffer.readline(_LONGEST_LINE + 2)
        if line.strip():
            say(work.answer(line))
