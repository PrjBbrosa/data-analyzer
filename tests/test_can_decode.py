"""Vectorised CAN decode matches the cantools path bit for bit (spec 2026-12-10 A6).

The oracle is ``blf_format._decode_blf_with_dbc`` (cantools per-frame decode
with ``decode_choices=False, allow_truncated=True``) followed by the shared
``_assemble_blf_channels``. Both sides are compared after assembly: column
order, units, the shared ``Time`` axis and every signal's time and value
arrays, as float64 bit patterns.
"""
from __future__ import annotations

import random

import numpy as np
import pytest

pytest.importorskip("cantools")

# One DBC that exercises every decode rule the vectorised path must copy.
#   0x100 Intel     little-endian unsigned/signed, int and float scaling
#   0x101 Moto      big-endian, signed, odd bit positions
#   0x102 Floats    IEEE float32 / float64 (CAN FD length 16)
#   0x103 Mux       simple multiplexing; Sel=2 is undefined -> frame dropped
#   0x104 ExtMux    extended multiplexing (SG_MUL_VAL_)
#   0x105 Wide      a 60-bit signal -> whole message falls back to cantools
#   0x106 Dup       reuses Intel's U16 name and has a "Time" signal
#   0x107 Choice    value table; numbers only (decode_choices=False)
#   0x108 Long      64-byte FD message; short frames lose the far signals
#   0x109 Empty     no signals at all
#   0x10A ScaledMux multiplexer with a non-integer scale -> fallback
#   0x10B Huge      scale/offset that overflow int64 maths -> exact anyway
_DBC = r'''VERSION ""

NS_ :

BS_:

BU_: ECU

BO_ 256 Intel: 8 ECU
 SG_ U16 : 0|16@1+ (0.25,0) [0|0] "rpm" ECU
 SG_ S12 : 16|12@1- (1,-5) [0|0] "Nm" ECU
 SG_ U3 : 28|3@1+ (1,0) [0|0] "" ECU
 SG_ S1 : 31|1@1- (1,0) [0|0] "" ECU
 SG_ U32 : 32|32@1+ (0.001,-100) [0|0] "V" ECU

BO_ 257 Moto: 8 ECU
 SG_ M16 : 7|16@0+ (0.1,0) [0|0] "deg" ECU
 SG_ MS9 : 21|9@0- (2,1) [0|0] "" ECU
 SG_ M1 : 39|1@0+ (1,0) [0|0] "" ECU
 SG_ M24 : 38|24@0- (0.5,0.25) [0|0] "A" ECU
 SG_ M52 : 62|7@0+ (3,7) [0|0] "" ECU

BO_ 258 Floats: 16 ECU
 SG_ F32 : 0|32@1- (1,0) [0|0] "" ECU
 SG_ F64 : 64|64@1- (2,1) [0|0] "" ECU
 SG_ After : 32|8@1+ (1,0) [0|0] "" ECU

BO_ 259 Mux: 8 ECU
 SG_ Sel M : 0|8@1+ (1,0) [0|0] "" ECU
 SG_ A m0 : 8|16@1+ (0.5,0) [0|0] "" ECU
 SG_ B m1 : 8|16@1- (1,0) [0|0] "" ECU
 SG_ C : 24|8@1+ (1,0) [0|0] "" ECU
 SG_ D m1 : 40|8@1+ (1,0) [0|0] "" ECU

BO_ 260 ExtMux: 8 ECU
 SG_ Sel M : 0|4@1+ (1,0) [0|0] "" ECU
 SG_ Sub m1M : 4|4@1+ (1,0) [0|0] "" ECU
 SG_ X m2 : 8|8@1+ (1,0) [0|0] "" ECU
 SG_ Y m0 : 16|8@1+ (1,0) [0|0] "" ECU
 SG_ Z m3 : 24|8@1- (1,0) [0|0] "" ECU

BO_ 261 Wide: 8 ECU
 SG_ W60 : 0|60@1+ (1,0) [0|0] "" ECU
 SG_ Tail : 60|4@1+ (1,0) [0|0] "" ECU

BO_ 262 Dup: 8 ECU
 SG_ U16 : 0|16@1+ (1,0) [0|0] "x" ECU
 SG_ Time : 16|8@1+ (1,0) [0|0] "s" ECU

BO_ 263 Choice: 8 ECU
 SG_ Gear : 0|4@1+ (1,0) [0|0] "" ECU

BO_ 264 Long: 64 ECU
 SG_ Near : 0|8@1+ (1,0) [0|0] "" ECU
 SG_ Mid : 96|16@1+ (1,0) [0|0] "" ECU
 SG_ Far : 496|16@1+ (1,0) [0|0] "" ECU
 SG_ FarMoto : 487|8@0+ (1,0) [0|0] "" ECU

BO_ 265 Empty: 8 ECU

BO_ 266 ScaledMux: 8 ECU
 SG_ Q M : 0|8@1+ (0.5,0) [0|0] "" ECU
 SG_ Q0 m0 : 8|8@1+ (1,0) [0|0] "" ECU
 SG_ Q1 m1 : 8|8@1+ (1,0) [0|0] "" ECU

BO_ 267 Huge: 8 ECU
 SG_ H : 0|48@1+ (1000000,123456789012) [0|0] "" ECU

VAL_ 263 Gear 0 "P" 1 "R" 2 "N" 3 "D" ;
SIG_VALTYPE_ 258 F32 : 1;
SIG_VALTYPE_ 258 F64 : 2;
SG_MUL_VAL_ 260 Sub Sel 1-1;
SG_MUL_VAL_ 260 Y Sub 0-0;
SG_MUL_VAL_ 260 X Sel 2-2;
SG_MUL_VAL_ 260 Z Sub 3-3;
'''

_IDS = (0x100, 0x101, 0x102, 0x103, 0x104, 0x105, 0x106, 0x107, 0x108, 0x109,
        0x10A, 0x10B, 0x7FF)


def _dbc(tmp_path, text=_DBC):
    path = tmp_path / "rules.dbc"
    path.write_text(text, encoding="ascii")
    return path


def _float_payload(rng):
    import struct
    special = rng.choice([0.0, -0.0, 1.5, -2.25, float("inf"), float("-inf"),
                          float("nan"), 3.4e38, 1e-40, rng.uniform(-1e6, 1e6)])
    special64 = rng.choice([0.0, 1e308, -1e-310, float("nan"), rng.uniform(-1e9, 1e9)])
    return struct.pack("<f", special) + bytes([rng.randrange(256)]) + bytes(3) + struct.pack("<d", special64)


def _frames(seed=7, count=3000, *, truncate_every=0, excess_every=0, ids=_IDS):
    """Random traffic over every id; lengths vary when asked to."""
    rng = random.Random(seed)
    frames = []
    t = 100.0
    for k in range(count):
        aid = ids[k % len(ids)] if k < len(ids) * 2 else rng.choice(ids)
        length = 64 if aid == 0x108 else (16 if aid == 0x102 else 8)
        if aid == 0x102 and rng.random() < .5:
            data = _float_payload(rng)
        else:
            data = bytes(rng.randrange(256) for _ in range(length))
        if aid in (0x103, 0x104, 0x10A):
            data = bytes([rng.choice([0, 1, 2, 0x10, 0x11, 0x12, 0x13, 0x20, 0x31])]) + data[1:]
        if truncate_every and k % truncate_every == 3:
            data = data[: rng.randrange(0, len(data))]
        elif excess_every and k % excess_every == 5:
            data = data + bytes(rng.randrange(256) for _ in range(rng.randrange(1, 9)))
        t += rng.choice([0.001, 0.0005, 0.002, 0.0])
        frames.append((t, aid, data))
    return frames


def _columns(frames):
    from mf4_analyzer.io.can_columns import CanFrameColumns

    return CanFrameColumns.from_frames(frames)


def _bits(a):
    return np.ascontiguousarray(np.asarray(a, dtype=np.float64)).view(np.uint64)


def _same_floats(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    if a.shape != b.shape:
        return False
    same = _bits(a) == _bits(b)
    return bool(np.all(same | (np.isnan(a) & np.isnan(b))))


def _assert_same_result(new, old):
    new_frame, new_cols, new_units = new
    old_frame, old_cols, old_units = old
    assert new_cols == old_cols
    assert new_units == old_units
    assert _same_floats(new_frame._ref_t, old_frame._ref_t)
    for name in old_cols[1:]:
        nt, nv = new_frame._series[name]
        ot, ov = old_frame._series[name]
        assert _same_floats(nt, ot), name
        assert _same_floats(nv, ov), name
        assert _same_floats(new_frame.get_column(name), old_frame.get_column(name)), name


def _both(frames, dbc):
    from mf4_analyzer.io.blf_format import _decode_blf_columns, _decode_blf_with_dbc

    t0 = min(f[0] for f in frames)
    old = _decode_blf_with_dbc(frames, [str(dbc)], t0)
    new = _decode_blf_columns(_columns(frames), [str(dbc)], t0)
    return new, old


def test_full_length_traffic_matches_cantools(tmp_path):
    new, old = _both(_frames(), _dbc(tmp_path))
    _assert_same_result(new, old)
    cols = new[1]
    # Every rule above is actually exercised.
    for name in ("Intel.U16", "Dup.U16", "Dup.Time", "S12", "M24", "F32", "F64", "A", "B", "D",
                 "X", "Y", "Z", "Sub", "W60", "Gear", "Far", "FarMoto", "Q0", "H"):
        assert name in cols, name


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_excess_bytes_are_trimmed_like_cantools(tmp_path, seed):
    new, old = _both(_frames(seed=seed, excess_every=4), _dbc(tmp_path))
    _assert_same_result(new, old)


def test_truncated_only_messages_match_cantools(tmp_path):
    """Every frame of a message is short: only fully present signals decode."""
    frames = []
    for k in range(200):
        frames.append((k * .01, 0x108, bytes(range(13 + k % 3))))
        frames.append((k * .01 + .001, 0x101, bytes([k % 256, 1, 2, 3, 4])[: 2 + k % 3]))
        frames.append((k * .01 + .002, 0x103, bytes([k % 2, 5, 6])))
        frames.append((k * .01 + .003, 0x100, b""))
    new, old = _both(frames, _dbc(tmp_path))
    _assert_same_result(new, old)
    assert "Far" not in new[1] and "Mid" in new[1]


def test_mixed_truncation_keeps_every_sample_on_its_own_time(tmp_path):
    """Full and short frames of one plain message.

    The cantools path shares one time list across a message only for full
    frames and appends short-frame times to a per-signal list, then keeps the
    per-signal list when the counts differ, so a signal seen in both kinds of
    frame ends up with fewer times than values. The vectorised path keeps one
    time per value; every value still matches.
    """
    from mf4_analyzer.io.blf_format import _decode_blf_columns, _decode_blf_with_dbc

    frames = []
    for k in range(60):
        full = k % 3 != 0
        frames.append((k * .01, 0x100, bytes([k, 0, 3, 4, 5, 6, 7, 8]) if full else bytes([k, 0])))
    dbc = _dbc(tmp_path)
    old = _decode_blf_with_dbc(frames, [str(dbc)], 0.0)
    new = _decode_blf_columns(_columns(frames), [str(dbc)], 0.0)
    assert new[1] == old[1]
    t_new, v_new = new[0]._series["Intel.U16"]
    t_old, v_old = old[0]._series["Intel.U16"]
    assert t_new.size == v_new.size == 60
    assert t_old.size != v_old.size  # the legacy defect this documents
    assert _same_floats(v_new, v_old)
    assert _same_floats(t_new, [f[0] for f in frames])
    for name in ("S12", "U3", "S1", "U32"):
        t, v = new[0]._series[name]
        assert t.size == v.size == 40
        assert _same_floats(old[0]._series[name][1], v)


@pytest.mark.parametrize("seed", [11, 12])
def test_random_truncation_matches_cantools_where_cantools_is_consistent(tmp_path, seed):
    frames = _frames(seed=seed, truncate_every=5,
                     ids=(0x101, 0x102, 0x103, 0x104, 0x108, 0x109, 0x7FF))
    dbc = _dbc(tmp_path)
    # Multiplexed and per-frame-partial messages never share a time list,
    # so the legacy path is consistent here and must match exactly.
    new, old = _both(frames, dbc)
    for name in old[1][1:]:
        ot, ov = old[0]._series[name]
        if ot.size != ov.size:
            continue
        nt, nv = new[0]._series[name]
        assert _same_floats(nt, ot) and _same_floats(nv, ov), name
    assert new[1] == old[1] and new[2] == old[2]


def test_undefined_multiplexer_value_drops_the_whole_frame(tmp_path):
    frames = [(k * .01, 0x103, bytes([2, 1, 2, 3, 4, 5, 6, 7])) for k in range(5)]
    frames += [(1 + k * .01, 0x103, bytes([1, 1, 2, 3, 4, 5, 6, 7])) for k in range(5)]
    new, old = _both(frames, _dbc(tmp_path))
    _assert_same_result(new, old)
    assert new[0]._series["C"][1].size == 5


def test_messages_outside_the_dbc_only_raise_when_nothing_decodes(tmp_path):
    from mf4_analyzer.io.blf_format import _decode_blf_columns

    frames = [(k * .01, 0x7FF, bytes(8)) for k in range(10)]
    with pytest.raises(ValueError, match="不匹配"):
        _decode_blf_columns(_columns(frames), [str(_dbc(tmp_path))], 0.0)


def test_fallback_messages_are_reported(tmp_path):
    from mf4_analyzer.io.can_decode import decode_can_columns
    from mf4_analyzer.io.blf_format import _load_dbc_database

    frames = [(k * .01, aid, bytes(range(8))) for k in range(10) for aid in (0x105, 0x10A, 0x100)]
    db = _load_dbc_database([str(_dbc(tmp_path))])
    result = decode_can_columns(_columns(frames), db)
    fallback = dict(result.fallback_messages)
    assert set(fallback) == {"Wide", "ScaledMux"}
    assert all(reason for reason in fallback.values())


def test_progress_is_monotonic_and_completes_once(tmp_path):
    from mf4_analyzer.io.blf_format import _decode_blf_columns

    seen = []
    frames = _frames(count=2000)
    _decode_blf_columns(_columns(frames), [str(_dbc(tmp_path))], 0.0,
                        progress_callback=lambda cur, total: seen.append((cur, total)))
    values = [cur for cur, _ in seen]
    assert values == sorted(values)
    assert values.count(seen[-1][1]) == 1 and values[-1] == seen[-1][1]


def test_multiple_dbcs_refuse_a_key_defined_twice_and_merge_disjoint_ones(tmp_path):
    """A second, different definition of a sent key is a conflict whatever the order;
    messages only one file defines decode as with that file alone (multi-DBC plan T1)."""
    from mf4_analyzer.io.blf_format import _decode_blf_columns, _decode_blf_with_dbc
    from mf4_analyzer.io.dbc_set import DbcConflictError

    extra = tmp_path / "extra.dbc"
    extra.write_text(
        'VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: ECU\n\n'
        'BO_ 2047 Late: 8 ECU\n SG_ L : 0|16@1+ (2,0) [0|0] "" ECU\n\n'
        'BO_ 256 Intel: 8 ECU\n SG_ Other : 8|8@1+ (1,0) [0|0] "" ECU\n',
        encoding="ascii")
    frames = _frames(count=800)
    t0 = min(f[0] for f in frames)
    for paths in ([str(_dbc(tmp_path)), str(extra)], [str(extra), str(_dbc(tmp_path))]):
        for decode in (lambda: _decode_blf_columns(_columns(frames), paths, t0),
                       lambda: _decode_blf_with_dbc(frames, paths, t0)):
            with pytest.raises(DbcConflictError) as caught:
                decode()
            (conflict,) = caught.value.conflicts
            assert conflict.kind == "definition" and conflict.key == 0x100
    # Without frames of 0x100 the duplicate is never read: both files decode.
    kept = [f for f in frames if f[1] != 0x100] + [(t0 + 1.0, 0x7FF, bytes(8))]
    paths = [str(_dbc(tmp_path)), str(extra)]
    new = _decode_blf_columns(_columns(kept), paths, t0)
    _assert_same_result(new, _decode_blf_with_dbc(kept, paths, t0))
    assert "L" in new[1]
    swapped = _decode_blf_columns(_columns(kept), paths[::-1], t0)
    assert sorted(swapped[1]) == sorted(new[1])


def test_raw_mode_matches_the_byte_channels(tmp_path):
    from mf4_analyzer.io.blf_format import _raw_blf_channels, _raw_blf_columns

    frames = _frames(seed=5, truncate_every=4, count=1500)
    t0 = min(f[0] for f in frames)
    _assert_same_result(_raw_blf_columns(_columns(frames), t0), _raw_blf_channels(frames, t0))


def test_unsorted_timestamps_match(tmp_path):
    frames = _frames(count=600)
    rng = random.Random(3)
    frames = [(t + rng.uniform(-.01, .01), aid, data) for t, aid, data in frames]
    new, old = _both(frames, _dbc(tmp_path))
    _assert_same_result(new, old)


_HEADER = 'VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: ECU\n\n'


def _dbc_set(path):
    """One DBC file as the ``DbcSet`` ``decode_can_columns`` takes (strict off, as cantools.load_file)."""
    import cantools
    from mf4_analyzer.io.dbc_set import DbcSet

    return DbcSet.build([path], [cantools.database.load_file(path, strict=False)])


@pytest.mark.parametrize("count", [1, 2, 200])
def test_message_longer_than_the_padding_matches_cantools(tmp_path, count):
    """A DBC length beyond ``max(64, widest frame) + 8`` used to crash the gather.

    Few frames gave ``ValueError: strides is incompatible...``, many gave
    ``IndexError``; cantools pads with 0xFF and decodes what is inside.
    """
    dbc = tmp_path / "long.dbc"
    dbc.write_text(_HEADER + 'BO_ 256 Long128: 128 ECU\n'
                   ' SG_ S : 0|8@1+ (1,0) [0|0] "" ECU\n'
                   ' SG_ Far : 1000|16@1+ (1,0) [0|0] "" ECU\n', encoding="ascii")
    frames = [(k * .01, 0x100, bytes([(7 + k) % 256, 1, 2, 3, 4, 5, 6, 7])) for k in range(count)]
    new, old = _both(frames, dbc)
    _assert_same_result(new, old)
    assert new[1] == ["Time", "S"]


def _collision_dbcs(tmp_path):
    """Two DBCs that both define messages named ``Intel`` and ``Mux`` under other ids."""
    other = tmp_path / "other.dbc"
    other.write_text(
        _HEADER
        + 'BO_ 512 Intel: 8 ECU\n SG_ U16 : 0|16@1+ (2,0) [0|0] "km" ECU\n'
        ' SG_ Extra : 16|8@1+ (1,0) [0|0] "" ECU\n\n'
        'BO_ 515 Mux: 8 ECU\n SG_ Sel M : 0|8@1+ (1,0) [0|0] "" ECU\n'
        ' SG_ A m0 : 8|16@1+ (1,0) [0|0] "" ECU\n SG_ E m1 : 16|8@1+ (1,0) [0|0] "" ECU\n',
        encoding="ascii")
    return [str(_dbc(tmp_path)), str(other)]


class _CountingDecode:
    """Counts per-frame cantools decodes (``blf_format._decode_can_payload``)."""

    def __init__(self, monkeypatch):
        from mf4_analyzer.io import blf_format

        self.calls = 0
        self._real = blf_format._decode_can_payload
        monkeypatch.setattr(blf_format, "_decode_can_payload", self)

    def __call__(self, msg, payload):
        self.calls += 1
        return self._real(msg, payload)


def test_duplicate_message_names_are_refused_before_any_decode(tmp_path, monkeypatch):
    """Two messages publishing one name are a conflict, not a merged column (review R3)."""
    from mf4_analyzer.io.blf_format import _decode_blf_columns, _decode_blf_with_dbc
    from mf4_analyzer.io.dbc_set import DbcConflictError

    frames = _frames(count=3000, ids=_IDS + (0x200, 0x203))
    paths = _collision_dbcs(tmp_path)
    t0 = min(f[0] for f in frames)
    counter = _CountingDecode(monkeypatch)
    for decode in (lambda: _decode_blf_columns(_columns(frames), paths, t0),
                   lambda: _decode_blf_with_dbc(frames, paths, t0)):
        with pytest.raises(DbcConflictError) as caught:
            decode()
        kinds = {conflict.kind for conflict in caught.value.conflicts}
        assert kinds == {"name"}
        text = str(caught.value)
        assert "0x100" in text and "0x200" in text and "other.dbc" in text
    assert counter.calls == 0


def _simple_collision_dbcs(tmp_path):
    """``M`` at 0x100 in one DBC and at 0x200 in the other, one signal each."""
    paths = []
    for name, aid in (("a", 256), ("b", 512)):
        path = tmp_path / f"{name}.dbc"
        path.write_text(_HEADER + f'BO_ {aid} M: 8 ECU\n SG_ S : 0|8@1+ (1,0) [0|0] "" ECU\n',
                        encoding="ascii")
        paths.append(str(path))
    return paths


def test_same_name_messages_decode_when_the_log_sends_only_one_of_them(tmp_path):
    """A name shared by a message the log never sends is not a conflict."""
    from mf4_analyzer.io.blf_format import _decode_blf_columns

    paths = _simple_collision_dbcs(tmp_path)
    frames = [(k * .001, 0x100, bytes([k % 256, 1, 2, 3, 4, 5, 6, 7])) for k in range(50)]
    _frame, channels, _units = _decode_blf_columns(_columns(frames), paths, 0.0)
    assert channels == ["Time", "S"]


def test_cancel_during_the_cantools_message_fallback(tmp_path, monkeypatch):
    from mf4_analyzer.io.blf_format import _decode_blf_columns
    from mf4_analyzer.io.can_columns import CanReadCancelled

    frames = [(k * .001, 0x105, bytes([k % 256, 1, 2, 3, 4, 5, 6, 7])) for k in range(20000)]
    counter = _CountingDecode(monkeypatch)
    with pytest.raises(CanReadCancelled):
        _decode_blf_columns(_columns(frames), [str(_dbc(tmp_path))], 0.0,
                            cancel_check=lambda: counter.calls >= 5000)
    assert 5000 <= counter.calls <= 5000 + 4096


def test_legacy_decode_honours_cancel_check(tmp_path, monkeypatch):
    from mf4_analyzer.io.blf_format import _decode_blf_with_dbc
    from mf4_analyzer.io.can_columns import CanReadCancelled

    frames = [(k * .001, 0x100, bytes([k % 256, 1, 2, 3, 4, 5, 6, 7])) for k in range(20000)]
    counter = _CountingDecode(monkeypatch)
    with pytest.raises(CanReadCancelled):
        _decode_blf_with_dbc(frames, _simple_collision_dbcs(tmp_path), 0.0,
                             cancel_check=lambda: counter.calls >= 5000)
    assert 5000 <= counter.calls <= 5000 + 4096


def test_decode_admits_its_output_before_materializing_it(tmp_path):
    """A log whose decoded signals exceed the budget is refused with a reason."""
    from mf4_analyzer.io import blf_format
    from mf4_analyzer.io.can_columns import CanFrameColumns
    from mf4_analyzer.io.import_limits import ImportLimits, ImportResourceError, budget_context

    dbc = _dbc(tmp_path)

    frames = [(k * 0.001, 0x100, bytes([k % 256, 1, 2, 3, 4, 5, 6, 7])) for k in range(4000)]
    columns = CanFrameColumns.from_frames(frames)
    for decode in (
        lambda: blf_format._decode_blf_columns(columns, [str(dbc)], 0.0),
        lambda: blf_format._raw_blf_columns(columns, 0.0),
    ):
        limits = ImportLimits(max_memory_bytes=64 * 1024, max_output_bytes=32 * 1024)
        with budget_context(limits), pytest.raises(ImportResourceError) as caught:
            decode()
        assert "CAN" in str(caught.value)


def _wide_message_dbc(tmp_path, signals):
    lines = ['VERSION ""', "", "NS_ :", "", "BS_:", "", "BU_: ECU", "", "BO_ 256 Wide: 8 ECU"]
    width = 64 // signals
    for k in range(signals):
        lines.append(f' SG_ S{k} : {k * width}|{width}@1+ (0.5,{k}) [0|0] "" ECU')
    path = tmp_path / "wide.dbc"
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def test_decode_peak_stays_near_the_output_not_signals_times_frames(tmp_path):
    """One id, many frames, many signals: temporaries must not pile up per signal.

    The output is one float64 per signal per frame plus one shared time
    array. Caching every signal's full-length raw and scaled arrays (and a
    private row index per signal) until the message was done held several
    times that; signals are now produced one by one.
    """
    import tracemalloc

    import cantools

    from mf4_analyzer.io.can_columns import CanFrameColumns
    from mf4_analyzer.io.can_decode import decode_can_columns

    frames, signals = 100_000, 16
    rng = np.random.default_rng(3)
    columns = CanFrameColumns(
        times=np.arange(frames, dtype=np.float64) * 0.001,
        channels=np.zeros(frames, np.int16),
        ids=np.full(frames, 0x100, np.uint32),
        extended=np.zeros(frames, bool),
        lengths=np.full(frames, 8, np.uint16),
        payload=rng.integers(0, 256, frames * 8, dtype=np.uint8),
        offsets=np.arange(frames + 1, dtype=np.int64) * 8,
    )
    db = _dbc_set(str(_wide_message_dbc(tmp_path, signals)))
    output_bytes = frames * 8 * (signals + 1)

    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        result = decode_can_columns(columns, db)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert len(result.series) == signals
    first_t = result.series["S0"][0]
    assert all(t is first_t for t, _v in result.series.values())  # one shared time array
    raw = columns.payload.reshape(-1, 8).view("<u8").reshape(-1)
    for k in range(signals):
        expected = ((raw >> np.uint64(4 * k)) & np.uint64(0xF)).astype(np.float64) * 0.5 + k
        assert np.array_equal(result.series[f"S{k}"][1], expected)
    # Order of magnitude: the old caches held ~5x the output.
    assert peak < 2 * output_bytes, (peak, output_bytes)


def _decoded_signal_charge(columns, db):
    from mf4_analyzer.io.can_decode import decode_can_columns
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    limits = ImportLimits(max_memory_bytes=1 << 40, max_output_bytes=1 << 39)
    with budget_context(limits) as budget:
        result = decode_can_columns(columns, db)
    charged = sum(amount for label, amount, _unit in budget._components
                  if label == "CAN decoded signals")
    return result, charged


def test_decode_charges_one_shared_time_array_per_message_not_one_per_signal(tmp_path):
    """Follow-up T5 (1): signals of one message share one time array.

    The ledger charged 16 B per decoded value (a value plus a private time),
    so a 16-signal message cost 16 x 16 B per frame while the output holds
    16 values and one time array. The 4-bit values are stored as one raw
    byte each (memory spec 2026-12-29 D2): 16 x 1 + 8 B per frame.
    """
    import cantools

    frames, signals = 5_000, 16
    rng = np.random.default_rng(5)
    columns = _wide_columns(frames, rng)
    db = _dbc_set(str(_wide_message_dbc(tmp_path, signals)))

    result, charged = _decoded_signal_charge(columns, db)

    assert len(result.series) == signals
    assert charged == (signals * 1 + 8) * frames


def test_decode_charges_each_distinct_time_array_of_a_multiplexed_message(tmp_path):
    """Branches of a multiplexer keep their own rows, hence their own time arrays."""
    import cantools

    frames = [(k * 0.001, 0x103, bytes([k % 2, 1, 2, 3, 4, 5, 6, 7])) for k in range(1000)]
    db = _dbc_set(str(_dbc(tmp_path)))

    result, charged = _decoded_signal_charge(_columns(frames), db)

    # Sel and C decode in every frame (one shared time array); A in the
    # Sel=0 half; B and D in the Sel=1 half (one shared time array).
    values = sum(v.size for _t, v in result.series.values())
    distinct_times = {id(t): t.size for t, _v in result.series.values()}
    assert values == 1000 + 1000 + 500 + 500 + 500
    assert sorted(distinct_times.values()) == [500, 500, 1000]
    assert charged == 8 * values + 8 * (1000 + 500 + 500)


def test_cantools_fallback_charges_shared_rows_once(tmp_path):
    """The per-frame fallback builds one row array per signal; equal rows share a time."""
    import cantools

    frames = [(k * 0.001, 0x105, bytes([k % 256, 1, 2, 3, 4, 5, 6, 7])) for k in range(800)]
    db = _dbc_set(str(_dbc(tmp_path)))

    result, charged = _decoded_signal_charge(_columns(frames), db)

    assert result.fallback_messages
    assert len(result.series) == 2  # W60 and Tail
    assert charged == (2 + 1) * 8 * 800


def _wide_columns(frames, rng):
    from mf4_analyzer.io.can_columns import CanFrameColumns

    return CanFrameColumns(
        times=np.arange(frames, dtype=np.float64) * 0.001,
        channels=np.zeros(frames, np.int16),
        ids=np.full(frames, 0x100, np.uint32),
        extended=np.zeros(frames, bool),
        lengths=np.full(frames, 8, np.uint16),
        payload=rng.integers(0, 256, frames * 8, dtype=np.uint8),
        offsets=np.arange(frames + 1, dtype=np.int64) * 8,
    )


def _scaled_events(monkeypatch, events):
    from mf4_analyzer.io import can_decode

    original = can_decode._MessageFrames.scaled

    def scaled(self, plan):
        events.append("scaled")
        return original(self, plan)

    monkeypatch.setattr(can_decode._MessageFrames, "scaled", scaled)


def test_vectorised_decode_polls_cancel_between_the_signals_of_one_message(tmp_path, monkeypatch):
    """A9: one id of a 200 MiB log holds ~2 M frames and takes ~1 s to decode.

    Polling only between ids left the child deaf to a cancel for that long,
    past the 0.5 s target and up to the 2 s grace, after which it was killed.
    """
    from mf4_analyzer.io.can_decode import decode_can_columns

    signals = 16
    events = []
    _scaled_events(monkeypatch, events)
    db = _dbc_set(str(_wide_message_dbc(tmp_path, signals)))

    def check():
        events.append("check")
        return False

    result = decode_can_columns(_wide_columns(2000, np.random.default_rng(5)), db,
                                cancel_check=check)

    assert len(result.series) == signals
    assert events.count("scaled") == signals
    assert all(not (a == b == "scaled") for a, b in zip(events, events[1:])), events


def test_cancel_inside_one_message_stops_before_its_next_signal(tmp_path, monkeypatch):
    from mf4_analyzer.io.can_columns import CanReadCancelled
    from mf4_analyzer.io.can_decode import decode_can_columns

    events = []
    _scaled_events(monkeypatch, events)
    db = _dbc_set(str(_wide_message_dbc(tmp_path, 16)))

    with pytest.raises(CanReadCancelled):
        decode_can_columns(_wide_columns(2000, np.random.default_rng(6)), db,
                           cancel_check=lambda: events.count("scaled") >= 3)
    assert events.count("scaled") == 3


def test_constant_mux_compacts_after_selection_but_charges_every_event(tmp_path):
    frames = [(float(k), 0x103, bytes([k % 2, 4 + k % 2, 0, 3, 0, 2, 0, 0]))
              for k in range(8192)]
    result, charged = _decoded_signal_charge(_columns(frames), _dbc_set(str(_dbc(tmp_path))))
    assert not result.fallback_messages
    assert list(result.series) == ["Mux.Sel", "C", "A", "B", "D"]
    # Sel and C: 8192 one-byte raws; A and B: 4096 two-byte raws, D: 4096
    # one-byte raws; three distinct time arrays. Constants get no discount.
    assert charged == 8192 * (1 + 1) + 4096 * (2 + 2 + 1) + 8 * (8192 + 4096 + 4096)
    t, values = result.series["A"]
    np.testing.assert_array_equal(t, np.arange(0., 8192., 2.))
    assert result.series["B"][0] is result.series["D"][0]
    np.testing.assert_array_equal(result.series["Mux.Sel"][1], np.arange(8192) % 2)
    assert values.shape == (4096,) and values.dtype == np.float64
    assert np.all(values == 2.)
    assert values.strides == (0,) and values.base.nbytes == 8
    for arr in (values, values.base):
        with pytest.raises(ValueError):
            arr.setflags(write=True)


# ---------------------------------------------------------------------------
# Long integer signals keep their raw samples (memory spec 2026-12-29 D1)
# ---------------------------------------------------------------------------

def _single_signal_dbc(tmp_path, definition, length=8):
    path = tmp_path / "one.dbc"
    path.write_text('VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: ECU\n\n'
                    f'BO_ 256 One: {length} ECU\n SG_ {definition} [0|0] "" ECU\n', encoding="ascii")
    return path


def _stored(result, name):
    return result[0]._series[name][1]


@pytest.mark.parametrize("scaling, kind", [
    ("(1,0)", "identity"), ("(3,-7)", "linear_int"), ("(-2,5)", "linear_int"),
    ("(0.1,-12.7)", "linear"), ("(-0.003,1e-3)", "linear"),
])
@pytest.mark.parametrize("length, signed, dtype", [
    (1, "+", np.uint8), (8, "+", np.uint8), (8, "-", np.int8), (9, "-", np.int16),
    (16, "+", np.uint16), (16, "-", np.int16), (17, "+", np.uint32),
    (32, "+", np.uint32), (32, "-", np.int32),
])
def test_long_integer_signal_is_stored_raw_and_reads_the_same_bits(
        tmp_path, scaling, kind, length, signed, dtype):
    from mf4_analyzer.io._can_values import ScaledEventValues

    rng = random.Random(length)
    # Every raw bit pattern at the ends of the range, then random ones.
    edges = [0, 1, (1 << length) - 1, 1 << (length - 1), (1 << (length - 1)) - 1]
    raws = edges + [rng.randrange(1 << length) for _ in range(4096 - len(edges))]
    for order in ("1", "0"):
        start = 5 if order == "1" else 3  # both cross byte borders
        dbc = _single_signal_dbc(tmp_path, f"S : {start}|{length}@{order}{signed} {scaling}")
        if order == "1":
            payloads = [(raw << start).to_bytes(8, "little") for raw in raws]
        else:
            payloads = [(raw << (64 - 4 - length)).to_bytes(8, "big") for raw in raws]
        new, old = _both([(k * .001, 0x100, data) for k, data in enumerate(payloads)], dbc)
        stored = _stored(new, "S")
        assert type(stored) is ScaledEventValues
        assert stored.raw.dtype == dtype and stored.kind == kind
        assert not stored.raw.flags.writeable
        assert stored.nbytes == 4096 * np.dtype(dtype).itemsize
        assert np.array_equal(_bits(stored), _bits(_stored(old, "S")))
        _assert_same_result(new, old)


@pytest.mark.parametrize("count, raw", [(4095, False), (4096, True)])
def test_only_long_signals_are_stored_raw(tmp_path, count, raw):
    from mf4_analyzer.io._can_values import ScaledEventValues

    dbc = _single_signal_dbc(tmp_path, "S : 0|8@1+ (1,0)")
    new, old = _both([(k * .001, 0x100, bytes([k % 256] * 8)) for k in range(count)], dbc)
    stored = _stored(new, "S")
    assert (type(stored) is ScaledEventValues) is raw
    assert raw or stored.dtype == np.float64
    _assert_same_result(new, old)


@pytest.mark.parametrize("definition", [
    "S : 0|33@1+ (1,0)", "S : 0|33@1- (0.5,0)",
    # A factor whose 32-bit products could leave int64 is not worth a raw type.
    "S : 0|20@1+ (2000000000,1)",
])
def test_wide_integers_stay_float64(tmp_path, definition):
    rng = random.Random(1)
    dbc = _single_signal_dbc(tmp_path, definition)
    new, old = _both([(k * .001, 0x100, rng.randbytes(8)) for k in range(4096)], dbc)
    assert type(_stored(new, "S")) is np.ndarray
    _assert_same_result(new, old)


def test_floats_and_cantools_fallbacks_stay_float64(tmp_path):
    frames = [f for f in _frames(count=9000, ids=(0x102, 0x105))]
    new, old = _both(frames, _dbc(tmp_path))
    for name in ("F32", "F64", "W60", "Tail"):
        assert type(_stored(new, name)) is np.ndarray, name
    _assert_same_result(new, old)


@pytest.mark.parametrize("definition", [
    "S : 0|8@1+ (1,0)", "S : 0|8@1- (0.1,-3)",
    "S : 0|8@1+ (0,-2.5)",           # the factor makes a varying raw constant
    "S : 0|8@1+ (0.0000001,1e30)",   # so does an offset that absorbs it
])
def test_constant_integer_signals_keep_the_constant_layout(tmp_path, definition):
    varying = "(0," in definition or "1e30" in definition
    dbc = _single_signal_dbc(tmp_path, definition)
    new, old = _both([(k * .001, 0x100, bytes([k % 256 if varying else 200] * 8))
                      for k in range(4096)], dbc)
    stored = _stored(new, "S")
    assert stored.strides == (0,) and stored.base.nbytes == 8
    assert np.array_equal(_bits(stored), _bits(_stored(old, "S")))


def test_unsorted_multiplexed_and_truncated_long_signals_match_cantools(tmp_path):
    """Row selection and time sorting act on the raw integers."""
    from mf4_analyzer.io._can_values import ScaledEventValues
    from mf4_analyzer.io.blf_format import LazyZohFrame

    rng = random.Random(4)
    frames = []
    for k in range(30_000):
        aid = (0x103, 0x108)[k % 2]
        data = rng.randbytes(8 if aid == 0x103 else 64)
        if aid == 0x103:
            data = bytes([rng.choice([0, 0, 0, 1, 1, 2])]) + data[1:]
        if k % 5 == 3:
            data = data[:rng.randrange(len(data))]
        frames.append((100.0 + k * .001 + rng.choice([0., 0., -.0105, .0105]), aid, data))
    new, old = _both(frames, _dbc(tmp_path))
    times = [f[0] for f in frames]
    assert times != sorted(times)
    raw = set()
    # The legacy path loses samples of the truncated plain message (its short
    # time lists), so that message is checked against the payloads below and
    # every column against the same frame holding float64 arrays.
    frame = new[0]
    dense = LazyZohFrame(frame._ref_t, {name: (t, np.array(v)) for name, (t, v) in
                                        frame._series.items()}, frame.column_names())
    for name in old[1][1:]:
        nt, nv = new[0]._series[name]
        ot, ov = old[0]._series[name]
        assert nt.size == len(nv)
        assert np.all(np.diff(nt) >= 0)
        if type(nv) is ScaledEventValues:
            raw.add(name)
        if name not in ("Near", "Mid", "Far", "FarMoto"):
            assert _same_floats(nt, ot) and np.array_equal(_bits(nv), _bits(ov)), name
        assert np.array_equal(_bits(frame.get_column(name)), _bits(dense.get_column(name))), name
    assert {"Mux.Sel", "A", "Near", "Mid", "Far"} <= raw
    t0 = min(times)
    for name, start, stop in (("Near", 0, 1), ("Mid", 12, 14), ("Far", 62, 64)):
        rows = sorted((f for f in frames if f[1] == 0x108 and len(f[2]) >= stop), key=lambda f: f[0])
        t, v = frame._series[name]
        assert _same_floats(t, [f[0] - t0 for f in rows]), name
        assert _same_floats(v, [int.from_bytes(f[2][start:stop], "little") for f in rows]), name
    assert new[1] == old[1]


def test_multiplexer_branch_below_the_limit_is_float64(tmp_path):
    from mf4_analyzer.io._can_values import ScaledEventValues

    frames = [(k * .001, 0x103, bytes([k % 8 == 0, k % 256, k % 7, 3, 0, k % 200, 0, 0]))
              for k in range(8192)]
    new, old = _both(frames, _dbc(tmp_path))
    assert type(_stored(new, "A")) is ScaledEventValues
    for name in ("B", "D"):
        assert type(_stored(new, name)) is np.ndarray and _stored(new, name).size == 1024
    _assert_same_result(new, old)


@pytest.mark.parametrize("definitions", [
    ["S0 : 0|32@1- (0.5,1)", "S1 : 32|32@1+ (3,1)"],
    ["S0 : 7|16@0- (0.5,1)", "S1 : 16|1@1+ (1,0)", "S2 : 24|40@1- (0.1,0)"],
    ["S0 M : 0|1@1+ (1,0)", "S1 m0 : 8|24@1- (0.1,0)", "S2 m1 : 8|8@1+ (1,0)", "S3 : 32|32@1+ (1,0)"],
])
def test_decode_peak_stays_within_its_own_charges(tmp_path, definitions):
    """The ledger covers the temporaries of the signal being decoded."""
    import tracemalloc

    from mf4_analyzer.io.can_decode import decode_can_columns
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    dbc = tmp_path / "peak.dbc"
    dbc.write_text('VERSION ""\n\nNS_ :\n\nBS_:\n\nBU_: ECU\n\nBO_ 256 Peak: 8 ECU\n' + "".join(
        f' SG_ {line} [0|0] "" ECU\n' for line in definitions), encoding="ascii")
    columns = _wide_columns(200_000, np.random.default_rng(8))
    db = _dbc_set(str(dbc))
    decode_can_columns(_wide_columns(10, np.random.default_rng(8)), db)  # warm caches
    limits = ImportLimits(max_memory_bytes=1 << 40, max_output_bytes=1 << 39)
    with budget_context(limits) as budget:
        tracemalloc.start()
        try:
            result = decode_can_columns(columns, db)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert len(result.series) == len(definitions)
    assert peak <= budget.used_bytes + (1 << 20), (peak, budget.used_bytes)
