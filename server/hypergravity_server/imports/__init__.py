"""Read-only external conversation readers and path allowlists."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from .readers import (
    ALLOWED_SOURCES,
    ConversationRecord,
    RefusedPath,
    SourceScan,
    is_allowlisted_path,
    read_claude_conversations,
    read_codex_conversations,
    read_jsonl_conversation,
    read_pi_conversations,
)
from .t3code import (
    T3CODE_UNREADABLE_ERROR,
    read_t3code_conversations,
    read_t3code_db,
)

__all__ = [
    "ALLOWED_SOURCES",
    "T3CODE_UNREADABLE_ERROR",
    "ConversationRecord",
    "RefusedPath",
    "SourceScan",
    "is_allowlisted_path",
    "read_claude_conversations",
    "read_codex_conversations",
    "read_jsonl_conversation",
    "read_pi_conversations",
    "read_t3code_conversations",
    "read_t3code_db",
    "scan_all_sources",
]


def scan_all_sources(
    home: Path | None = None,
    *,
    skip: Mapping[str, tuple[int, int]] | None = None,
) -> dict[str, SourceScan]:
    """Scan all allowlisted local conversation sources without modifying external files."""
    return {
        "claude": read_claude_conversations(home, skip=skip),
        "codex": read_codex_conversations(home, skip=skip),
        "pi": read_pi_conversations(home, skip=skip),
        "t3code": read_t3code_conversations(home, skip=skip),
    }
