"""Private import directories, and removal of the ones a dead process left.

A directory is private to one supervisor and one reader process. Both hold a
file lock in it for as long as they live, and the system drops the lock however
the process ends. A directory is removed here only when its lock file exists
and nobody holds it. Age alone never decides; a directory without a lock file
(written by an older version, or on a file system without locks) is left alone.
"""
from __future__ import annotations

import atexit
from contextlib import contextmanager
from functools import partial
import logging
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time

logger = logging.getLogger(__name__)

DIRECTORY_PREFIX = "tracelab-import-"
_LOCK_NAME = "owner.lock"
# A directory exists for an instant before its owner holds the lock.
_CREATION_GRACE_SECONDS = 600.0
# Windows can keep the files of a process that just ended, above all one that
# crashed, in use for a moment.
_REMOVE_SECONDS = 2.0


def _lock(stream, *, exclusive):
    """Take the lock now or raise ``OSError``; closing the file drops it."""
    if os.name == "nt":
        import msvcrt

        # Windows has no shared mode here. Only the supervisor locks: its Job
        # ends the reader process with it.
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)


def _remove(root, seconds):
    """Remove ``root``. What stays in use is logged and left for a later sweep.

    A leftover must not fail the import that is already done, nor stop the
    reader from being replaced.
    """
    deadline = time.monotonic() + seconds
    while True:
        try:
            # The lock file goes last: a sweep recognises a leftover by it.
            for path in list(root.iterdir()):
                if path.name == _LOCK_NAME:
                    continue
                if path.is_dir() and not path.is_symlink():
                    shutil.rmtree(path)
                else:
                    path.unlink()
            shutil.rmtree(root)
            return
        except OSError as exc:
            if not root.exists():
                return
            if time.monotonic() >= deadline:
                logger.warning("Cannot remove import directory %s: %s", root, exc)
                return
        time.sleep(.02)


@contextmanager
def private_directory():
    """A new private directory that is locked until it is about to be removed."""
    root = Path(tempfile.mkdtemp(prefix=DIRECTORY_PREFIX))
    # For an exit that ends a daemon thread inside the block.
    at_exit = atexit.register(partial(_remove, root, 0))
    try:
        path = root / _LOCK_NAME
        with path.open("xb") as stream:
            try:
                _lock(stream, exclusive=False)
                locked = True
            except OSError as exc:
                logger.warning("Import directory %s cannot be locked: %s", root, exc)
                locked = False
            if locked:
                yield root
                return
        # Without a lock it must never look abandoned.
        path.unlink()
        yield root
    finally:
        _remove(root, _REMOVE_SECONDS)
        atexit.unregister(at_exit)


def share_directory(root):
    """Reader process: keep ``root`` in use until this process ends.

    Returns the open lock file, which the caller must keep, or ``None``.
    """
    if os.name == "nt":
        return None
    try:
        stream = (Path(root) / _LOCK_NAME).open("rb")
    except FileNotFoundError:
        return None
    try:
        _lock(stream, exclusive=False)
    except OSError:
        stream.close()
        return None
    return stream


def _abandoned(path, *, now):
    lock = path / _LOCK_NAME
    try:
        info = os.lstat(lock)
        if (not stat.S_ISREG(info.st_mode) or now - info.st_mtime < _CREATION_GRACE_SECONDS
                or (os.name != "nt" and info.st_uid != os.getuid())):
            return False
        with lock.open("r+b") as stream:
            _lock(stream, exclusive=True)
    except OSError:
        # No lock file, or somebody still holds it.
        return False
    return True


def remove_abandoned_directories():
    """Delete import directories whose processes are all gone; return the count."""
    now = time.time()
    removed = 0
    try:
        with os.scandir(tempfile.gettempdir()) as entries:
            found = [Path(entry.path) for entry in entries
                     if entry.name.startswith(DIRECTORY_PREFIX)
                     and entry.is_dir(follow_symlinks=False)]
    except OSError as exc:
        logger.warning("Cannot look for abandoned import directories: %s", exc)
        return 0
    for path in found:
        if not _abandoned(path, now=now):
            continue
        # Directory names are never reused, so nobody can adopt it from here on.
        try:
            shutil.rmtree(path)
        except OSError as exc:
            logger.warning("Cannot remove abandoned import directory %s: %s", path, exc)
        else:
            removed += 1
    if removed:
        logger.info("Removed %d abandoned import directories", removed)
    return removed
