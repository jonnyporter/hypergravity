"""Local checks and repairs for this Mac."""

from __future__ import annotations

from .. import i18n
from .commands import DONE, FAILED, Desk
from .words import plain


async def doctor(desk: Desk) -> int:
    if desk.args.fix:
        rows = await desk.mac.post("/api/doctor", {"action": "safe"}, limit=60)
    else:
        rows = await desk.mac.get("/api/doctor", limit=60)
    if desk.args.fix:
        changed = False
        for row in rows:
            if row.get("action") == "kept":
                if await desk.review(i18n.t("doctor.clear", "Clear saved model states? Your messages won’t be deleted.")):  # words: draft
                    await desk.mac.post("/api/storage", {"kind": "kept", "confirm": True}, limit=60)
                    changed = True
            elif row.get("action") == "processes":
                if await desk.review(i18n.t("doctor.stop", "Stop commands left running from an earlier run of Hypergravity?")):  # words: draft
                    await desk.mac.post("/api/doctor", {"action": "processes", "confirm": True}, limit=60)
                    changed = True
        if changed:
            rows = await desk.mac.get("/api/doctor", limit=60)
    status = DONE
    for row in rows:
        line = plain(row["text"], strict=True).replace("\n", " ").replace("\t", " ")
        if row.get("folder"):
            line += " " + plain(row["folder"], strict=True).replace("\n", " ").replace("\t", " ")
        if row["result"] in ("fine", "unused", "off"):
            desk.screen.tell(line)
        else:
            desk.screen.tell(desk.screen.bad(line))
            status = FAILED
    return status
