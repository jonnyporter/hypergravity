"""A seeded year in an isolated home. See docs/soak.md."""

from __future__ import annotations

import argparse
import random
import signal
import sqlite3
import subprocess
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from soak_faults import CASES, complete, exercise, releases, upgrade
from soak_home import CHECK, FakeLMStudio, Home, until
from soak_meter import Meter

CLIENT = Path(__file__).parent / ".build" / "SoakPhone"


def phones(h: Home, ids: list[str], lap: int) -> list[str]:
    lines = []
    if not lap:
        for kind in ("phone", "phone", "phone", "mac"):
            code = h.call("POST", "pairing", json={"kind": kind, "rights": "all"})["pairing_uri"]
            url = urlsplit(code)
            parts = [(k, v) for k, v in parse_qsl(url.query) if k not in ("lan", "tailscale", "relay", "place", "proof")]
            lines.append(url._replace(query=urlencode([*parts, ("lan", h.phone)])).geturl())
    texts = [f"Waiting {lap} on {index}" for index in range(4)]
    for index, text in enumerate(texts):
        delay = "day" if index == 0 else "now"
        lines.append(f"{index} {ids[index]} {delay} {text}")
    result = subprocess.run([CLIENT], cwd=h.root, env=h.env, timeout=40, text=True,
                            input="\n".join(lines) + "\n", capture_output=True)
    output = result.stdout.splitlines()
    if result.returncode or output.count("ok") != len(lines):
        raise RuntimeError("Swift connection failed", result.returncode, output.count("ok"), result.stderr[:230])
    requests = [line.rsplit(" ", 1) for line in output if line != "ok"]
    assert requests, "Rebuild the Swift client with bench/soak-phone.sh"
    for route, value in requests:
        h.times[route].append(float(value))
    devices = h.call("GET", "devices")["devices"]
    assert len(devices) == 4 and sum(row["kind"] == "mac" for row in devices) == 1
    for sid in ids[:4]:
        until(lambda: not h.detail(sid)["is_active"])
    return texts


def branch(h: Home, sid: str) -> None:
    path = f"sessions/{sid}"
    rows = h.detail(sid)["messages"]
    assert len(rows) >= 4
    fork = h.call("POST", path + "/fork", json={"message_id": rows[-1]["id"]})["fork_id"]
    copied = h.detail(fork)["messages"]
    assert [r["content"] for r in copied] == [r["content"] for r in rows]
    body = {"message_id": copied[-2]["id"], "last_id": copied[-1]["id"]}
    rewind = f"sessions/{fork}/rewind"
    headers = {"X-Hypergravity-Sure": "1"}
    preview = h.call("POST", "sure", headers=headers, json={"method": "POST", "path": "/api/" + rewind, "body": body})
    headers["X-Hypergravity-Code"] = preview["code"]
    saved = h.call("POST", rewind, headers=headers, json=body)["fork_id"]
    assert len(h.detail(fork)["messages"]) == len(rows) - 2
    assert [r["content"] for r in h.detail(saved)["messages"]] == [r["content"] for r in rows]
    for child in (fork, saved):
        h.call("DELETE", "sessions/" + child)


def pages(h: Home, sid: str) -> None:
    params = {"session": sid, "path": "table.csv"}
    assert h.call("GET", "files/open", params=params)["doc_meta"]["rows"] == 2
    assert h.call("GET", "files/table", params=params)
    path = f"sessions/{sid}"
    h.call("GET", path + "/preview")
    h.call("GET", path + "/changes")
    h.call("GET", "sessions")
    term = h.call("POST", "terminals", json={"session_id": sid})
    url = "terminals/" + term["id"]
    h.call("DELETE", url, params={"keep_log": True})
    h.call("GET", url + "/log")
    h.call("DELETE", url)


def listen(h: Home, sid: str, text: str) -> None:
    until(lambda: any(a["id"] == "codex" and a["state"] == "ready" for a in h.call("GET", "agents")["agents"]))
    with ThreadPoolExecutor(max_workers=1) as pool:
        events = pool.submit(h.call, "GET", "agents/events", params={"kind": "finished", "timeout": 8})
        time.sleep(.05)
        h.say(sid, text, worker={"agent_id": "codex", "model_id": "gpt-6-luna"})
        assert any(event["session_id"] == sid for event in events.result()["events"])
    detail = h.detail(sid)
    assert detail["session"]["agent_id"] == "local"
    prompt, reply = detail["messages"][-2:]
    assert prompt["role"] == "user" and prompt["content"] == text
    assert reply["role"] == "assistant" and reply["content"].startswith("Done with ")
    assert prompt["worker"] == reply["worker"] and reply["worker"]["agent_id"] == "codex"


def check(h: Home, sid: str, expected: str, **options: Any) -> None:
    path = f"sessions/{sid}/checks"
    h.call("POST", path, json=options)
    def result() -> Any:
        answer = h.call("GET", path)
        if answer["work"]["state"] == "working":
            return None
        for item in answer["checks"]:
            if item["is_chosen"] and (value := item.get("result")):
                if value["state"] in ("passed", "failed") and not value.get("is_old"):
                    return value
    found = until(result)
    # A check that could not start is also shown as failed.
    if found.get("reason") == "no_start":
        raise RuntimeError("The fixture check could not start. See docs/soak.md for nested sandboxes.")
    assert found["state"] == expected and not found.get("reason") and found.get("at"), found


def copy_work(h: Home, project: Path, lap: int) -> None:
    copy = h.new(project, f"Change {lap}", own_copy=True, auto_approve=True)
    sid = copy["id"]
    folder = Path(copy["workspace_path"])
    name = f"change-{lap}.txt"
    h.say(sid, f"[write {name}]")
    written = (folder / name).read_bytes()
    assert written and not (project / name).exists()
    check(h, sid, "failed", trust=[{"command": CHECK}])
    path = "sessions/" + sid
    h.call("POST", path + "/fix", json={"what": "checks"})
    until(lambda: not h.detail(sid)["is_active"])
    until(lambda: h.detail(sid)["session"]["work"]["state"] != "working")
    (folder / "note.txt").write_text(f"repaired {lap}\n")
    check(h, sid, "passed")
    h.call("POST", path + "/land", json={"message": f"Keep change {lap}"})
    until(lambda: (project / name).is_file())
    until(lambda: not h.detail(sid)["session"]["work"].get("landing"))
    assert (project / name).read_bytes() == written
    assert (project / "note.txt").read_text() == f"repaired {lap}\n"
    assert len(h.git(project, "log", "--format=%H", "--", name).splitlines()) == 1
    blank = h.new(project, "Discard", own_copy=True)
    h.call("DELETE", "sessions/" + blank["id"])
    assert not Path(blank["workspace_path"]).exists()


def night(h: Home, project: Path, lap: int) -> None:
    task = h.call("POST", "night/tasks", json={
        "project": str(project), "prompt": f"Read the notes {lap}", "agent_mode": "ask", "preferred_agent": "local",
    })
    plan = h.call("GET", "night/plan")
    h.call("POST", "night/start", json={"plan_hash": plan["plan_hash"]})
    until(lambda: (h.call("GET", "night").get("last_report") or {}).get("shift_id") == task["shift_id"], 30)
    report = h.call("GET", "night/report")
    assert task["id"] in {row["task_id"] for row in report["ready"]}, report["stop_reason"]


def run(h: Home, meter: Meter, short: bool) -> None:
    start = time.monotonic()
    rng = random.Random(20261226)
    projects = [h.project(i) for i in range(12)]
    sessions = [h.new(projects[i % 12], f"Session {i}", agent_mode="agent" if i == 59 else "ask", own_copy=i == 59)
                for i in range(60)]
    ids = [s["id"] for s in sessions]
    assert sessions[-1]["copy_of"]
    h.call("GET", "project", params={"path": str(projects[-1])})
    h.detail(ids[7])
    h.call("GET", "devices")
    h.call("GET", "agents")
    h.call("GET", "night")
    pages(h, ids[7])
    meter.sample(0, .4 if short else 2)
    turns = 0
    expected: list[tuple[str, str]] = []
    for lap in range(1 if short else 10):
        texts = phones(h, ids, lap)
        expected.extend(zip(ids, texts))
        turns += len(texts)
        directed = f"Use Codex {lap}"
        listen(h, ids[4], directed)
        turns += 1
        expected.append((ids[4], directed))
        for index in range(7 if short else 195):
            sid = ids[5] if index < 2 else rng.choice(ids[:-1])
            text = f"Report {turns}"
            h.say(sid, text)
            expected.append((sid, text))
            turns += 1
            if index == 2 and lap % 2 == 0:
                branch(h, ids[5])
            if index == 3:
                pages(h, ids[7])
                for i in range(2):
                    project = projects[(lap * 2 + i + 1) % len(projects)]
                    params = {"path": str(project), "file": "table.csv", "line": 1}
                    def history() -> bool:
                        found = h.call("GET", "project/why-line", params=params)
                        return found["kind"] == "git" and bool(found["commit"])
                    until(history)
            if index == 4 and lap % 3 == 0:
                copy_work(h, projects[lap], lap)
            if index == 5 and lap % 3 == 0:
                night(h, projects[(lap + 5) % 12], lap)
            if index % 10 == 0:
                h.detail(sid)
            if index % 25 == 0:
                h.call("GET", "sessions")
            if turns % 50 == 0:
                print("turn", turns, "s", round(time.monotonic() - start, 2), flush=True)
        time.sleep(.4 if short else 1)
        meter.sample(turns, .5 if short else 2)
    with closing(sqlite3.connect(h.db)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        seen = Counter(db.execute("SELECT session_id,content FROM messages WHERE role='user'"))
        assert len(set(expected)) == turns and all(seen[t] == 1 for t in expected)
        replies = Counter(db.execute("SELECT session_id,content FROM messages WHERE role='assistant'"))
        for sid, text in expected:
            if not text.startswith("Use Codex "):
                assert replies[sid, "You wrote: " + text] == 1, text
        directed_count = sum(n for (sid, text), n in replies.items() if sid == ids[4] and text.startswith("Done with "))
        assert directed_count == (1 if short else 10)
    print("verified", turns, "distinct messages in", round(time.monotonic() - start, 2), "s")


def trial(case: str, short: bool, at: int, ref: str = "") -> None:
    print("begin", case or "mix", ref[:10], flush=True)
    with tempfile.TemporaryDirectory(prefix="year-") as folder:
        root = Path(folder).resolve()
        with FakeLMStudio(root / "model.json") as model:
            if case not in ("disk", "apfs"):
                model.record_request = lambda body: None
            h = Home(root, model)
            if case == "network":
                h.env["SOAK_CASE"] = case
                with h.running():
                    ids = [h.new(h.project(i), f"Device {i}")["id"] for i in range(4)]
                    for lap in range(2):
                        for sid, text in zip(ids, phones(h, ids, lap)):
                            assert complete(h, sid, text)["session"]["last_run"]["outcome"] == "completed"
            elif case == "upgrade":
                upgrade(h, h.project(1), ref)
            elif case:
                exercise(h, h.project(1), case, at)
            else:
                meter = None
                try:
                    with h.running():
                        meter = Meter(h)
                        run(h, meter, short)
                finally:
                    if meter:
                        meter.finish()
    print("passed", case or "mix", ref[:10], flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--short", action="store_true")
    choice.add_argument("--case", choices=(*CASES, "apfs", "all"), action="append")
    parser.add_argument("--at", type=int, default=2, help="SQL write number for --case write")
    args = parser.parse_args()

    def deadline(*_: Any) -> None:
        raise TimeoutError("The soak exceeded its time budget")

    signal.signal(signal.SIGALRM, deadline)
    signal.alarm(78 if args.short else 565)
    if (not args.case or any(c in ("all", "network") for c in args.case)) and not CLIENT.is_file():
        parser.error("Run bench/soak-phone.sh first.")
    if not __debug__ or args.at < 1:
        parser.error("Enable Python assertions and use a positive write number.")
    cases = args.case or [""]
    for case in CASES if "all" in cases else cases:
        for ref in releases() if case == "upgrade" else [""]:
            trial(case, args.short, args.at, ref)


if __name__ == "__main__":
    main()
