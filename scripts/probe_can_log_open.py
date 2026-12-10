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

def _product_digests(blf: Path, dbcs, entry_ref: dict, *, skip_raw: bool, stages) -> dict:
    """Digests of the new product path for one file, shaped like an oracle entry."""
    from mf4_analyzer.io.import_limits import ImportLimits, budget_context

    # A4: 200 MiB logs are compared under a relaxed budget; the default
    # budget is measured by ``timing``, not here.
    relaxed = ImportLimits(max_memory_bytes=64 * 2**30, max_output_bytes=32 * 2**30)
    with budget_context(relaxed):
        return _product_digests_unbudgeted(blf, dbcs, entry_ref, skip_raw=skip_raw, stages=stages)


def _product_digests_unbudgeted(blf, dbcs, entry_ref, *, skip_raw, stages):
    from mf4_analyzer.io import blf_format as bf
    from mf4_analyzer.io.can_columns import read_blf_columns

    started = time.perf_counter()
    columns = read_blf_columns(blf)
    stages["read"] = time.perf_counter() - started
    out = {"columns": _columns_digest({
        "times": columns.times, "channels": columns.channels, "ids": columns.ids,
        "extended": columns.extended, "lengths": columns.lengths, "payload": columns.payload,
    }), "probes": {}, "decoded": {}, "warnings": list(columns.warnings)}
    if not len(columns):
        return out
    t0 = float(columns.times.min())
    summary = None
    if hasattr(bf, "_probe_blf_dbc_summary"):
        from mf4_analyzer.io.can_columns import summarize_columns
        summary = summarize_columns(columns, blf)
    for dbc in dbcs:
        if dbc.name not in entry_ref.get("probes", {}):
            continue
        if summary is not None:
            probe = bf._probe_blf_dbc_summary(summary, [str(dbc)])
            out["probes"][dbc.name] = _probe_digest(probe)
        if dbc.name in entry_ref.get("decoded", {}):
            started = time.perf_counter()
            try:
                result = bf._decode_blf_columns(columns, [str(dbc)], t0)
            except ValueError as exc:
                out["decoded"][dbc.name] = {"error": str(exc)}
            else:
                out["decoded"][dbc.name] = _channels_digest(result)
            stages[f"decode {dbc.name}"] = time.perf_counter() - started
    if not skip_raw and "<raw>" in entry_ref.get("decoded", {}):
        out["decoded"]["<raw>"] = _channels_digest(bf._raw_blf_columns(columns, t0))
    return out


def _diff(ref, got, path=""):
    """Differences between two digest trees, ignoring legacy-defect signals."""
    issues = []
    if isinstance(ref, dict) and isinstance(got, dict):
        for key in ref:
            if key in ("seconds", "path", "size", "misaligned"):
                continue
            if key not in got:
                issues.append(f"{path}/{key}: missing")
                continue
            issues += _diff(ref[key], got[key], f"{path}/{key}")
        return issues
    if ref != got:
        issues.append(f"{path}: {ref!r} != {got!r}")
    return issues


def cmd_compare(args) -> int:
    oracle = json.loads(Path(args.oracle).read_text(encoding="utf-8"))
    dbcs = _dbcs(Path(args.dbc_dir))
    report = {"environment": _environment(), "files": {}}
    failures = 0
    for blf in _blfs(Path(args.blf_dir), args.only):
        ref = oracle["files"].get(blf.name)
        if ref is None:
            print(f"{blf.name}: not in oracle yet, skipped", flush=True)
            continue
        stages = {}
        got = _product_digests(blf, dbcs, ref, skip_raw=args.skip_raw, stages=stages)
        issues = []
        issues += _diff(ref["columns"], got["columns"], "columns")
        for dbc_name, probe in got["probes"].items():
            issues += _diff(ref["probes"][dbc_name], probe, f"probe[{dbc_name}]")
        for name, decoded in ref["decoded"].items():
            if args.skip_raw and name == "<raw>":
                continue
            defects = set(decoded.get("misaligned", ()))
            mine = got["decoded"].get(name)
            if mine is None:
                issues.append(f"decoded[{name}]: missing")
                continue
            if defects:
                # The legacy path paired these signals with too few times;
                # values must still agree, times are checked for self-consistency.
                for sig in defects:
                    d = mine["signals"][sig]
                    if d["t_size"] != d["v_size"] or d["v"] != decoded["signals"][sig]["v"]:
                        issues.append(f"decoded[{name}]/{sig}: legacy-defect signal differs in values")
                trimmed_ref = {k: v for k, v in decoded.items() if k not in ("signals", "ref_t", "ref_t_size")}
                trimmed_got = {k: v for k, v in mine.items() if k not in ("signals", "ref_t", "ref_t_size")}
                issues += _diff(trimmed_ref, trimmed_got, f"decoded[{name}]")
                for sig, d in decoded["signals"].items():
                    if sig not in defects:
                        issues += _diff({"v": d["v"], "unit": d["unit"]},
                                        {"v": mine["signals"][sig]["v"], "unit": mine["signals"][sig]["unit"]},
                                        f"decoded[{name}]/{sig}")
            else:
                issues += _diff(decoded, mine, f"decoded[{name}]")
        failures += bool(issues)
        report["files"][blf.name] = {
            "frames": got["columns"]["frames"], "issues": issues,
            "stages_s": {k: round(v, 3) for k, v in stages.items()},
            "warnings": got["warnings"], "probes_compared": sorted(got["probes"]),
            "decoded_compared": sorted(got["decoded"]),
        }
        status = "OK" if not issues else f"MISMATCH ({len(issues)})"
        print(f"{blf.name}: {status} {got['columns']['frames']:,} frames "
              f"probes={len(got['probes'])} decoded={len(got['decoded'])}", flush=True)
        for issue in issues[:10]:
            print("   ", issue, flush=True)
    if args.output:
        Path(args.output).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    return 1 if failures else 0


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


# ---------------------------------------------------------------------------
# Timing (A1, A2, A8, A9)
# ---------------------------------------------------------------------------

_PEAK_SCRIPT = r"""
import ctypes, json, sys, tempfile, time
from ctypes import wintypes
from pathlib import Path
from mf4_analyzer.io import import_worker
from mf4_analyzer.io.import_limits import budget_context, default_limits
from mf4_analyzer.io.import_transport import write_import_result

class PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]

def peak():
    c = PMC(); c.cb = ctypes.sizeof(c)
    k = ctypes.WinDLL("kernel32"); psapi = ctypes.WinDLL("psapi")
    k.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    psapi.GetProcessMemoryInfo(k.GetCurrentProcess(), ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize, c.PeakPagefileUsage

method, path, dbc = sys.argv[1], sys.argv[2], sys.argv[3]
kwargs = {"dbc_paths": [dbc]} if method == "load_can_log" else {}
limits = default_limits()
started = time.perf_counter()
with budget_context(limits) as budget:
    result = import_worker._dispatch(method, path, kwargs, lambda *a, **k: None)
    reserved = budget.used_bytes
with tempfile.TemporaryDirectory() as tmp:
    write_import_result(result, Path(tmp) / "r", request_id="peak", max_bytes=limits.max_output_bytes)
ws, commit = peak()
print(json.dumps({"method": method, "seconds": time.perf_counter() - started,
                  "peak_working_set": ws, "peak_commit": commit,
                  "budget_reserved": reserved, "budget_limit": limits.max_memory_bytes}))
"""


def _child_peak(method, blf, dbc):
    import subprocess

    env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONIOENCODING="utf-8")
    out = subprocess.run([sys.executable, "-c", _PEAK_SCRIPT, method, str(blf), str(dbc)],
                         capture_output=True, text=True, encoding="utf-8",
                         errors="replace", env=env, cwd=ROOT, timeout=900)
    if out.returncode != 0:
        return {"method": method, "error": out.stderr[-2000:]}
    return json.loads(out.stdout.strip().splitlines()[-1])


class _TimingLog:
    """Collects the broker's ``Import timing`` records (TRACELAB_IMPORT_TIMINGS=1)."""

    def __init__(self):
        import logging

        self.records = []
        handler = logging.Handler()
        handler.emit = lambda record: self.records.append(record.getMessage())
        logger = logging.getLogger("mf4_analyzer")
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)

    def take(self):
        out = [r for r in self.records if r.startswith("Import timing")]
        self.records.clear()
        return out


def _isolated_settings(tmp):
    from PyQt5.QtCore import QSettings
    import mf4_analyzer.ui.batch_settings as batch_settings
    import mf4_analyzer.ui.inspector_sections as pkg
    import mf4_analyzer.ui.inspector_sections._helpers as helpers
    import mf4_analyzer.ui.inspector_sections.collapsible as collapsible
    import mf4_analyzer.ui.inspector_sections.persistent_top as persistent_top
    import mf4_analyzer.ui.inspector_sections.presets as presets

    ini = str(Path(tmp) / "qsettings.ini")

    def temp_settings(*_args, **_kwargs):
        return QSettings(ini, QSettings.IniFormat)

    for module in (pkg, helpers, collapsible, presets, persistent_top):
        if hasattr(module, "_preset_settings"):
            module._preset_settings = temp_settings
    batch_settings._default_settings = temp_settings
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp))
    QSettings.setPath(QSettings.IniFormat, QSettings.SystemScope, str(tmp))


def _no_modal_dialogs():
    """An unexpected modal box would block an offscreen run forever: fail instead."""
    from PyQt5.QtWidgets import QDialog, QMessageBox

    def refuse(self, *args, **kwargs):
        text = getattr(self, "text", lambda: "")()
        raise RuntimeError(f"unexpected modal dialog: {type(self).__name__} {text!r}")

    def refuse_static(*args, **kwargs):
        raise RuntimeError(f"unexpected message box: {args[1:3]!r}")

    QDialog.exec_ = refuse
    QDialog.exec = refuse
    for name in ("critical", "warning", "information", "question"):
        setattr(QMessageBox, name, staticmethod(refuse_static))


def _install_idle_readers(coordinator):
    """What ``enable_prewarm`` creates on a real screen (it skips offscreen)."""
    install = getattr(coordinator, "_install_idle_readers", None)
    if install is not None:
        install()
    else:  # trees before follow-up plan T7 have only the generic reader
        from mf4_analyzer.io.import_process import MdfImportPrewarm

        coordinator._prewarm = MdfImportPrewarm()


def _idle_readers(coordinator):
    return [reader for reader in (coordinator._prewarm,
                                  getattr(coordinator, "_can_decode_prewarm", None))
            if reader is not None]


def _gui_open_once(app, blf, dbc, *, mode, log):
    """Selected file -> channels registered, dialogs answered instantly (A1/A2).

    Excluded as user dwell time: the DBC candidate confirmation and, for
    files over the heavy-load threshold, the size confirmation.

    ``mode``: ``cold`` has no idle reader at all (prewarm off, as offscreen
    or a custom broker); ``early`` has prewarm on but opens before the idle
    reader is ready, so the scan starts cold (a file opened right after the
    window appears); ``warm`` opens after the idle reader is ready (the first
    open after the window has been idle).
    """
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    coordinator = window._imports
    try:
        window.show()
        window._candidate_blf_dbc_paths = lambda _path: [[str(dbc)]]
        window._ask_blf_dbc_candidate_action = lambda *_a, **_k: "use"
        window._remember_blf_dbc_paths = lambda *_a, **_k: None
        window._confirm_heavy_load = lambda *_a, **_k: True
        window.confirm_leave_unsaved_project = lambda *_a, **_k: True
        deadline = time.monotonic() + 60
        if mode != "cold" and coordinator._prewarm is None:
            _install_idle_readers(coordinator)
        if mode == "warm":
            while True:
                prewarm = coordinator._prewarm
                if prewarm is not None and prewarm.accepts("scan_can_log"):
                    break
                if prewarm is None or not prewarm.running:
                    coordinator.prepare_open()
                app.processEvents()
                time.sleep(0.01)
                if time.monotonic() > deadline:
                    raise RuntimeError("prewarmed reader never became ready")
        else:
            coordinator._prewarm_timer.stop()
            if mode == "cold":
                coordinator._start_prewarm = lambda: None
                for reader in _idle_readers(coordinator):
                    reader.discard()
                    while reader.running and time.monotonic() < deadline:
                        app.processEvents()
                        time.sleep(0.01)
        log.take()
        before = len(window.files)
        started = time.perf_counter()
        window._open_paths([str(blf)])
        app.processEvents()
        while coordinator.busy or (len(window.files) == before
                                   and time.perf_counter() - started < 1.0):
            app.processEvents()
            time.sleep(0.002)
            if time.perf_counter() - started > 600:
                raise RuntimeError("open did not finish within 600 s")
        elapsed = time.perf_counter() - started
        if len(window.files) == before:
            failures = [r for r in log.records if "failed" in r or "code=" in r]
            return {"seconds": round(elapsed, 3), "error": failures[-3:] or ["no file registered"],
                    "calls": log.take()}
        fd = next(iter(window.files.values()))
        return {"seconds": round(elapsed, 3), "channels": len(fd.channels), "calls": log.take()}
    finally:
        for reader in _idle_readers(coordinator):
            reader.close()
        for reader in _idle_readers(coordinator):
            # Reap before the next run so no child overlaps its timing.
            if reader._thread is not None:
                reader._thread.join(timeout=15)
        window.close()
        window.deleteLater()
        app.processEvents()


def _broker_cancel(method, blf, dbc, after_s):
    from mf4_analyzer.io.import_process import ImportProcessError, run_import

    kwargs = {"dbc_paths": [str(dbc)]} if method == "load_can_log" else {}
    started = time.monotonic()
    marks = {}

    def cancel_check():
        if time.monotonic() - started >= after_s:
            marks.setdefault("cancel", time.monotonic())
            return True
        return False

    try:
        run_import(method, blf, kwargs=kwargs, cancel_check=cancel_check)
    except ImportProcessError as exc:
        end = time.monotonic()
        return {"method": method, "cancel_after_s": after_s, "code": exc.code,
                "cancel_to_return_s": round(end - marks.get("cancel", end), 3)}
    return {"method": method, "cancel_after_s": after_s, "code": "finished-before-cancel"}


def _broker_progress(method, blf, dbc):
    from mf4_analyzer.io.import_process import run_import

    kwargs = {"dbc_paths": [str(dbc)]} if method == "load_can_log" else {}
    seen = []
    run_import(method, blf, kwargs=kwargs,
               progress_callback=lambda fraction, phase=None: seen.append(float(fraction)))
    fractions = [f for f in seen if f >= 0]
    return {"method": method, "updates": len(fractions),
            "monotonic": all(a <= b for a, b in zip(fractions, fractions[1:])),
            "max_fraction": max(fractions, default=None)}


def cmd_timing(args) -> int:
    import tempfile

    os.environ.setdefault("TRACELAB_IMPORT_TIMINGS", "1")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    dbc = Path(args.dbc)
    files = _blfs(Path(args.blf_dir), args.only)
    report = {"environment": _environment(), "dbc": dbc.name, "reps": args.reps,
              "qt_platform": os.environ["QT_QPA_PLATFORM"], "files": {}}
    app = QApplication.instance() or QApplication([])
    _no_modal_dialogs()
    log = _TimingLog()
    with tempfile.TemporaryDirectory() as tmp:
        _isolated_settings(tmp)
        for blf in files:
            entry = {"size_mib": round(blf.stat().st_size / 2**20, 1), "modes": {}}
            for mode in args.modes:
                runs = []
                for _rep in range(args.reps):
                    runs.append(_gui_open_once(app, blf, dbc, mode=mode, log=log))
                    status = "FAILED " + str(runs[-1]["error"])[:300] if "error" in runs[-1] else "ok"
                    print(f"{blf.name} {mode}: {runs[-1]['seconds']:.2f} s {status}", flush=True)
                    if "error" in runs[-1]:
                        break
                seconds = [r["seconds"] for r in runs if "error" not in r]
                entry["modes"][mode] = {
                    "median_s": statistics.median(seconds) if seconds else None,
                    "max_s": max(seconds) if seconds else None,
                    "failed": sum("error" in r for r in runs), "runs": runs}
            if args.memory:
                entry["peak"] = [_child_peak(m, blf, dbc) for m in ("scan_can_log", "load_can_log")]
                print(f"{blf.name} peak: {entry['peak']}", flush=True)
            if args.cancel:
                entry["cancel"] = [_broker_cancel("scan_can_log", blf, dbc, args.cancel),
                                   _broker_cancel("load_can_log", blf, dbc, args.cancel_load)]
                entry["progress"] = [_broker_progress(m, blf, dbc)
                                     for m in ("scan_can_log", "load_can_log")]
                print(f"{blf.name} cancel: {entry['cancel']} progress: {entry['progress']}", flush=True)
            report["files"][blf.name] = entry
            if args.output:
                Path(args.output).write_text(json.dumps(report, indent=1, ensure_ascii=False),
                                             encoding="utf-8")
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
    p = sub.add_parser("compare")
    p.add_argument("--blf-dir", default=str(DEFAULT_BLF_DIR))
    p.add_argument("--dbc-dir", default=str(DEFAULT_DBC_DIR))
    p.add_argument("--oracle", default=str(VERIFY_DIR / "oracle.json"))
    p.add_argument("--output")
    p.add_argument("--only", nargs="*")
    p.add_argument("--skip-raw", action="store_true")
    p.set_defaults(func=cmd_compare)
    p = sub.add_parser("timing")
    p.add_argument("--blf-dir", default=str(DEFAULT_BLF_DIR))
    p.add_argument("--dbc", default=str(DEFAULT_DBC_DIR / "SBW_PPV_PCAN1_V5.0_250826.dbc"))
    p.add_argument("--only", nargs="*")
    p.add_argument("--reps", type=int, default=5)
    p.add_argument("--modes", nargs="+", choices=("cold", "early", "warm"),
                   default=["cold", "early", "warm"],
                   help="idle reader state at open; see _gui_open_once")
    p.add_argument("--memory", action="store_true", help="child peak memory (A8)")
    p.add_argument("--cancel", type=float, default=0.0,
                   help="cancel scan after N s and load after --cancel-load s (A9)")
    p.add_argument("--cancel-load", type=float, default=4.0)
    p.add_argument("--output")
    p.set_defaults(func=cmd_timing)
    p = sub.add_parser("channels")
    p.add_argument("--blf-dir", default=str(DEFAULT_BLF_DIR))
    p.add_argument("--only", nargs="*")
    p.set_defaults(func=cmd_channels)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
