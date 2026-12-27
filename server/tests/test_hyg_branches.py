"""Branch and return through the terminal with a helper and a real project."""

import json

from test_hyg import Home, home, put_stand_in, until


def test_finding_the_saved_conversation(home: Home) -> None:
    root = home.folder("forks")
    assert home.hyg(root, "--copy", "first").returncode == 0
    sid = home.last()["id"]
    home.hyg(root, "go", "second")
    path = f"/api/sessions/{sid}"
    before = home.api("GET", path)["messages"]
    assert len(before) == 4
    made = home.hyg(root, "fork", sid, "--at", before[1]["id"], "--json")
    assert made.returncode == 0, made.stderr
    fork = json.loads(made.stdout)["fork_id"]
    assert len(home.api("GET", f"/api/sessions/{fork}")["messages"]) == 2
    args = ("rewind", sid, "--before", before[2]["id"])
    assert home.hyg(root, *args).returncode != 0
    assert len(home.api("GET", path)["messages"]) == 4
    tty = home.terminal(root, *args)
    tty.sees("just before message 3")
    tty.sees("n no")
    tty.press("y")
    assert tty.ends() == 0, tty.text
    assert len(home.api("GET", path)["messages"]) == 2
    links = json.loads(home.hyg(root, "fork", sid, "--json").stdout)["forks"]
    assert len(links) == 2
    saved = next(link["session_id"] for link in links if link["saved"])
    assert saved in tty.text
    assert [m["content"] for m in home.api("GET", f"/api/sessions/{saved}")["messages"]] == [
        m["content"] for m in before
    ]
    for key in [fork, sid]:
        more = home.hyg(root, "go", "--session", key, "alternative")
        assert more.returncode == 0, more.stderr
        again = home.api("GET", f"/api/sessions/{key}")["messages"]
        assert len(again) == 4 and again[2]["content"] == "alternative"
        assert home.api("GET", f"/api/sessions/{saved}")["messages"][2]["content"] == "second"
    copies = [home.api("GET", f"/api/sessions/{key}")["session"]["workspace_path"] for key in [fork, sid]]
    assert len({*copies, str(root)}) == 3


def test_detach_queues_and_rewind_leaves_the_queue_alone(home: Home) -> None:
    folder = home.folder("queue")
    put_stand_in(home.root / "programs" / "claude")
    home.api("GET", "/api/agents?again=true")
    until(lambda: any(a["id"] == "claude" and a["state"] == "ready" for a in home.api("GET", "/api/agents")["agents"]))
    assert home.hyg(folder, "-a", "claude", "-d", "long").returncode == 0
    sid = home.last()["id"]
    path = f"/api/sessions/{sid}"
    try:
        more = home.terminal(folder, "go", "-d", "--session", sid, "later")
        assert more.ends(5) == 0
        assert sid[:4] in more.text
        before = home.api("GET", path)
        assert [item["content"] for item in before["queued_steers"]] == ["later"]
        stopped = home.hyg(folder, "rewind", sid, "--yes", "--before", before["messages"][0]["id"])
        assert stopped.returncode == 1 and "queued messages" in stopped.stderr
        after = home.api("GET", path)
        assert after["is_active"] and before["queued_steers"] == after["queued_steers"]
    finally:
        home.hyg(folder, "stop", sid)
