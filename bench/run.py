"""Runs the tests on one engine and writes what it measured.

    python bench/run.py --engine lmstudio --model <folder of an MLX model> --tests read,write --out numbers.json
    python bench/run.py --same a.json b.json

It adds to a file that is there already, so the tests can be done in pieces. With 75 it says that
the person needs the Mac now. See README.md.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import re
import secrets
import signal
import sys
import time
from contextlib import suppress
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "server")]

import mac  # noqa: E402
import texts  # noqa: E402
from answer import Answer  # noqa: E402
from gpu import GPUWatch  # noqa: E402
from lmstudio import LMStudio, SomebodyWorks  # noqa: E402
from bench_cases import all_tests  # noqa: E402

_RUN_NAME = re.compile(r"[A-Za-z0-9]{1,12}")


def run_name(value: str) -> str:
    """Checks that a --run name is safe for prompts and file names."""
    if not _RUN_NAME.fullmatch(value):
        raise argparse.ArgumentTypeError("must be 1 to 12 letters or digits")
    return value


def _written(answer: Answer) -> list[Any]:
    calls = [[call.get("name", ""), call.get("arguments", "")] for call in answer.calls]
    return [answer.text, calls]


def fingerprint(first: Answer, *rest: Answer) -> str:
    """First 16 hex characters of sha256 over text and calls, without keeping the text."""
    body: Any = _written(first) if not rest else [_written(answer) for answer in (first, *rest)]
    return hashlib.sha256(json.dumps(body).encode("utf-8")).hexdigest()[:16]


class _Seen:
    """Records every engine.ask answer so multi-step tests keep each step's text and boundaries."""

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self.answers: list[Answer] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(self._engine, name)

    async def ask(self, *args: Any, **kwargs: Any) -> Answer:
        answer = await self._engine.ask(*args, **kwargs)
        self.answers.append(answer)
        return answer


def _resolve_run(chosen: str | None, existing: dict[str, Any]) -> str:
    """Keeps the recorded run name when adding to an existing file, and refuses a mismatch."""
    prior = existing.get("run")
    if prior is not None:
        prior_name = run_name(str(prior))
        if chosen is not None and chosen != prior_name:
            raise ValueError(f"output file already uses --run {prior_name}, not {chosen}")
        return prior_name
    return run_name(chosen) if chosen is not None else secrets.token_hex(3)


def _turns(entries: list[dict[str, Any]]) -> dict[tuple[bool, int], list[str | None]]:
    grouped: dict[tuple[bool, int], list[str | None]] = {}
    for index, entry in enumerate(entries):
        turn = entry.get("turn")
        key = (True, int(turn)) if turn is not None else (False, index)
        text = entry.get("text")
        grouped.setdefault(key, []).append(text if isinstance(text, str) and text else None)
    return grouped


def compare(
    first: dict[str, Any], second: dict[str, Any], labels: tuple[str, str] = ("A", "B"),
) -> tuple[bool, list[str]]:
    """Checks for each test whether both runs wrote the same text."""
    first_tests: dict[str, list[dict[str, Any]]] = first.get("tests") or {}
    second_tests: dict[str, list[dict[str, Any]]] = second.get("tests") or {}
    names = list(dict.fromkeys([*first_tests, *second_tests]))
    if not names:
        return False, ["missing    (no tests in either file)"]
    all_same, lines = True, []
    for name in names:
        left_entries, right_entries = first_tests.get(name) or [], second_tests.get(name) or []
        if not left_entries and not right_entries:
            all_same = False
            lines.append(f"missing    {name} (no runs in either file)")
            continue
        if not left_entries or not right_entries:
            all_same = False
            where = labels[0] if left_entries else labels[1]
            lines.append(f"missing    {name} (only in {where})")
            continue
        left, right = _turns(left_entries), _turns(right_entries)
        has_diff, notes = False, []
        for key in sorted(left.keys() | right.keys()):
            has_turn, number = key
            left_vals, right_vals = left.get(key, []), right.get(key, [])
            count = max(len(left_vals), len(right_vals))
            for pos in range(count):
                lv = left_vals[pos] if pos < len(left_vals) else None
                rv = right_vals[pos] if pos < len(right_vals) else None
                slot = (f"turn {number}" if count == 1 else f"turn {number} #{pos + 1}") if has_turn else f"entry {number}"
                if lv and rv and lv != rv:
                    has_diff = True
                    notes.append(f"{slot}: {lv} vs {rv}")
                elif not lv or not rv:
                    if not lv:
                        notes.append(f"{slot} missing in {labels[0]}")
                    if not rv:
                        notes.append(f"{slot} missing in {labels[1]}")
        if has_diff:
            all_same = False
            lines.append(f"different  {name} ({'; '.join(notes)})")
        elif notes:
            all_same = False
            lines.append(f"missing    {name} ({'; '.join(notes)})")
        else:
            lines.append(f"same       {name}")
    return all_same, lines


def same(first: Path, second: Path) -> int:
    labels = (first.name, second.name) if first.name != second.name else (str(first), str(second))
    ok, lines = compare(json.loads(first.read_text("utf-8")), json.loads(second.read_text("utf-8")), labels)
    for line in lines:
        print(line)
    return 0 if ok else 1


def engine_for(choice: argparse.Namespace, family: str) -> Any:
    if choice.engine == "lmstudio":
        return LMStudio(choice.key or choice.model.name.lower().removesuffix("-4bit").removesuffix("-8bit"), family, choice.context, choice.option)
    from ours import Ours

    return Ours(choice.model, family, choice.context, choice.option)


async def measure(choice: argparse.Namespace) -> None:
    existed = choice.out.exists()
    existing: dict[str, Any] = json.loads(choice.out.read_text("utf-8")) if existed else {}
    run = _resolve_run(choice.run, existing)
    config = json.loads((choice.model / "config.json").read_text("utf-8"))
    family = str(config["model_type"])
    engine = engine_for(choice, family)
    numbers: dict[str, Any] = existing if existed else {
        "mac": mac.about(), "text": texts.identity(), "tests": {},
        "model": {"family": family, "bits": (config.get("quantization") or {}).get("bits"), "name": choice.model.name},
    }
    numbers["engine"] = {"name": engine.name} | engine.about()
    numbers["run"] = run
    watch = mac.MemoryWatch(engine.pids)
    before = watch.base()
    print(f"{engine.name}: loaded in {await engine.start():.1f} s", flush=True)
    wrote = False
    try:
        await asyncio.sleep(1.5)
        numbers["memory"] = numbers.get("memory", {}) | {"loaded_gb": round((watch.now - before) / mac.GB, 2)}
        clock = GPUWatch()
        watch.lately()
        for turn in range(choice.first, choice.first + choice.turns):
            for wanted in choice.tests.split(","):
                # What the screen and other programs ask of the graphics chip while the engine rests.
                clock.begin()
                await asyncio.sleep(2)
                rest = clock.end()
                clock.begin()
                heat = mac.heat()
                seen = _Seen(engine)
                async for name, answer, more in all_tests()[wanted](seen, f"{run}{turn}", turn):
                    recorded, seen.answers = seen.answers, []
                    figures = {"when": time.strftime("%Y-%m-%d %H:%M"), "turn": turn, "gpu": clock.end(), "at_rest": rest, "heat": [heat, heat := mac.heat()]}
                    figures |= {"text": fingerprint(*recorded) if recorded else fingerprint(answer)} | answer.figures() | more
                    figures["begins"] = (answer.thinking + answer.text)[:200]
                    # What is neither the model nor kept is what the work took, with memory the engine holds back for later.
                    figures["memory"] = {"most_gb": round((watch.lately() - before) / mac.GB, 2)} | engine.keeps()
                    numbers.setdefault("tests", {}).setdefault(name, []).append(figures)
                    choice.out.write_text(json.dumps(numbers, indent=1), "utf-8")
                    wrote = True
                    shown = {k: v for k, v in figures.items() if k not in ("when", "turn", "steps", "calls", "begins", "at_rest")}
                    print(f"{name}: {shown}", flush=True)
                    if choice.show:
                        print(f"--- thinking\n{answer.thinking}\n--- text\n{answer.text}\n--- calls\n{answer.calls}", flush=True)
                engine.give_way()
    finally:
        seen_memory = watch.finish()
        await engine.stop()
        old = numbers.get("memory", {})
        numbers["memory"] = old | {
            "most_gb": max(old.get("most_gb", 0), round(seen_memory["most_gb"] - before / mac.GB, 2)),
            "swapped_out_gb": round(old.get("swapped_out_gb", 0) + seen_memory["swapped_out_gb"], 2),
        }
        if wrote or not existed:
            choice.out.write_text(json.dumps(numbers, indent=1), "utf-8")
        print("memory", numbers["memory"], flush=True)


def main(argv: list[str] | None = None) -> int:
    ask = argparse.ArgumentParser(description="Measures an engine for local models.")
    ask.add_argument("--engine", choices=("lmstudio", "ours"))
    ask.add_argument("--model", type=Path, help="folder of an MLX model")
    ask.add_argument("--key", help="the model's key in LM Studio, where it is not the folder's name")
    ask.add_argument("--tests", default="read,write,file,call,long,new,project,run")
    ask.add_argument("--turns", type=int, default=3)
    ask.add_argument("--first", type=int, default=0, help="number of the first turn, to go on with an earlier run")
    ask.add_argument("--context", type=int, default=40960)
    ask.add_argument("--option", action="append", default=[], help="passed on to the engine")
    ask.add_argument("--run", type=run_name, metavar="NAME", help="name for the prompts, at most 12 letters or digits")
    ask.add_argument("--show", action="store_true", help="also print what the model wrote")
    ask.add_argument("--out", type=Path)
    ask.add_argument("--same", nargs=2, type=Path, metavar=("A", "B"), help="check whether two runs wrote the same")
    choice = ask.parse_args(argv)
    if choice.same:
        return same(*choice.same)
    missing = [flag for flag, value in (("--engine", choice.engine), ("--model", choice.model), ("--out", choice.out)) if not value]
    if missing:
        ask.error(f"the following arguments are required: {', '.join(missing)}")
    if choice.out.exists():
        try:
            _resolve_run(choice.run, json.loads(choice.out.read_text("utf-8")))
        except (ValueError, argparse.ArgumentTypeError) as why:
            ask.error(str(why))
    if mac.free_share() < 60:
        print("Less than 60 % of the memory is free. Try again later.")
        return 75
    try:
        asyncio.run(ended_in_order(choice))
    except SomebodyWorks as why:
        print(why)
        return 75
    except asyncio.CancelledError:
        return 75
    return 0


async def ended_in_order(choice: argparse.Namespace) -> None:
    """Also when it is told to end: the model leaves the memory first."""
    work = asyncio.ensure_future(measure(choice))
    for sign in (signal.SIGTERM, signal.SIGINT):
        with suppress(NotImplementedError):  # Windows has no such signals.
            asyncio.get_running_loop().add_signal_handler(sign, work.cancel)
    await work


if __name__ == "__main__":
    sys.exit(main())
