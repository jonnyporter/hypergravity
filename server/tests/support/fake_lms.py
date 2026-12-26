#!/usr/bin/env python3
"""Fake lms command-line tool backed by the shared fake LM Studio state file."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

# Allow running directly as a script from any working directory.
_SUPPORT_DIR = Path(__file__).resolve().parent
if str(_SUPPORT_DIR) not in sys.path:
    sys.path.insert(0, str(_SUPPORT_DIR))

from fake_lmstudio import DEFAULT_CONTEXT_LENGTH, load_state, save_state


def _get_state_path() -> Path:
    raw = os.environ.get("FAKE_LMS_STATE", "").strip()
    if not raw:
        raise RuntimeError("FAKE_LMS_STATE is not set.")
    return Path(raw)


def _get_delay() -> float:
    raw = os.environ.get("FAKE_LMS_DELAY", "").strip()
    if not raw:
        return 0.0
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.0


def _cmd_ls(state: dict[str, Any], as_json: bool) -> int:
    items: list[dict[str, Any]] = []
    for model in state.get("models", []):
        if not isinstance(model, dict) or not model.get("id"):
            continue
        mid = str(model["id"])
        item: dict[str, Any] = {
            "type": "llm",
            "modelKey": mid,
            "id": mid,
            "displayName": str(model.get("display_name") or mid),
            "architecture": str(model.get("architecture") or "unknown"),
            "paramsString": str(model.get("params") or ""),
            "format": str(model.get("format") or "mlx"),
            "quantization": str(model.get("quantization") or ""),
            "sizeBytes": int(model.get("size_bytes") or 0),
            "vision": bool(model.get("vision", False)),
            "trainedForToolUse": bool(model.get("tool_use", False)),
            "path": str(model.get("path") or mid),
        }
        max_ctx = model.get("max_context_length", 131072)
        if max_ctx is not None:
            item["maxContextLength"] = int(max_ctx)
        items.append(item)
    if as_json:
        print(json.dumps(items))
    else:
        for item in items:
            print(f"{item['modelKey']} ({item['paramsString']}, {item['format']})")
    return 0


def _cmd_ps(state: dict[str, Any], as_json: bool) -> int:
    instances: list[dict[str, Any]] = []
    for entry in state.get("loaded", []):
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        mid = str(entry["id"])
        ctx = int(entry.get("context_length") or DEFAULT_CONTEXT_LENGTH)
        instances.append(
            {
                "type": "llm",
                "identifier": mid,
                "modelKey": mid,
                "id": mid,
                "contextLength": ctx,
                "status": "idle",
            }
        )
    if as_json:
        print(json.dumps(instances))
    else:
        if not instances:
            print("No models loaded.")
        for inst in instances:
            print(f"{inst['identifier']} (context {inst['contextLength']})")
    return 0


def _cmd_load(
    state_path: Path,
    state: dict[str, Any],
    model_id: str,
    context_length: int,
) -> int:
    if context_length <= 0:
        print("Context length must be positive.", file=sys.stderr)
        return 1

    known_ids = {
        str(m["id"])
        for m in state.get("models", [])
        if isinstance(m, dict) and m.get("id")
    }
    if model_id not in known_ids:
        print(f"Model not found: {model_id}", file=sys.stderr)
        return 1

    delay = _get_delay()
    steps = [
        f"Loading {model_id}... 20%",
        f"Loading {model_id}... 55%",
        f"Loading {model_id}... 85%",
        f"Loading {model_id}... 100%",
    ]
    for idx, line in enumerate(steps):
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        if delay > 0 and idx + 1 < len(steps):
            time.sleep(delay)

    loaded = [
        entry
        for entry in state.get("loaded", [])
        if isinstance(entry, dict) and str(entry.get("id") or "") != model_id
    ]
    loaded.append({"id": model_id, "context_length": int(context_length)})
    state["loaded"] = loaded
    save_state(state_path, state)
    print(f"Loaded {model_id} with context length {context_length}.")
    return 0


def _cmd_unload(
    state_path: Path,
    state: dict[str, Any],
    *,
    unload_all: bool,
    model_id: str | None,
) -> int:
    if unload_all:
        state["loaded"] = []
        save_state(state_path, state)
        print("Unloaded all models.")
        return 0

    if not model_id:
        print("Specify a model id or --all.", file=sys.stderr)
        return 1

    existing = [
        entry
        for entry in state.get("loaded", [])
        if isinstance(entry, dict) and entry.get("id")
    ]
    remaining = [
        entry
        for entry in existing
        if str(entry["id"]) != model_id
        and not str(entry["id"]).startswith(f"{model_id}:")
    ]
    if len(remaining) == len(existing):
        print(f"No models loaded matching {model_id}.", file=sys.stderr)
        return 1

    state["loaded"] = remaining
    save_state(state_path, state)
    print(f"Unloaded {model_id}.")
    return 0


def _cmd_server(state_path: Path, action: str) -> int:
    load_state(state_path)
    if action == "start":
        print("Server started.")
        return 0
    if action == "status":
        print("The server is running.")
        return 0
    print(f"Unknown server action: {action}", file=sys.stderr)
    return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lms", description="Fake LM Studio CLI.")
    subparsers = parser.add_subparsers(dest="command")

    ls_parser = subparsers.add_parser("ls")
    ls_parser.add_argument("--json", action="store_true")

    ps_parser = subparsers.add_parser("ps")
    ps_parser.add_argument("--json", action="store_true")

    load_parser = subparsers.add_parser("load")
    load_parser.add_argument("model_id")
    load_parser.add_argument(
        "--context-length",
        type=int,
        default=DEFAULT_CONTEXT_LENGTH,
    )
    load_parser.add_argument("-y", "--yes", action="store_true")
    load_parser.add_argument("--identifier", default=None)

    unload_parser = subparsers.add_parser("unload")
    unload_parser.add_argument("model_id", nargs="?")
    unload_parser.add_argument("--all", action="store_true", dest="unload_all")

    server_parser = subparsers.add_parser("server")
    server_parser.add_argument("action", choices=["start", "status"])

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_usage(sys.stderr)
        return 1

    try:
        state_path = _get_state_path()
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    if args.command == "server":
        return _cmd_server(state_path, args.action)

    state = load_state(state_path)
    if args.command == "ls":
        return _cmd_ls(state, as_json=bool(args.json))
    if args.command == "ps":
        return _cmd_ps(state, as_json=bool(args.json))
    if args.command == "load":
        return _cmd_load(state_path, state, args.model_id, int(args.context_length))
    if args.command == "unload":
        return _cmd_unload(
            state_path,
            state,
            unload_all=bool(args.unload_all),
            model_id=args.model_id,
        )

    print(f"Unknown command: {args.command}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
