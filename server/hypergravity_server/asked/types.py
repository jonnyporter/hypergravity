"""What is kept about a check of finished work against the person's own words."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Answer = Literal["done", "partly", "missing", "unsure"]


class AskedPoint(BaseModel):
    """One wish, in the person's own words, and what became of it."""

    id: str
    quote: str
    message_id: str = ""
    answer: Answer = "unsure"
    note: str = ""
    # The place that shows it: a file (and line), or the name of a check or "reply".
    path: str = ""
    line: int | None = None
    place: str = ""
    set_aside: bool = False


class AskedExtra(BaseModel):
    """Something that changed although no point asked for it."""

    path: str
    text: str


class AskedCheck(BaseModel):
    state: str = "done"  # running, done, failed, cancelled
    agent_id: str = ""
    model_id: str = ""
    # What it was made from. The same key is never run twice.
    key: str = ""
    # The files and the person's words as they were. Another mark means that the answer is from before.
    files_mark: str = ""
    words_mark: str = ""
    is_stale: bool = False
    points: list[AskedPoint] = Field(default_factory=list)
    extra: list[AskedExtra] = Field(default_factory=list)
    # False when something may have been left unread. Then it never says that everything is there.
    complete: bool = True
    # Why it could not be done.
    problem: str = ""
    by_itself: bool = False
