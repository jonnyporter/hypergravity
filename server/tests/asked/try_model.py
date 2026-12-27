"""Run the made up cases against a real model. Nothing here runs by itself.

    cd server
    python tests/asked/try_model.py --run 'claude -p --model haiku'
    python tests/asked/try_model.py --url http://127.0.0.1:1234 --model NAME

`--run` is any program that reads the request from its input and writes the answer. `--url` is any
server that speaks like OpenAI. `--only NAME` tries one case, `--show` prints what was kept.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import urllib.request
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parents[2]), str(Path(__file__).parents[1])]

from asked.cases import CASES, Case  # noqa: E402

from hypergravity_server.asked.judge import judge, normal, parse, verdict  # noqa: E402
from hypergravity_server.asked.pack import SYSTEM, bounded, prompt  # noqa: E402
from hypergravity_server.asked.types import AskedCheck  # noqa: E402


def ask(options: argparse.Namespace, text: str) -> str:
    if options.run:
        done = subprocess.run(
            shlex.split(options.run), input=f"{SYSTEM}\n\n{text}", capture_output=True, text=True, timeout=600,
            check=True,
        )
        return done.stdout
    body = {
        "model": options.model, "temperature": 0,
        "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
    }
    request = urllib.request.Request(
        f"{options.url.rstrip('/')}/v1/chat/completions", json.dumps(body).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=600) as answer:
        return json.load(answer)["choices"][0]["message"]["content"]


def score(case: Case, check: AskedCheck) -> tuple[int, int, bool]:
    """Missing points found, false alarms, and whether it wrongly said that everything is there."""
    wanted = [normal(words) for words in case.truth]
    raised = [normal(p.quote) for p in check.points if p.answer in ("missing", "partly")]

    def same(a: str, b: str) -> bool:
        return a in b or b in a

    found = sum(any(same(w, r) for r in raised) for w in wanted)
    false = sum(not any(same(w, r) for w in wanted) for r in raised)
    wrong = bool(wanted) and verdict(check)["kind"] in ("all_there", "settled") and not case.fine
    return found, false, wrong


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    options.add_argument("--run")
    options.add_argument("--url")
    options.add_argument("--model", default="")
    options.add_argument("--only")
    options.add_argument("--show", action="store_true")
    chosen = options.parse_args()
    if not (chosen.run or chosen.url):
        options.error("name a model with --run or --url")
    total = found = false = wrong = unread = cases = 0
    for case in CASES:
        if (chosen.only and chosen.only != case.name) or case.cut:
            continue
        packed = bounded(case.material())
        try:
            raw = parse(ask(chosen, prompt(packed)))
        except (OSError, subprocess.SubprocessError, KeyError, ValueError) as exc:
            print(f"{case.name}: no answer ({type(exc).__name__})")
            raw = None
        cases += 1
        if raw is None:
            unread += 1
            continue
        check = judge(raw, packed)
        hit, alarm, bad = score(case, check)
        total += len(case.truth)
        found += hit
        false += alarm
        wrong += bad
        mark = "WRONG ALL THERE" if bad else "ok" if hit == len(case.truth) and not alarm else "off"
        print(f"{case.name}: {verdict(check)['kind']}, {hit} of {len(case.truth)} found, {alarm} false, {mark}")
        if chosen.show:
            for p in check.points:
                print(f"    {p.answer:8} {p.quote}")
    print(
        f"\n{cases} cases. Missing points found: {found} of {total}. False alarms: {false}. "
        f"Wrong \"Everything is there\": {wrong}. Unreadable answers: {unread}."
    )
    return 1 if wrong else 0


if __name__ == "__main__":
    raise SystemExit(main())
