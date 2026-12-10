"""CAN log (BLF / CANoe ASC) open-speed probe: oracle, timing and channel stats.

Spec: docs/analyzer/specs/2026-12-10-can-log-open-speed-spec.md (A1-A9).
Evidence: docs/analyzer/verify/2026-12-10-can-log-open-speed/.

Subcommands
-----------
``oracle``   Record the *pre-change* reference: per file the python-can frame
             columns (SHA-256 of time / channel / id / extended / length /
             payload), per file x DBC the full ``BlfDbcProbe`` and, for every
             matching DBC (and the database-free raw mode), the assembled
             channel layout with per-signal SHA-256 of time and values.
             Generated once with the legacy functions (python-can reader,
             ``_probe_blf_dbc_frames``, ``_decode_blf_with_dbc``,
             ``_raw_blf_channels``). Frames are read with python-can directly,
             so the product's retained-frame budget does not apply *in this
             probe only* and 200 MiB logs that the product rejects still get a
             reference. Resumable: files already in the output are skipped.
``compare``  Recompute the same digests with the product path and diff them
             against ``oracle.json``. Any difference is a blocker.
``timing``   Stage timings (read / probe / decode / broker end to end).
``channels`` Channel x ID statistics and cross-channel duplicate IDs.

This is a measurement script, never imported by the product.
"""
from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

DEFAULT_BLF_DIR = ROOT / "testdoc" / "X13"
DEFAULT_DBC_DIR = ROOT / "testdoc" / "X13 dbc"
VERIFY_DIR = ROOT / "docs" / "analyzer" / "verify" / "2026-12-10-can-log-open-speed"


def _sha(array) -> str:
    arr = np.ascontiguousarray(array)
    return hashlib.sha256(arr.tobytes()).hexdigest()


def _rel(path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _dbcs(dbc_dir: Path) -> list[Path]:
    return sorted(p for p in Path(dbc_dir).glob("*.dbc") if "_Filled" not in p.name)


def _blfs(blf_dir: Path, names=None) -> list[Path]:
    files = sorted(Path(blf_dir).glob("*.blf"), key=lambda p: (p.stat().st_size, p.name))
    if names:
        wanted = set(names)
        files = [p for p in files if p.name in wanted or any(n in p.name for n in wanted)]
    return files


# ---------------------------------------------------------------------------
# Frame columns
# ---------------------------------------------------------------------------

def _python_can_columns(path: Path) -> dict:
    """Legacy reader semantics (python-can, drop error + remote), as columns."""
    from can.io import BLFReader

    times, chans, ids, ext, lens, chunks = [], [], [], [], [], []
    reader = BLFReader(str(path))
    try:
        for msg in reader:
            if msg.is_error_frame or msg.is_remote_frame:
                continue
            data = bytes(msg.data)
            times.append(float(msg.timestamp))
            chans.append(int(msg.channel))
            ids.append(int(msg.arbitration_id))
            ext.append(bool(msg.is_extended_id))
            lens.append(len(data))
            chunks.append(data)
    finally:
        reader.stop()
    n = len(times)
    lengths = np.asarray(lens, dtype=np.uint16)
    offsets = np.zeros(n + 1, dtype=np.int64)
    np.cumsum(lengths, out=offsets[1:])
    return {
        "times": np.asarray(times, dtype=np.float64),
        "channels": np.asarray(chans, dtype=np.int16),
        "ids": np.asarray(ids, dtype=np.uint32),
        "extended": np.asarray(ext, dtype=bool),
        "lengths": lengths,
        "payload": np.frombuffer(b"".join(chunks), dtype=np.uint8),
        "offsets": offsets,
    }


def _columns_digest(cols: dict) -> dict:
    return {
        "frames": int(cols["times"].size),
        "times": _sha(cols["times"].astype(np.float64)),
        "channels": _sha(cols["channels"].astype(np.int16)),
        "ids": _sha(cols["ids"].astype(np.uint32)),
        "extended": _sha(cols["extended"].astype(np.uint8)),
        "lengths": _sha(cols["lengths"].astype(np.uint16)),
        "payload": _sha(cols["payload"].astype(np.uint8)),
    }


def _tuples(cols: dict) -> list:
    payload = cols["payload"].tobytes()
    offsets = cols["offsets"].tolist()
    return [
        (t, i, payload[offsets[k]:offsets[k + 1]])
        for k, (t, i) in enumerate(zip(cols["times"].tolist(), cols["ids"].tolist()))
    ]


# ---------------------------------------------------------------------------
# Probe and decode digests
# ---------------------------------------------------------------------------

def _probe_digest(probe) -> dict:
    out = dataclasses.asdict(probe)
    out["dbc_paths"] = [Path(p).name for p in out["dbc_paths"]]
    out["signal_names"] = list(out["signal_names"])
    out["is_match"] = bool(probe.is_match)
    out["strength"] = probe.strength
    return out


def _channels_digest(result) -> dict:
    frame, column_names, units = result
    series = getattr(frame, "_series", {})
    signals = {}
    for name in column_names:
        if name == "Time":
            continue
        t, v = series[name]
        signals[name] = {
            "unit": units.get(name, ""),
            "t_size": int(np.asarray(t).size),
            "v_size": int(np.asarray(v).size),
            "t": _sha(np.asarray(t, dtype=np.float64)),
            "v": _sha(np.asarray(v, dtype=np.float64)),
        }
    ref_t = np.asarray(frame._ref_t, dtype=np.float64)
    return {
        "column_names": list(column_names),
        "ref_t_size": int(ref_t.size),
        "ref_t": _sha(ref_t),
        "signals": signals,
        "misaligned": sorted(
            name for name, d in signals.items() if d["t_size"] != d["v_size"]
        ),
    }


def cmd_oracle(args) -> int:
    from mf4_analyzer.io import blf_format as bf

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    data = {"schema": 1, "files": {}}
    if out_path.exists():
        data = json.loads(out_path.read_text(encoding="utf-8"))
    dbcs = _dbcs(Path(args.dbc_dir))
    data["dbcs"] = [p.name for p in dbcs]
    data.setdefault("generated_with", _environment())
    for blf in _blfs(Path(args.blf_dir), args.only):
        key = blf.name
        if key in data["files"] and not args.force:
            print(f"skip {key} (already recorded)", flush=True)
            continue
        started = time.perf_counter()
        cols = _python_can_columns(blf)
        entry = {
            "path": _rel(blf),
            "size": blf.stat().st_size,
            "columns": _columns_digest(cols),
            "probes": {},
            "decoded": {},
        }
        frames = _tuples(cols)
        del cols
        if frames:
            t0 = min(frame[0] for frame in frames)
            for dbc in dbcs:
                probe = bf._probe_blf_dbc_frames(frames, [str(dbc)])
                entry["probes"][dbc.name] = _probe_digest(probe)
                if probe.is_match:
                    try:
                        result = bf._decode_blf_with_dbc(frames, [str(dbc)], t0)
                    except ValueError as exc:
                        entry["decoded"][dbc.name] = {"error": str(exc)}
                    else:
                        entry["decoded"][dbc.name] = _channels_digest(result)
                        del result
            if not args.skip_raw:
                entry["decoded"]["<raw>"] = _channels_digest(bf._raw_blf_channels(frames, t0))
        entry["seconds"] = round(time.perf_counter() - started, 1)
        data["files"][key] = entry
        out_path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        print(f"{key}: {entry['columns']['frames']:,} frames, "
              f"matches={[k for k, v in entry['probes'].items() if v['is_match']]}, "
              f"{entry['seconds']} s", flush=True)
        del frames
    return 0


def _environment() -> dict:
    import platform
    import subprocess

    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=False).stdout.strip()
    except OSError:
        head = "?"
    return {"head": head, "python": sys.version.split()[0], "platform": platform.platform(),
            "date": time.strftime("%Y-%m-%d %H:%M")}


# ---------------------------------------------------------------------------
# compare / timing / channels (product path; filled in as the plan lands)
# ---------------------------------------------------------------------------

def cmd_channels(args) -> int:
    for blf in _blfs(Path(args.blf_dir), args.only):
        cols = _python_can_columns(blf)
        pairs = {}
        for ch, i in zip(cols["channels"].tolist(), cols["ids"].tolist()):
            pairs.setdefault(i, {}).setdefault(ch, 0)
            pairs[i][ch] += 1
        dup = {hex(i): chs for i, chs in pairs.items() if len(chs) > 1}
        per_channel = {}
        for i, chs in pairs.items():
            for ch, n in chs.items():
                per_channel.setdefault(ch, []).append((hex(i), n))
        print(json.dumps({"file": blf.name, "frames": int(cols["times"].size),
                          "channels": per_channel, "cross_channel_duplicate_ids": dup}))
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("oracle")
    p.add_argument("--blf-dir", default=str(DEFAULT_BLF_DIR))
    p.add_argument("--dbc-dir", default=str(DEFAULT_DBC_DIR))
    p.add_argument("--output", default=str(VERIFY_DIR / "oracle.json"))
    p.add_argument("--only", nargs="*")
    p.add_argument("--force", action="store_true")
    p.add_argument("--skip-raw", action="store_true")
    p.set_defaults(func=cmd_oracle)
    p = sub.add_parser("channels")
    p.add_argument("--blf-dir", default=str(DEFAULT_BLF_DIR))
    p.add_argument("--only", nargs="*")
    p.set_defaults(func=cmd_channels)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
