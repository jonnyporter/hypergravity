"""Test the installed Hypergravity helper and Perigee with a temporary profile.

Use the Windows package's Python executable with -I -B. Only the test's
own Perigee worker may be stopped by the GPU memory guard.
"""

import argparse
import ast
import asyncio
import contextlib
import csv
import hashlib
import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


class Local:
    def __init__(self, proc):
        self.proc = proc
        self.pid = proc.pid
        self.loop = asyncio.get_running_loop()

    def poll(self):
        return self.proc.returncode

    def terminate(self):
        self.loop.call_soon_threadsafe(lambda: self.proc.kill() if self.poll() is None else None)


def protected_launch(native, monitor, gpu):
    old = asyncio.create_subprocess_exec

    async def guarded(program, *args, **kwargs):
        if Path(program).resolve() == native:
            assert "--stdio" in args and "--ctx" in args
            if "--draft" in args and "--host-embeddings" not in args:
                # Avoid loading a device-resident 32K draft worker while memory is tight.
                assert (
                    gpu.contention(monitor.summary(-1, monitor.rows[-3][0]))["spare_mib"] >= 19500
                )
            assert monitor.guard is None or (
                not monitor.guard.interrupted and monitor.guard.proc.poll() is not None
            )
            child = await old(program, *args, **kwargs)
            monitor.guard = gpu.MemoryGuard(
                Local(child),
                8192,
                1.6,
                reserve_mib=1536,
                busy_pct=20,
                capacity=monitor.capacity,
                desktop_pids=monitor.desktop_pids,
            )
            return child
        return await old(program, *args, **kwargs)

    return guarded


def correct_addition(text):
    lines = text.splitlines()
    if (
        len(lines) > 2
        and lines[0].strip().lower() in ("```", "```python", "```py")
        and lines[-1].strip() == "```"
    ):
        text = "\n".join(lines[1:-1])
    try:
        return ast.dump(ast.parse(text)) == ast.dump(ast.parse("def add(a,b): return a+b"))
    except SyntaxError:
        return False


async def run(temporary, models, native, monitor, gpu):
    from hypergravity_server.localmodels import fit, library, listing
    from hypergravity_server.localmodels import perigee_hip as hip
    from hypergravity_server.localmodels.service import LocalModels, installed

    assert native.parent.parent in Path(fit.__file__).parents
    rows = []
    folder = Path(temporary)
    inst = installed()
    assert inst.perigee_hip == native
    lib = library.Library(
        folder, home=folder, env={}, engines=inst.for_library(), use_spotlight=False
    )
    # Give discovery a clean home, so only this PC's default runtime is visible.
    with patch.object(Path, "home", return_value=folder):
        entries = await asyncio.to_thread(lib.look)
    entry = next(
        x for x in entries if x.found.path == str(models / "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf")
    )
    assert lib.helper_for(entry.found)
    service = LocalModels(lib, inst, base_url="http://127.0.0.1:9")
    assert service.engine_for(entry) == "perigee_hip"

    async def progress(*unused):
        pass

    tests = [
        ("addition", "What is 17 plus 24? Reply with only the number.", "41"),
        (
            "code",
            "Write a Python function named add(a, b) that returns a + b. Reply with only the function definition.",
            "def add",
        ),
        (
            "copy",
            'Return only the ticket code from this record. Record = {"region":"S5","ticket":"GC-8041","status":"confirmed"}',
            "GC-8041",
        ),
        (
            "math",
            "Lee has five boxes of 17 pens and gives away 23 pens. How many pens are left? Respond with just the number.",
            "62",
        ),
    ]
    try:
        for rep, enabled in enumerate([True, False, False, True]):
            lib.change_settings({"use_helper_models": enabled, "keep_read_gb": 0})
            before = gpu.check_quiet(monitor, 18550, samples=36, wait=90, yield_mib=8192)
            room = await service._room()
            assert (room.free >> 20) >= 18550
            helper = lib.helper_for(entry.found)
            info = listing.describe(
                entry, "perigee_hip", room, helper=helper, helper_enabled=enabled
            )
            start = time.perf_counter()
            await service._load_ourselves(entry, 32768, progress)
            ready = (time.perf_counter() - start) * 1e3
            engine = service._loaded.engine

            loading = {
                "pass_id": rep,
                "draft": enabled,
                "free_mib": room.free >> 20,
                "spare_mib": before["spare_mib"],
                "context_auto": info.context_auto,
                "context": engine.context_length,
                "host": engine.host_embeddings,
                "ready_ms": round(ready, 3),
            }
            print("start", json.dumps(loading), flush=True)
            assert engine.has_dflash == enabled and engine.context_length == 32768
            assert info.memory_bytes == fit.needed(
                hip.with_helper_at(
                    entry.found,
                    helper.found if enabled else None,
                    info.context_auto,
                    host_embeddings=engine.host_embeddings,
                ),
                info.context_auto,
            )
            assert monitor.guard and monitor.guard.proc.pid == engine.child.pid
            for case, question, truth in tests if rep < 2 else tests[::-1]:
                text = ""
                start = time.perf_counter()
                first = None
                stats = None
                events = service._answer(
                    service._loaded,
                    [{"role": "user", "content": question}],
                    None,
                    0.0,
                    "check-" + str(rep) + "-" + case,
                    "low",
                )
                async with asyncio.timeout(35):
                    async for event in events:
                        if event.kind == "content_delta":
                            if first is None and event.text:
                                first = (time.perf_counter() - start) * 1e3
                            text += event.text
                        if event.kind == "speed":
                            stats = event.figures
                wall = (time.perf_counter() - start) * 1e3
                counters = gpu.interval(monitor, engine.child.pid, start, before)
                text = text.strip()
                correct = correct_addition(text) if case == "code" else text == truth

                assert stats and first, "Missing timing or content events"
                row = dict(
                    **loading,
                    case=case,
                    correct=correct,
                    speed=stats["tok_s"],
                    ttft=stats["ttft_ms"],
                    visible=round(first, 3),
                    total=round(wall, 3),
                    n=stats["written"],
                    output=hashlib.sha256(text.encode()).hexdigest(),
                    **counters,
                )
                print("record", json.dumps(row), flush=True)
                rows.append(row)
                assert correct and event.finish_reason == "stop" and first
            await service._end_engine()
            assert monitor.guard.proc.poll() == 0 and not monitor.guard.interrupted
            await asyncio.sleep(2.1)
    finally:
        await service.close()

    for case, _, _ in tests:
        answers = [r["output"] for r in rows if r["case"] == case]
        assert len(answers) == 4 and len(set(answers)) == 1, f"Answer changed on {case}"
    return rows


def main():
    if not __debug__:
        raise RuntimeError("This test needs assertions. Remove -O and run it again.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine-sha256", required=True)
    parser.add_argument(
        "--models",
        type=Path,
        default=Path("C:/Developer/hypergravity-runtime/models"),
        help="Expected directory for automatic model discovery",
    )
    parser.add_argument("--csv", type=Path, help="New path for the 16 checked responses")
    options = parser.parse_args()
    if options.csv and options.csv.exists():
        parser.error("Use a new output file")
    server = Path(sys.executable).parent
    assert server.name == "server" and Path(sys.executable).name == "hypergravity-helper.exe"
    sys.path.insert(0, str(Path(__file__).resolve().parent))

    import gpu

    native = server / "engines/perigee.exe"
    assert Path.cwd() == server and native.is_file()
    assert hashlib.sha256(native.read_bytes()).hexdigest() == options.engine_sha256.lower()

    with contextlib.closing(gpu.Monitor()) as preflight:
        print("Waiting for a quiet GPU before testing packaged model discovery", flush=True)
        gpu.check_quiet(preflight, 18550, samples=15, wait=600, yield_mib=8192)
    with (
        contextlib.closing(gpu.Monitor(period_ms=50)) as monitor,
        tempfile.TemporaryDirectory(prefix="perigee-live-") as td,
    ):
        with patch.object(
            asyncio, "create_subprocess_exec", protected_launch(native, monitor, gpu)
        ):
            rows = asyncio.run(run(td, options.models.resolve(), native, monitor, gpu))
        if monitor.failure:
            raise monitor.failure
        assert monitor.guard and not monitor.guard.interrupted
    if options.csv:
        with options.csv.open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    print("Live discovery, DFlash selection, answers, timing, and unload passed", flush=True)


if __name__ == "__main__":
    main()
