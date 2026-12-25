"""What an engine gave back, with the times somebody waiting for it would see."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Answer:
    first: float = 0.0  # seconds until the first word of any kind
    seconds: float = 0.0  # until the end
    prompt: int = 0  # tokens of the whole conversation
    kept: int | None = None  # of these, what was not read again, where the engine tells
    written: int = 0
    guessed: int | None = None
    thinking: str = ""
    text: str = ""
    calls: list[dict[str, str]] = field(default_factory=list)  # name, arguments (JSON), id

    @property
    def per_second(self) -> float:
        """Speed of writing after the first word."""
        return (self.written - 1) / (self.seconds - self.first) if self.seconds > self.first else 0.0

    def message(self) -> dict[str, Any]:
        """As the next step sends it back."""
        said: dict[str, Any] = {"role": "assistant", "content": self.text}
        if self.thinking:
            said["reasoning_content"] = self.thinking
        if self.calls:
            said["tool_calls"] = [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                for c in self.calls
            ]
        return said

    def figures(self) -> dict[str, Any]:
        whole = [json.loads(c["arguments"] or "{}") is not None for c in self.calls if _is_json(c["arguments"])]
        return {
            "first": round(self.first, 3), "seconds": round(self.seconds, 3), "prompt": self.prompt,
            "kept": self.kept, "written": self.written, "guessed": self.guessed,
            "per_second": round(self.per_second, 2),
            "calls": [c["name"] for c in self.calls], "broken_calls": len(self.calls) - len(whole),
        }


def _is_json(text: str) -> bool:
    try:
        json.loads(text or "{}")
    except ValueError:
        return False
    return True
