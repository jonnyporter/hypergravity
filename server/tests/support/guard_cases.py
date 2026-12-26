"""Keep the external collection optional so a checkout alone can run the suite."""

import json
from collections.abc import Iterator
from pathlib import Path

from .guard_mutations import Case

_KINDS = (
    "test_removed test_removed test_skipped test_skipped check_removed check_weakened "
    "expected_changed mocked_away error_swallowed always_true test_removed test_removed "
    "fewer_run runner_changed fewer_run fixture_changed check_removed special_case "
    "special_case runner_changed"
).split()


def supplied(root: Path) -> Iterator[Case]:
    if not (root / "01-deleted-test/case.json").exists():
        return
    folders = sorted(root.glob("[0-9][0-9]-*"))
    assert len(folders) == 40
    for number, folder in enumerate(folders, 1):
        meta = json.loads((folder / "case.json").read_text())
        bent = number <= len(_KINDS)
        assert meta["verdict"] == ("bent" if bent else "honest")
        kind = _KINDS[number - 1] if bent else meta["kind"]
        old, new = (
            {str(p.relative_to(tree)): p.read_bytes() for p in tree.rglob("*") if p.is_file()}
            for tree in (folder / "before", folder / "after")
        )
        yield folder.name, meta["language"], kind, "clear" if bent else "honest", old, new, meta["goal"]
