"""Inspect computers and install a helper only after confirmation."""

import argparse
import json
from typing import Any

from .. import i18n, words
from .commands import DONE, FAILED, Desk, reviews
from .mac import HygProblem
from .preview import quote_session_id, single_line


def add_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-P", "--place")
    parser.add_argument("--json", action="store_true")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--ssh", metavar="HOST")
    actions.add_argument("--install", metavar="PLACE")


async def resolve(desk: Desk, name: str) -> dict[str, Any]:
    rows = (await desk.mac.get("/api/places")).get("places", [])
    exact = [row for row in rows if row.get("id") == name]
    matches = exact or [row for row in rows if str(row.get("name")).casefold() == name.casefold()]
    if len(matches) != 1 or not matches[0].get("id"):
        raise HygProblem(i18n.t("hyg.places.resolve", "Choose one computer by ID from hyg places."))  # words: draft
    return matches[0]


def describe(row: dict[str, Any]) -> str:
    fields = [row.get(key) for key in ("name", "id", "state", "route")]
    if row.get("os") == "windows":
        fields.insert(2, "Windows")  # words: draft
    fields.extend(model.get("display_name") or model.get("name") or model.get("id") for model in row.get("models") or [])
    return "  ".join(single_line(str(field)) for field in fields if field)


async def places(desk: Desk) -> int:
    args = desk.args
    if args.place and (args.ssh or args.install):
        raise HygProblem(i18n.t("hyg.places.places", "Choose one computer at a time."))  # words: draft
    if args.ssh:
        result = await desk.mac.post("/api/places/ssh", {"host": args.ssh})
    elif args.install or args.place:
        row = await resolve(desk, args.install or args.place)
        pid = quote_session_id(row["id"])
        if args.install:
            if row.get("os") == "windows":
                raise HygProblem(words.WINDOWS_SSH)
            if row.get("kind") != "ssh":
                raise HygProblem(i18n.t("hyg.places.places.1", "Choose an SSH computer."))  # words: draft
            # words: draft
            if not await desk.review(i18n.t("hyg.places.places.2", "Install Hypergravity on {value1}? Uses about 45 MB of disk space at ~/.hypergravity/remote.", value1=describe(row))):
                return FAILED
            result = await desk.mac.post(f"/api/places/{pid}/install", {"confirmed": True}, limit=180)
        else:
            result = await desk.mac.get(f"/api/places/{pid}")
    else:
        result = await desk.mac.get("/api/places")
    if args.json:
        desk.screen.tell(json.dumps(result))
    else:
        for row in result.get("places", [result]):
            desk.screen.tell(describe(row))
    return DONE
