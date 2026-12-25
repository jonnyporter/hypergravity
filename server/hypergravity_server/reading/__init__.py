"""Choose the lines to review in two Git revisions."""

from collections.abc import Mapping
from pathlib import Path

from .folds import fold
from .revisions import changes
from .types import Fact, Folded, Place, Reading, Touch

__all__ = ["Fact", "Folded", "Place", "Reading", "Touch", "read_first"]


def read_first(
    project: Path, base: str, head: str, covered: Mapping[str, set[int]] | None = None, most: int = 40,
) -> Reading:
    diff = changes(project, base, head)
    total = sum(len(old) + len(new) for old, new in diff.hunks)
    edits, folded = fold(diff)
    touches = [
        Touch("deleted", path, 1, "File removed") for path in sorted(diff.before.keys() - diff.after.keys())
    ]
    places = []
    for edit in edits:
        line = edit.at
        fact = Fact("Line removed" if edit.new is None else "Line changed", 1)
        places.append(Place(
            line.path, line.number, line.number, fact.reason, (fact,), fact.weight,
            "head" if edit.new else "base",
        ))
    return Reading(total, tuple(places[:max(0, most)]), tuple(folded), tuple(touches))
