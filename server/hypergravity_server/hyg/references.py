"""Short references from lists visible to the current caller."""

from __future__ import annotations

from typing import Any

from .. import i18n
from .commands import Desk
from .mac import HygProblem
from .words import one_line


async def choices(
    desk: Desk, session: str, token: str, commands: list[str], workers: dict[int, dict[str, str]] | None = None,
) -> list[tuple[str, str]]:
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
    if not here and (session or marker != "@"):
        return []
    path = (here.get("copy_of") or here["workspace_path"]) if here else ""
    if marker == "@":
        options = await items("/api/agents", "turn_workers", for_message=session)
        agent, colon, rest = query.partition(":")
        model, sep, level = rest.partition(":")
        for item in options:
            title = item["name"]
            if item["model_name"] != title:
                title += " · " + item["model_name"]
            if colon:
                if agent != item["agent_id"].casefold() or model not in item["model_id"].casefold():
                    continue
            elif not any(query in name.casefold() for name in (title, item["model_id"], item["agent_id"])):
                continue
            why = item.get("blocked")
            label = i18n.t("hyg.ref.once", "Only this message")  # words: draft
            levels = item.get("efforts", [])
            for effort in (levels if sep else [""]):
                if not effort.startswith(level):
                    continue
                key = f"@{item['agent_id']}:{item['model_id']}"
                if effort:
                    key += ":" + effort
                elif levels:
                    key += ": " + ", ".join(levels)
                if workers is not None:
                    choice = {"agent_id": item["agent_id"], "model_id": item["model_id"], "blocked": why or ""}
                    if effort:
                        choice["effort"] = effort
                    workers[len(rows)] = choice
                rows.append((label, one_line(key + " · " + (why or title), 500, strict=True)))
        if not here or colon and rows:
            return rows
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
