"""The morning report uses each copy's secrets without watching unrelated copies."""

from pathlib import Path

from hypergravity_server.files.net import Nets
from hypergravity_server.night_report import build_morning_report
from tests.test_night_store import _init_git_repo, _make_store


async def test_new_key_in_another_copy_is_hidden_in_report(tmp_path: Path) -> None:
    nets = Nets()
    _, _, store = await _make_store(tmp_path, nets=nets)
    repo = _init_git_repo(tmp_path / "project")
    copies = [_init_git_repo(tmp_path / name) for name in ("first", "second")]
    value = "report-private-123456789"
    for folder in copies:
        task = await store.add_task(project=str(repo), prompt="Read", title=f"Read {value}")
        await store.update_task(task["id"], copy_path=str(folder), session_id=folder.name)
    shift = task["shift_id"]
    assert value in (await build_morning_report(store, shift)).model_dump_json()
    (copies[1] / ".env").write_text(f"REPORT_TOKEN={value}\n")
    report = await build_morning_report(store, shift)
    assert len(report.not_done) == 2
    assert all(row.title == "Read (hidden: REPORT_TOKEN)" for row in report.not_done)
    saved = await store.get_shift(shift)
    assert saved and value not in saved["report_json"]
    assert str(copies[1]) not in nets._of["first"].folders
