from itertools import count
import os
from pathlib import Path

from mf4_analyzer import blf_dbc_candidates
from mf4_analyzer.blf_dbc_choice import SOURCE_LIBRARY, SOURCE_NEARBY
from mf4_analyzer.blf_dbc_discovery import discover_dbc_selection, discover_dbc_sets
from mf4_analyzer.blf_dbc_library import DbcSetRecord


def test_request_discovery_resolves_each_member_once_and_freezes_results(tmp_path, monkeypatch):
    library = tmp_path / "library"
    library.mkdir()
    log = tmp_path / "runs" / "vehicle" / "case" / "logs" / "sample.blf"
    log.parent.mkdir(parents=True)
    records = tuple(
        DbcSetRecord(str(group), str(group), tuple(
            str(library / f"group-{group}-{member}.dbc") for member in range(6)
        ))
        for group in range(20)
    )
    for record in records:
        for file in record.files:
            Path(file).touch()
    calls = []
    real_path = blf_dbc_candidates._real_path

    def counted(path):
        calls.append(path)
        return real_path(path)

    monkeypatch.setattr(blf_dbc_candidates, "_real_path", counted)
    snapshot = discover_dbc_sets(log, records, cancel_check=lambda: False)
    assert len(calls) == len(set(calls)) == 120
    assert len(snapshot.probe_sets(3)) == 3
    assert [item.paths for item in snapshot.candidates] == [record.files for record in records]
    assert all(not snapshot.set_for(record.files).missing for record in records)

    # Reading the snapshot, including display-order variants, is pure. A
    # later request observes the deleted file instead of carrying it forward.
    Path(records[0].files[0]).unlink()
    assert snapshot.set_for(reversed(records[0].files)).identity == snapshot.candidates[0].identity
    assert not snapshot.set_for(records[0].files).missing
    assert len(calls) == 120
    again = discover_dbc_sets(log, records, cancel_check=lambda: False)
    assert again.candidates[0].missing == (records[0].files[0],)


def test_exact_folder_rule_and_nearby_alias_share_the_candidate(tmp_path):
    base = tmp_path / "sample"
    base.mkdir()
    log = base / "capture.asc"
    dbc = base / "v1.dbc"
    dbc.touch()
    alias = base / "alias.DBC"
    alias.symlink_to(dbc)
    unreadable = str(base / "absent.dbc")
    records = (
        DbcSetRecord("recent", "recent", (unreadable, str(dbc))),
        DbcSetRecord("rule", "rule", (str(alias),), folder_rules=(str(base),),
                     rule_digests=((str(base), ("a" * 64,)),)),
    )
    snapshot = discover_dbc_sets(log, records, cancel_check=lambda: False)
    assert snapshot.rule is records[1]
    assert snapshot.current_rule_digests(snapshot.rule) == ("a" * 64,)
    assert snapshot.candidates[0].sources == {SOURCE_LIBRARY, SOURCE_NEARBY}
    assert snapshot.candidates[0].paths == (str(dbc.resolve()),)
    assert snapshot.candidates[1].missing == (unreadable,)
    assert snapshot.probe_sets(3) == (snapshot.candidates[0],)


def test_discovery_respects_depth_and_extends_only_a_selected_group(tmp_path, monkeypatch):
    folder = tmp_path / "a" / "b" / "c" / "d" / "e"
    folder.mkdir(parents=True)
    nearby = folder.parent.parent.parent / "nearby.DBC"
    outside = folder.parent.parent.parent.parent / "outside.dbc"
    nearby.touch()
    outside.touch()
    seen = []
    scan = os.scandir

    def counted(path):
        seen.append(path)
        return scan(path)

    monkeypatch.setattr(os, "scandir", counted)
    snapshot = discover_dbc_sets(folder / "capture.blf", (), cancel_check=lambda: False)
    assert len(seen) == len(set(seen)) == 4
    assert tuple(item.paths for item in snapshot.candidates) == ((str(nearby.resolve()),),)
    assert snapshot.set_for((outside,)) is None
    extended, selected = discover_dbc_selection(snapshot, (nearby, outside), cancel_check=lambda: False)
    assert extended.set_for(selected.paths) is selected
    assert snapshot.set_for((outside,)) is None
    assert len(seen) == 4


def test_cancelled_discovery_discards_partial_results(tmp_path):
    for index in range(6):
        (tmp_path / f"{index}.dbc").touch()
    cursor = count()
    assert discover_dbc_sets(
        tmp_path / "capture.blf", (), cancel_check=lambda: next(cursor) >= 3
    ) is None
