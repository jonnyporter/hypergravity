"""One resident-model comparison trial. Run the engines separately. See docs/plan/perigee-nanoattention.md."""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

import mac

TASKS = {
    "code": (
        "Write a Python function that finds the longest common prefix of a list of strings. Handle an empty list. "
        "Include tests for an empty list, a singleton, matching words and no shared prefix. Include two more "
        "adversarial examples and explain the time complexity."
    ),
    "tools": (
        'Return only a JSON array containing eight tool calls. Each item has a tool key equal to "schedule" and '
        'an arguments object with keys title, date and hour. Use titles "Review 1" through "Review 8". Start on '
        "2031-03-10 at 09:00. Advance by one calendar day each time. Use ISO dates and integer hours."
    ),
    "math": (
        "Show how to calculate the sum of the integers from 1 to 1000. Explain two methods and check each result "
        "using the first ten integers."
    ),
    "long": (
        "Review this inventory and list the section numbers with outstanding orders in ascending order. "
        "Give the order count and calculate the total.\n"
        + "".join(f"Section {i}: {i % 7} orders outstanding.\n" for i in range(1, 98))
    ),
    # Separate raw prompts for checking target parity after tuning the original four.
    "swift": (
        "Write a Swift function to remove duplicate strings from an array while preserving order. "
        "Include an example using four strings and an edge case."
    ),
    "spanish": (
        "Translate the following into Spanish and then French. We moved the meeting from the library to the garden. "
        "Bring an umbrella in case it rains. Each guest can bring a friend."
    ),
    "data": (
        "For each month from January through December, output one line of CSV with month, quarter and number of days "
        "in a non-leap year. Include a header."
    ),
    "log": (
        "Find what broke in this log and suggest one fix and one regression test.\n02:14 build 87 success\n"
        "02:15 deployment started\n02:15 retry 1 assets/today.csv HTTP 404\n02:16 retry 2 assets/today.csv HTTP 404\n"
        "02:16 deploy aborted"
    ),
}
CHECKS = {
    "product": "What is 37 multiplied by 19? Return only the integer, with no other text.",
    "call": (
        'Return just the JSON object for a tool call with name "move", and arguments '
        '{"source":"red.txt","destination":"old/red.txt"}. Only two keys at the top level: name and arguments. '
        'Do not use a code block.'
    ),
    "function": (
        "Write a Python function named clamp(x, low, high) that limits an integer x to the inclusive range "
        "[low, high]. Assume low <= high. Return just the function in a Python code block, no extra text."
    ),
    "stock": (
        "Calculate the sum of units in sections A, B, C and D. The numbers of units are 91, 74, 62 and 17 "
        "respectively. Only reply with the total as an integer."
    ),
}


def prompt(folder: Path, task: str) -> list[int]:
    from tokenizers import Tokenizer

    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    if task in TASKS:
        config = json.loads((folder / "config.json").read_text())
        bos = config.get("text_config", config).get("bos_token_id")
        return ([] if bos is None else [bos]) + tokenizer.encode(TASKS[task], add_special_tokens=False).ids

    from jinja2.sandbox import ImmutableSandboxedEnvironment

    # The tags mark spans for training. They have no effect on the text.
    source = re.sub(r"{%-? (?:end)?generation -?%}", "", (folder / "chat_template.jinja").read_text())
    template = ImmutableSandboxedEnvironment(trim_blocks=True, lstrip_blocks=True).from_string(source)
    text = template.render(
        messages=[{"role": "user", "content": CHECKS[task]}], reasoning_effort="low", current_date=None,
        add_generation_prompt=True, bos_token="<|begin_of_text|>",
    )
    return tokenizer.encode(text, add_special_tokens=False).ids


def perigee(args: argparse.Namespace, tokens: list[int]) -> tuple[list[dict[str, float]], list[int]]:
    import mlx.core as mx
    from hypergravity_server.localmodels.mlx_worker.networks import open_networks

    open_networks()
    from hypergravity_server.localmodels.mlx_worker.drafts import Costs, Guesser, Lookup
    from hypergravity_server.localmodels.mlx_worker.machine import Machine
    from hypergravity_server.localmodels.mlx_worker.work import How

    if args.worker_load:
        from hypergravity_server.localmodels.mlx_worker.model import load

        model, _tokenizer, _known = load({"model": args.model, "helper": args.draft, "context": 2048}, lambda _: None)
    else:
        model = Machine(args.model, lambda _: None, 2048)
        if args.draft:
            model.add_helper(args.draft)
    model.verification = getattr(args, "verification", "auto")
    results = []
    previous = None
    for _ in range(args.repeats + 1):
        state = model.fresh()
        lookup = Lookup()
        if args.draft:
            lookup.add(tokens)
            lookup.begin(tokens[-32:])
        guesser = Guesser(lookup, Costs(mixture=model.mixture), model.helper_most, on=bool(args.draft))
        how = How(guesser, frozenset(), args.length, lambda: False, temperature=0)
        mx.synchronize()
        start = time.perf_counter()
        logits = model.read(state, tokens, lambda _: None)
        writer = model.write(state, logits, how)
        stream = writer.run()
        output = list(next(stream))
        mx.synchronize()
        first = time.perf_counter()
        for chunk in stream:
            output.extend(chunk)
        mx.synchronize()
        end = time.perf_counter()
        if previous is not None and output != previous:
            raise ValueError("Repeated Perigee answers differ")
        previous = output
        results.append(dict(
            prefill_ms=(first - start) * 1000, decode_ms=(end - first) * 1000, steps=writer.steps,
            metal_steps=getattr(writer, "metal_steps", 0), tree_steps=getattr(writer, "tree_steps", 0),
            compactions=getattr(writer, "compactions", 0),
        ))
    return results[1:], output


def nano(args: argparse.Namespace, tokens: list[int]) -> tuple[list[dict[str, float]], list[int]]:
    exe = args.nano.resolve()

    def run(*options: str) -> str:
        proc = subprocess.run([exe, *options], cwd=exe.parent, text=True, capture_output=True, timeout=300)
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr)[-1000:])
        return proc.stdout + "\n" + proc.stderr

    if args.family == "nanbeige":
        # The CLI requires decode rows even with greedy feedback enabled.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "workload.json"
            path.write_text(json.dumps(dict(bos=tokens[0], code=tokens[1:], decode=[0] * (args.length - 1))))
            raw = run(
                "bench", str(args.model), "--prompt-tokens", str(len(tokens)), "--bench-tokens", str(path),
                "--decode-tokens", str(args.length - 1), "--repeats", str(args.repeats), "--decode-mode", "greedy",
                "--knobs", "nanbeige", "--context", "2048",
            )
        data = next(json.loads(line) for line in raw.splitlines() if line.startswith('{"type":"nano_bench"'))
        if "free-running greedy" not in data["decode_mode"] or data["prompt_tokens"] != len(tokens):
            raise ValueError("Unexpected nano benchmark mode")
        return [
            dict(prefill_ms=p * 1000, decode_ms=d * 1000)
            for p, d in zip(data["prefill_seconds"], data["decode_seconds"], strict=True)
        ], data["predictions"]

    raw = run(
        "--model", str(args.model), "--prompt-tokens", ",".join(map(str, tokens)), "--max-tokens", str(args.length),
        "--max-ctx", "2048", "--ignore-eos", "--repeats", str(args.repeats + 1), "--disable-ane",
        *(["--draft", str(args.draft)] if args.draft else ["--no-draft", "--no-hist"]),
    )
    rows = []
    for line in raw.splitlines():
        if line.startswith("STATS_RUN "):
            row = {k: float(v) for k, v in (part.split("=") for part in line.split()[1:])}
            if row["prompt_tok"] != len(tokens) or row["gen_tok"] != args.length:
                raise ValueError("Unexpected nano-glimmer token counts")
            rows.append(dict(prefill_ms=row["prefill_ms"], decode_ms=row["decode_ms"], steps=row.get("draft_steps", 0)))
    output = next(line.split()[1] for line in raw.splitlines() if line.startswith("GEN_TOKENS "))
    return rows[1:], list(map(int, output.split(",")))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", choices=[*TASKS, *CHECKS])
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--draft", type=Path)
    parser.add_argument("--tokenizer", type=Path, help="Use this reference model folder to prepare inputs for both engines")
    parser.add_argument("--nano", type=Path, help="Path to the nanoattention executable. Omit for Perigee.")
    parser.add_argument("--worker-load", action="store_true", help="Use the app's tokenizer, grammar and memory setup")
    parser.add_argument(
        "--verification", choices=("auto", "metal", "tree", "reference"), default="auto",
        help="Perigee only. Force trees on eligible blocks, use linear Metal, or use the original sampler.",
    )
    parser.add_argument("--family", choices=["glimmer", "nanbeige"], default="glimmer")
    parser.add_argument("--length", type=int, default=128)
    parser.add_argument("--repeats", type=int, default=3, help="Measured runs after one warmup")
    args = parser.parse_args()
    if args.nano and args.verification != "auto":
        parser.error("--verification applies to Perigee only")
    if args.nano and args.worker_load:
        parser.error("The worker loader belongs to Perigee")
    if args.length < 2 or args.repeats < 1:
        parser.error("Choose at least two output tokens and one measured run")
    if args.family == "nanbeige" and (args.draft or args.task in CHECKS):
        parser.error("The Nanbeige control uses plain prompts and no assistant")
    args.model = args.model.resolve()
    if args.draft:
        args.draft = args.draft.resolve()
    tokens = prompt(args.tokenizer or args.model, args.task)
    if len(tokens) + args.length + 16 > 2048:
        parser.error("Prompt and generation exceed the comparison context")
    heat = mac.heat()
    rows, ids = (nano if args.nano else perigee)(args, tokens)
    if len(rows) != args.repeats or len(ids) != args.length:
        raise ValueError("Incomplete benchmark")
    print(json.dumps(dict(
        task=args.task, engine="nanoattention" if args.nano else "perigee", model=args.model.name,
        draft=args.draft.name if args.draft else None, heat=[heat, mac.heat()], input_ids=tokens, output_ids=ids,
        worker_load=args.worker_load, verification=None if args.nano else args.verification, rows=rows,
        decode_tok_s=(args.length - 1) * 1000 / statistics.median(row["decode_ms"] for row in rows),
        total_ms=statistics.median(row["prefill_ms"] + row["decode_ms"] for row in rows),
    )))


if __name__ == "__main__":
    main()
