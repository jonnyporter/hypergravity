"""Choose the lines to review in two Git revisions."""

from collections.abc import Callable, Collection, Mapping
from pathlib import Path

from .folds import fold
from .interfaces import interfaces
from .revisions import changes
from .risks import risks
from .touches import touches
from .types import Fact, Folded, Place, Reading, Touch

__all__ = ["Fact", "Folded", "Place", "Reading", "Touch", "read_first"]

# Direct changes to data or access precede new dependencies and project settings.
_IMPACT = {
    "auth": 35, "money": 35, "key": 35, "database": 35,
    "command": 25, "address": 25, "package": 25,
    "build": 10, "agent": 10, "deleted": 10, "interface": 10,
}


def read_first(
    project: Path,
    base: str,
    head: str,
    covered: Mapping[str, set[int]] | None = None,
    most: int = 40,
    only: Collection[str] | None = None,
    ignore: Callable[[str], bool] | None = None,
) -> Reading:
    diff = changes(project, base, head, only=only, ignore=ignore)
    total = sum(len(old) + len(new) for old, new in diff.hunks)
    edits, folded, findings = fold(diff)
    effects = touches(edits, diff.before, diff.after)
    effects.extend(interfaces(project, head, diff, edits, findings))
    effects.extend(
        Touch("deleted", path, 1, "File removed") for path in sorted(diff.before.keys() - diff.after.keys())
    )
    impact = {}
    for effect in effects:
        impact.setdefault((effect.path, effect.line), {})[effect.kind] = Fact(effect.detail, _IMPACT[effect.kind])
    facts = risks(edits, diff, covered)
    places = []
    for edit in edits:
        line = edit.at
        if edit.old and edit.new:
            fact = Fact("Existing line changed", 15)
        else:
            fact = Fact("Line removed" if edit.new is None else "Line added", 1)
        extra = impact.get((line.path, line.number), {})
        evidence = [fact, *facts.get(line, ()), *findings.get(line, ()), *extra.values()]
        evidence.sort(key=lambda f: -f.weight)
        places.append(Place(
            line.path, line.number, line.number, evidence[0].reason, tuple(evidence),
            sum(f.weight for f in evidence),
            "head" if edit.new else "base",
        ))
    places.sort(key=lambda p: (-p.weight, p.path, p.first))
    return Reading(total, tuple(places[:max(0, most)]), tuple(folded), tuple(effects))
