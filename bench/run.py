"""Runs the tests on one engine and writes what it measured.

    python bench/run.py --engine lmstudio --model <folder of an MLX model> --tests read,write --out numbers.json

It adds to a file that is there already, so the tests can be done in pieces. With 75 it says that
the person needs the Mac now. See README.md.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import secrets
import signal
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "server"), str(HERE)]

import mac  # noqa: E402
from gpu import GPUWatch  # noqa: E402
import texts  # noqa: E402
from lmstudio import LMStudio, SomebodyWorks  # noqa: E402
from tests import all_tests  # noqa: E402


def engine_for(choice: argparse.Namespace, family: str) -> Any:
    if choice.engine == "lmstudio":
        return LMStudio(choice.key or choice.model.name.lower().removesuffix("-4bit").removesuffix("-8bit"), family, choice.context, choice.option)
    from ours import Ours

    return Ours(choice.model, family, choice.context, choice.option)


async def measure(choice: argparse.Namespace) -> None:
    config = json.loads((choice.model / "config.json").read_text("utf-8"))
    family = str(config["model_type"])
    engine = engine_for(choice, family)
    numbers: dict[str, Any] = json.loads(choice.out.read_text("utf-8")) if choice.out.exists() else {
        "mac": mac.about(), "text": texts.identity(), "tests": {},
        "model": {"family": family, "bits": (config.get("quantization") or {}).get("bits"), "name": choice.model.name},
    }
    numbers["engine"] = {"name": engine.name} | engine.about()
    run = secrets.token_hex(3)
    watch = mac.MemoryWatch(engine.pids)
    before = watch.base()
    print(f"{engine.name}: loaded in {await engine.start():.1f} s", flush=True)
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
                async for name, answer, more in all_tests()[wanted](engine, f"{run}{turn}", turn):
                    figures = {"when": time.strftime("%Y-%m-%d %H:%M"), "turn": turn, "gpu": clock.end(), "at_rest": rest, "heat": [heat, heat := mac.heat()]}
                    figures |= answer.figures() | more | {"begins": (answer.thinking + answer.text)[:200]}
                    # What is neither the model nor kept is what the work took, with memory the engine holds back for later.
                    figures["memory"] = {"most_gb": round((watch.lately() - before) / mac.GB, 2)} | engine.keeps()
                    numbers["tests"].setdefault(name, []).append(figures)
                    choice.out.write_text(json.dumps(numbers, indent=1), "utf-8")
                    shown = {k: v for k, v in figures.items() if k not in ("when", "turn", "steps", "calls", "begins", "at_rest")}
                    print(f"{name}: {shown}", flush=True)
                    if choice.show:
                        print(f"--- thinking\n{answer.thinking}\n--- text\n{answer.text}\n--- calls\n{answer.calls}", flush=True)
                engine.give_way()
    finally:
        seen = watch.finish()
        await engine.stop()
        old = numbers.get("memory", {})
        numbers["memory"] = old | {
            "most_gb": max(old.get("most_gb", 0), round(seen["most_gb"] - before / mac.GB, 2)),
            "swapped_out_gb": round(old.get("swapped_out_gb", 0) + seen["swapped_out_gb"], 2),
        }
        choice.out.write_text(json.dumps(numbers, indent=1), "utf-8")
        print("memory", numbers["memory"], flush=True)


def main() -> int:
    ask = argparse.ArgumentParser(description="Measures an engine for local models.")
    ask.add_argument("--engine", choices=("lmstudio", "ours"), required=True)
    ask.add_argument("--model", type=Path, required=True, help="folder of an MLX model")
    ask.add_argument("--key", help="the model's key in LM Studio, where it is not the folder's name")
    ask.add_argument("--tests", default="read,write,file,call,long,new,project,run")
    ask.add_argument("--turns", type=int, default=3)
    ask.add_argument("--first", type=int, default=0, help="number of the first turn, to go on with an earlier run")
    ask.add_argument("--context", type=int, default=40960)
    ask.add_argument("--option", action="append", default=[], help="passed on to the engine")
    ask.add_argument("--show", action="store_true", help="also print what the model wrote")
    ask.add_argument("--out", type=Path, required=True)
    choice = ask.parse_args()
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
        asyncio.get_running_loop().add_signal_handler(sign, work.cancel)
    await work


if __name__ == "__main__":
    sys.exit(main())
