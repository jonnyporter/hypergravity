"""Tracks what an agent changes or deletes in files with keys during a run, so it can be put back by name."""

from __future__ import annotations

import asyncio
import logging
import os
import stat
import time
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .. import words
from ..agents import AGENT_NAMES
from ..db import Database, KeptKey, utc_now
from ..git_run import ask
from . import disk, env
from . import text as texts
from .finding import project_folder
from .hiding import looks_like_env
from .keeping import Keeping
from .keys import Keys
from .pages import Files, Place
from .saving import version_of
from .spots import Refused, Spot, find, held, parts_of, true_folder
from .where import LARGEST, files_with_keys, keep_out_of_git

logger = logging.getLogger(__name__)

_KEPT_FOR = 30 * 24 * 60 * 60
# A file that is only in the cloud. Reading it would download it.
_IS_ELSEWHERE = 0x40000000


class Losses:
    """Snapshots files with keys before each run, compares after, and restores lost values by name."""

    def __init__(
        self,
        db: Database,
        keys: Keys,
        files: Files,
        *,
        keeping: Keeping | None = None,
    ) -> None:
        self._db = db
        self._keys = keys
        self._files = files
        self._folder: Path | None = None if keeping is not None else db.db_path.parent / "kept-keys"
        self._keeping = keeping or Keeping(self._folder or db.db_path.parent / "kept-keys")
        self._lock = asyncio.Lock()
        self._catching_up: asyncio.Task[None] | None = None

    async def start(self) -> None:
        """Compares any run that never ended because the helper stopped. That may wait for the Keychain, so it goes
        on by itself. Which runs those are is settled here, before a new one can begin."""
        try:
            unfinished = await self._db.load_open_kept_runs()
        except Exception as exc:
            logger.warning("Could not look for runs that never ended: %s", type(exc).__name__)
            return
        self._catching_up = asyncio.create_task(self._catch_up(unfinished), name="hypergravity-kept-keys")

    async def close(self) -> None:
        if self._catching_up is not None:
            self._catching_up.cancel()
            await asyncio.gather(self._catching_up, return_exceptions=True)

    async def _catch_up(self, unfinished: Sequence[KeptKey]) -> None:
        try:
            for row in unfinished:
                session = await self._db.get_session(row.session_id)
                who = AGENT_NAMES.get(session.agent_id) if session is not None else None
                await self.after(row.session_id, row.run_id, who)
            await asyncio.to_thread(self._keeping.prune)
            cutoff = datetime.fromtimestamp(time.time() - _KEPT_FOR, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            await self._db.prune_kept_keys(cutoff)
        except Exception as exc:
            logger.warning("Could not compare runs that never ended: %s", type(exc).__name__)

    async def before(self, session: str, run: str, *folders: str) -> None:
        """Stores encrypted snapshots of files with keys in `folders` before the agent starts."""
        discovered = await _discover_env_paths(*folders)
        if not discovered:
            return
        roots = [root for root, _ in discovered]
        # Hold the lock across read, encrypt, and DB insert so a concurrent edit by the person is never missed.
        async with self._lock:
            files = await asyncio.to_thread(_read_discovered, discovered)
            if not files:
                return
            kept_id = await asyncio.to_thread(self._keeping.keep, files)
            if kept_id is None:
                return
            await self._db.save_open_kept_run(session, run, kept_id, utc_now(), roots)

    async def after(self, session: str, run: str, who: str | None) -> list[str]:
        """Compares files with keys against the start of the run and records what changed or went missing."""
        async with self._lock:
            pending = await self._db.get_open_kept_run(session, run)
            if pending is None:
                return []
            try:
                before_files = await asyncio.to_thread(self._keeping.kept, pending.kept_id)
            except KeyError:
                if self._folder is not None and not (self._folder / pending.kept_id).is_file():
                    await self._db.delete_kept_key(pending.id)
                return []
            now = utc_now()
            all_names: list[str] = []
            losses: list[KeptKey] = []
            for full, before_bytes in before_files.items():
                root = _root_for(full, pending.roots)
                ignored = set(pending.ignored.get(full, ()))
                lost, is_gone = await asyncio.to_thread(_diff_file, root, full, before_bytes, ignored)
                if not lost:
                    continue
                all_names.extend(lost)
                losses.append(
                    KeptKey(
                        id=uuid.uuid4().hex,
                        session_id=session,
                        run_id=run,
                        kept_id=pending.kept_id,
                        file=full,
                        names=lost,
                        who=who,
                        at=now,
                        is_gone=is_gone,
                    )
                )
            await self._db.finish_open_kept_run(pending.id, losses)
            return list(dict.fromkeys(all_names))

    async def by_person(self, full: str, before: env.Env, now: env.Env) -> None:
        """Applies edits made by the person through `Keys` to open runs so they are not blamed on the agent."""
        changed = {name: entry.value for name, entry in now.last.items() if entry.value != before.value(name)}
        removed = [name for name in before.last if name not in now.last]
        if not changed and not removed:
            return
        touched = set(changed) | set(removed)
        async with self._lock:
            open_runs = await self._db.load_open_kept_runs()
            if not open_runs:
                return
            for row in open_runs:
                try:
                    files = await asyncio.to_thread(self._keeping.kept, row.kept_id)
                except KeyError:
                    continue
                targets = await asyncio.to_thread(_match_paths, files, full)
                if not targets:
                    continue
                ignored = {path: list(names) for path, names in row.ignored.items()}
                updated_targets: list[str] = []
                ignored_changed = False
                for target in targets:
                    updated = _apply_person_change(target, files[target], changed, removed)
                    if updated is not None:
                        files[target] = updated
                        updated_targets.append(target)
                    else:
                        ignored_changed = _add_ignored(ignored, target, (*changed, *removed)) or ignored_changed
                new_kept_id = await asyncio.to_thread(self._keeping.keep, files) if updated_targets else None
                if new_kept_id is not None:
                    for target in updated_targets:
                        if target in ignored:
                            left = [name for name in ignored[target] if name not in touched]
                            if left:
                                ignored[target] = left
                            else:
                                del ignored[target]
                            ignored_changed = True
                    await self._db.update_open_kept_run(row.id, new_kept_id, ignored if ignored_changed else None)
                else:
                    for target in updated_targets:
                        ignored_changed = _add_ignored(ignored, target, (*changed, *removed)) or ignored_changed
                    if ignored_changed:
                        await self._db.update_open_kept_run(row.id, row.kept_id, ignored)

    async def from_copy(self, session: str, copy: str, project: str, who: str | None) -> list[str]:
        """Keeps names that exist only in a copy before the copy is removed, stored under the project path."""
        copy_root, project_root = await asyncio.gather(
            ask(copy, "rev-parse", "--show-toplevel"),
            ask(project, "rev-parse", "--show-toplevel"),
        )
        try:
            here = await asyncio.to_thread(true_folder, copy_root or copy)
            there = await asyncio.to_thread(true_folder, project_root or project)
        except Refused:
            return []
        if here == there:
            return []
        kept = await files_with_keys(here)
        if not kept.paths:
            return []
        found = await asyncio.to_thread(_copy_only_names, here, there, kept.paths)
        if not found:
            return []
        now = utc_now()
        blobs: dict[str, bytes] = {}
        entries: list[tuple[str, str, list[str], bool]] = []
        for project_full, names, is_gone, copy_bytes in found:
            loss_id = uuid.uuid4().hex
            # Key by loss id so multiple copy files resolving to one project file never overwrite each other.
            blobs[loss_id] = copy_bytes
            entries.append((loss_id, project_full, names, is_gone))
        kept_id = await asyncio.to_thread(self._keeping.keep, blobs)
        if kept_id is None:
            return []
        losses = [
            KeptKey(
                id=loss_id,
                session_id=session,
                run_id="clean_up",
                kept_id=kept_id,
                file=project_full,
                names=names,
                who=who,
                at=now,
                is_gone=is_gone,
            )
            for loss_id, project_full, names, is_gone in entries
        ]
        async with self._lock:
            await self._db.add_kept_keys(losses)
        return [loss.id for loss in losses]

    async def drop(self, ids: list[str]) -> None:
        """Removes recorded entries if the action that created them did not complete."""
        if not ids:
            return
        async with self._lock:
            await self._db.delete_kept_keys(ids)

    async def list(self, place: Place) -> list[dict[str, Any]]:
        """Lists kept losses inside `place`, with names only."""
        root = await asyncio.to_thread(project_folder, place)
        rows = await self._db.list_kept_keys()
        prefix = root.rstrip("/") + "/"
        return [
            {
                "id": row.id,
                "at": row.at,
                "session": row.session_id,
                "who": row.who,
                "names": row.names,
                "is_gone": row.is_gone,
                "path": os.path.relpath(row.file, root),
            }
            for row in rows
            if row.file.startswith(prefix) and row.names
        ]

    async def back(self, place: Place, id: str, names: list[str] | None = None) -> dict[str, Any]:
        """Restores lost keys by name through `Keys.save`, or restores a deleted file with its bytes."""
        root = await asyncio.to_thread(project_folder, place)
        row = await self._db.get_kept_key(id)
        prefix = root.rstrip("/") + "/"
        if row is None or row.is_open or not row.file.startswith(prefix) or not row.names:
            raise Refused(404, words.NO_SUCH_FILE)
        rel_path = os.path.relpath(row.file, root)
        if names is None:
            wanted = list(row.names)
        else:
            if not names:
                return {"path": rel_path, "names": []}
            available = set(row.names)
            if any(name not in available for name in names):
                raise Refused(404, words.NO_SUCH_KEY)
            wanted = list(dict.fromkeys(names))
        try:
            kept_files = await asyncio.to_thread(self._keeping.kept, row.kept_id)
        except KeyError as exc:
            raise Refused(404, words.NO_SUCH_FILE) from exc
        raw_bytes = kept_files[row.id] if row.id in kept_files else kept_files.get(row.file)
        if raw_bytes is None:
            raise Refused(404, words.NO_SUCH_FILE)

        try:
            before_text, _ = texts.read(raw_bytes)
        except texts.NotText as exc:
            raise Refused(400, words.NO_NAMES_IN_THERE) from exc
        before_env = env.read(before_text, in_shell=env.is_shell(rel_path))
        values = {name: before_env.last[name].value for name in wanted if name in before_env.last}
        if len(values) != len(wanted):
            raise Refused(404, words.NO_SUCH_KEY)

        restore_all = len(wanted) == len(row.names) and set(wanted) == set(row.names)
        can_restore_bytes = row.is_gone and restore_all and set(before_env.last) <= set(wanted)

        is_broken, target_rel = await asyncio.to_thread(_broken_link, root, row.file)
        if is_broken and target_rel is None:
            await self._unlink_bad_symlink(root, rel_path)

        restored_whole = False
        if is_broken and target_rel is not None:
            if can_restore_bytes:
                restored_whole = await self._restore_gone(place, root, target_rel, raw_bytes)
            else:
                await self._restore_gone(place, root, target_rel, b"")
        elif can_restore_bytes and not await asyncio.to_thread(os.path.lexists, row.file):
            restored_whole = await self._restore_gone(place, root, rel_path, raw_bytes)

        if not restored_whole:
            await self._keys.save(place, rel_path, values)

        async with self._lock:
            current = await self._db.get_kept_key(id)
            if current is not None and not current.is_open:
                restored_set = set(wanted)
                left = [name for name in current.names if name not in restored_set]
                if left:
                    await self._db.update_kept_key(id, left, is_gone=False)
                else:
                    await self._db.delete_kept_key(id)
        return {"path": rel_path, "names": wanted}

    async def _restore_gone(self, place: Place, root: str, rel_path: str, data: bytes) -> bool:
        spot = await asyncio.to_thread(disk.room_for, root, rel_path)
        async with self._files.lock(spot.full):
            if await asyncio.to_thread(os.path.lexists, spot.full):
                return False
            try:
                stamp = await asyncio.to_thread(disk.make, spot, data, is_private=True)
            except Refused as exc:
                if exc.status == 400 and await asyncio.to_thread(os.path.lexists, spot.full):
                    return False
                raise
            await self._files.was_written(place, spot, None, version_of(data, is_secret=True), stamp, is_here=True)
        await keep_out_of_git(root, await files_with_keys(root))
        return True

    async def _unlink_bad_symlink(self, root: str, rel_path: str) -> None:
        spot = await asyncio.to_thread(find, root, rel_path, follows=False)
        async with self._files.lock(spot.full):
            await asyncio.to_thread(_unlink_symlink, spot)


async def _discover_env_paths(*folders: str) -> list[tuple[str, list[str]]]:
    discovered: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    home = f"{os.path.realpath(Path.home())}/"
    for folder in folders:
        if not folder:
            continue
        try:
            root = await asyncio.to_thread(true_folder, folder)
        except Refused:
            continue
        if root in seen or home.startswith(root.rstrip("/") + "/"):
            continue
        seen.add(root)
        kept = await files_with_keys(root)
        if kept.paths:
            discovered.append((root, kept.paths))
    return discovered


def _read_discovered(discovered: list[tuple[str, list[str]]]) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for root, paths in discovered:
        found.update(_read_all(root, paths))
    return found


def _read_all(root: str, paths: list[str]) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for path in paths:
        try:
            spot = find(root, path)
            if os.lstat(spot.full).st_flags & _IS_ELSEWHERE:
                continue
            read = disk.read(spot, LARGEST)
            key_spot = spot if looks_like_env(spot.path) else find(root, path, follows=False)
        except (Refused, OSError):
            continue
        if read.data is None or key_spot.full in found:
            continue
        found[key_spot.full] = read.data
    return found


def _root_for(full: str, roots: list[str]) -> str:
    for root in sorted(roots, key=len, reverse=True):
        if full.startswith(root.rstrip("/") + "/"):
            return root
    return os.path.dirname(full)


def _match_paths(files: dict[str, bytes], full: str) -> list[str]:
    return [path for path in files if path == full or os.path.realpath(path) == full]


def _add_ignored(ignored: dict[str, list[str]], target: str, names: tuple[str, ...]) -> bool:
    existing = ignored.setdefault(target, [])
    added = False
    for name in names:
        if name not in existing:
            existing.append(name)
            added = True
    return added


def _apply_person_change(
    path: str, data: bytes, changed: dict[str, str], removed: list[str]
) -> bytes | None:
    try:
        text, shape = texts.read(data)
        after = env.change(text, changed, removed, in_shell=env.is_shell(path))
        return texts.write(after, shape, text)
    except (texts.NotText, env.CannotWrite, UnicodeError):
        return None


def _broken_link(root: str, full: str) -> tuple[bool, str | None]:
    """If `full` is a symlink that escapes `root`, loops, or points to a missing target, says so and returns
    the target's relative path inside `root` when that target can be created inside `root`."""
    if not os.path.islink(full):
        return False, None
    try:
        resolved = os.path.realpath(full)
        prefix = root.rstrip("/") + "/"
        if not resolved.startswith(prefix) or os.path.islink(resolved):
            return True, None
        target_rel = os.path.relpath(resolved, root)
        parts = parts_of(root, target_rel)
    except (OSError, Refused):
        return True, None
    if os.path.lexists(resolved):
        return False, None
    cur = root
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        if os.path.lexists(cur) and not os.path.isdir(cur):
            return True, None
    return True, target_rel


def _unlink_symlink(spot: Spot) -> None:
    with held(spot) as folder:
        try:
            info = os.stat(spot.name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            return
        if stat.S_ISLNK(info.st_mode):
            os.unlink(spot.name, dir_fd=folder)


def _diff_file(root: str, full: str, before_bytes: bytes, ignored: set[str]) -> tuple[list[str], bool]:
    try:
        before_text, _ = texts.read(before_bytes)
    except texts.NotText:
        return [], False
    in_shell = env.is_shell(full)
    before_env = env.read(before_text, in_shell=in_shell)
    if not before_env.last:
        return [], False
    all_lost = [name for name in before_env.names if name not in ignored]
    if not os.path.lexists(full):
        return all_lost, True
    rel_path = os.path.relpath(full, root)
    try:
        spot = find(root, rel_path)
    except Refused:
        return all_lost, True
    if not os.path.lexists(spot.full) or os.path.islink(spot.full):
        return all_lost, True
    try:
        if os.lstat(spot.full).st_flags & _IS_ELSEWHERE:
            return [], False
        found = disk.read(spot, LARGEST)
    except (Refused, OSError):
        if not os.path.lexists(spot.full):
            return all_lost, True
        return all_lost, False
    if found.data == before_bytes:
        return [], False
    if found.data is None:
        return all_lost, False
    try:
        now_text, _ = texts.read(found.data)
    except texts.NotText:
        return all_lost, False
    now_env = env.read(now_text, in_shell=in_shell)
    lost = [
        name
        for name, entry in before_env.last.items()
        if name not in ignored and now_env.value(name) != entry.value
    ]
    return lost, False


def _copy_only_names(
    copy_root: str, project_root: str, paths: list[str]
) -> list[tuple[str, list[str], bool, bytes]]:
    found: list[tuple[str, list[str], bool, bytes]] = []
    for rel_path in paths:
        try:
            copy_spot = find(copy_root, rel_path)
            if os.lstat(copy_spot.full).st_flags & _IS_ELSEWHERE:
                continue
            copy_read = disk.read(copy_spot, LARGEST)
            if copy_read.data is None:
                continue
            copy_text, _ = texts.read(copy_read.data)
        except (Refused, OSError, texts.NotText):
            continue
        in_shell = env.is_shell(rel_path)
        copy_env = env.read(copy_text, in_shell=in_shell)
        if not copy_env.last:
            continue
        try:
            parts = parts_of(project_root, rel_path)
        except Refused:
            continue
        if not parts:
            continue
        candidate = os.path.join(project_root, *parts)
        if os.path.lexists(candidate):
            try:
                proj_spot = find(project_root, rel_path)
                if os.lstat(proj_spot.full).st_flags & _IS_ELSEWHERE:
                    continue
                proj_read = disk.read(proj_spot, LARGEST)
                if proj_read.data is None:
                    continue
                proj_text, _ = texts.read(proj_read.data)
                proj_env = env.read(proj_text, in_shell=in_shell)
                project_full = proj_spot.full if looks_like_env(proj_spot.path) else find(
                    project_root, rel_path, follows=False
                ).full
            except (Refused, OSError, texts.NotText):
                continue
            only = [name for name in copy_env.names if name not in proj_env.last]
            is_gone = False
        else:
            project_full = candidate
            only = list(copy_env.names)
            is_gone = True
        if only:
            found.append((project_full, only, is_gone, copy_read.data))
    return found
