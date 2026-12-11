"""Remembered DBC sets (review plan 2026-12-11 T3): migration, eviction, rules."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
import os

from mf4_analyzer.blf_dbc_library import (
    LEGACY_SETTINGS_KEY, LIBRARY_MAX, LIBRARY_SETTINGS_KEY, DbcLibrary, default_set_name,
)


class _Settings:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.syncs = 0

    def value(self, key, default=None):
        return self.values.get(key, default)

    def setValue(self, key, value):
        self.values[key] = value

    def sync(self):
        self.syncs += 1


class _Clock:
    def __init__(self):
        self.t = datetime(2026, 12, 11, 9, 0, 0)

    def __call__(self):
        self.t += timedelta(minutes=1)
        return self.t


def _files(tmp_path, *names, create=True):
    paths = []
    for name in names:
        path = tmp_path / name
        if create:
            path.write_text("VERSION \"\"\n", encoding="ascii")
        paths.append(str(path))
    return paths


def _library(settings):
    return DbcLibrary.load(lambda: settings, now=_Clock())


def test_legacy_history_migrates_newest_first_and_keeps_missing_files(tmp_path):
    vehicle, bench = _files(tmp_path, "vehicle.dbc", "bench.dbc")
    gone = str(tmp_path / "gone.dbc")
    settings = _Settings({LEGACY_SETTINGS_KEY: json.dumps([[gone], [vehicle, bench]])})

    library = _library(settings)

    assert [record.name for record in library.records] == ["vehicle + bench", "gone"]
    assert library.records[1].missing_files() == (os.path.realpath(gone),)
    stored = json.loads(settings.values[LIBRARY_SETTINGS_KEY])
    assert [entry["name"] for entry in stored["sets"]] == ["vehicle + bench", "gone"]
    # Reloading reads the new key, not the legacy one again.
    assert [record.id for record in _library(settings).records] == [r.id for r in library.records]


def test_remember_moves_a_set_to_the_front_and_writes_the_legacy_key(tmp_path):
    first, second = _files(tmp_path, "a.dbc", "b.dbc")
    settings = _Settings()
    library = _library(settings)

    library.remember([first], log_path=tmp_path / "x.blf")
    library.remember([second], name="  台架 ")
    again = library.remember([first], log_path=tmp_path / "y.blf")

    assert [record.name for record in library.records] == ["a", "台架"]
    assert again.last_log == "y.blf" and again.last_used
    legacy = json.loads(settings.values[LEGACY_SETTINGS_KEY])
    assert legacy == [[os.path.realpath(second)], [os.path.realpath(first)]]


def test_order_of_files_does_not_make_a_second_set(tmp_path):
    a, b = _files(tmp_path, "a.dbc", "b.dbc")
    library = _library(_Settings())
    library.remember([a, b])
    library.remember([b, a])
    assert len(library.records) == 1
    assert library.find([b, a]) is library.records[0]


def test_eviction_skips_pinned_sets(tmp_path):
    library = _library(_Settings())
    paths = _files(tmp_path, *(f"s{index}.dbc" for index in range(LIBRARY_MAX + 2)))
    oldest = library.remember([paths[0]])
    library.set_pinned(oldest.id, True)
    for path in paths[1:]:
        library.remember([path])

    assert len(library.records) == LIBRARY_MAX
    names = {record.name for record in library.records}
    assert "s0" in names            # pinned, kept although oldest
    assert "s1" not in names and "s2" not in names


def test_a_folder_rule_belongs_to_one_set_and_compares_by_folder(tmp_path):
    a, b = _files(tmp_path, "a.dbc", "b.dbc")
    logs = tmp_path / "logs"
    logs.mkdir()
    library = _library(_Settings())
    first = library.remember([a])
    second = library.remember([b])

    library.add_rule(first.id, logs)
    assert library.rule_for(str(logs) + os.sep).id == first.id
    library.add_rule(second.id, logs)
    assert library.rule_for(logs).id == second.id
    assert library.get(first.id).folder_rules == ()
    assert library.rule_for(tmp_path) is None

    library.remove_rule(second.id, logs)
    assert library.rule_for(logs) is None


def test_rename_relocate_forget_and_clear_unpinned(tmp_path):
    a, b = _files(tmp_path, "a.dbc", "b.dbc")
    moved = _files(tmp_path, "moved.dbc")[0]
    library = _library(_Settings())
    kept = library.remember([a, b])
    dropped = library.remember([b])

    library.rename(kept.id, "整车 + 台架")
    library.rename(kept.id, "   ")
    library.relocate(kept.id, os.path.realpath(b), moved)
    record = library.get(kept.id)
    assert record.name == "整车 + 台架"
    assert record.files == (os.path.realpath(a), os.path.realpath(moved))

    library.set_pinned(kept.id, True)
    library.clear_unpinned()
    assert [r.id for r in library.records] == [kept.id]
    library.forget(kept.id)
    assert library.records == []
    assert library.get(dropped.id) is None


def test_corrupt_settings_start_empty(tmp_path):
    settings = _Settings({LIBRARY_SETTINGS_KEY: "{not json", LEGACY_SETTINGS_KEY: "[1, 2"})
    assert _library(settings).records == []


def test_default_name_uses_file_stems():
    assert default_set_name(["C:/x/T1TP_2503.DBC", "D:/y/TestRunOutput(1).dbc"]) == \
        "T1TP_2503 + TestRunOutput(1)"
