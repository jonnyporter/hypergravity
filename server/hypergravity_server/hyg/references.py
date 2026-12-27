"""Short references from lists visible to the current caller."""

from __future__ import annotations

from typing import Any

from .. import i18n
from .commands import Desk
from .mac import HygProblem
from .words import one_line


async def choices(desk: Desk, session: str, token: str, commands: list[str]) -> list[tuple[str, str]]:
    if not token:
        return []
    marker, query = token[0], token[1:].casefold()
    rows: list[tuple[str, str]] = []

    async def items(route: str, key: str, **params: str) -> list[dict[str, Any]]:
        try:
            return (await desk.mac.get(route, params=params)).get(key, [])
        except HygProblem:
            return []

    def add(kind: str, text: str) -> None:
        if query in text.casefold():
            rows.append((kind, one_line(text, 500, strict=True)))

    if marker == "/":
        for name in commands:
            add(i18n.t("hyg.ref.command", "Command"), "/" + name)  # words: draft
        return rows
    visible = await desk.sessions()
    here = next((item for item in visible if item["id"] == session), None)
    if not here:
        return []
    path = here.get("copy_of") or here["workspace_path"]
    if marker == "@":
        for item in await items("/api/files/names", "files", session=session, query=query):
            if item.get("kind") in ("env", "secret"):
                continue
            if item.get("kind") in ("document", "pdf", "table") or item["path"].lower().endswith(".md"):
                label = i18n.t("hyg.ref.document", "Document")  # words: draft
            else:
                label = i18n.t("hyg.ref.file", "File")  # words: draft
            add(label, "@" + item["path"])
        for item in visible:
            if item["id"] != session:
                steps = item.get("plan_steps") or []
                note = (item.get("current_focus") or (steps[-1]["title"] if steps else ""))[:200]
                text = f"@[{item['title'][:100]}] ({item['id']}) {note}"
                add(i18n.t("hyg.ref.session", "Session"), text)  # words: draft
        for item in await items("/api/projects", "projects"):
            add(i18n.t("hyg.ref.project", "Project"), "@" + item["path"])  # words: draft
        for item in await items("/api/agents", "agents"):
            add(i18n.t("hyg.ref.agent", "Agent"), "@" + item["name"])  # words: draft
    elif marker == "#":
        for item in await items("/api/project/issues", "issues", path=path):
            add(i18n.t("hyg.ref.issue", "Issue"), f"#{item['number']} {item['title']} {item['url']}")  # words: draft
        for item in await items("/api/project/requests", "requests", path=path):
            add(i18n.t("hyg.ref.request", "Pull request"), f"#{item['number']} {item['title']} {item['url']}")  # words: draft
    elif marker == "$":
        for item in await items("/api/tools", "skills", project=path):
            if item.get("enabled", True) and not item.get("is_hidden") and not item.get("shadowed_by"):
                add(i18n.t("hyg.ref.skill", "Skill"), "$" + item["name"])  # words: draft
    return rows
