"""Multi-DBC compatibility and ambiguity protection (multi-DBC plan T1).

Plan: docs/analyzer/plans/2026-12-10-can-multi-dbc-compatibility-plan.md
Review: docs/analyzer/reviews/2026-12-10-can-import-correctness-review.md
(R1 standard / extended frames, R2 one id defined twice, R3 two messages
publishing one name). Everything here runs through the real scan / probe /
decode entry points of :class:`DataLoader`, in process.
"""
from __future__ import annotations

import os
import sys

import numpy as np
import pytest

pytest.importorskip("cantools")

from mf4_analyzer.io.dbc_set import (  # noqa: E402
    CONFLICTS_LISTED, DbcConflictError, DbcInputError, frame_key,
)
from mf4_analyzer.io.loader import DataLoader  # noqa: E402
from tests._helpers.blf_factory import can_message_obj, write_blf_objects  # noqa: E402

_HEAD = 'VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: ECU\n\n'


def _dbc(path, body, *, attribute_type="INT 0 100"):
    """A DBC that also declares ``GenSigStartValue`` with ``attribute_type``."""
    path.write_text(
        _HEAD + body
        + f'\nBA_DEF_ SG_  "GenSigStartValue" {attribute_type};\n'
        + 'BA_DEF_DEF_  "GenSigStartValue" 0;\n',
        encoding="ascii")
    return str(path)


def _blf(path, frames):
    """``frames``: ``(id, data, t_ns, channel, extended)``; channel is 1-based."""
    return str(write_blf_objects(path, [
        can_message_obj(aid, data, timestamp=t, channel=channel, extended=ext)
        for aid, data, t, channel, ext in frames]))


def _open(fp, dbc_paths):
    """Scan, probe and decode one log with ``dbc_paths``, like the GUI."""
    summary = DataLoader.scan_can_log(fp)
    probe = DataLoader.probe_can_summary(summary, dbc_paths)
    frame, channels, units = DataLoader.load_can_log(fp, dbc_paths,
                                                     fingerprint=summary.fingerprint)
    # Native (time, value) pairs, before the shared-axis ZOH.
    series = {name: tuple(np.asarray(a) for a in frame._series[name]) for name in channels[1:]}
    return probe, channels, units, series


def _values(fp, dbc_paths):
    _probe, channels, units, series = _open(fp, dbc_paths)
    return {name: (units[name], series[name][1].tolist()) for name in channels[1:]}


# ---------------------------------------------------------------------------
# The reported failure: two valid DBCs whose shared attribute types differ
# ---------------------------------------------------------------------------

def _complementary(tmp_path):
    vehicle = _dbc(tmp_path / "vehicle.dbc",
                   'BO_ 291 Eps: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n',
                   attribute_type="INT 0 100")
    bench = _dbc(tmp_path / "bench.dbc",
                 'BO_ 1024 Bench: 8 ECU\n SG_ Travel : 0|8@1+ (10,0) [0|0] "mm" ECU\n',
                 attribute_type="FLOAT 0 100")
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3, 0, 0, 0, 0, 0, 0, 0]), 0, 1, False),
        (0x400, bytes([7, 0, 0, 0, 0, 0, 0, 0]), 1_000_000, 1, False),
        (0x123, bytes([4, 0, 0, 0, 0, 0, 0, 0]), 2_000_000, 1, False),
    ])
    return log, vehicle, bench


def _cantools_version():
    import cantools

    parts = []
    for piece in str(getattr(cantools, "__version__", "0")).split(".")[:2]:
        digits = "".join(ch for ch in piece if ch.isdigit())
        parts.append(int(digits or 0))
    return tuple(parts + [0] * (2 - len(parts)))


# Upstream cantools 45.2.0 (PR #867) started merging file-level DBC attributes
# and refusing sets whose shared definitions differ. Older releases append the
# messages instead, so this pin of the upstream behaviour only holds there; the
# decode tests below must pass on both sides (requirements: cantools>=42,<46).
@pytest.mark.skipif(_cantools_version() < (45, 2),
                    reason="cantools < 45.2 merges these files without refusing")
def test_cantools_alone_refuses_these_files_together(tmp_path):
    import cantools

    _log, vehicle, bench = _complementary(tmp_path)
    database = cantools.database.Database()
    database.add_dbc_file(vehicle)
    with pytest.raises(cantools.errors.Error, match="GenSigStartValue"):
        database.add_dbc_file(bench)


def test_complementary_dbcs_with_incompatible_attributes_decode_in_either_order(tmp_path):
    log, vehicle, bench = _complementary(tmp_path)
    forward = _values(log, [vehicle, bench])
    assert forward == {"Torque": ("Nm", [3.0, 4.0]), "Travel": ("mm", [70.0])}
    assert _values(log, [bench, vehicle]) == forward
    alone = _values(log, [vehicle])
    assert alone["Torque"] == forward["Torque"]
    probe = DataLoader.probe_can_summary(DataLoader.scan_can_log(log), [vehicle, bench])
    assert probe.is_match and probe.matched_frame_count == 3


def test_scan_probes_each_set_and_keeps_the_summary_when_one_set_is_unreadable(tmp_path):
    log, vehicle, bench = _complementary(tmp_path)
    broken = tmp_path / "broken.dbc"
    broken.write_text("VERSION \"\"\nBO_ zz garbage\n", encoding="ascii")
    result = DataLoader.scan_can_log(log, probe_dbc_sets=[[str(broken)], [vehicle, bench]])
    assert result["summary"].total_frames == 3
    failed, good = result["probes"]
    assert failed["code"] == "dbc_input_error" and "broken.dbc" in failed["dbc_input_error"]
    assert good.is_match and good.matched_frame_count == 3


# ---------------------------------------------------------------------------
# R1: standard and extended frames of one id
# ---------------------------------------------------------------------------

_STD_EXT_DBC = ('BO_ 291 Std: 8 ECU\n SG_ S : 0|8@1+ (1,0) [0|0] "Nm" ECU\n\n'
                'BO_ 2147483939 Ext: 8 ECU\n SG_ X : 0|8@1+ (10,0) [0|0] "mm" ECU\n')


def test_standard_and_extended_frames_of_one_id_use_their_own_definitions(tmp_path):
    dbc = _dbc(tmp_path / "bus.dbc", _STD_EXT_DBC)
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3] + [0] * 7), 0, 1, False),
        (0x123, bytes([7] + [0] * 7), 1_000_000, 1, True),
    ])
    probe, channels, units, series = _open(log, [dbc])
    assert probe.matched_frame_count == 2 and probe.matched_frame_id_count == 2
    assert sorted(channels[1:]) == ["S", "X"]
    assert (units["S"], units["X"]) == ("Nm", "mm")
    assert series["S"][1][0] == 3.0 and series["X"][1][-1] == 70.0


def test_a_lone_low_id_extended_frame_matches_its_extended_definition(tmp_path):
    dbc = _dbc(tmp_path / "ext.dbc", 'BO_ 2147483939 Ext: 8 ECU\n SG_ X : 0|8@1+ (10,0) [0|0] "mm" ECU\n')
    log = _blf(tmp_path / "log.blf", [(0x123, bytes([7] + [0] * 7), 0, 1, True)])
    probe, channels, _units, series = _open(log, [dbc])
    assert probe.matched_frame_count == 1 and probe.is_match
    assert channels[1:] == ["X"] and series["X"][1].tolist() == [70.0]
    # A standard 0x123 frame is not the extended message.
    std = _blf(tmp_path / "std.blf", [(0x123, bytes([7] + [0] * 7), 0, 1, False)])
    assert DataLoader.probe_can_summary(DataLoader.scan_can_log(std), [dbc]).matched_frame_count == 0


@pytest.mark.parametrize("fallback", [False, True])
def test_asc_keeps_the_extended_marker(tmp_path, monkeypatch, fallback):
    if fallback:
        pytest.importorskip("can")
        from mf4_analyzer.io import asc_can_format

        monkeypatch.setattr(asc_can_format, "_read_asc_frames_fast",
                            lambda *a, **k: asc_can_format._FastScanResult(None, 0, None))
    dbc = _dbc(tmp_path / "bus.dbc", _STD_EXT_DBC)
    asc = tmp_path / "log.asc"
    asc.write_text(
        "date Mon Jan 01 12:00:00 PM 2024\nbase hex  timestamps absolute\n"
        "internal events logged\nBegin Triggerblock Mon Jan 01 12:00:00 PM 2024\n"
        "   0.001000 1  123             Rx   d 8 03 00 00 00 00 00 00 00\n"
        "   0.002000 1  123x            Rx   d 8 07 00 00 00 00 00 00 00\n"
        "End TriggerBlock\n", encoding="ascii")
    columns = DataLoader.read_can_log_columns(str(asc))
    assert columns.extended.tolist() == [False, True]
    _probe, channels, units, series = _open(str(asc), [dbc])
    assert sorted(channels[1:]) == ["S", "X"]
    assert series["X"][1][-1] == 70.0 and units["X"] == "mm"


def test_ids_above_eleven_bits_are_extended_even_without_the_flag():
    assert frame_key(0x18FF1234, False) == frame_key(0x18FF1234, True)
    assert frame_key(0x123, False) != frame_key(0x123, True)


# ---------------------------------------------------------------------------
# R2 / R3: one key or one output name with two meanings
# ---------------------------------------------------------------------------

def _torque_and_travel(tmp_path):
    torque = _dbc(tmp_path / "eps.dbc", 'BO_ 291 Eps: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n')
    travel = _dbc(tmp_path / "rig.dbc", 'BO_ 291 Rig: 8 ECU\n SG_ Travel : 0|8@1+ (10,0) [0|0] "mm" ECU\n')
    return torque, travel


@pytest.mark.parametrize("channels", [(1, 1), (1, 2)])
def test_an_id_defined_differently_by_two_dbcs_is_refused_in_either_order(tmp_path, channels):
    torque, travel = _torque_and_travel(tmp_path)
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3] + [0] * 7), 0, channels[0], False),
        (0x123, bytes([7] + [0] * 7), 1_000_000, channels[1], False),
    ])
    summary = DataLoader.scan_can_log(log)
    texts = set()
    for paths in ([torque, travel], [travel, torque]):
        with pytest.raises(DbcConflictError) as probe_error:
            DataLoader.probe_can_summary(summary, paths)
        with pytest.raises(DbcConflictError) as load_error:
            DataLoader.load_can_log(log, paths, fingerprint=summary.fingerprint)
        for caught in (probe_error, load_error):
            (conflict,) = caught.value.conflicts
            assert conflict.kind == "definition" and conflict.key == 0x123
            assert conflict.channels == tuple(sorted({c - 1 for c in channels}))
            text = str(caught.value)
            assert "eps.dbc" in text and "rig.dbc" in text and "0x123" in text
            texts.add(text.replace("rig.dbc（Rig）、eps.dbc（Eps）", "eps.dbc（Eps）、rig.dbc（Rig）"))
    assert len(texts) == 1


def test_a_duplicate_the_log_never_sends_does_not_block_the_rest(tmp_path):
    torque, travel = _torque_and_travel(tmp_path)
    extra = _dbc(tmp_path / "extra.dbc", 'BO_ 1024 Extra: 8 ECU\n SG_ E : 0|8@1+ (1,0) [0|0] "" ECU\n')
    log = _blf(tmp_path / "log.blf", [(0x400, bytes([5] + [0] * 7), 0, 1, False)])
    assert _values(log, [torque, travel, extra]) == {"E": ("", [5.0])}


def test_identical_definitions_in_two_files_are_one_interpretation(tmp_path):
    body = 'BO_ 291 Eps: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n'
    full = _dbc(tmp_path / "full.dbc", body + 'BO_ 1024 Other: 8 ECU\n SG_ O : 0|8@1+ (1,0) [0|0] "" ECU\n')
    subset = _dbc(tmp_path / "subset.dbc", body, attribute_type="FLOAT 0 100")
    log = _blf(tmp_path / "log.blf", [(0x123, bytes([3] + [0] * 7), 0, 1, False)])
    assert _values(log, [full, subset]) == _values(log, [subset, full]) == {"Torque": ("Nm", [3.0])}


def test_a_shared_id_on_two_buses_with_one_definition_still_decodes_with_the_warning(tmp_path):
    """Spec D4 behaviour is kept: one definition, two channels, one warning line."""
    torque, _travel = _torque_and_travel(tmp_path)
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3] + [0] * 7), 0, 1, False),
        (0x123, bytes([4] + [0] * 7), 1_000_000, 2, False),
    ])
    summary = DataLoader.scan_can_log(log)
    assert any("多个通道" in warning for warning in summary.warnings)
    assert _values(log, [torque]) == {"Torque": ("Nm", [3.0, 4.0])}


@pytest.mark.parametrize("multiplexed", [False, True])
def test_two_ids_publishing_one_name_are_refused(tmp_path, multiplexed):
    """Review R3: 3 Nm and 70 mm must not become one signal ``S``."""
    mux = (' SG_ Sel M : 8|8@1+ (1,0) [0|0] "" ECU\n', " m0") if multiplexed else ("", "")
    a = _dbc(tmp_path / "a.dbc", f'BO_ 291 Same: 8 ECU\n{mux[0]} SG_ S{mux[1]} : 0|8@1+ (1,0) [0|0] "Nm" ECU\n')
    b = _dbc(tmp_path / "b.dbc", f'BO_ 292 Same: 8 ECU\n{mux[0]} SG_ S{mux[1]} : 0|8@1+ (10,0) [0|0] "mm" ECU\n')
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3] + [0] * 7), 0, 1, False),
        (0x124, bytes([7] + [0] * 7), 1_000_000, 1, False),
    ])
    summary = DataLoader.scan_can_log(log)
    for paths in ([a, b], [b, a]):
        for call in (lambda: DataLoader.probe_can_summary(summary, paths),
                     lambda: DataLoader.load_can_log(log, paths)):
            with pytest.raises(DbcConflictError) as caught:
                call()
            assert {c.kind for c in caught.value.conflicts} == {"name"}
            assert "0x123" in str(caught.value) and "0x124" in str(caught.value)


def test_conflict_listing_is_bounded_and_counts_the_rest(tmp_path):
    count = CONFLICTS_LISTED + 5
    a = _dbc(tmp_path / "a.dbc", "".join(
        f'BO_ {0x100 + k} A{k}: 8 ECU\n SG_ a{k} : 0|8@1+ (1,0) [0|0] "" ECU\n' for k in range(count)))
    b = _dbc(tmp_path / "b.dbc", "".join(
        f'BO_ {0x100 + k} B{k}: 8 ECU\n SG_ b{k} : 0|8@1+ (2,0) [0|0] "" ECU\n' for k in range(count)))
    log = _blf(tmp_path / "log.blf", [
        (0x100 + k, bytes(8), k * 1_000_000, 1, False) for k in range(count)])
    with pytest.raises(DbcConflictError) as caught:
        DataLoader.probe_can_summary(DataLoader.scan_can_log(log), [a, b])
    assert len(caught.value.conflicts) == count
    text = str(caught.value)
    assert text.count("\n· ") == CONFLICTS_LISTED + 1
    assert f"另有 {count - CONFLICTS_LISTED} 处" in text and f"{count} 处" in text


# ---------------------------------------------------------------------------
# Unreadable DBC files name the file; other failures are not wrapped
# ---------------------------------------------------------------------------

def _broken(tmp_path):
    path = tmp_path / "broken.dbc"
    path.write_text('VERSION ""\nBO_ zz garbage\n', encoding="ascii")
    return str(path)


@pytest.mark.parametrize("kind", ["syntax", "missing", "directory", "permission"])
def test_unreadable_dbc_raises_an_input_error_that_names_it(tmp_path, kind):
    log, vehicle, _bench = _complementary(tmp_path)
    if kind == "syntax":
        path = _broken(tmp_path)
    elif kind == "missing":
        path = str(tmp_path / "gone.dbc")
    elif kind == "directory":
        path = str(tmp_path / "folder.dbc")
        os.mkdir(path)
    else:
        if sys.platform == "win32" or os.geteuid() == 0:
            pytest.skip("POSIX file permissions only")
        path = _dbc(tmp_path / "locked.dbc", "")
        os.chmod(path, 0)
    summary = DataLoader.scan_can_log(log)
    try:
        for call in (lambda: DataLoader.probe_can_summary(summary, [vehicle, path]),
                     lambda: DataLoader.load_can_log(log, [path, vehicle])):
            with pytest.raises(DbcInputError) as caught:
                call()
            assert not isinstance(caught.value, DbcConflictError)
            assert os.path.basename(path) in str(caught.value)
            assert caught.value.path == path
    finally:
        if kind == "permission":
            os.chmod(path, 0o600)


def test_missing_cantools_is_not_turned_into_a_dbc_error(tmp_path, monkeypatch):
    log, vehicle, _bench = _complementary(tmp_path)
    summary = DataLoader.scan_can_log(log)
    monkeypatch.setitem(sys.modules, "cantools", None)
    with pytest.raises(ImportError):
        DataLoader.probe_can_summary(summary, [vehicle])


# ---------------------------------------------------------------------------
# Probe names are the channel names the decode publishes (review plan
# 2026-12-11 T2; correctness review R4). Batch discovery lists the probe's
# names as its channels, so a bare ``Torque`` there must not stand for the
# ``A.Torque`` / ``B.Torque`` that the load actually produces.
# ---------------------------------------------------------------------------

def _probe_names_match_loaded_channels(fp, dbc_paths):
    probe, channels, _units, _series = _open(fp, dbc_paths)
    loaded = set(channels[1:])
    assert set(probe.signal_names) == loaded
    assert set(DataLoader.probe_blf_dbc(fp, dbc_paths).signal_names) == loaded
    return loaded


def test_probe_reports_qualified_names_when_one_dbc_has_two_torques(tmp_path):
    dbc = _dbc(tmp_path / "eps.dbc",
               'BO_ 291 A: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n\n'
               'BO_ 292 B: 8 ECU\n SG_ Torque : 0|8@1+ (10,0) [0|0] "Nm" ECU\n')
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3, 0, 0, 0, 0, 0, 0, 0]), 0, 1, False),
        (0x124, bytes([7, 0, 0, 0, 0, 0, 0, 0]), 1_000_000, 1, False),
    ])
    assert _probe_names_match_loaded_channels(log, [dbc]) == {"A.Torque", "B.Torque"}


def test_adding_a_dbc_that_reuses_a_signal_name_qualifies_it_in_the_probe_too(tmp_path):
    vehicle = _dbc(tmp_path / "vehicle.dbc",
                   'BO_ 291 Eps: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n')
    # The bench message never appears in the log, yet its Torque makes the
    # vehicle's Torque ambiguous by name, so both sides publish Eps.Torque.
    bench = _dbc(tmp_path / "bench.dbc",
                 'BO_ 1024 Bench: 8 ECU\n SG_ Torque : 0|8@1+ (1,0) [0|0] "Nm" ECU\n',
                 attribute_type="FLOAT 0 100")
    log = _blf(tmp_path / "log.blf", [
        (0x123, bytes([3, 0, 0, 0, 0, 0, 0, 0]), 0, 1, False),
    ])
    assert _probe_names_match_loaded_channels(log, [vehicle]) == {"Torque"}
    assert _probe_names_match_loaded_channels(log, [vehicle, bench]) == {"Eps.Torque"}


# ---------------------------------------------------------------------------
# Review plan 2026-12-11 T4: skip the messages a conflict is about
# ---------------------------------------------------------------------------

def _rival_dbc(path):
    """Redefines 0x123 differently from ``write_two_message_dbc``."""
    path.write_text('VERSION ""\n\nBU_: ECU\n\nBO_ 291 Rival: 8 ECU\n'
                    ' SG_ R : 0|8@1+ (10,0) [0|0] "mm" ECU\n', encoding="ascii")
    return path


def test_conflict_report_and_excluded_keys_decode_the_rest(tmp_path):
    from mf4_analyzer.io.dbc_set import DbcConflictError, dbc_probe_failure
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    good = write_two_message_dbc(tmp_path / "bus.dbc")
    rival = _rival_dbc(tmp_path / "rival.dbc")
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    summary = DataLoader.scan_can_log(str(blf))
    paths = [str(good), str(rival)]

    with pytest.raises(DbcConflictError) as raised:
        DataLoader.probe_can_summary(summary, paths)
    failure = dbc_probe_failure(raised.value)
    assert failure["code"] == "dbc_conflict" and failure["keys_complete"]
    assert failure["conflict_keys"] == [0x123] and failure["conflict_total"] == 1
    assert "0x123" in failure["conflicts"][0]

    probe = DataLoader.probe_can_summary(summary, paths, excluded_keys=[0x123])
    assert probe.is_match and set(probe.signal_names) == {"Speed"}
    _data, channels, _units = DataLoader.load_can_log(
        str(blf), paths, fingerprint=summary.fingerprint, excluded_keys=[0x123])
    assert "Speed" in channels and "EngineSpeed" not in channels and "R" not in channels


# ---------------------------------------------------------------------------
# 2026-12-12: compatible duplicates ("_Filled" copies) are not conflicts
# ---------------------------------------------------------------------------

_ENGINE = ('VERSION ""\n\nBU_: ECU\n\nBO_ 291 {name}: 8 ECU\n'
           ' SG_ EngineSpeed : 0|16@1+ (0.25,0) [0|0] "rpm" ECU\n'
           ' SG_ Throttle : 16|8@1+ ({throttle},0) [0|0] "%" ECU\n{extra}')


def _engine_variant(path, *, name="EngineData", throttle="0.4", extra="", drop_throttle=False):
    text = _ENGINE.format(name=name, throttle=throttle, extra=extra)
    if drop_throttle:
        text = "\n".join(line for line in text.splitlines() if "Throttle" not in line) + "\n"
    path.write_text(text, encoding="ascii")
    return path


_RESERVE = ' SG_ EngineData_Reserve0 : 24|8@1+ (1,0) [0|0] "" ECU\n'


def test_a_filled_copy_is_merged_and_says_so(tmp_path):
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    plain = write_two_message_dbc(tmp_path / "bus.dbc")
    filled = _engine_variant(tmp_path / "bus_Filled.dbc", extra=_RESERVE)
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    summary = DataLoader.scan_can_log(str(blf))
    paths = [str(plain), str(filled)]

    probe = DataLoader.probe_can_summary(summary, paths)
    assert probe.is_match and len(probe.merged_definitions) == 1
    line = probe.merged_definitions[0]
    assert "0x123（EngineData）" in line and "bus_Filled.dbc 解码" in line and "多 1 个信号" in line
    # The frame probe and the summary probe still agree field for field.
    assert DataLoader.probe_blf_dbc(str(blf), paths) == probe

    merged, channels, _units = DataLoader.load_can_log(
        str(blf), paths, fingerprint=summary.fingerprint)
    alone, _channels, _units = DataLoader.load_can_log(
        str(blf), [str(plain)], fingerprint=summary.fingerprint)
    assert {"EngineSpeed", "Throttle", "Speed", "EngineData_Reserve0"} <= set(channels)
    for name in ("EngineSpeed", "Throttle", "Speed"):
        assert merged[name].tolist() == alone[name].tolist()


@pytest.mark.parametrize("variant", [
    {"throttle": "0.5"},                                  # a shared signal differs
    {"name": "EngineFrame", "extra": _RESERVE},           # another message name
    {"drop_throttle": True, "extra": _RESERVE},           # neither holds every signal
])
def test_duplicates_that_do_not_agree_stay_conflicts(tmp_path, variant):
    from mf4_analyzer.io.dbc_set import DbcConflictError
    from mf4_analyzer.io.loader import DataLoader
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    plain = write_two_message_dbc(tmp_path / "bus.dbc")
    other = _engine_variant(tmp_path / "other.dbc", **variant)
    blf = write_sample_blf(tmp_path / "log.blf", n=5)
    summary = DataLoader.scan_can_log(str(blf))
    with pytest.raises(DbcConflictError) as raised:
        DataLoader.probe_can_summary(summary, [str(plain), str(other)])
    assert [conflict.key for conflict in raised.value.conflicts] == [0x123]
