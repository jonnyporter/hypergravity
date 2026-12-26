"""Check the path used only by hyg from a clash back to the agent."""

import pytest
from test_hyg import ENGINE, Home, git, home, until  # noqa: F401


@pytest.mark.skipif(ENGINE is None, reason="Build the Git engine to compare branches")
def test_fix_runs_the_step_shown_by_the_helper(home: Home) -> None:  # noqa: F811
    folder = home.folder("fruit")
    made = home.hyg(folder, "--copy", "--edits", "[edit days.py]")
    assert made.returncode == 0, made.stderr
    path = f"/api/sessions/{home.last()['id']}"
    file = folder / "days.py"
    file.write_text(file.read_text().replace('row["date"]', 'row["harvest"]'))
    git(folder, "commit", "-qam", "Use the harvest date")
    until(lambda: home.last()["work"]["why"] == "clash", seconds=20)
    assert home.last()["work"]["next"]["do"] == "fix_clash"
    fixed = home.hyg(folder, "fix")
    messages = home.api("GET", path)["messages"]
    asked = [m for m in messages if m["role"] == "user"][-1]
    assert (asked.get("asked") or {}).get("do") == "fix_clash", fixed.stderr
    assert "days.py" in asked["content"]
    # The stand-in answered without changing the file. The clash still needs attention.
    assert fixed.returncode == 1
    assert home.last()["work"]["why"] == "clash"
