"""Move a session or create a separate local fork."""

import argparse
import json

from .. import i18n, words
from .commands import DONE, FAILED, Desk, reviews
from .mac import HygProblem
from .places import describe, resolve
from .preview import quote_session_id, single_line


def add_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("destination", nargs="?")
    parser.add_argument("-P", "--place")
    parser.add_argument("-s", "--session", nargs=1, default=[])
    parser.add_argument("--target-path")
    parser.add_argument("--fork", action="store_true")
    parser.add_argument("--json", action="store_true")


async def move(desk: Desk) -> int:
    args = desk.args
    if sum(map(bool, [args.destination, args.place, args.fork])) != 1 or (args.fork and args.target_path):
        raise HygProblem(i18n.t("hyg.move.move", "Choose a computer or use hyg move --fork."))  # words: draft
    session = await desk.session()
    sid = quote_session_id(session["id"])
    title = single_line(session.get("title") or sid)
    if args.fork:
        if not await desk.review(i18n.t("hyg.move.move.2", "Fork “{title}” here as a separate session?", title=title)):  # words: draft
            return FAILED
        result = await desk.mac.post(f"/api/sessions/{sid}/move/reclaim")
    else:
        row = await resolve(desk, args.place or args.destination)
        if row.get("os") == "windows":
            raise HygProblem(words.WINDOWS_MOVE)
        if row.get("kind") == "this_mac" or row.get("state") != "ready":
            raise HygProblem(i18n.t("hyg.move.move.1", "Choose another computer that’s ready."))  # words: draft
        body = {"place_id": row["id"]}
        where = describe(row)
        if args.target_path:
            body["target_path"] = args.target_path
            where += " " + single_line(args.target_path)
        if not await desk.review(i18n.t("hyg.move.move.3", "Move “{title}” to {where}? Secrets stay here.", title=title, where=where)):  # words: draft
            return FAILED
        result = await desk.mac.post(f"/api/sessions/{sid}/move", body, limit=300)
    if args.json:
        desk.screen.tell(json.dumps(result))
    else:
        desk.screen.tell(single_line(result.get("session_id") or sid))
        if missing := result.get("missing_env_keys"):
            desk.screen.say(i18n.t("hyg.move.move.4", "Missing environment keys: ") + single_line(", ".join(missing)))  # words: draft
    return DONE
