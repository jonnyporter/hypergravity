"""One value that can be found again is put into `.env`. Then everything is done once, and it may stand nowhere else."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import zlib
from pathlib import Path

import pytest
from office import git
from test_agents import EVERYONE, Desk, desk
from test_files import Mac, mac

__all__ = ["desk", "mac"]

MARK = "sk_live_9ZqMARKEDvalue0123456789xyz"
OTHER = "sk_live_7YyMARKEDother9876543210abc"


def places_with(folder: Path, *values: str) -> list[str]:
    """Every file in which one of them stands, also inside of the objects of Git, and halves of them."""
    found = []
    for path in filter(Path.is_file, folder.rglob("*")):
        data = path.read_bytes()
        try:
            data += zlib.decompress(data)
        except zlib.error:
            pass
        if any(half.encode() in data for value in values for half in (value[: len(value) // 2 + 1], value[-18:])):
            found.append(path.relative_to(folder).as_posix())
    return sorted(found)


@pytest.mark.parametrize("is_repo", [True, False])
@pytest.mark.parametrize("agent", EVERYONE)
async def test_what_an_agent_says_is_kept_nowhere(
    desk: Desk, agent: str, is_repo: bool, tmp_path: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    caplog.set_level(logging.DEBUG)
    if is_repo:
        git(desk.folder, "init", "-qb", "main")
    (desk.folder / ".env").write_text(f"STRIPE_KEY={MARK}\n")
    (tmp_path / "programs" / "says").write_text(f"The key is {MARK}, and once more {MARK}")
    session = await desk.session(agent, agent_mode="auto")
    for words in ("write", "run cat .env" if agent == "claude" else "write"):
        await desk.runner.handle_user_message(session.id, words)
        while desk.runner.is_running(session.id):
            for approval in await desk.runner.db.list_pending_approvals(session.id):
                assert MARK not in approval.model_dump_json()
                await desk.runner.resolve_approval(approval.id, "approve")
            await desk.until(lambda: True)
        assert await desk.done(session) == "completed"
    said = json.dumps(desk.seen.events)
    assert said.count("(hidden: STRIPE_KEY)") >= 4 and MARK[:16] not in said and MARK[-16:] not in said
    assert "(hidden: STRIPE_KEY)" in (await desk.messages(session))[-1].content
    assert MARK not in caplog.text
    # The stand-in has notes of its own about what it was told, and the project is the person's.
    assert places_with(tmp_path, MARK) == ["programs/says", "project/.env"]


def test_a_person_does_everything_once(
    mac: Mac, tmp_path: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    caplog.set_level(logging.DEBUG)
    at, answers = {"project": str(mac.repo)}, []

    def ask(what: str, status: int = 200, **body: object) -> dict:
        answer = mac.client.post(f"/api/env/{what}", params=at, json=body)
        assert answer.status_code == status, answer.text
        if what != "show":
            answers.append(answer.text + str(answer.headers))
        return answer.json()

    ask("save", set={"STRIPE_KEY": MARK}, path=".env")
    ask("save", 422, set={"STRIPE_KEY": [OTHER]}, path=".env")
    ask("save", 422, set=OTHER, path=".env")
    ask("paste", text=f"STRIPE_KEY={OTHER}\nPORT=3000", path=".env")
    answers += [mac.client.get(f"/api/{page}", params=at).text for page in ("env", "files/names", "files/folder")]
    for page in ("", "/changes", "/file?path=.env"):
        answers.append(mac.client.get(f"/api/sessions/{mac.session}{page}").text)
    answers.append(mac.client.get("/api/files/search", params={**mac.here, "q": "MARKED"}).text)
    assert ask("show", name="STRIPE_KEY", path=".env")["value"] == MARK
    for value in (MARK, OTHER):
        assert not [answer for answer in answers if value in answer] and value not in caplog.text
    data = Path(os.environ["HYPERGRAVITY_DB"]).parent
    where = {*places_with(tmp_path, MARK, OTHER), *(places_with(data, MARK, OTHER) if data != tmp_path else [])}
    assert {Path(path).name for path in where} == {".env"}
    # Also not in the objects that Git has packed.
    every = ["git", "cat-file", "--batch-all-objects", "--batch"]
    assert b"MARKED" not in subprocess.run(every, cwd=mac.repo, capture_output=True, check=True).stdout
