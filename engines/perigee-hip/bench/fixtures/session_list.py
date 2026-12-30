"""A small, deterministic list for a local session picker."""


def recent_sessions(rows, limit=8):
    shown = []
    seen = set()
    for row in sorted(rows, key=lambda item: item["updated"], reverse=True):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        shown.append(row["title"])
        if len(shown) == limit:
            break
    return shown
