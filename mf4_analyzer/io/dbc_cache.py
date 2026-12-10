"""Per-user cache of parsed cantools DBC databases.

A CAN log open parses the same DBC files in more than one import child (scan
with its probes, then decode), and every later open parses them again. This
module keeps a parsed ``cantools`` database as a pickle in the user's
cache directory. The product stores one entry per DBC file
(``blf_format._load_dbc_database``), keyed by the file's absolute path, size and
``st_mtime_ns`` plus the cantools version, the Python version and
:data:`CACHE_SCHEMA` (follow-up plan 2026-12-10 T4 (b)).

Trust boundary: ``pickle.load`` runs code named by the file it reads. Entries
are only ever read from :func:`resolve_cache_dir`, the user's own per-user
cache directory (``%LOCALAPPDATA%\\TraceLab\\cache\\dbc`` on Windows). That
is the same trust level as the app's other per-user state: its QSettings,
its logs (:func:`mf4_analyzer.diagnostics.resolve_log_dir`) and its icon
cache. Never read cache entries from anywhere else, such as a folder next to
a DBC or a log, which may be a shared or downloaded location.

Every failure here falls back to parsing: a missing, corrupt or mismatched
entry, or a database that cannot be pickled, is logged at debug level and the
DBC files are parsed as if there were no cache. Only the specific errors
those cases raise are caught.

The cache is bounded: at most :data:`MAX_ENTRIES` entries, each at most
:data:`MAX_ENTRY_BYTES`. A hit refreshes the entry's modification time, and
every store removes the least recently used entries beyond the bound.
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
import pickle
import sys
import tempfile
import time

_LOG = logging.getLogger(__name__)

#: Bump when the stored layout or the meaning of a key changes.
#: 2: one entry per DBC file (multi-DBC plan T1); sets are no longer merged.
CACHE_SCHEMA = 2
#: Most recently used entries kept; older ones are deleted on the next store.
MAX_ENTRIES = 32
#: A larger pickled database is not stored (parsing it stays the fallback).
MAX_ENTRY_BYTES = 64 * 1024 * 1024
#: Same override convention as ``TRACELAB_LOG_DIR``: set in the user's own
#: environment (tests and measurements point it at a scratch directory).
CACHE_DIR_ENV = "TRACELAB_CACHE_DIR"

_SUFFIX = ".dbcpickle"
_TEMP_SUFFIX = ".tmp"
#: A temporary file older than this was left behind by a crashed writer.
_STALE_TEMP_SECONDS = 600

# pickle.load documents AttributeError, EOFError, ImportError and IndexError
# besides UnpicklingError; truncated or foreign bytes also surface as
# TypeError / ValueError / KeyError from the opcodes they corrupt.
_LOAD_ERRORS = (
    OSError, EOFError, pickle.UnpicklingError, AttributeError, ImportError,
    IndexError, KeyError, TypeError, ValueError,
)
_DUMP_ERRORS = (pickle.PicklingError, TypeError, AttributeError, RecursionError)


def resolve_cache_dir() -> Path:
    """Return the per-user DBC cache directory (not created here).

    Mirrors :func:`mf4_analyzer.diagnostics.resolve_log_dir`'s platform
    conventions, with the cache root instead of the log root.
    """
    override = os.environ.get(CACHE_DIR_ENV)
    if override:
        return Path(override).expanduser() / "dbc"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "TraceLab" / "cache" / "dbc"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "TraceLab" / "dbc"
    base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "TraceLab" / "dbc"


def cache_key(dbc_paths, cantools_version) -> tuple:
    """Identity of one parse: every file's path, size and mtime, in order.

    Order matters: ``add_dbc_file`` in a different order can resolve a
    duplicate frame id differently. Raises ``OSError`` for a missing file.
    """
    files = []
    for path in dbc_paths:
        absolute = os.path.abspath(os.fspath(path))
        stat = os.stat(absolute)
        files.append((absolute, int(stat.st_size), int(stat.st_mtime_ns)))
    return (CACHE_SCHEMA, str(cantools_version), tuple(sys.version_info[:2]), tuple(files))


def _entry_path(directory: Path, key) -> Path:
    digest = hashlib.sha256(repr(key).encode("utf-8")).hexdigest()[:40]
    return directory / f"{digest}{_SUFFIX}"


def load_database(dbc_paths, parse, *, cantools_version, database_type, directory=None):
    """Return ``parse(dbc_paths)``, served from the cache when it is still valid.

    ``database_type`` is the class ``parse`` returns; a cached object of any
    other type is treated as a miss. ``directory`` exists for tests; product
    callers leave it ``None`` so entries come only from
    :func:`resolve_cache_dir`.
    """
    paths = [os.fspath(path) for path in dbc_paths]
    directory = resolve_cache_dir() if directory is None else Path(directory)
    try:
        key = cache_key(paths, cantools_version)
    except OSError:
        # A missing DBC: let the parser raise its own, user-facing error.
        return parse(paths)
    entry = _entry_path(directory, key)
    database = _read_entry(entry, key, database_type)
    if database is not None:
        return database
    database = parse(paths)
    try:
        unchanged = cache_key(paths, cantools_version) == key
    except OSError:
        unchanged = False
    if unchanged:
        _store_entry(directory, entry, key, database)
    else:
        _LOG.debug("DBC changed while it was parsed; not caching %s", paths)
    return database


def _read_entry(entry: Path, key, database_type):
    try:
        with entry.open("rb") as stream:
            stored_key = pickle.load(stream)
            if stored_key != key:
                _LOG.debug("DBC cache key mismatch in %s", entry.name)
                return None
            database = pickle.load(stream)
    except FileNotFoundError:
        return None
    except _LOAD_ERRORS as exc:
        _LOG.debug("Unreadable DBC cache entry %s; parsing instead: %r", entry.name, exc)
        return None
    if type(database) is not database_type:
        _LOG.debug("DBC cache entry %s holds %s; parsing instead",
                   entry.name, type(database).__name__)
        return None
    try:
        os.utime(entry)  # least-recently-used order for eviction
    except OSError as exc:
        _LOG.debug("Could not refresh DBC cache entry %s: %r", entry.name, exc)
    return database


def _store_entry(directory: Path, entry: Path, key, database) -> None:
    try:
        payload = (pickle.dumps(key, protocol=pickle.HIGHEST_PROTOCOL)
                   + pickle.dumps(database, protocol=pickle.HIGHEST_PROTOCOL))
    except _DUMP_ERRORS as exc:
        _LOG.debug("Parsed DBC database is not picklable; not caching: %r", exc)
        return
    if len(payload) > MAX_ENTRY_BYTES:
        _LOG.debug("Parsed DBC database is %d bytes; not caching", len(payload))
        return
    temporary = None
    try:
        directory.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=directory, prefix=entry.stem, suffix=_TEMP_SUFFIX)
        temporary = Path(name)
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
        # Atomic: a reader sees the old entry, no entry, or the whole new one.
        os.replace(temporary, entry)
        temporary = None
    except OSError as exc:
        # A full disk, a read-only profile, or (Windows) another process
        # holding the entry open. The parse result is still returned.
        _LOG.debug("Could not write DBC cache entry %s: %r", entry.name, exc)
        return
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass  # left for the stale-temp sweep below
    _evict(directory)


def _evict(directory: Path) -> None:
    """Keep the :data:`MAX_ENTRIES` most recently used entries; drop stale temps."""
    entries = []
    now = time.time()
    try:
        children = list(directory.iterdir())
    except OSError as exc:
        _LOG.debug("Could not list DBC cache %s: %r", directory, exc)
        return
    for child in children:
        try:
            mtime = child.stat().st_mtime
        except OSError:
            continue  # removed concurrently
        if child.name.endswith(_SUFFIX):
            entries.append((mtime, child))
        elif child.name.endswith(_TEMP_SUFFIX) and now - mtime > _STALE_TEMP_SECONDS:
            _remove(child)
    entries.sort(key=lambda item: item[0], reverse=True)
    for _mtime, child in entries[MAX_ENTRIES:]:
        _remove(child)


def _remove(path: Path) -> None:
    try:
        path.unlink()
    except OSError as exc:
        # Windows refuses while another process reads it; the next store retries.
        _LOG.debug("Could not remove DBC cache file %s: %r", path.name, exc)
