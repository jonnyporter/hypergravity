"""Print the guest link once, to standard output only."""

import argparse
import json

from .. import i18n
from .commands import DONE, Desk
from .mac import HygProblem
from .preview import single_line


def add_parser(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ttl", choices=("day", "week"), default="day")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--label", default="")


async def share(desk: Desk) -> int:
    session = await desk.session()
    result = await desk.mac.post("/api/guests", {
        "session_id": session["id"], "ttl": desk.args.ttl, "label": desk.args.label,
    })
    link = result.get("link")
    if not isinstance(link, str) or "#" not in link or single_line(link) != link:
        raise HygProblem(i18n.t("hyg.share.share", "Couldn’t read the guest link."))  # words: draft
    desk.screen.tell(json.dumps(result) if desk.args.json else link)
    return DONE
