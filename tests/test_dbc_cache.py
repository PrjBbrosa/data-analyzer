"""Per-user parsed-DBC cache (follow-up plan 2026-12-10 T4 (b))."""
from functools import partial
from hashlib import sha256
import os
import pickle

import pytest

cantools = pytest.importorskip("cantools")

from mf4_analyzer.io import dbc_cache  # noqa: E402
from tests._helpers.blf_factory import (  # noqa: E402
    engine_payload, speed_payload, write_engine_only_dbc, write_two_message_dbc,
)


class _CountingParser:
    def __init__(self):
        from mf4_analyzer.io.blf_format import _parse_dbc_database

        self.calls = 0
        self._parse = _parse_dbc_database

    def __call__(self, path, *, content=None):
        self.calls += 1
        return self._parse(path, content=content)


def _load(path, parse, directory, *, version=cantools.__version__, database_type=None):
    from mf4_analyzer.io.dbc_set import read_dbc_file

    content = read_dbc_file(path)
    return dbc_cache.load_database(
        path, sha256(content).hexdigest(), partial(parse, path, content=content),
        cantools_version=version, database_type=database_type or cantools.database.Database,
        directory=directory,
    )


def _entries(directory):
    return sorted(p for p in directory.iterdir() if p.name.endswith(dbc_cache._SUFFIX))


def _same_database(left, right):
    assert [(m.name, m.frame_id, m.length) for m in left.messages] == \
        [(m.name, m.frame_id, m.length) for m in right.messages]
    for message in left.messages:
        other = right.get_message_by_frame_id(message.frame_id)
        assert [(s.name, s.start, s.length, s.scale, s.offset, s.unit)
                for s in message.signals] == \
            [(s.name, s.start, s.length, s.scale, s.offset, s.unit) for s in other.signals]
    for frame_id, payload in ((0x123, engine_payload(3)), (0x100, speed_payload(5))):
        assert left.decode_message(frame_id, payload) == right.decode_message(frame_id, payload)


def test_hit_returns_an_equivalent_database_without_parsing(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    cache = tmp_path / "cache"
    parse = _CountingParser()

    first = _load(dbc, parse, cache)
    assert parse.calls == 1
    assert len(_entries(cache)) == 1
    second = _load(dbc, parse, cache)

    assert parse.calls == 1, "an unchanged DBC must be served from the cache"
    assert second is not first
    _same_database(first, second)
    _same_database(second, parse(dbc))


def test_only_changed_content_misses(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    cache = tmp_path / "cache"
    parse = _CountingParser()
    _load(dbc, parse, cache)

    stat = dbc.stat()
    os.utime(dbc, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
    _load(dbc, parse, cache)
    assert parse.calls == 1

    write_engine_only_dbc(dbc)  # different content and size
    db = _load(dbc, parse, cache)
    assert parse.calls == 2
    assert [m.name for m in db.messages] == ["EngineData"]


def test_each_file_is_one_entry_that_every_combination_reuses(tmp_path, monkeypatch):
    """Multi-DBC plan T1: files are parsed one by one, so a set never has its own entry."""
    from mf4_analyzer.io import blf_format

    monkeypatch.setenv(dbc_cache.CACHE_DIR_ENV, str(tmp_path / "user-cache"))
    a = str(write_two_message_dbc(tmp_path / "a.dbc"))
    b = str(write_engine_only_dbc(tmp_path / "b.dbc"))
    parse = _CountingParser()
    monkeypatch.setattr(blf_format, "_parse_dbc_database", parse)
    for paths in ([a], [a, b], [b, a]):
        blf_format._load_dbc_database(paths)
    assert parse.calls == 2
    assert len(_entries(tmp_path / "user-cache" / "dbc")) == 2


def test_same_size_and_mtime_dbc_replacement_changes_decoded_values(tmp_path):
    from mf4_analyzer.io import blf_format

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    original = dbc.read_bytes()
    updated = original.replace(b"(0.01,0.0)", b"(0.02,0.0)")
    assert updated != original and len(updated) == len(original)
    stat = dbc.stat()
    first = blf_format._load_dbc_database([dbc]).databases[0]

    dbc.write_bytes(updated)
    os.utime(dbc, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    second = blf_format._load_dbc_database([dbc]).databases[0]

    assert first.decode_message(0x100, speed_payload()) == {"Speed": 20.0}
    assert second.decode_message(0x100, speed_payload()) == {"Speed": 40.0}


def test_cantools_version_is_part_of_the_key(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    cache = tmp_path / "cache"
    parse = _CountingParser()
    _load(dbc, parse, cache)
    _load(dbc, parse, cache, version="0.0.0-other")
    assert parse.calls == 2


@pytest.mark.parametrize("damage", ["garbage", "truncated", "empty", "wrong_type", "wrong_key"])
def test_corrupt_entry_falls_back_to_parsing(tmp_path, damage):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    cache = tmp_path / "cache"
    parse = _CountingParser()
    expected = _load(dbc, parse, cache)
    (entry,) = _entries(cache)
    data = entry.read_bytes()
    key = dbc_cache.cache_key(dbc, sha256(dbc.read_bytes()).hexdigest(), cantools.__version__)
    entry.write_bytes({
        "garbage": b"not a pickle at all",
        "truncated": data[: len(data) // 2],
        "empty": b"",
        "wrong_type": pickle.dumps(key) + pickle.dumps({"messages": []}),
        "wrong_key": pickle.dumps(("other",)) + data,
    }[damage])

    db = _load(dbc, parse, cache)

    assert parse.calls == 2
    _same_database(db, expected)
    # The fallback parse rewrites a good entry.
    _load(dbc, parse, cache)
    assert parse.calls == 2


def test_unpicklable_database_is_returned_but_not_stored(tmp_path):
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    cache = tmp_path / "cache"

    class Unpicklable:
        def __reduce__(self):
            raise TypeError("cannot pickle")

    value = Unpicklable()
    assert _load(dbc, lambda path, content: value, cache, database_type=Unpicklable) is value
    assert not cache.exists() or not _entries(cache)


def test_missing_dbc_raises_the_parser_error(tmp_path):
    from mf4_analyzer.io.dbc_set import DbcInputError

    from mf4_analyzer.io.blf_format import _load_dbc_database

    with pytest.raises(DbcInputError, match="missing.dbc"):
        _load_dbc_database([str(tmp_path / "missing.dbc")])


def test_cache_keeps_only_the_most_recent_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(dbc_cache, "MAX_ENTRIES", 2)
    cache = tmp_path / "cache"
    parse = _CountingParser()
    dbcs = [write_two_message_dbc(tmp_path / f"{index}.dbc") for index in range(3)]
    for index, dbc in enumerate(dbcs):
        _load(dbc, parse, cache)
        for entry in _entries(cache):
            # Deterministic recency on coarse-mtime filesystems: older index = older.
            stat = entry.stat()
            os.utime(entry, ns=(stat.st_atime_ns, stat.st_mtime_ns - 10**9))
    assert len(_entries(cache)) == 2
    # The newest two are still hits; the first one was evicted.
    _load(dbcs[2], parse, cache)
    _load(dbcs[1], parse, cache)
    assert parse.calls == 3
    _load(dbcs[0], parse, cache)
    assert parse.calls == 4


def test_cache_directory_is_per_user(monkeypatch, tmp_path):
    monkeypatch.delenv(dbc_cache.CACHE_DIR_ENV, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    path = dbc_cache.resolve_cache_dir()
    assert path.name == "dbc" and "TraceLab" in path.parts
    monkeypatch.setenv(dbc_cache.CACHE_DIR_ENV, str(tmp_path / "override"))
    assert dbc_cache.resolve_cache_dir() == tmp_path / "override" / "dbc"


def test_probe_and_decode_load_the_database_through_the_cache(tmp_path, monkeypatch):
    from mf4_analyzer.io import blf_format

    monkeypatch.setenv(dbc_cache.CACHE_DIR_ENV, str(tmp_path / "user-cache"))
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    parse = _CountingParser()
    monkeypatch.setattr(blf_format, "_parse_dbc_database", parse)

    first = blf_format._load_dbc_database([str(dbc)])
    second = blf_format._load_dbc_database([str(dbc)])

    assert parse.calls == 1
    assert len(_entries(tmp_path / "user-cache" / "dbc")) == 1
    _same_database(first.databases[0], second.databases[0])


def _listing(directory):
    if not directory.is_dir():
        return None
    return sorted((p.name, p.stat().st_mtime_ns) for p in directory.iterdir())


def test_tests_never_touch_the_real_user_cache(tmp_path, tmp_path_factory, monkeypatch):
    """``tests/conftest.py`` points every item, and the children it starts, elsewhere."""
    import subprocess
    import sys
    from pathlib import Path

    from mf4_analyzer.io import blf_format

    isolated = dbc_cache.resolve_cache_dir()
    assert tmp_path_factory.getbasetemp() in isolated.parents
    with monkeypatch.context() as real_env:
        real_env.delenv(dbc_cache.CACHE_DIR_ENV)
        real = dbc_cache.resolve_cache_dir()
    assert real != isolated
    before = _listing(real)

    blf_format._load_dbc_database([str(write_two_message_dbc(tmp_path / "bus.dbc"))])

    assert len(_entries(isolated)) == 1
    assert _listing(real) == before
    root = str(Path(__file__).resolve().parents[1])
    child = subprocess.run(
        [sys.executable, "-c",
         "from mf4_analyzer.io import dbc_cache; print(dbc_cache.resolve_cache_dir())"],
        capture_output=True, text=True, check=True, cwd=root,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(
            filter(None, [root, os.environ.get("PYTHONPATH")]))},
    )
    assert child.stdout.strip() == str(isolated)
