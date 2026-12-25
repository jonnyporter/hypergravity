"""Line origins for one project. Paths are relative to its root, lines start at one."""

from __future__ import annotations

from pathlib import Path
from threading import RLock
from types import TracebackType

from .journal import Journal, Note
from .lines import Content, Origin, Page, changed, keys

__all__ = ["Origin", "Origins"]

_HAND = Origin("hand", None, "person", None)


def _replay(files: dict[str, Page], notes: list[Note]) -> None:
    previous: dict[str, Page] = {}
    step = None
    for note in notes:
        name, reason = note.path, note.origin
        if step != (reason.session, reason.step):
            previous.clear()
            step = reason.session, reason.step
        page = files.get(name)
        if page is None:
            page = Page(note.before, ((),) * len(note.before))
        elif page.keys != note.before:
            page = changed(page, note.before, _HAND)
        previous[name] = page
        sources = (value for path, value in (files | previous).items() if path != name)
        files[name] = changed(page, note.after, reason, sources)


class Origins:
    """Keep one instance open per project. Use a private database outside the worktree."""

    def __init__(self, database: str | Path) -> None:
        self._path = Path(database)
        self._journal = Journal(self._path)
        self._lock = RLock()
        self._project: Path | None = None
        self._files: dict[str, Page] = {}
        self._open: tuple[str, Content, Page] | None = None

    def __enter__(self) -> Origins:
        return self

    def __exit__(self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._files.clear()
            self._open = None
            self._project = None
            self._journal.latest.clear()
            self._journal.db.close()

    def forget(self) -> None:
        """On removal of the project, drop the private file too."""
        with self._lock:
            self.close()
            self._path.unlink(missing_ok=True)

    def wrote(
        self, session: str, message: str, step: str, worker: str, path: str | Path, before: Content, after: Content
    ) -> None:
        start, finish = keys(before), keys(after)
        if start == finish:
            return
        with self._lock:
            self._journal.write(session, message, step, worker, str(path), start, finish)
            self._project = None

    def landed(self, session: str, commit: str, checks: object) -> None:
        """Attach the commit and JSON checks to just the pending steps of this session."""
        with self._lock:
            self._journal.land(session, commit, checks)
            self._project = None

    def followed(self, old: str, new: str) -> None:
        with self._lock:
            self._journal.follow(old, new)
            self._project = None

    def prepare(self, project: str | Path) -> None:
        """Call off the event loop before the first click and when the Git tip changes."""
        with self._lock:
            files: dict[str, Page] = {}
            _replay(files, list(self._journal.notes()))
            self._files, self._project, self._open = files, Path(project), None

    def why(self, project: str | Path, path: str | Path, line: int, content: Content) -> list[Origin]:
        """An empty answer means unknown. Content is the whole current buffer."""
        if line < 1:
            return []
        with self._lock:
            if self._project != Path(project):
                self.prepare(project)
            name = str(path)
            if self._open and self._open[:2] == (name, content):
                page = self._open[2]
            else:
                if name not in self._files:
                    return []
                page = self._files[name]
                current = keys(content)
                if current != page.keys:
                    page = changed(page, current, _HAND)
                self._open = name, content, page
            if line > len(page.trails) or not page.keys[line - 1]:
                return []
            return list(page.trails[line - 1])
