"""Workspace-sandboxed 31-tool suite, git inspection, and OpenAI function schemas."""

from __future__ import annotations

import asyncio
import codecs
import difflib
import errno
import fnmatch
import hashlib
import inspect
import os
import re
import shutil
import signal
import subprocess
import stat
import sys
import threading
import unicodedata
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import platform, update_paths, words
from .computer.commands import steers_apps
from .computer.tools import COMPUTER_TOOLS, checked
from .config import get_config_path, get_db_path, is_config_file
from .files import disk
from .files import text as texts
from .files.hiding import CannotPutBack, has_secret, looks_like_env, looks_secret, names_only, put_back, seen
from .files.spots import Refused, find
from .guards import GuardSettings, reject_emptying_write
from .lifecycle import CommandRegistry
from .docs.tools import (
    DOC_APPROVAL_REQUIRED_TOOLS,
    DOC_READ_ONLY_TOOLS,
    DOC_TOOL_DEFINITIONS,
    DOC_TOOL_NAMES,
    commit_write_document,
    preview_write_document,
    read_document,
    validate_doc_tool_arguments,
    write_document,
)
from .platform.desktop import shell_for_scripts
from .platform.names import here
from .preview.browser_tools import (
    BROWSER_TOOL_NAMES,
    PREVIEW_INPUT_TOOL_NAMES,
    PREVIEW_LOOK_TOOL_NAMES,
    PREVIEW_TOOL_DEFINITIONS,
    PREVIEW_TOOL_NAMES,
    SIMULATOR_TOOL_NAMES,
    preview_tool_summary,
    validate_preview_tool_arguments,
)
from .starting import end_command, newest_path, own_group, startable

MAX_OUTPUT_CHARS = 16384
MAX_COMMAND_OUTPUT_BYTES = 64 * 1024
MAX_FILE_READ_BYTES = 256 * 1024
MAX_READ_LINES = 500
MAX_LIST_ENTRIES = 500
MAX_FIND_ENTRIES = 500
MAX_SEARCH_MATCHES = 100
MAX_UNTRACKED_DIFF_BYTES = 256 * 1024
MAX_SUBPROCESS_COLLECT_BYTES = 512 * 1024

SKIP_DIRS = {
    ".git",
    ".hypergravity",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".build",
    "DerivedData",
    ".DS_Store",
}

BROWSER_TOOLS = frozenset(BROWSER_TOOL_NAMES)
SIMULATOR_TOOLS = frozenset(SIMULATOR_TOOL_NAMES)
PREVIEW_TOOLS = frozenset(PREVIEW_TOOL_NAMES)
DOC_TOOLS = frozenset(DOC_TOOL_NAMES)

SUGGEST_RULE_TOOL_NAME = "suggest_rule"
SUGGEST_RULE_TARGETS: tuple[str, ...] = ("rule", "agents_md", "claude_md")
MAX_SUGGEST_SENTENCE_LEN = 1000
MAX_SUGGEST_DRAFT_LEN = 16000
MAX_SUGGEST_REASON_LEN = 500
_SUGGEST_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

READ_ONLY_TOOLS = frozenset(
    {
        "list_dir",
        "find_files",
        "read_file",
        "search_files",
        "git_status",
        "git_diff",
        "describe_tool",
        "use_skill",
        *PREVIEW_LOOK_TOOL_NAMES,
        *DOC_READ_ONLY_TOOLS,
        SUGGEST_RULE_TOOL_NAME,
    }
)
COORDINATION_TOOLS = frozenset({"update_plan", "update_focus", "ask_user", "ask_for_key"})
APPROVAL_REQUIRED_TOOLS = frozenset(
    {
        "edit_file",
        "write_file",
        "run_command",
        "web_search",
        "web_fetch",
        "call_tool",
        *PREVIEW_INPUT_TOOL_NAMES,
        *DOC_APPROVAL_REQUIRED_TOOLS,
    }
)
WEB_TOOLS = frozenset({"web_search", "web_fetch"})
ALL_TOOLS = READ_ONLY_TOOLS | COORDINATION_TOOLS | APPROVAL_REQUIRED_TOOLS

_SENSITIVE_ENV_EXACT = frozenset(
    {
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "HF_TOKEN",
        "HUGGING_FACE_HUB_TOKEN",
        "NPM_TOKEN",
        "PYPI_TOKEN",
        "TWINE_PASSWORD",
        "DOCKER_PASSWORD",
        "SLACK_TOKEN",
        "STRIPE_API_KEY",
        "GEMINI_API_KEY",
    }
)
_SENSITIVE_ENV_PREFIXES = (
    "AWS_",
    "GOOGLE_",
    "GCP_",
    "AZURE_",
    "HYPERGRAVITY_",
    "OPENAI_",
    "ANTHROPIC_",
    "GH_",
    "GITHUB_",
    "HF_",
)
_SENSITIVE_ENV_SUFFIXES = (
    "_API_KEY",
    "_SECRET",
    "_SECRET_KEY",
    "_ACCESS_TOKEN",
    "_AUTH_TOKEN",
    "_PRIVATE_KEY",
    "_PASSWORD",
)

_WORKSPACE_COMMIT_LOCKS_GUARD = threading.Lock()
_WORKSPACE_COMMIT_LOCKS: dict[str, threading.Lock] = {}

OutputDeltaCallback = Callable[[str], Awaitable[None] | None]


class WorkspaceSecurityError(ValueError):
    """Raised when a path escapes the session's workspace directory."""


class FilePreimageMismatchError(RuntimeError):
    """Raised when a target file changed on disk between preview and commit."""


class FileTooLargeError(ValueError):
    """Raised when a requested file exceeds the bounded preview/read byte cap."""


class BinaryFileError(ValueError):
    """Raised when a requested file appears to be binary (contains NUL bytes)."""


@dataclass
class FileMutationPlan:
    workspace_root: str
    rel_path: str
    expected_existed: bool
    expected_sha256: str | None
    proposed_bytes: bytes
    summary: str
    diff_preview: str
    operation: str  # "edit_file" | "write_file"
    before: bytes = field(default=b"", repr=False)


@dataclass
class ToolPreview:
    summary: str
    diff_preview: str | None = None
    command: str | None = None
    sandboxed: bool | None = None
    mutation_plan: FileMutationPlan | None = None
    at_stake: bool | None = None


@dataclass
class CommandResult:
    output: str
    exit_code: int
    timed_out: bool = False
    truncated: bool = False

    @property
    def is_error(self) -> bool:
        return self.timed_out or self.exit_code != 0


@dataclass
class ToolExecutionResult:
    output: str
    is_error: bool = False
    timed_out: bool = False


TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "List files and subdirectories inside a directory within the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path inside the workspace (defaults to '.').",
                        "default": ".",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Recursively find files matching a glob pattern inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Filename or path glob pattern (defaults to '*').",
                        "default": "*",
                    },
                    "path": {
                        "type": "string",
                        "description": "Relative directory inside the workspace to search (defaults to '.').",
                        "default": ".",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read lines from a UTF-8 text file inside the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file inside the workspace.",
                    },
                    "start_line": {
                        "type": "integer",
                        "description": "1-based starting line number (default 1).",
                        "default": 1,
                    },
                    "end_line": {
                        "type": "integer",
                        "description": "1-based ending line number inclusive (default 250).",
                        "default": 250,
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_files",
            "description": "Search text or regex across files in the workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Text or regex pattern to search for.",
                    },
                    "glob": {
                        "type": "string",
                        "description": "Optional filename glob filter (default '*').",
                        "default": "*",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_status",
            "description": "Show git branch and working tree status for the active workspace.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_diff",
            "description": "Show unified git diff for the workspace or a specific relative path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Optional relative file or directory path inside the workspace.",
                        "default": "",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_plan",
            "description": "Update the live task checklist displayed on the user's device.",
            "parameters": {
                "type": "object",
                "properties": {
                    "steps": {
                        "type": "array",
                        "description": "Ordered list of plan steps.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "title": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": [
                                        "pending",
                                        "in_progress",
                                        "done",
                                        "failed",
                                        "skipped",
                                    ],
                                },
                            },
                            "required": ["title", "status"],
                        },
                    }
                },
                "required": ["steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_focus",
            "description": "Update the live activity pill shown to the user (e.g. 'Running pytest suite').",
            "parameters": {
                "type": "object",
                "properties": {
                    "focus": {
                        "type": "string",
                        "description": "Short present-participle activity description.",
                    }
                },
                "required": ["focus"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": "Pause execution and present an interactive question with choices to the user on their iPhone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "Clear question for the user.",
                    },
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Suggested answer options.",
                    },
                    "allow_custom": {
                        "type": "boolean",
                        "description": "Whether the user may enter a custom free-text response (default true).",
                        "default": True,
                    },
                },
                "required": ["question", "options"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_for_key",
            "description": (
                "Ask the user for a secret or API key. The value is saved directly to .env and never shown to you."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Environment variable name, such as STRIPE_KEY.",
                    },
                    "why": {
                        "type": "string",
                        "description": "Short reason why this key is needed.",
                    },
                },
                "required": ["name", "why"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit_file",
            "description": "Replace exact target text in an existing file inside the workspace. Blocked in ask/plan modes; requires approval in agent mode unless auto-approve is enabled.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file inside the workspace.",
                    },
                    "old_text": {
                        "type": "string",
                        "description": "Exact existing text to replace.",
                    },
                    "new_text": {
                        "type": "string",
                        "description": "Replacement text.",
                    },
                },
                "required": ["path", "old_text", "new_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a file inside the workspace. Blocked in ask/plan modes; requires approval in agent mode unless auto-approve is enabled.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file inside the workspace.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Full UTF-8 text content to write.",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Execute a shell command inside the workspace with live streaming output. Blocked in ask/plan modes; requires per-command approval in agent mode.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command to execute.",
                    },
                    "timeout_seconds": {
                        "type": "integer",
                        "description": "Stop the command after so many seconds. Leave it out to let it finish. Set it for a command that does not end on its own, such as a server.",
                    },
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web when web access is enabled. Blocked in ask/plan modes; "
                "returns untrusted external content."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search words to send to the configured web search provider.",
                    }
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_fetch",
            "description": (
                "Fetch a public web page when web access is enabled. Blocked in ask/plan modes; "
                "returns untrusted external content."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Exact http or https URL to fetch.",
                    }
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "describe_tool",
            "description": "Search enabled MCP tools or inspect a tool's description and status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {
                        "type": "string",
                        "description": "Optional MCP server ID or name filter.",
                        "default": "",
                    },
                    "tool": {
                        "type": "string",
                        "description": "Optional exact tool name to inspect.",
                        "default": "",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional keyword query to search enabled MCP tools.",
                        "default": "",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "call_tool",
            "description": (
                "Call an enabled MCP tool on a configured server. Blocked in ask/plan modes; "
                "returns untrusted external content."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "server": {
                        "type": "string",
                        "description": "MCP server ID or name.",
                    },
                    "tool": {
                        "type": "string",
                        "description": "Tool name on that MCP server.",
                    },
                    "arguments": {
                        "type": "object",
                        "description": "JSON object of tool arguments (defaults to {}).",
                        "default": {},
                    },
                },
                "required": ["server", "tool"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "use_skill",
            "description": (
                "Search discovered skills by query, load a skill's SKILL.md, or read a file inside a skill folder."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {
                        "type": "string",
                        "description": "Optional skill name to load or search inside.",
                        "default": "",
                    },
                    "path": {
                        "type": "string",
                        "description": "Optional relative file path inside the named skill folder.",
                        "default": "",
                    },
                    "query": {
                        "type": "string",
                        "description": "Optional search query across skills or within a named skill.",
                        "default": "",
                    },
                },
                "required": [],
            },
        },
    },
    *PREVIEW_TOOL_DEFINITIONS,
    *DOC_TOOL_DEFINITIONS,
    {
        "type": "function",
        "function": {
            "name": SUGGEST_RULE_TOOL_NAME,
            "description": (
                "Propose a draft rule or AGENTS.md/CLAUDE.md line for the person to review. "
                "Read-only: never creates files, edits rules, or turns anything on."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "sentence": {
                        "type": "string",
                        "description": "Plain one-sentence description of the suggested rule.",
                    },
                    "target": {
                        "type": "string",
                        "enum": list(SUGGEST_RULE_TARGETS),
                        "description": "Where the suggestion would go after review (default 'rule').",
                        "default": "rule",
                    },
                    "draft_content": {
                        "type": "string",
                        "description": "Optional draft TOML rule body or single AGENTS.md/CLAUDE.md line.",
                        "default": "",
                    },
                    "reason": {
                        "type": "string",
                        "description": "Optional short note explaining why this rule helps.",
                        "default": "",
                    },
                },
                "required": ["sentence"],
            },
        },
    },
]


def _get_workspace_commit_lock(workspace_root: str) -> threading.Lock:
    with _WORKSPACE_COMMIT_LOCKS_GUARD:
        lock = _WORKSPACE_COMMIT_LOCKS.get(workspace_root)
        if lock is None:
            lock = threading.Lock()
            _WORKSPACE_COMMIT_LOCKS[workspace_root] = lock
        return lock


def _optional_str(arguments: dict[str, Any], tool_name: str, key: str) -> str:
    raw = arguments.get(key)
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError(f"{tool_name} '{key}' must be a string")
    return raw.strip()


def validate_tool_arguments(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Strictly validate required tool arguments before preview or execution."""
    if not isinstance(arguments, dict):
        raise ValueError("Tool arguments must be a JSON object")

    if tool_name in COMPUTER_TOOLS:
        checked(tool_name, arguments)
        return arguments

    if tool_name == "edit_file":
        path = arguments.get("path")
        old_text = arguments.get("old_text")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("edit_file requires a non-empty string 'path'")
        if not isinstance(old_text, str) or not old_text:
            raise ValueError("edit_file requires a non-empty string 'old_text'")
        if "new_text" not in arguments or not isinstance(arguments["new_text"], str):
            raise ValueError("edit_file requires a string 'new_text' field")
        return {
            "path": path,
            "old_text": old_text,
            "new_text": arguments["new_text"],
        }

    if tool_name == "write_file":
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("write_file requires a non-empty string 'path'")
        if "content" not in arguments or not isinstance(arguments["content"], str):
            raise ValueError("write_file requires a string 'content' field")
        return {
            "path": path,
            "content": arguments["content"],
        }

    if tool_name == "run_command":
        command = arguments.get("command")
        if not isinstance(command, str) or not command.strip():
            raise ValueError("run_command requires a non-empty string 'command'")
        raw_timeout = arguments.get("timeout_seconds")
        try:
            timeout_val = None if raw_timeout is None else max(1, int(raw_timeout))
        except (TypeError, ValueError) as exc:
            raise ValueError("run_command 'timeout_seconds' must be an integer") from exc
        return {
            "command": command,
            "timeout_seconds": timeout_val,
        }

    if tool_name == "read_file":
        path = arguments.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("read_file requires a non-empty string 'path'")
        try:
            start_line = int(arguments.get("start_line", 1))
            end_line = int(arguments.get("end_line", 250))
        except (TypeError, ValueError) as exc:
            raise ValueError("read_file start_line/end_line must be integers") from exc
        return {
            "path": path,
            "start_line": start_line,
            "end_line": end_line,
        }

    if tool_name == "search_files":
        query = arguments.get("query")
        if not isinstance(query, str) or not query:
            raise ValueError("search_files requires a non-empty string 'query'")
        glob = arguments.get("glob", "*")
        if not isinstance(glob, str):
            raise ValueError("search_files 'glob' must be a string")
        return {"query": query, "glob": glob}

    if tool_name == "list_dir":
        path = arguments.get("path", ".")
        if not isinstance(path, str):
            raise ValueError("list_dir 'path' must be a string")
        return {"path": path}

    if tool_name == "find_files":
        pattern = arguments.get("pattern", "*")
        path = arguments.get("path", ".")
        if not isinstance(pattern, str) or not isinstance(path, str):
            raise ValueError("find_files 'pattern' and 'path' must be strings")
        return {"pattern": pattern, "path": path}

    if tool_name == "git_status":
        return {}

    if tool_name == "git_diff":
        path = arguments.get("path", "")
        if not isinstance(path, str):
            raise ValueError("git_diff 'path' must be a string")
        return {"path": path}

    if tool_name == "update_plan":
        if "steps" not in arguments or not isinstance(arguments["steps"], list):
            raise ValueError("'steps' must be a list of {title, status} objects.")
        return {"steps": arguments["steps"]}

    if tool_name == "update_focus":
        focus = arguments.get("focus")
        if focus is None:
            focus = ""
        if not isinstance(focus, str):
            raise ValueError("update_focus 'focus' must be a string")
        return {"focus": focus}

    if tool_name == "ask_user":
        question = arguments.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("'question' must not be empty.")
        raw_options = arguments.get("options", [])
        if not isinstance(raw_options, list):
            raise ValueError("'options' must be a list of strings.")
        options = [str(opt).strip() for opt in raw_options if str(opt).strip()]
        raw_allow_custom = arguments.get("allow_custom", True)
        if not isinstance(raw_allow_custom, bool):
            allow_custom = bool(raw_allow_custom)
        else:
            allow_custom = raw_allow_custom
        if not allow_custom and not options:
            raise ValueError(
                "ask_user requires at least one non-empty option when allow_custom is false."
            )
        return {
            "question": question.strip(),
            "options": options,
            "allow_custom": allow_custom,
        }

    if tool_name == "ask_for_key":
        name = arguments.get("name")
        why = arguments.get("why")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("ask_for_key requires a non-empty string 'name'")
        if not isinstance(why, str) or not why.strip():
            raise ValueError("ask_for_key requires a non-empty string 'why'")
        return {"name": name.strip(), "why": why.strip()}

    if tool_name == "web_search":
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            raise ValueError("web_search requires a non-empty string 'query'")
        return {"query": query.strip()}

    if tool_name == "web_fetch":
        url = arguments.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError("web_fetch requires a non-empty string 'url'")
        return {"url": url.strip()}

    if tool_name == "describe_tool":
        return {
            "server": _optional_str(arguments, tool_name, "server"),
            "tool": _optional_str(arguments, tool_name, "tool"),
            "query": _optional_str(arguments, tool_name, "query"),
        }

    if tool_name == "call_tool":
        server = arguments.get("server")
        tool = arguments.get("tool")
        if not isinstance(server, str) or not server.strip():
            raise ValueError("call_tool requires a non-empty string 'server'")
        if not isinstance(tool, str) or not tool.strip():
            raise ValueError("call_tool requires a non-empty string 'tool'")
        raw_args = arguments.get("arguments")
        if raw_args is None:
            parsed_args: dict[str, Any] = {}
        elif isinstance(raw_args, dict):
            parsed_args = dict(raw_args)
        else:
            raise ValueError("call_tool 'arguments' must be a JSON object")
        return {
            "server": server.strip(),
            "tool": tool.strip(),
            "arguments": parsed_args,
        }

    if tool_name == "use_skill":
        return {
            "name": _optional_str(arguments, tool_name, "name"),
            "path": _optional_str(arguments, tool_name, "path"),
            "query": _optional_str(arguments, tool_name, "query"),
        }

    if tool_name == SUGGEST_RULE_TOOL_NAME:
        sentence = arguments.get("sentence")
        if not isinstance(sentence, str) or not sentence.strip():
            raise ValueError("suggest_rule requires a non-empty string 'sentence'")
        if len(sentence) > MAX_SUGGEST_SENTENCE_LEN:
            raise ValueError(f"suggest_rule 'sentence' exceeds {MAX_SUGGEST_SENTENCE_LEN} characters")
        if _SUGGEST_CONTROL_RE.search(sentence) is not None:
            raise ValueError("suggest_rule 'sentence' contains control characters")
        norm_sentence = sentence.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
        if has_secret(sentence) or has_secret(norm_sentence):
            raise ValueError("suggest_rule 'sentence' appears to contain a secret value")
        target = arguments.get("target", "rule")
        if target is None:
            target = "rule"
        if not isinstance(target, str) or target not in SUGGEST_RULE_TARGETS:
            raise ValueError("suggest_rule 'target' must be 'rule', 'agents_md', or 'claude_md'")
        draft_content = arguments.get("draft_content", "")
        if draft_content is None:
            draft_content = ""
        if not isinstance(draft_content, str):
            raise ValueError("suggest_rule 'draft_content' must be a string")
        if len(draft_content) > MAX_SUGGEST_DRAFT_LEN:
            raise ValueError(f"suggest_rule 'draft_content' exceeds {MAX_SUGGEST_DRAFT_LEN} characters")
        if _SUGGEST_CONTROL_RE.search(draft_content) is not None:
            raise ValueError("suggest_rule 'draft_content' contains control characters")
        norm_draft = draft_content.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
        if has_secret(draft_content) or has_secret(norm_draft):
            raise ValueError("suggest_rule 'draft_content' appears to contain a secret value")
        reason = arguments.get("reason", "")
        if reason is None:
            reason = ""
        if not isinstance(reason, str):
            raise ValueError("suggest_rule 'reason' must be a string")
        if len(reason) > MAX_SUGGEST_REASON_LEN:
            raise ValueError(f"suggest_rule 'reason' exceeds {MAX_SUGGEST_REASON_LEN} characters")
        if _SUGGEST_CONTROL_RE.search(reason) is not None:
            raise ValueError("suggest_rule 'reason' contains control characters")
        norm_reason = reason.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
        if has_secret(reason) or has_secret(norm_reason):
            raise ValueError("suggest_rule 'reason' appears to contain a secret value")
        return {
            "sentence": sentence.strip(),
            "target": target,
            "draft_content": draft_content,
            "reason": reason.strip(),
        }

    if tool_name in PREVIEW_TOOLS:
        return validate_preview_tool_arguments(tool_name, arguments)

    if tool_name in DOC_TOOLS:
        return validate_doc_tool_arguments(tool_name, arguments)

    raise ValueError(f"Unknown tool: {tool_name}")


def truncate_output(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    kept = _whole_words(text[:limit])
    omitted = len(text) - len(kept)
    return f"{kept}\n\n... [output truncated, {omitted} chars omitted]"


def _whole_words(text: str) -> str:
    """What was cut off ends with a whole word, so that nobody sees the first half of a key."""
    end = max(text.rfind(sign, max(0, len(text) - 500)) for sign in " \t\n")
    return text[: end + 1] if end >= 0 else text


def _holding_keys(*names: str) -> str | None:
    """The first of these names of a file that says there are keys in it. One is what was asked for, the other what
    a link leads to."""
    return next((name for name in names if looks_secret(name)), None)


def _as_seen(raw: bytes, *names: str) -> str:
    """The text as a model and the apps get it. A file with keys has its names, and no value."""
    holds = _holding_keys(*names)
    return seen(holds, raw) if holds else raw.decode("utf-8", errors="replace")


def resolve_workspace_path(workspace_path: str | Path, target_path: str = ".") -> Path:
    root = Path(workspace_path).expanduser().resolve()
    resolved = root if not target_path or target_path.strip() == "." else (root / target_path).resolve()

    if update_paths.private(resolved) or update_paths.private(root / target_path):
        raise WorkspaceSecurityError(words.UPDATE_PRIVATE)
    if resolved.is_relative_to((get_db_path().parent / "computer").resolve()):
        raise WorkspaceSecurityError("This folder holds private windows.")  # words: draft
    if not resolved.is_relative_to(root):
        raise WorkspaceSecurityError(
            f"Path '{target_path}' escapes workspace '{root}'"
        )
    return resolved


def _open_workspace_file_readonly(
    workspace_path: str | Path, target_path: str
) -> tuple[int, Path, str]:
    """Open a verified regular file inside workspace_path using O_NOFOLLOW component traversal."""
    root = Path(workspace_path).expanduser().resolve()
    resolved = resolve_workspace_path(root, target_path)
    rel = resolved.relative_to(root)
    if not rel.parts:
        raise IsADirectoryError(f"Not a file: {target_path}")
    if resolved == get_config_path().resolve():
        raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))

    if platform.IS_WINDOWS:
        try:
            checked_path = platform.validate_windows_relative_path(
                root, str(rel), reject_hardlinks=False
            )
        except ValueError as exc:
            raise WorkspaceSecurityError(str(exc)) from exc
        if checked_path.is_dir():
            raise IsADirectoryError(f"Not a file: {target_path}")
        try:
            file_fd = os.open(str(checked_path), os.O_RDONLY | platform.O_BINARY)
        except FileNotFoundError as exc:
            raise FileNotFoundError(f"File not found: {target_path}") from exc
        except PermissionError as exc:
            if checked_path.is_dir():
                raise IsADirectoryError(f"Not a file: {target_path}") from exc
            raise
    else:
        dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        nofollow = getattr(os, "O_NOFOLLOW", 0)

        cur_fd = os.open(str(root), dir_flags)
        try:
            for part in rel.parts[:-1]:
                if part in ("", ".", ".."):
                    raise WorkspaceSecurityError(f"Invalid path component in '{target_path}'")
                try:
                    next_fd = os.open(part, dir_flags | nofollow, dir_fd=cur_fd)
                except OSError as exc:
                    if exc.errno == errno.ELOOP:
                        raise WorkspaceSecurityError(
                            f"Symlink component rejected for '{target_path}'"
                        ) from exc
                    raise
                os.close(cur_fd)
                cur_fd = next_fd

            leaf = rel.parts[-1]
            if leaf in ("", ".", ".."):
                raise WorkspaceSecurityError(f"Invalid filename in '{target_path}'")
            try:
                # Otherwise a named pipe would hold us for ever.
                file_fd = os.open(leaf, os.O_RDONLY | os.O_NONBLOCK | nofollow, dir_fd=cur_fd)
            except OSError as exc:
                if exc.errno == errno.ELOOP:
                    raise WorkspaceSecurityError(
                        f"Symlink file rejected for '{target_path}'"
                    ) from exc
                if exc.errno == errno.ENOENT:
                    raise FileNotFoundError(f"File not found: {target_path}") from exc
                if exc.errno == errno.EISDIR:
                    raise IsADirectoryError(f"Not a file: {target_path}") from exc
                raise
        finally:
            os.close(cur_fd)

    try:
        st = os.fstat(file_fd)
        if is_config_file(file_fd):
            raise WorkspaceSecurityError(here("This file contains your Mac’s pairing key."))
        if stat.S_ISDIR(st.st_mode):
            raise IsADirectoryError(f"Not a file: {target_path}")
        if not stat.S_ISREG(st.st_mode):
            raise WorkspaceSecurityError(f"Not a regular file: {target_path}")
    except Exception:
        os.close(file_fd)
        raise

    return file_fd, root, rel.as_posix()


def _read_bounded_workspace_file(
    workspace_path: str | Path,
    target_path: str,
    *,
    max_bytes: int = MAX_FILE_READ_BYTES,
    reject_binary: bool = True,
) -> tuple[bytes, str]:
    """Read a workspace file off a verified descriptor with size check BEFORE reading."""
    fd, _, rel = _open_workspace_file_readonly(workspace_path, target_path)
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            raise FileTooLargeError(
                f"File '{rel}' is too large ({st.st_size} bytes; limit is {max_bytes} bytes)"
            )
        with os.fdopen(fd, "rb", closefd=True) as f:
            fd = -1
            raw = f.read(max_bytes + 1)
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw) > max_bytes:
        raise FileTooLargeError(
            f"File '{rel}' exceeds {max_bytes} bytes limit"
        )
    if reject_binary and b"\x00" in raw[:8192]:
        raise BinaryFileError(f"File '{rel}' appears to be binary")
    return raw, rel


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _format_size(size: int) -> str:
    if size < 1024:
        return f"{size}B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f}KB"
    return f"{size / (1024 * 1024):.1f}MB"


def list_dir(workspace_path: str | Path, path: str = ".") -> str:
    target = resolve_workspace_path(workspace_path, path)
    if not target.exists():
        raise FileNotFoundError(f"Directory not found: {path}")
    if not target.is_dir():
        raise NotADirectoryError(f"Not a directory: {path}")

    entries = [p for p in target.iterdir() if not update_paths.private(p)
               and not update_paths.private(p.resolve())]
    entries.sort(key=lambda p: (not p.is_dir(), p.name.lower()))

    lines: list[str] = []
    for entry in entries[:MAX_LIST_ENTRIES]:
        if entry.is_dir():
            lines.append(f"{entry.name}/")
        else:
            try:
                size = _format_size(entry.stat().st_size)
                lines.append(f"{entry.name} ({size})")
            except OSError:
                lines.append(entry.name)

    if len(entries) > MAX_LIST_ENTRIES:
        lines.append(f"... ({len(entries) - MAX_LIST_ENTRIES} more entries)")

    if not lines:
        return "(empty directory)"
    return truncate_output("\n".join(lines))


def find_files(
    workspace_path: str | Path, pattern: str = "*", path: str = "."
) -> str:
    root = Path(workspace_path).expanduser().resolve()
    start_dir = resolve_workspace_path(root, path)
    if not start_dir.exists():
        raise FileNotFoundError(f"Directory not found: {path}")
    if not start_dir.is_dir():
        raise NotADirectoryError(f"Not a directory: {path}")

    glob_pat = pattern or "*"
    results: list[str] = []
    for dirpath, dirnames, filenames in os.walk(start_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS
                             and not update_paths.private(Path(dirpath) / d))
        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            try:
                resolved = full.resolve()
                if not resolved.is_relative_to(root) or update_paths.private(resolved):
                    continue
                rel = resolved.relative_to(root).as_posix()
            except (OSError, ValueError):
                continue

            if fnmatch.fnmatch(filename, glob_pat) or fnmatch.fnmatch(rel, glob_pat):
                results.append(rel)
                if len(results) >= MAX_FIND_ENTRIES:
                    results.append("... (result limit reached)")
                    return truncate_output("\n".join(results))

    if not results:
        return "No files matched."
    return truncate_output("\n".join(results))


_ABOUT_KEYS = (
    "Values in this file are never shown. Where one stands you see (hidden: NAME). Programs that run here read the "
    "real ones. When you change this file, leave (hidden: NAME) behind its name to keep the value."
)


def read_file(
    workspace_path: str | Path,
    path: str,
    start_line: int = 1,
    end_line: int = 250,
) -> str:
    raw, rel = _read_bounded_workspace_file(
        workspace_path,
        path,
        max_bytes=MAX_FILE_READ_BYTES,
        reject_binary=True,
    )
    start = max(1, int(start_line))
    end = max(start, int(end_line))
    if end - start + 1 > MAX_READ_LINES:
        end = start + MAX_READ_LINES - 1

    text = _as_seen(raw, rel, path)
    all_lines = text.splitlines()
    total = len(all_lines)
    if total == 0:
        return f"File: {rel} (0 lines, empty)"

    sliced = all_lines[start - 1 : end]
    actual_end = min(end, total)
    header = f"File: {rel} (lines {start}-{actual_end} of {total})"
    if _holding_keys(rel, path):
        header += f"\n{_ABOUT_KEYS}"
    # The lines as they are. Numbers before them would be read each time, would end up in changes of the file,
    # and an engine that copies from what it has read could not copy more than one line.
    return truncate_output(header + "\n" + "\n".join(sliced))


def text_of_file(workspace_path: str | Path, path: str, max_bytes: int) -> str:
    """The text as a model sees it. Raises an OSError or a ValueError when there is none."""
    raw, rel = _read_bounded_workspace_file(
        workspace_path, path, max_bytes=max_bytes, reject_binary=True
    )
    return _as_seen(raw, rel, path) if _holding_keys(rel, path) else raw.decode("utf-8")


def origin_bytes(workspace: str, path: str) -> bytes | None:
    """Only bounded, ordinary files inside the workspace may go into line history."""
    if not path or looks_secret(path):
        return None
    try:
        raw, rel = _read_bounded_workspace_file(
            workspace, path, max_bytes=MAX_FILE_READ_BYTES, reject_binary=True
        )
        return None if looks_secret(rel) else raw
    except FileNotFoundError:
        return b""
    except (OSError, ValueError):
        return None


def read_workspace_file_raw(
    workspace_path: str | Path, path: str
) -> dict[str, Any]:
    raw, rel = _read_bounded_workspace_file(
        workspace_path,
        path,
        max_bytes=MAX_FILE_READ_BYTES,
        reject_binary=True,
    )
    text = _as_seen(raw, rel, path)
    line_count = len(text.splitlines()) if text else 0
    return {
        "path": rel,
        "content": text,
        "line_count": line_count,
    }


def _search_files_python(root: Path, query: str, glob: str) -> str:
    try:
        pattern = re.compile(query)
        use_regex = True
    except re.error:
        pattern = None
        use_regex = False

    matches: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS
                             and not update_paths.private(Path(dirpath) / d))
        for filename in sorted(filenames):
            file_path = Path(dirpath) / filename
            try:
                resolved = file_path.resolve()
                if not resolved.is_relative_to(root) or update_paths.private(resolved):
                    continue
                rel = resolved.relative_to(root).as_posix()
            except (OSError, ValueError):
                continue
            if _holding_keys(rel, filename):
                continue

            if glob and glob != "*":
                if not (fnmatch.fnmatch(filename, glob) or fnmatch.fnmatch(rel, glob)):
                    continue

            try:
                raw, _ = _read_bounded_workspace_file(
                    root, rel, max_bytes=MAX_FILE_READ_BYTES, reject_binary=True
                )
                content = raw.decode("utf-8", errors="replace")
            except (OSError, WorkspaceSecurityError, FileTooLargeError, BinaryFileError):
                continue

            for lineno, line in enumerate(content.splitlines(), start=1):
                matched = (
                    bool(pattern.search(line))
                    if use_regex and pattern is not None
                    else (query in line)
                )
                if matched:
                    matches.append(f"{rel}:{lineno}:{line}")
                    if len(matches) >= MAX_SEARCH_MATCHES:
                        matches.append("... (match limit reached)")
                        return truncate_output("\n".join(matches))

    if not matches:
        return "No matches found."
    return truncate_output("\n".join(matches))


async def _run_bounded_subprocess(
    cmd: list[str],
    *,
    cwd: Path,
    timeout: float = 30.0,
    max_stdout_bytes: int = MAX_SUBPROCESS_COLLECT_BYTES,
    env: dict[str, str] | None = None,
) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *startable(cmd, os.environ.get("PATH", "")),
        cwd=str(cwd),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **own_group(),
    )
    pgid = proc.pid
    stdout_buf = bytearray()
    stderr_buf = bytearray()

    async def _drain(stream: asyncio.StreamReader | None, buf: bytearray, cap: int) -> None:
        if stream is None:
            return
        while True:
            chunk = await stream.read(8192)
            if not chunk:
                break
            rem = cap - len(buf)
            if rem > 0:
                buf.extend(chunk[:rem])

    try:
        await asyncio.wait_for(
            asyncio.gather(
                _drain(proc.stdout, stdout_buf, max_stdout_bytes),
                _drain(proc.stderr, stderr_buf, 64 * 1024),
                proc.wait(),
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        await _terminate_process_group(pgid, proc)
        return (-1, bytes(stdout_buf), b"command timed out")
    except asyncio.CancelledError:
        await _terminate_process_group(pgid, proc)
        raise
    finally:
        await _terminate_process_group(pgid, proc, only_if_alive=True)

    return (proc.returncode or 0, bytes(stdout_buf), bytes(stderr_buf))


def _found(raw: bytes) -> str:
    """Each line has the path, a zero byte, and then the number and the text. What was found in a file with keys is
    left out without a word, because whoever searches for a value would learn from it that it is there."""
    lines: list[str] = []
    for line in raw.decode("utf-8", errors="replace").split("\n"):
        path, _, rest = line.partition("\0")
        if rest and not looks_secret(path):
            lines.append(f"{path}:{rest}")
    if len(lines) > MAX_SEARCH_MATCHES:
        lines = lines[:MAX_SEARCH_MATCHES] + ["... (match limit reached)"]
    return truncate_output("\n".join(lines)) if lines else "No matches found."


async def search_files(
    workspace_path: str | Path, query: str, glob: str = "*"
) -> str:
    root = resolve_workspace_path(workspace_path, ".")
    if not query:
        raise ValueError("Search query must not be empty")

    # If the settings could be here, check each open file before reading it.
    settings = get_config_path().resolve()
    private = (get_db_path().parent / "computer").resolve()
    if (update_paths.contains(root)
            or private.is_relative_to(root) or settings.is_relative_to(root)
            or (settings.exists() and settings.stat().st_nlink > 1)):
        return await asyncio.to_thread(_search_files_python, root, query, glob)
    rg_bin = shutil.which("rg")
    if rg_bin:
        base_cmd = [
            rg_bin,
            "--line-number",
            "--no-heading",
            "--null",
            "--color",
            "never",
            "--max-count",
            "50",
            "--glob",
            "!.git/**",
            "--glob",
            "!.hypergravity/**",
            "--glob",
            "!node_modules/**",
            "--glob",
            "!.venv/**",
        ]
        if platform.IS_WINDOWS:
            base_cmd += ["--path-separator", "/"]
        if glob and glob != "*":
            base_cmd.extend(["--glob", glob])

        cmd = base_cmd + ["--", query, "."]
        rc, stdout_b, stderr_b = await _run_bounded_subprocess(cmd, cwd=root, timeout=30.0)
        if rc == 0:
            return _found(stdout_b)
        if rc == 1:
            return "No matches found."
        if rc == 2:
            # Regex syntax error: retry with --fixed-strings BEFORE the single `--` delimiter.
            fixed_cmd = base_cmd + ["--fixed-strings", "--", query, "."]
            rc2, stdout2_b, stderr2_b = await _run_bounded_subprocess(
                fixed_cmd, cwd=root, timeout=30.0
            )
            if rc2 == 0:
                return _found(stdout2_b)
            if rc2 == 1:
                return "No matches found."
            err_msg = stderr2_b.decode("utf-8", errors="replace").strip() or stderr_b.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ripgrep search failed: {err_msg or f'exit code {rc2}'}")
        err_msg = stderr_b.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"ripgrep search failed: {err_msg or f'exit code {rc}'}")

    return await asyncio.to_thread(_search_files_python, root, query, glob)


_git_shim_works = False


def find_git_binary() -> str | None:
    """Find git without waking macOS's install dialog.

    On a Mac without the developer tools, /usr/bin/git exists but only opens a window that
    offers to install them.
    """
    global _git_shim_works
    git_bin = shutil.which("git")
    if git_bin != "/usr/bin/git" or _git_shim_works:
        return git_bin
    try:
        found = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        _git_shim_works = found.returncode == 0
    except (OSError, subprocess.SubprocessError):
        _git_shim_works = False
    return git_bin if _git_shim_works else None


async def _run_git_bytes(
    root: Path, args: list[str], timeout: float = 15.0
) -> tuple[int, bytes, bytes]:
    git_bin = await asyncio.to_thread(find_git_binary)
    if not git_bin:
        return (127, b"", b"git is not installed")
    return await _run_bounded_subprocess([git_bin, *args], cwd=root, timeout=timeout)


async def _run_git(
    root: Path, args: list[str], timeout: float = 15.0
) -> tuple[int, str, str]:
    rc, stdout_b, stderr_b = await _run_git_bytes(root, args, timeout=timeout)
    return (
        rc,
        stdout_b.decode("utf-8", errors="replace"),
        stderr_b.decode("utf-8", errors="replace"),
    )


@dataclass
class _GitContext:
    ws_root: Path
    repo_root: Path
    ws_prefix: str  # "" at repo root, or "sub/dir/"


async def _resolve_git_context(workspace_path: str | Path) -> _GitContext | None:
    ws_root = resolve_workspace_path(workspace_path, ".")
    rc_check, out_check, _ = await _run_git(
        ws_root, ["rev-parse", "--is-inside-work-tree"]
    )
    if rc_check != 0 or out_check.strip() != "true":
        return None

    rc_top, out_top, _ = await _run_git(ws_root, ["rev-parse", "--show-toplevel"])
    if rc_top != 0 or not out_top.strip():
        return None
    repo_root = Path(out_top.strip()).resolve()
    if ws_root == repo_root:
        ws_prefix = ""
    elif ws_root.is_relative_to(repo_root):
        ws_prefix = ws_root.relative_to(repo_root).as_posix() + "/"
    else:
        return None
    return _GitContext(ws_root=ws_root, repo_root=repo_root, ws_prefix=ws_prefix)


def _parse_porcelain_v1_z(
    raw_bytes: bytes, ws_prefix: str
) -> list[tuple[str, str]]:
    """Parse `git status --porcelain=v1 -z` output, scoping strictly to `ws_prefix`."""
    entries: list[tuple[str, str]] = []
    if not raw_bytes:
        return entries
    tokens = raw_bytes.split(b"\x00")
    i = 0
    n = len(tokens)
    while i < n:
        token = tokens[i]
        i += 1
        if not token:
            continue
        text = token.decode("utf-8", errors="replace")
        if len(text) < 4:
            continue
        xy = text[:2]
        dest_path = text[3:]
        # For renames/copies in porcelain v1 -z, git emits `XY NEW\0OLD\0`.
        if xy[0] in ("R", "C") or xy[1] in ("R", "C"):
            if i < n:
                i += 1  # consume source path
        if ws_prefix:
            if not dest_path.startswith(ws_prefix):
                continue
            rel_path = dest_path[len(ws_prefix) :]
        else:
            rel_path = dest_path
        if not rel_path or rel_path.startswith("../"):
            continue
        entries.append((xy, rel_path))
    return entries


async def _get_git_branch(ws_root: Path) -> str | None:
    rc_branch, branch_out, _ = await _run_git(
        ws_root, ["rev-parse", "--abbrev-ref", "HEAD"]
    )
    branch: str | None = (
        branch_out.strip() if rc_branch == 0 and branch_out.strip() else None
    )
    if not branch:
        rc_sym, sym_out, _ = await _run_git(ws_root, ["symbolic-ref", "--short", "HEAD"])
        if rc_sym == 0 and sym_out.strip():
            branch = sym_out.strip()
    return branch


def _multi_repo_entries(repos: Sequence[Any] | None) -> list[Any]:
    return list(repos) if repos is not None and len(repos) >= 2 else []


def _repo_dir_inside(ws_root: Path, repo: Any) -> Path | None:
    folder = getattr(repo, "folder", None) or ""
    rel_path = getattr(repo, "rel_path", None) or ""
    if folder:
        try:
            candidate = Path(str(folder)).expanduser().resolve()
            if candidate.is_relative_to(ws_root) and candidate.is_dir():
                return candidate
        except OSError:
            pass
    if rel_path:
        try:
            candidate = resolve_workspace_path(ws_root, str(rel_path))
            if candidate.is_dir():
                return candidate
        except (WorkspaceSecurityError, OSError):
            return None
    return None


def _repo_label(repo: Any) -> str:
    name = str(getattr(repo, "name", "") or "").strip()
    rel_path = str(getattr(repo, "rel_path", "") or "").strip()
    repo_id = str(getattr(repo, "id", "") or "").strip()
    if name and rel_path and name != rel_path and rel_path != ".":
        return f"{name} ({rel_path})"
    return name or rel_path or repo_id


async def _git_status_one(workspace_path: str | Path) -> str:
    ctx = await _resolve_git_context(workspace_path)
    if ctx is None:
        return "Not a git repository."

    branch = await _get_git_branch(ctx.ws_root)
    rc, raw_out, raw_err = await _run_git_bytes(
        ctx.ws_root,
        ["status", "--porcelain=v1", "-z", "-uall", "--", "."],
    )
    if rc != 0:
        err = raw_err.decode("utf-8", errors="replace").strip()
        return f"git status failed: {err}"

    entries = _parse_porcelain_v1_z(raw_out, ctx.ws_prefix)
    lines: list[str] = []
    if branch:
        lines.append(f"## {branch}")
    for xy, rel_path in entries:
        lines.append(f"{xy} {rel_path}")
    if not entries and not lines:
        return "Working tree clean."
    if not entries and lines:
        return "\n".join(lines) + "\nWorking tree clean."
    return truncate_output("\n".join(lines))


async def git_status(
    workspace_path: str | Path,
    *,
    repos: Sequence[Any] | None = None,
) -> str:
    multi = _multi_repo_entries(repos)
    if not multi:
        return await _git_status_one(workspace_path)
    ws_root = resolve_workspace_path(workspace_path, ".")
    sections: list[str] = []
    for repo in multi:
        kind = getattr(repo, "kind", "git")
        if kind == "plain":
            continue
        label = _repo_label(repo)
        if getattr(repo, "read_only", False):
            sections.append(f"=== {label} (read only) ===")
            continue
        repo_dir = _repo_dir_inside(ws_root, repo)
        if repo_dir is None:
            continue
        sections.append(f"=== {label} ===\n{await _git_status_one(repo_dir)}")
    if not sections:
        return "Not a git repository."
    return truncate_output("\n\n".join(sections))


async def _git_diff_one(workspace_path: str | Path, path: str = "") -> str:
    ctx = await _resolve_git_context(workspace_path)
    if ctx is None:
        return "Not a git repository."

    rel_target = "."
    if path and path.strip():
        resolved = resolve_workspace_path(ctx.ws_root, path.strip())
        rel_target = resolved.relative_to(ctx.ws_root).as_posix() or "."

    rc_head, _, _ = await _run_git(ctx.ws_root, ["rev-parse", "--verify", "HEAD"])
    out = ""
    for against in ["HEAD"] if rc_head == 0 else ["", "--cached"]:
        base = ["--relative", *([against] if against else []), "--", rel_target]
        rc, names, err = await _run_git(ctx.ws_root, ["diff", "--name-only", "-z", "--no-renames", *base])
        if rc != 0:
            return f"git diff failed: {err.strip()}"
        with_keys = [name for name in names.split("\0") if looks_secret(name)]
        # Git would show the values, so these are left to us.
        others = [f":(exclude,literal){name}" for name in with_keys]
        rc, out, err = await _run_git(ctx.ws_root, ["diff", "--no-ext-diff", "--no-textconv", *base, *others])
        if rc != 0:
            return f"git diff failed: {err.strip()}"
        for name in with_keys:
            out += await _diff_by_name(ctx, name, None if against == "--cached" else against)
        if out.strip():
            break
    if not out.strip():
        return "(no diff)"
    return truncate_output(out)


async def git_diff(
    workspace_path: str | Path,
    path: str = "",
    *,
    repos: Sequence[Any] | None = None,
) -> str:
    multi = _multi_repo_entries(repos)
    if not multi:
        return await _git_diff_one(workspace_path, path)
    ws_root = resolve_workspace_path(workspace_path, ".")
    if path and path.strip():
        resolved = resolve_workspace_path(ws_root, path.strip())
        matches: list[tuple[int, Any, Path]] = []
        for repo in multi:
            repo_dir = _repo_dir_inside(ws_root, repo)
            if repo_dir is not None and (resolved == repo_dir or resolved.is_relative_to(repo_dir)):
                matches.append((len(repo_dir.parts), repo, repo_dir))
        if matches:
            _, repo, repo_dir = max(matches, key=lambda item: item[0])
            if getattr(repo, "kind", "git") == "plain":
                return "(no diff)"
            if getattr(repo, "read_only", False):
                return f"Repository '{_repo_label(repo)}' is read only."
            sub_path = resolved.relative_to(repo_dir).as_posix() or "."
            return await _git_diff_one(repo_dir, sub_path)
        return await _git_diff_one(ws_root, path)
    sections: list[str] = []
    for repo in multi:
        if getattr(repo, "kind", "git") == "plain" or getattr(repo, "read_only", False):
            continue
        repo_dir = _repo_dir_inside(ws_root, repo)
        if repo_dir is None:
            continue
        diff = await _git_diff_one(repo_dir, "")
        if diff != "(no diff)":
            sections.append(f"=== {_repo_label(repo)} ===\n{diff}")
    if not sections:
        return "(no diff)"
    return truncate_output("\n\n".join(sections))


async def _diff_by_name(ctx: _GitContext, rel_path: str, revision: str | None) -> str:
    """What is another one in a file with keys, without a value of it. An empty revision means what is staged, and
    `None` that there was nothing before."""
    code, old = 1, b""
    if revision is not None:
        code, old, _ = await _run_git_bytes(ctx.ws_root, ["cat-file", "blob", f"{revision}:./{rel_path}"])
    try:
        new, _ = await asyncio.to_thread(_read_bounded_workspace_file, ctx.ws_root, rel_path, reject_binary=False)
        is_there = True
    except FileTooLargeError as exc:
        return f"{exc}\n"
    except (OSError, WorkspaceSecurityError):
        new, is_there = b"", False
    before = seen(rel_path, old) if code == 0 else ""
    after = seen(rel_path, new, old if code == 0 else None)
    if before == after and old != new:
        return f"In {rel_path} only something hidden is different.\n"
    return _make_unified_diff(
        before, after, f"a/{rel_path}" if code == 0 else "/dev/null", f"b/{rel_path}" if is_there else "/dev/null"
    )


def _normalize_porcelain_status(xy: str) -> str:
    if xy == "??":
        return "?"
    if "R" in xy:
        return "R"
    if "A" in xy:
        return "A"
    if "D" in xy:
        return "D"
    if "M" in xy:
        return "M"
    return xy.strip() or "M"


def _make_unified_diff(
    old_text: str, new_text: str, from_label: str, to_label: str
) -> str:
    diff_iter = difflib.unified_diff(
        old_text.splitlines(keepends=True),
        new_text.splitlines(keepends=True),
        fromfile=from_label,
        tofile=to_label,
        lineterm="\n",
    )
    rendered: list[str] = []
    for line in diff_iter:
        if line.endswith("\n"):
            rendered.append(line)
        else:
            rendered.append(line + "\n")
            rendered.append("\\ No newline at end of file\n")
    diff = "".join(rendered)
    if not diff:
        return "(no changes)"
    return truncate_output(diff)


def _preview_untracked_file(ws_root: Path, rel_path: str) -> str:
    """Build a bounded diff preview for an untracked file without unbounded reads."""
    try:
        fd, _, verified_rel = _open_workspace_file_readonly(ws_root, rel_path)
    except (OSError, WorkspaceSecurityError, IsADirectoryError):
        return ""
    try:
        st = os.fstat(fd)
        if st.st_size > MAX_UNTRACKED_DIFF_BYTES:
            return (
                f"New file {verified_rel} ({st.st_size} bytes, too large to preview)"
            )
        with os.fdopen(fd, "rb", closefd=True) as f:
            fd = -1
            raw_bytes = f.read(MAX_UNTRACKED_DIFF_BYTES + 1)
    except OSError:
        return ""
    finally:
        if fd >= 0:
            os.close(fd)

    if len(raw_bytes) > MAX_UNTRACKED_DIFF_BYTES:
        return f"New file {verified_rel} (>{MAX_UNTRACKED_DIFF_BYTES} bytes, too large to preview)"
    if b"\x00" in raw_bytes[:8192]:
        return f"Binary file {verified_rel} ({len(raw_bytes)} bytes)"
    content = _as_seen(raw_bytes, verified_rel, rel_path)
    return _make_unified_diff("", content, "/dev/null", f"b/{verified_rel}")


async def _batch_diffs(root: Path, paths: list[str], flags: list[str]) -> dict[str, str]:
    """Only use complete, unambiguous patches. Other paths keep the single-file read."""
    patches: dict[str, str] = {}
    for start in range(0, len(paths), 32):
        batch = paths[start:start + 32]
        if len(batch) < 2:
            break
        code, raw, _ = await _run_git_bytes(root, ["diff", *flags, "--no-renames", "HEAD", "--", *batch])
        if code or len(raw) >= MAX_SUBPROCESS_COLLECT_BYTES:
            continue
        headers = {f"diff --git a/{path} b/{path}": path for path in batch}
        found: dict[str, str] = {}
        for patch in re.split(r"(?m)(?=^diff --git )", raw.decode("utf-8", errors="replace")):
            if not patch:
                continue
            path = headers.get(patch.partition("\n")[0])
            if path is None or path in found:
                break
            found[path] = truncate_output(patch)
        else:
            patches.update(found)
    return patches


async def get_workspace_git_changes(
    workspace_path: str | Path, *, ignore_space: bool = False
) -> dict[str, Any]:
    """Return git repo status, branch, and per-file unified diffs scoped to workspace_path."""
    ctx = await _resolve_git_context(workspace_path)
    if ctx is None:
        return {"is_git_repo": False, "branch": None, "files": []}

    branch = await _get_git_branch(ctx.ws_root)
    rc_head, _, _ = await _run_git(ctx.ws_root, ["rev-parse", "--verify", "HEAD"])
    has_head = rc_head == 0

    rc_status, raw_status_out, raw_status_err = await _run_git_bytes(
        ctx.ws_root,
        ["status", "--porcelain=v1", "-z", "-uall", "--", "."],
    )
    if rc_status != 0:
        err_msg = raw_status_err.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git status failed: {err_msg or f'exit code {rc_status}'}")

    parsed_entries = _parse_porcelain_v1_z(raw_status_out, ctx.ws_prefix)
    common_diff_flags = ["--no-ext-diff", "--no-textconv", "--relative"]
    if ignore_space:
        common_diff_flags.append("-w")
    files: list[dict[str, str]] = []

    allowed = []
    for xy, rel_path in parsed_entries:
        try:
            resolve_workspace_path(ctx.ws_root, rel_path)
        except WorkspaceSecurityError:
            continue
        allowed.append((xy, rel_path))

    ordinary = [
        path for xy, path in allowed
        if xy in ("A ", "M ", " M", "MM", " D", "D ") and re.fullmatch(r"[a-zA-Z0-9_./-]+", path)
        and not looks_secret(path)
    ]
    patches = await _batch_diffs(ctx.ws_root, ordinary, common_diff_flags) if has_head else {}

    for xy, rel_path in allowed:
        status_code = _normalize_porcelain_status(xy)
        diff_text = ""

        if xy == "??":
            diff_text = await asyncio.to_thread(
                _preview_untracked_file, ctx.ws_root, rel_path
            )
        elif looks_secret(rel_path):
            diff_text = await _diff_by_name(ctx, rel_path, "HEAD" if has_head else None)
        elif rel_path in patches:
            diff_text = patches[rel_path]
        else:
            if has_head:
                _, diff_out, _ = await _run_git(
                    ctx.ws_root,
                    ["diff", *common_diff_flags, "HEAD", "--", rel_path],
                )
            else:
                _, diff_out, _ = await _run_git(
                    ctx.ws_root,
                    ["diff", *common_diff_flags, "--cached", "--", rel_path],
                )
                if not diff_out.strip():
                    _, diff_out, _ = await _run_git(
                        ctx.ws_root,
                        ["diff", *common_diff_flags, "--", rel_path],
                    )
            diff_text = truncate_output(diff_out) if diff_out else ""

        files.append(
            {
                "path": rel_path,
                "status": status_code,
                "diff": diff_text,
            }
        )

    return {
        "is_git_repo": True,
        "branch": branch,
        "files": files,
    }


def _verify_parent_inside_workspace(root: Path, target: Path) -> None:
    """Verify no existing ancestor component between root and target is a symlink escaping root."""
    rel = target.relative_to(root)
    cur = root
    for part in rel.parts[:-1]:
        cur = cur / part
        if cur.is_symlink() or cur.is_junction():
            resolved = cur.resolve()
            if not resolved.is_relative_to(root):
                raise WorkspaceSecurityError(
                    f"Symlink directory '{cur}' escapes workspace '{root}'"
                )


def _change_by_name(path: str, raw: bytes, change: Callable[[str], str]) -> tuple[str, str, bytes]:
    """A model changes a file with keys without having seen a value. What it sees before and after, and the bytes."""
    try:
        text, shape = texts.read(raw)
    except texts.NotText:
        text, shape = "", None
    if raw and (shape is None or not looks_like_env(path)):
        raise ValueError("This file holds keys. Only the person can change it.")
    before = names_only(path, text) if raw else ""
    after = change(before).replace("\r\n", "\n")
    try:
        made = put_back(path, after, text)
    except CannotPutBack as exc:
        raise ValueError(
            "(hidden: NAME) can only stand behind the name that it had. Leave that line as it is, or give a new value."
        ) from exc
    return before, after, texts.write(made, shape or texts.Shape(), text)


def _path_key(path: str | Path) -> str:
    normalized = os.path.realpath(str(Path(path).expanduser()))
    if sys.platform == "darwin":
        return unicodedata.normalize("NFD", normalized).casefold()
    return normalized


def _reject_read_only_path(
    target: Path, read_only_paths: Sequence[str | Path], label: str
) -> None:
    if not read_only_paths:
        return
    target_key = Path(_path_key(target))
    for ro in read_only_paths:
        if not str(ro).strip():
            continue
        ro_key = Path(_path_key(ro))
        if target_key == ro_key or target_key.is_relative_to(ro_key):
            raise WorkspaceSecurityError(f"Path '{label}' is read only.")


def preview_edit_file(
    workspace_path: str | Path,
    path: str,
    old_text: str,
    new_text: str,
    *,
    guard_settings: GuardSettings | None = None,
    read_only_paths: Sequence[str | Path] = (),
) -> ToolPreview:
    root = Path(workspace_path).expanduser().resolve()
    if not old_text:
        raise ValueError("old_text must not be empty")

    target = resolve_workspace_path(root, path)
    _reject_read_only_path(target, read_only_paths, path)
    raw_bytes, rel = _read_bounded_workspace_file(
        root, path, max_bytes=MAX_FILE_READ_BYTES * 4, reject_binary=True
    )
    _reject_read_only_path(root / rel, read_only_paths, rel)

    def edit(text: str) -> str:
        if old_text not in text:
            raise ValueError(f"Target text not found in {path}")
        return text.replace(old_text, new_text, 1)

    if holds := _holding_keys(rel, path):
        original, updated, proposed_bytes = _change_by_name(holds, raw_bytes, edit)
    else:
        original = raw_bytes.decode("utf-8")
        updated = edit(original)
        proposed_bytes = updated.encode("utf-8")
    reject_emptying_write(rel, raw_bytes, proposed_bytes, settings=guard_settings)
    diff = _make_unified_diff(original, updated, f"a/{rel}", f"b/{rel}")
    summary = f"Edit file: {rel}"
    plan = FileMutationPlan(
        workspace_root=str(root),
        rel_path=rel,
        expected_existed=True,
        expected_sha256=_sha256_hex(raw_bytes),
        proposed_bytes=proposed_bytes,
        summary=summary,
        diff_preview=diff,
        operation="edit_file", before=raw_bytes,
    )
    return ToolPreview(summary=summary, diff_preview=diff, mutation_plan=plan)


def preview_write_file(
    workspace_path: str | Path,
    path: str,
    content: str,
    *,
    guard_settings: GuardSettings | None = None,
    read_only_paths: Sequence[str | Path] = (),
) -> ToolPreview:
    root = Path(workspace_path).expanduser().resolve()
    target = resolve_workspace_path(root, path)
    _verify_parent_inside_workspace(root, target)
    rel = target.relative_to(root).as_posix()
    _reject_read_only_path(target, read_only_paths, rel)
    proposed_bytes = content.encode("utf-8")

    if target.exists() or target.is_symlink():
        if target.is_symlink():
            raise WorkspaceSecurityError(f"Refusing to overwrite symlink: {path}")
        if target.is_dir():
            raise IsADirectoryError(f"Cannot overwrite directory: {path}")
        raw_bytes, rel = _read_bounded_workspace_file(
            root, path, max_bytes=MAX_FILE_READ_BYTES * 4, reject_binary=False
        )
        if holds := _holding_keys(rel, path):
            original, _, proposed_bytes = _change_by_name(holds, raw_bytes, lambda _: content)
        else:
            original = raw_bytes.decode("utf-8", errors="replace")
        reject_emptying_write(rel, raw_bytes, proposed_bytes, settings=guard_settings)
        diff = _make_unified_diff(original, content, f"a/{rel}", f"b/{rel}")
        summary = f"Overwrite file: {rel}"
        expected_existed = True
        expected_sha256: str | None = _sha256_hex(raw_bytes)
    else:
        if looks_like_env(rel):
            _change_by_name(rel, b"", lambda _: content)  # Nothing is hidden behind a name that is not there yet.
        diff = _make_unified_diff("", content, "/dev/null", f"b/{rel}")
        summary = f"Create file: {rel}"
        expected_existed = False
        expected_sha256 = None

    plan = FileMutationPlan(
        workspace_root=str(root),
        rel_path=rel,
        expected_existed=expected_existed,
        expected_sha256=expected_sha256,
        proposed_bytes=proposed_bytes,
        summary=summary,
        diff_preview=diff,
        operation="write_file", before=raw_bytes if expected_existed else b"",
    )
    return ToolPreview(summary=summary, diff_preview=diff, mutation_plan=plan)


def commit_file_mutation(
    plan: FileMutationPlan,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    guard_settings: GuardSettings | None = None,
) -> str:
    """Puts it in place when the file is still what it was, and in one piece. When somebody writes at the same moment,
    what they wrote stays."""
    if plan.operation == "write_document":
        return commit_write_document(plan, is_cancelled=is_cancelled)

    def go_on() -> None:
        if is_cancelled is not None and is_cancelled():
            raise RuntimeError("File mutation cancelled before commit.")

    changed = FilePreimageMismatchError(f"File '{plan.rel_path}' changed on disk since preview; aborting write.")
    root = str(Path(plan.workspace_root).expanduser().resolve())
    with _get_workspace_commit_lock(root):
        go_on()
        if plan.expected_existed:
            try:
                spot = find(root, plan.rel_path)
                there = disk.read(spot, MAX_FILE_READ_BYTES * 4)
            except Refused as exc:
                raise FilePreimageMismatchError(
                    f"File '{plan.rel_path}' was removed after preview; aborting write."
                    if exc.status == 404
                    else exc.detail
                ) from exc
            if there.data is None or _sha256_hex(there.data) != plan.expected_sha256:
                raise changed
            if not there.can_write:
                raise PermissionError(f"File '{plan.rel_path}' is read-only.")
            reject_emptying_write(plan.rel_path, there.data, plan.proposed_bytes, settings=guard_settings)
            go_on()
            try:
                disk.replace(spot, plan.proposed_bytes, there)
            except disk.Changed as exc:
                raise changed from exc
        else:
            if os.path.lexists(os.path.join(root, plan.rel_path)):
                raise FilePreimageMismatchError(
                    f"File '{plan.rel_path}' was created on disk since preview; aborting write."
                )
            disk.make(disk.room_for(root, plan.rel_path), plan.proposed_bytes, is_private=looks_secret(plan.rel_path))

    if plan.operation == "edit_file":
        return f"Successfully edited {plan.rel_path}\n{plan.diff_preview}"
    action = "Updated" if plan.expected_existed else "Created"
    return f"{action} {plan.rel_path} ({len(plan.proposed_bytes)} bytes)"


def edit_file(
    workspace_path: str | Path,
    path: str,
    old_text: str,
    new_text: str,
    *,
    guard_settings: GuardSettings | None = None,
    read_only_paths: Sequence[str | Path] = (),
) -> str:
    preview = preview_edit_file(
        workspace_path,
        path,
        old_text,
        new_text,
        guard_settings=guard_settings,
        read_only_paths=read_only_paths,
    )
    assert preview.mutation_plan is not None
    return commit_file_mutation(preview.mutation_plan, guard_settings=guard_settings)


def write_file(
    workspace_path: str | Path,
    path: str,
    content: str,
    *,
    guard_settings: GuardSettings | None = None,
    read_only_paths: Sequence[str | Path] = (),
) -> str:
    preview = preview_write_file(
        workspace_path,
        path,
        content,
        guard_settings=guard_settings,
        read_only_paths=read_only_paths,
    )
    assert preview.mutation_plan is not None
    return commit_file_mutation(preview.mutation_plan, guard_settings=guard_settings)


_sandbox_probe_cache: bool | None = None


def _probe_sandbox_exec() -> bool:
    """Actually try sandbox-exec: mere presence is not enough.

    On some hosts (e.g. inside an agent/CI sandbox, or with SIP
    restrictions) the binary exists but `sandbox_apply` fails with
    'Operation not permitted' (exit 71), which would make every
    run_command fail instantly. Probe once and cache the result.
    """
    global _sandbox_probe_cache
    if _sandbox_probe_cache is not None:
        return _sandbox_probe_cache
    try:
        result = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                "(version 1) (allow default)",
                "/usr/bin/true",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        _sandbox_probe_cache = result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        _sandbox_probe_cache = False
    return _sandbox_probe_cache


def is_shell_sandbox_enabled(policy: str = "workspace") -> bool:
    if policy == "unrestricted":
        return False
    if os.environ.get("HYPERGRAVITY_DISABLE_SANDBOX", "") == "1":
        return False
    return (
        sys.platform == "darwin"
        and Path("/usr/bin/sandbox-exec").is_file()
        and _probe_sandbox_exec()
    )


def _build_sanitized_env() -> dict[str, str]:
    return without_secrets(os.environ)


def without_secrets(env: Mapping[str, str]) -> dict[str, str]:
    """The environment for a command that comes from a model or from a project."""
    sanitized: dict[str, str] = {}
    for key, value in env.items():
        upper = key.upper()
        if upper in _SENSITIVE_ENV_EXACT:
            continue
        if any(upper.startswith(prefix) for prefix in _SENSITIVE_ENV_PREFIXES):
            continue
        if any(upper.endswith(suffix) for suffix in _SENSITIVE_ENV_SUFFIXES):
            continue
        sanitized[key] = value
    return sanitized


_SETS_THINGS_IN_MOTION = {
    ".git", ".mcp.json", ".claude", ".codex", ".gemini", ".agents", ".hypergravity", ".githooks", ".husky",
}  # fmt: skip


def _names(path: Path) -> list[str]:
    """As the disk compares them. Windows also takes `AGENTS.md.` and `AGENTS.md::$DATA` for AGENTS.md."""
    if platform.IS_WINDOWS:
        return [(part.partition(":")[0].rstrip(". ") or part).lower() for part in path.parts]
    return [part.lower() for part in path.parts]


def starts_programs(path: str, folder: str | Path) -> bool:
    """Whether a file can make another program run something later, without anyone asking for it:
    the hooks and settings of git and of the agents. Also true for what lies elsewhere."""
    root = Path(folder).resolve()
    try:
        written = Path(os.path.normpath(root / path)).relative_to(root)
        real = (root / path).resolve().relative_to(root)
    except (OSError, ValueError):
        return True
    return any(part in _SETS_THINGS_IN_MOTION for part in (*_names(written), *_names(real)))


def is_rule_protected_path(path: str, folder: str | Path) -> bool:
    """Whether a path targets rule definitions or project instruction files (AGENTS.md / CLAUDE.md)."""
    if not path or not str(path).strip():
        return True
    root = Path(folder).resolve()
    try:
        written = Path(os.path.normpath(root / path)).relative_to(root)
        real = (root / path).resolve().relative_to(root)
    except (OSError, ValueError):
        return True
    if update_paths.private(root / written) or update_paths.private(root / real):
        return True
    for rel in (written, real):
        parts = _names(rel)
        if not parts:
            continue
        if parts[-1] in ("agents.md", "claude.md", ".hypergravity"):
            return True
        for idx in range(len(parts) - 1):
            if parts[idx] == ".hypergravity" and parts[idx + 1] == "rules":
                return True
    return False


def _quoted(path: str | Path) -> str:
    return '"' + str(path).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _key_rules() -> str:
    """Nothing that a model starts may read the key, or it could approve its own steps. What was seen in other apps, and
    which of them may be used, is closed to it as well."""
    places = (("literal", get_config_path()), ("subpath", get_db_path().parent / "computer"))
    rules = dict.fromkeys(f"    ({kind} {_quoted(p)})" for kind, place in places for p in (place, place.resolve()))
    return "(deny file-read* file-write*\n" + "\n".join(rules) + ")\n" + update_paths.rules()


def _command_rules() -> str:
    # Apple events go through the desk and the script question, never through a command.
    return _key_rules() + (
        "(deny appleevent-send)\n"
        '(deny mach-lookup (global-name "com.apple.coreservices.appleevents") (global-name "com.apple.pasteboard.1"))\n'
    )


def _key_only_profile() -> str:
    return "(version 1)\n(allow default)\n" + _command_rules()


_MAX_SANDBOX_SCAN_DIRS = 5000


def _both_paths(path: str | Path) -> list[str]:
    raw = str(path)
    if not raw.strip():
        return []
    expanded = os.path.abspath(os.path.expanduser(raw))
    real = os.path.realpath(expanded)
    return [item for item in dict.fromkeys((expanded, real)) if item and item != "/"]


def _read_only_rules(read_only_paths: Sequence[str | Path]) -> str:
    rules = [
        f"    (subpath {_quoted(item)})"
        for path in read_only_paths
        for item in _both_paths(path)
    ]
    if not rules:
        return ""
    return "(deny file-write*\n" + "\n".join(dict.fromkeys(rules)) + ")\n"


def _resolve_git_pointer_path(base_dir: Path, pointer_file: Path) -> Path | None:
    try:
        st = os.lstat(pointer_file)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return None
        with open(pointer_file, "rb") as fh:
            raw = fh.read(4097)
        if len(raw) > 4096 or b"\0" in raw:
            return None
        first = raw.decode("utf-8").splitlines()[:1]
    except (OSError, UnicodeDecodeError):
        return None
    if not first or not first[0].startswith("gitdir:"):
        return None
    target = first[0][len("gitdir:") :].strip()
    if not target:
        return None
    joined = Path(target) if os.path.isabs(target) else base_dir / target
    return Path(os.path.realpath(joined))


def _record_git_entry(
    dot_git: Path,
    base_dir: Path,
    literals: list[str],
    subpaths: list[str],
    *,
    is_root: bool = False,
) -> None:
    if not os.path.lexists(dot_git):
        return
    try:
        st = os.lstat(dot_git)
    except OSError:
        literals.extend(_both_paths(dot_git))
        return
    git_dir: Path | None = None
    if stat.S_ISDIR(st.st_mode):
        if not is_root:
            subpaths.extend(_both_paths(dot_git))
        git_dir = Path(os.path.realpath(dot_git))
    elif stat.S_ISLNK(st.st_mode):
        literals.extend(_both_paths(dot_git))
        target = Path(os.path.realpath(dot_git))
        if target.is_dir():
            subpaths.extend(_both_paths(target))
            git_dir = target
    elif stat.S_ISREG(st.st_mode):
        if not is_root:
            literals.extend(_both_paths(dot_git))
        git_dir = _resolve_git_pointer_path(base_dir, dot_git)
        if git_dir is not None:
            subpaths.extend(_both_paths(git_dir))
    if git_dir is None:
        return
    modules = git_dir / "modules"
    if os.path.lexists(modules):
        subpaths.extend(_both_paths(modules))
    commondir_file = git_dir / "commondir"
    if os.path.isfile(commondir_file) and not os.path.islink(commondir_file):
        try:
            raw_common = commondir_file.read_text("utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            raw_common = []
        if len(raw_common) == 1 and raw_common[0].strip() and "\0" not in raw_common[0]:
            raw = raw_common[0].strip()
            common_dir = Path(os.path.realpath(Path(raw) if os.path.isabs(raw) else git_dir / raw))
            common_modules = common_dir / "modules"
            if os.path.lexists(common_modules):
                subpaths.extend(_both_paths(common_modules))
            hooks = common_dir / "hooks"
            if os.path.lexists(hooks):
                subpaths.extend(_both_paths(hooks))
            for name in ("config", "config.worktree"):
                cfg = common_dir / name
                if os.path.lexists(cfg):
                    literals.extend(_both_paths(cfg))


def _collect_git_deny_paths(
    ws_resolved: str,
    extra_git_paths: Sequence[str | Path] = (),
) -> tuple[list[str], list[str]]:
    literals: list[str] = []
    subpaths: list[str] = []
    ws_path = Path(ws_resolved)
    _record_git_entry(ws_path / ".git", ws_path, literals, subpaths, is_root=True)
    scanned = 0
    if ws_path.is_dir():
        for dirpath, dirnames, filenames in os.walk(ws_path, followlinks=False):
            scanned += 1
            if scanned > _MAX_SANDBOX_SCAN_DIRS:
                break
            current = Path(dirpath)
            if current != ws_path and (".git" in dirnames or ".git" in filenames):
                _record_git_entry(current / ".git", current, literals, subpaths, is_root=False)
            dirnames[:] = sorted(
                name
                for name in dirnames
                if name not in SKIP_DIRS
                and not os.path.islink(os.path.join(dirpath, name))
                and not os.path.isjunction(os.path.join(dirpath, name))
            )
    for extra in extra_git_paths:
        if not str(extra).strip():
            continue
        extra_path = Path(os.path.abspath(os.path.expanduser(str(extra))))
        if extra_path.name == ".git":
            _record_git_entry(extra_path, extra_path.parent, literals, subpaths, is_root=False)
        elif os.path.islink(extra_path) or os.path.isjunction(extra_path):
            literals.extend(_both_paths(extra_path))
            target = Path(os.path.realpath(extra_path))
            if target.is_dir():
                subpaths.extend(_both_paths(target))
        elif os.path.isfile(extra_path):
            literals.extend(_both_paths(extra_path))
        else:
            subpaths.extend(_both_paths(extra_path))
    return list(dict.fromkeys(literals)), list(dict.fromkeys(subpaths))


def _git_rules(folder: str) -> str:
    """Hooks and settings of git start programs outside of this sandbox later on."""
    git = Path(folder) / ".git"
    return (
        "(deny file-write*\n"
        f"    (literal {_quoted(git)})\n"
        f"    (subpath {_quoted(git / 'hooks')})\n"
        f"    (literal {_quoted(git / 'config')})\n"
        f"    (literal {_quoted(git / 'config.worktree')}))\n"
    )


def _rule_sandbox_rules(folder: str) -> str:
    """Deny rule/AGENTS.md writes, outbound network, and CLI credential reads during rule runs."""
    from .git_work import copies_folder

    ws = Path(folder).resolve()
    homes = dict.fromkeys((Path.home().resolve(), Path.home()))
    write_denies = [
        f"(literal {_quoted(ws / '.hypergravity')})",
        f"(literal {_quoted(ws / '.hypergravity' / 'rules')})",
        f"(subpath {_quoted(ws / '.hypergravity' / 'rules')})",
        f"(literal {_quoted(ws / 'AGENTS.md')})",
        f"(literal {_quoted(ws / 'CLAUDE.md')})",
        r'(regex #"/[Aa][Gg][Ee][Nn][Tt][Ss]\.[Mm][Dd]$")',
        r'(regex #"/[Cc][Ll][Aa][Uu][Dd][Ee]\.[Mm][Dd]$")',
        r'(regex #"/\.[Hh][Yy][Pp][Ee][Rr][Gg][Rr][Aa][Vv][Ii][Tt][Yy]/[Rr][Uu][Ll][Ee][Ss](/|$)")',
    ]
    cred_denies: list[str] = []
    for base in homes:
        cred_denies.append(f"(subpath {_quoted(base / '.config' / 'gh')})")
        cred_denies.append(f"(subpath {_quoted(base / '.ssh')})")
        cred_denies.append(f"(literal {_quoted(base / '.netrc')})")
        cred_denies.append(f"(literal {_quoted(base / '.git-credentials')})")
        for name in sorted(_SETS_THINGS_IN_MOTION - {".git"}):
            target = base / name
            kind = "literal" if name == ".mcp.json" else "subpath"
            cred_denies.append(f"({kind} {_quoted(target)})")
    cred_denies = list(dict.fromkeys(cred_denies))
    rules = (
        "(deny file-write*\n"
        + "\n".join(f"    {entry}" for entry in write_denies)
        + ")\n"
        "(deny network*)\n"
        "(deny file-read*\n"
        + "\n".join(f"    {entry}" for entry in cred_denies)
        + ")\n"
    )
    # Keep ~/.hypergravity (config, DB, secrets, other worktrees) denied while allowing this rule's own copy.
    copies_root = copies_folder().resolve()
    if ws != copies_root and ws.is_relative_to(copies_root):
        rules += f"(allow file-read* (subpath {_quoted(ws)}))\n" + _key_rules()
    return rules


def _git_deny_rules(folder: str, extra_git_paths: Sequence[str | Path] = ()) -> str:
    base = _git_rules(folder)
    literals, subpaths = _collect_git_deny_paths(folder, extra_git_paths)
    if not literals and not subpaths:
        return base
    lines = [
        *(f"    (literal {_quoted(path)})" for path in literals),
        *(f"    (subpath {_quoted(path)})" for path in subpaths),
    ]
    return base + "(deny file-write*\n" + "\n".join(lines) + ")\n"


def _build_sandbox_profile(
    workspace_path: str | Path,
    policy: str = "workspace",
    *,
    is_alone: bool = False,
    is_rule_run: bool = False,
    read_only_paths: Sequence[str | Path] = (),
    git_paths: Sequence[str | Path] = (),
) -> str:
    ws_resolved = str(Path(workspace_path).expanduser().resolve())
    ro = _read_only_rules(read_only_paths)
    if is_rule_run:
        # Rule runs never get unrestricted access.
        if policy == "read_only":
            return _write_only_here([]) + _rule_sandbox_rules(ws_resolved)
        git = _git_deny_rules(ws_resolved, git_paths) if is_alone else _git_rules(ws_resolved)
        return (
            _write_only_here([f"(subpath {_quoted(ws_resolved)})", *_shared_places()])
            + ro
            + git
            + _rule_sandbox_rules(ws_resolved)
        )
    if policy == "unrestricted":
        return _key_only_profile() + ro
    if policy == "read_only":
        return _write_only_here([])

    git = _git_deny_rules(ws_resolved, git_paths) if is_alone else ""
    return _write_only_here([f"(subpath {_quoted(ws_resolved)})", *_shared_places()]) + ro + git


def command_profile(
    policy: str,
    workspace: Path | None = None,
    *,
    is_alone: bool = False,
    bypass: bool = False,
    is_rule_run: bool = False,
    read_only_paths: Sequence[str | Path] = (),
    git_paths: Sequence[str | Path] = (),
) -> str | None:
    """A check runs in the engine's copy. Other commands run in their workspace."""
    if is_rule_run and workspace is None:
        raise ValueError("is_rule_run requires a workspace path.")
    if sys.platform != "darwin":
        if is_rule_run:
            raise WorkspaceSecurityError(here("Command didn’t run because this Mac can’t restrict rule commands."))  # words: draft
        return None
    try:
        settings = get_config_path().stat()
    except FileNotFoundError:
        settings = None
    except OSError as exc:
        raise WorkspaceSecurityError(here("This Mac can’t check the permissions of its pairing key, so the command didn’t run.")) from exc

    # Even a command allowed outside the workspace must leave the key alone.
    # Rules for its name cannot cover a second hard link.
    protect = settings is not None or update_paths.required()
    if (settings and settings.st_nlink > 1) or (protect and not _probe_sandbox_exec()):
        raise WorkspaceSecurityError(here("This Mac can’t protect its pairing key, so the command didn’t run."))
    if bypass and not is_rule_run:
        return "(version 1)\n(allow default)\n" + _key_rules() if protect else None
    effective_policy = "workspace" if is_rule_run and policy == "unrestricted" else policy
    if not is_shell_sandbox_enabled(effective_policy):
        if is_rule_run:
            raise WorkspaceSecurityError(here("Command didn’t run because this Mac can’t restrict rule commands."))  # words: draft
        if effective_policy == "read_only":
            raise WorkspaceSecurityError(here("This Mac can’t keep the command read-only."))  # words: draft
        if read_only_paths:
            if is_shell_sandbox_enabled("workspace"):
                return _build_sandbox_profile(
                    workspace or Path("."),
                    effective_policy,
                    is_alone=is_alone,
                    read_only_paths=read_only_paths,
                    git_paths=git_paths,
                )
            raise WorkspaceSecurityError(
                here("This Mac can’t protect read-only repositories, so the command didn’t run.")  # words: draft
            )
        return _key_only_profile() if protect else None
    if workspace is not None:
        return _build_sandbox_profile(
            workspace,
            effective_policy,
            is_alone=is_alone,
            is_rule_run=is_rule_run,
            read_only_paths=read_only_paths,
            git_paths=git_paths,
        )
    return check_sandbox_profile()


def check_sandbox_profile() -> str:
    """The same rules for a check. The engine fills in FOLDER, where the files are, normally a copy,
    and SCRATCH, a place that is thrown away."""
    copy = ['(subpath (param "FOLDER"))', '(subpath (param "SCRATCH"))']
    git = "\n".join(
        f'    ({kind} (string-append (param "FOLDER") "/.git{name}"))'
        for kind, name in (("literal", ""), ("subpath", "/hooks"), ("literal", "/config"), ("literal", "/config.worktree"))
    )
    return _write_only_here([*copy, *_shared_places()]) + f"(deny file-write*\n{git})\n"


def _write_only_here(places: list[str]) -> str:
    devices = [f'(literal "/dev/{name}")' for name in ("null", "zero", "tty", "stdout", "stderr")]
    rules = "\n".join(f"    {place}" for place in (*places, *devices, '(subpath "/dev/fd")'))
    return (
        "(version 1)\n"
        "(allow default)\n"
        "(deny file-write*)\n"
        "(allow file-write*\n"
        f"{rules})\n" + _command_rules()
    )


def _shared_places() -> list[str]:
    """Where tools keep what is not part of a project."""
    home = Path.home().resolve()
    subpaths: list[str] = [
        "/tmp",
        "/private/tmp",
        "/var/folders",
        "/private/var/folders",
    ]
    tmpdir = os.environ.get("TMPDIR", "").strip()
    if tmpdir:
        cleaned_tmp = tmpdir.rstrip("/")
        if cleaned_tmp:
            subpaths.append(cleaned_tmp)
        try:
            resolved_tmp = str(Path(tmpdir).expanduser().resolve())
            if resolved_tmp and resolved_tmp != "/" and resolved_tmp != cleaned_tmp:
                subpaths.append(resolved_tmp)
        except OSError:
            pass

    subpaths.extend(
        [
            str(home / ".cache"),
            str(home / ".uv"),
            str(home / ".npm"),
            str(home / "Library" / "Caches"),
            str(home / "Library" / "Developer" / "Xcode" / "DerivedData"),
        ]
    )

    return [f"(subpath {_quoted(path)})" for path in dict.fromkeys(subpaths) if path and path != "/"]


_build_macos_sandbox_profile = _build_sandbox_profile


# What a command left running in the background gets to close its output.
LEFT_RUNNING_SECONDS = 2.0


def preview_run_command(
    workspace_path: str | Path,
    command: str,
    timeout_seconds: int | None = None,
    sandbox_policy: str = "workspace",
) -> ToolPreview:
    resolve_workspace_path(workspace_path, ".")
    if not command or not command.strip():
        raise ValueError("command must not be empty")
    short_cmd = command.strip().splitlines()[0]
    if len(short_cmd) > 120:
        short_cmd = short_cmd[:117] + "..."
    sandboxed = is_shell_sandbox_enabled(sandbox_policy)
    return ToolPreview(
        summary=f"Run shell command: {short_cmd}",
        diff_preview=None,
        command=command,
        sandboxed=sandboxed,
    )


def _pgid_alive(pgid: int) -> bool:
    return platform.is_process_group_alive(pgid)


async def _terminate_process_group(
    pgid: int,
    proc: asyncio.subprocess.Process,
    *,
    only_if_alive: bool = False,
    job: Any = None,
) -> None:
    """Terminate the entire process group/job tree, even if the leader exited."""
    if platform.IS_WINDOWS:
        if job is not None:
            await asyncio.to_thread(end_command, pgid, job)
        else:
            platform.kill_process_tree(pgid, grace_seconds=0.2)
        if proc.returncode is None:
            try:
                proc.kill()
            except (ProcessLookupError, OSError):
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except (asyncio.TimeoutError, ProcessLookupError, OSError):
                pass
        return

    if only_if_alive and not _pgid_alive(pgid) and proc.returncode is not None:
        return

    platform.signal_process_group(pgid, signal.SIGTERM)

    for _ in range(5):
        if not _pgid_alive(pgid):
            break
        await asyncio.sleep(0.05)

    if _pgid_alive(pgid):
        platform.signal_process_group(pgid, platform.SIGKILL, force=True)

    if proc.returncode is None:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            await asyncio.wait_for(proc.wait(), timeout=1.0)
        except (asyncio.TimeoutError, ProcessLookupError, OSError):
            pass


async def _emit_delta(cb: OutputDeltaCallback | None, text: str) -> None:
    if cb is None or not text:
        return
    res = cb(text)
    if inspect.isawaitable(res):
        await res


async def run_command_detailed(
    workspace_path: str | Path,
    command: str,
    timeout_seconds: int | None = None,
    on_output_delta: OutputDeltaCallback | None = None,
    sandbox_policy: str = "workspace",
    is_alone: bool = False,
    bypass: bool = False,
    is_rule_run: bool = False,
    read_only_paths: Sequence[str | Path] = (),
    git_paths: Sequence[str | Path] = (),
    widget_env: dict[str, str] | None = None,
) -> CommandResult:
    root = resolve_workspace_path(workspace_path, ".")
    if not command or not command.strip():
        raise ValueError("command must not be empty")

    timeout = None if timeout_seconds is None else max(1, int(timeout_seconds))
    env = _build_sanitized_env()
    if widget_env and not is_rule_run:
        env.update(widget_env)

    profile = command_profile(
        sandbox_policy,
        root,
        is_alone=is_alone,
        bypass=bypass,
        is_rule_run=is_rule_run,
        read_only_paths=read_only_paths,
        git_paths=git_paths,
    )
    # On a Mac the sandbox keeps every command out of other apps, whoever said yes to it.
    if sys.platform != "darwin" and not bypass and steers_apps(command):
        raise WorkspaceSecurityError("Use this session's app tools instead.")  # words: draft
    if platform.IS_WINDOWS:
        env["PATH"] = await asyncio.to_thread(newest_path)
        env.setdefault("PYTHONIOENCODING", "utf-8")  # Otherwise Python writes for an old console there.
        exec_args = shell_for_scripts(command, environ=env)
    elif profile is not None:
        exec_args = [
            "/usr/bin/sandbox-exec",
            "-p",
            profile,
            "/bin/zsh",
            "-lc",
            command,
        ]
    elif sys.platform == "darwin" and Path("/bin/zsh").exists():
        exec_args = ["/bin/zsh", "-lc", command]
    else:
        shell = shutil.which("bash") or shutil.which("zsh") or "/bin/sh"
        exec_args = [shell, "-lc" if Path(shell).name in ("bash", "zsh") else "-c", command]

    proc = await asyncio.create_subprocess_exec(
        *exec_args,
        cwd=str(root),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **own_group(),
    )
    pgid = proc.pid
    win_job = None
    if platform.IS_WINDOWS and platform.WindowsJobObject is not None:
        try:
            win_job = platform.WindowsJobObject(kill_on_close=False)
            if not win_job.assign_pid(pgid):
                win_job.close()
                win_job = None
        except OSError:
            win_job = None
    commands = CommandRegistry.shared()

    stdout_parts: list[str] = []
    stderr_parts: list[str] = []
    cap_state: dict[str, Any] = {"bytes": 0, "truncated": False}
    truncation_marker = "\n... [output truncated at 64KB limit]\n"

    async def _append_bounded(bucket: list[str], text: str) -> None:
        if not text or cap_state["truncated"]:
            return
        encoded = text.encode("utf-8", errors="replace")
        remaining = MAX_COMMAND_OUTPUT_BYTES - int(cap_state["bytes"])
        if len(encoded) <= remaining:
            cap_state["bytes"] = int(cap_state["bytes"]) + len(encoded)
            bucket.append(text)
            await _emit_delta(on_output_delta, text)
        else:
            kept = _whole_words(encoded[: max(0, remaining)].decode("utf-8", errors="ignore"))
            cap_state["bytes"] = MAX_COMMAND_OUTPUT_BYTES
            cap_state["truncated"] = True
            if kept:
                bucket.append(kept)
                await _emit_delta(on_output_delta, kept)
            bucket.append(truncation_marker)
            await _emit_delta(on_output_delta, truncation_marker)

    async def _read_stream(
        stream: asyncio.StreamReader | None, bucket: list[str]
    ) -> None:
        if stream is None:
            return
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                break
            if cap_state["truncated"]:
                continue
            text = decoder.decode(chunk)
            if text:
                await _append_bounded(bucket, text)
        if not cap_state["truncated"]:
            tail = decoder.decode(b"", final=True)
            if tail:
                await _append_bounded(bucket, tail)

    reader_task = asyncio.gather(
        _read_stream(proc.stdout, stdout_parts),
        _read_stream(proc.stderr, stderr_parts),
    )

    async def _finish() -> None:
        if platform.IS_WINDOWS:
            # There `wait` also waits for the pipes, which a program in the background may hold open.
            while proc.returncode is None:
                await asyncio.sleep(0.02)
        else:
            await proc.wait()
        # The command has ended. A program it left running in the background must not keep the step open.
        done, _ = await asyncio.wait({reader_task}, timeout=LEFT_RUNNING_SECONDS)
        if not done:
            await _terminate_process_group(pgid, proc, only_if_alive=False, job=win_job)
        await reader_task

    try:
        await asyncio.to_thread(commands.started, pgid)
        await asyncio.wait_for(_finish(), timeout=timeout)
    except asyncio.TimeoutError:
        await _terminate_process_group(pgid, proc, job=win_job)
        return CommandResult(
            output=f"Command timed out after {timeout}s (exit_code=-1)",
            exit_code=-1,
            timed_out=True,
            truncated=bool(cap_state["truncated"]),
        )
    except asyncio.CancelledError:
        await _terminate_process_group(pgid, proc, job=win_job)
        raise
    finally:
        # Always terminate any surviving descendants in the process group.
        try:
            await _terminate_process_group(pgid, proc, only_if_alive=True, job=win_job)
        finally:
            if win_job is not None:
                win_job.close()
        commands.finished(pgid)

    exit_code = proc.returncode if proc.returncode is not None else 0
    stdout = "".join(stdout_parts)
    stderr = "".join(stderr_parts)
    parts: list[str] = [f"exit_code: {exit_code}"]
    if profile and exit_code and sandbox_policy != "unrestricted" and "Operation not permitted" in stderr:
        parts.append(f"The command may have reached the {sandbox_policy} sandbox limit.")  # words: draft
    if stdout:
        parts.append(f"stdout:\n{stdout}")
    if stderr:
        parts.append(f"stderr:\n{stderr}")
    return CommandResult(
        output=truncate_output("\n".join(parts)),
        exit_code=exit_code,
        timed_out=False,
        truncated=bool(cap_state["truncated"]),
    )


async def run_command(
    workspace_path: str | Path,
    command: str,
    timeout_seconds: int | None = None,
    on_output_delta: OutputDeltaCallback | None = None,
    sandbox_policy: str = "workspace",
) -> str:
    res = await run_command_detailed(
        workspace_path,
        command,
        timeout_seconds=timeout_seconds,
        on_output_delta=on_output_delta,
        sandbox_policy=sandbox_policy,
    )
    return res.output


def build_tool_preview(
    workspace_path: str | Path,
    tool_name: str,
    arguments: dict[str, Any],
    sandbox_policy: str = "workspace",
    *,
    guard_settings: GuardSettings | None = None,
    read_only_paths: Sequence[str | Path] = (),
) -> ToolPreview:
    validated = validate_tool_arguments(tool_name, arguments)
    if tool_name == "edit_file":
        return preview_edit_file(
            workspace_path,
            path=validated["path"],
            old_text=validated["old_text"],
            new_text=validated["new_text"],
            guard_settings=guard_settings,
            read_only_paths=read_only_paths,
        )
    if tool_name == "write_file":
        return preview_write_file(
            workspace_path,
            path=validated["path"],
            content=validated["content"],
            guard_settings=guard_settings,
            read_only_paths=read_only_paths,
        )
    if tool_name == "run_command":
        return preview_run_command(
            workspace_path,
            command=validated["command"],
            timeout_seconds=validated["timeout_seconds"],
            sandbox_policy=sandbox_policy,
        )
    if tool_name == "web_search":
        return ToolPreview(summary=f"Search web: {validated['query'][:120]}")
    if tool_name == "web_fetch":
        return ToolPreview(summary=f"Fetch URL: {validated['url'][:120]}")
    if tool_name == "call_tool":
        return ToolPreview(
            summary=f"Call MCP tool: {validated['server']}/{validated['tool']}"
        )
    if tool_name == "write_document":
        return preview_write_document(
            workspace_path,
            path=validated["path"],
            kind=validated["kind"],
            spec=validated["spec"],
        )
    if tool_name == SUGGEST_RULE_TOOL_NAME:
        return ToolPreview(summary=f"Suggest rule: {validated['sentence'][:120]}")
    if tool_name in PREVIEW_TOOLS:
        return ToolPreview(summary=preview_tool_summary(tool_name, validated))
    return ToolPreview(summary=f"Run tool: {tool_name}")


async def execute_tool_detailed(
    workspace_path: str | Path,
    tool_name: str,
    arguments: dict[str, Any],
    on_output_delta: OutputDeltaCallback | None = None,
    *,
    mutation_plan: FileMutationPlan | None = None,
    is_cancelled: Callable[[], bool] | None = None,
    sandbox_policy: str = "workspace",
    is_alone: bool = False,
    bypass: bool = False,
    is_rule_run: bool = False,
    guard_settings: GuardSettings | None = None,
    read_only_paths: Sequence[str | Path] = (),
    git_paths: Sequence[str | Path] = (),
    repos: Sequence[Any] | None = None,
    widget_env: dict[str, str] | None = None,
) -> ToolExecutionResult:
    validated = validate_tool_arguments(tool_name, arguments)
    if tool_name == "list_dir":
        out = await asyncio.to_thread(list_dir, workspace_path, validated["path"])
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "find_files":
        out = await asyncio.to_thread(
            find_files, workspace_path, validated["pattern"], validated["path"]
        )
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "read_file":
        out = await asyncio.to_thread(
            read_file,
            workspace_path,
            validated["path"],
            validated["start_line"],
            validated["end_line"],
        )
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "read_document":
        out = await asyncio.to_thread(
            read_document,
            workspace_path,
            validated["path"],
            validated["page_start"],
            validated["page_end"],
            validated["sheet"],
            validated["row_start"],
            validated["row_end"],
            validated["ocr"],
        )
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "write_document":
        if mutation_plan is not None:
            out = await asyncio.to_thread(
                commit_write_document,
                mutation_plan,
                is_cancelled=is_cancelled,
            )
            return ToolExecutionResult(output=out, is_error=False)
        out = await asyncio.to_thread(
            write_document,
            workspace_path,
            validated["path"],
            validated["kind"],
            validated["spec"],
        )
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "search_files":
        out = await search_files(
            workspace_path, query=validated["query"], glob=validated["glob"]
        )
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "git_status":
        out = await git_status(workspace_path, repos=repos)
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "git_diff":
        out = await git_diff(workspace_path, path=validated["path"], repos=repos)
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name in ("edit_file", "write_file"):
        if mutation_plan is not None:
            _reject_read_only_path(
                Path(mutation_plan.workspace_root) / mutation_plan.rel_path,
                read_only_paths,
                mutation_plan.rel_path,
            )
            out = await asyncio.to_thread(
                commit_file_mutation,
                mutation_plan,
                is_cancelled=is_cancelled,
                guard_settings=guard_settings,
            )
            return ToolExecutionResult(output=out, is_error=False)
        if tool_name == "edit_file":
            out = await asyncio.to_thread(
                edit_file,
                workspace_path,
                validated["path"],
                validated["old_text"],
                validated["new_text"],
                guard_settings=guard_settings,
                read_only_paths=read_only_paths,
            )
            return ToolExecutionResult(output=out, is_error=False)
        out = await asyncio.to_thread(
            write_file,
            workspace_path,
            validated["path"],
            validated["content"],
            guard_settings=guard_settings,
            read_only_paths=read_only_paths,
        )
        return ToolExecutionResult(output=out, is_error=False)
    if tool_name == "run_command":
        cmd_res = await run_command_detailed(
            workspace_path,
            widget_env=widget_env,
            command=validated["command"],
            timeout_seconds=validated["timeout_seconds"],
            on_output_delta=on_output_delta,
            sandbox_policy=sandbox_policy,
            is_alone=is_alone,
            bypass=bypass,
            is_rule_run=is_rule_run,
            read_only_paths=read_only_paths,
            git_paths=git_paths,
        )
        return ToolExecutionResult(output=cmd_res.output, is_error=cmd_res.is_error, timed_out=cmd_res.timed_out)
    raise ValueError(f"Unknown tool: {tool_name}")


async def execute_tool(
    workspace_path: str | Path,
    tool_name: str,
    arguments: dict[str, Any],
    on_output_delta: OutputDeltaCallback | None = None,
    sandbox_policy: str = "workspace",
) -> str:
    res = await execute_tool_detailed(
        workspace_path,
        tool_name,
        arguments,
        on_output_delta=on_output_delta,
        sandbox_policy=sandbox_policy,
    )
    return res.output
