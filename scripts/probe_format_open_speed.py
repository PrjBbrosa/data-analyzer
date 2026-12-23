"""Mediate the ordinary-format open-speed measurements; product code never imports this script.

Generate samples, record or compare the result graph returned by the import
broker, or measure broker and offscreen window times. Fixture paths are relative
to --fixtures; missing planned inputs and supplemental samples are listed.
"""
from __future__ import annotations

import argparse
import ast
from contextlib import contextmanager
from dataclasses import fields, is_dataclass
import hashlib
import json
import logging
import os
from pathlib import Path
import platform
import re
import statistics
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import numpy as np

REAL = (
    ("testdoc/RWS/Axial_000031.zfd", "load_zfd"),
    ("testdoc/63_BNB_002_Auto_20260715.tdms", "load_tdms"),
    ("testdoc/1111.wwt", "load_wwt_document"),
    ("testdoc/UCAN-b6_DC2E_0002.wwt", "load_wwt_document"),
    ("testdoc/2023-10-31_347#_C0203_running_1.hdf", "load_hdf"),
    ("testdoc/test1.mf4", "load_mf4"),
    ("testdoc/test1.mf4", "load_mf4_native"),
    ("testfile/resonance_high500degree.mf4", "load_mf4"),
    ("testfile/resonance_high500degree.mf4", "load_mf4_native"),
)
SUPPLEMENTAL = (
    ("testdoc/wwt/U-Can_D6-CSER double_00479.wwt", "load_wwt_document"),
    ("testdoc/wwt/U-Can_EO3_000089.wwt", "load_wwt_document"),
    ("testdoc/20260924_LS6_直驱#1 gear_running_outdoor.hdf", "load_hdf"),
    ("testdoc/mf4/2.W04_360_1s_rt_11201724.mf4", "load_mf4"),
    ("testdoc/mf4/2.W04_360_1s_rt_11201724.mf4", "load_mf4_native"),
)
SYNTHETIC = (
    ("eps_500k_x12.csv", "load_csv"),
    ("eps_60k_x10.xlsx", "load_excel"),
    ("eps_1m_x10.mat", "load_mat"),
    ("eps_240k_x8.tdms", "load_tdms"),
    ("eps_200k_x10.mf4", "load_mf4"),
)
FAMILIES = {
    "load_tdms": "tdms", "load_hdf": "hdf", "load_mat": "mat",
    "load_wwt_document": "wwt", "load_zfd": "zfd", "load_csv": "tabular",
    "load_excel": "excel",
}


def make_samples(out):
    from asammdf import MDF, Signal
    from openpyxl import Workbook
    from nptdms import ChannelObject, TdmsWriter
    from scipy.io import savemat

    def columns(rows, width):
        rng = np.random.default_rng(1210)
        names = ["SteeringTorque", "MotorSpeed", "MotorTorque"]
        names.extend(f"Aux{index}" for index in range(1, width - 3))
        return {"Time": np.arange(rows) * .001,
                **{name: rng.uniform(1, 100, size=rows) for name in names}}

    out.mkdir(parents=True, exist_ok=True)
    csv_data = columns(500_000, 12)
    np.savetxt(out / SYNTHETIC[0][0], np.column_stack(list(csv_data.values())),
               delimiter=",", fmt="%.5f", header=",".join(csv_data), comments="")
    book = Workbook(write_only=True)
    sheet = book.create_sheet()
    excel = columns(60_000, 10)
    sheet.append(list(excel))
    for row in zip(*excel.values()):
        sheet.append(row)
    book.save(out / SYNTHETIC[1][0])
    mat = columns(1_000_000, 10)
    mat["time"] = mat.pop("Time")
    savemat(out / SYNTHETIC[2][0], mat)
    tdms = columns(240_000, 9)
    tdms.pop("Time")
    with TdmsWriter(out / SYNTHETIC[3][0]) as writer:
        writer.write_segment([ChannelObject("EPS", name, values, {"wf_increment": .001})
                              for name, values in tdms.items()])
    mf4 = columns(200_000, 11)
    clock = mf4.pop("Time")
    with MDF(version="4.10") as measurement:
        measurement.append([Signal(values, clock, name=name) for name, values in mf4.items()])
        measurement.save(out / SYNTHETIC[4][0], overwrite=True)


class GraphDigest:
    """Digest public result objects independently of the transport encoder."""

    def __init__(self, source):
        self.source = str(source)
        self.objects = {}
        self.paths = {}

    def digest(self, value, path="$"):
        import pandas as pd
        from mf4_analyzer.io.file_data import FileData
        from mf4_analyzer.io.native_signal_store import NativeSignalStore

        if value is None or type(value) in (bool, int, str, float):
            if isinstance(value, str):
                return value.replace(self.source, "{sample}")
            return value.hex() if type(value) is float else value
        if isinstance(value, Path):
            return {"path": str(value).replace(self.source, "{sample}")}
        if isinstance(value, bytes):
            return {"bytes": hashlib.sha256(value).hexdigest(), "size": len(value)}
        identity = id(value)
        if identity in self.objects:
            self.paths[identity].append(path)
            return {"same_as": self.paths[identity][0]}
        self.objects[identity] = value
        self.paths[identity] = [path]

        def child(item, key):
            return self.digest(item, f"{path}/{key}")

        if isinstance(value, (np.ndarray, np.generic)):
            array = np.asarray(value)
            return {"kind": type(value).__name__, "dtype": array.dtype.str,
                    "shape": list(array.shape), "writeable": bool(array.flags.writeable),
                    "sha256": hashlib.sha256(array.tobytes()).hexdigest()}
        if isinstance(value, pd.DataFrame):
            return {"columns": child(value.columns, "columns"), "index": child(value.index, "index"),
                    "arrays": [child(array, f"column-{i}")
                               for i, array in enumerate(value._iter_column_arrays())],
                    "attrs": child(value.attrs, "attrs")}
        if isinstance(value, pd.RangeIndex):
            return {"range": [value.start, value.stop, value.step], "name": child(value.name, "name")}
        if isinstance(value, pd.Index):
            return {"index_kind": type(value).__name__, "index_dtype": str(value.dtype),
                    "labels": child(value.tolist(), "labels"), "names": child(list(value.names), "names")}
        if type(value) is dict:
            return {"mapping": [[child(key, f"key-{i}"), child(item, i)]
                                for i, (key, item) in enumerate(value.items())]}
        if isinstance(value, (tuple, list)):
            return {type(value).__name__: [child(item, i) for i, item in enumerate(value)]}
        if isinstance(value, FileData) and value.is_native:
            return {"path": child(value.filepath, "path"),
                    "metadata": child(value.source_metadata, "metadata"),
                    "store": child(value.native_store, "store")}
        if isinstance(value, NativeSignalStore):
            return {"revision": value.revision, "source_id": value.source_id,
                    "axes": child(tuple(value.axis(key) for key in value.axis_ids()), "axes"),
                    "channels": child(tuple(value.channels()), "channels")}
        if is_dataclass(value):
            return {"class": type(value).__name__,
                    "fields": {f.name: child(getattr(value, f.name), f.name) for f in fields(value)}}
        raise TypeError(f"unsupported result at {path}: {type(value)!r}")

    def summarize(self, value):
        graph = self.digest(value)
        return {"graph": graph, "shared": [paths for paths in self.paths.values() if len(paths) > 1]}


@contextmanager
def timing_log():
    log = logging.getLogger("mf4_analyzer")
    previous_level = log.level
    records = []

    class Handler(logging.Handler):
        def emit(self, record):
            if record.getMessage().startswith(("Import timing", "MF4 prewarm timing")):
                records.append(record.getMessage())

    handler = Handler()
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        yield records
    finally:
        log.removeHandler(handler)
        log.setLevel(previous_level)


def timing_fields(record):
    prefix, _, worker = record.partition(" worker_timings_ms=")
    fields = {}
    for key, value in re.findall(r"(\w+)=([^ ]+)", prefix):
        try:
            fields[key] = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            fields[key] = value
    if worker:
        fields["worker_timings_ms"] = ast.literal_eval(worker)
    return fields


def broker_once(method, path, mode, log):
    from mf4_analyzer.io.import_process import (
        MdfImportPrewarm, _rss_bytes, _windows_working_set, run_import,
    )

    idle = None
    ready = {}
    log.clear()
    try:
        if mode != "cold":
            idle = MdfImportPrewarm()
            options = {"preload_mdf": mode == "mdf"}
            # T0 can run against the baseline before the new keyword exists.
            import inspect
            if mode == "light" and "preload_family" in inspect.signature(idle.start).parameters:
                options["preload_family"] = FAMILIES.get(method)
            idle.start(**options)
            deadline = time.monotonic() + 30
            while not idle.accepts(method):
                if not idle.running or time.monotonic() >= deadline:
                    raise RuntimeError(f"{mode} reader did not become ready")
                time.sleep(.01)
            root, process, *_ = idle._ready
            ready = json.loads((root / "ready.json").read_text(encoding="utf-8"))
            ready.pop("runtime", None)
            ready.pop("methods", None)
            ready["rss"] = (_windows_working_set(int(process._handle)) if os.name == "nt"
                            else _rss_bytes(process.pid))
        started = time.perf_counter()
        result = run_import(method, path, prewarm=idle)
        elapsed = (time.perf_counter() - started) * 1000
        del result
        readout = next(timing_fields(row) for row in log if row.startswith("Import timing"))
        for key in ("gui_request", "worker_request"):
            readout.pop(key, None)
        startup = [timing_fields(row) for row in log if row.startswith("MF4 prewarm timing")]
        if startup:
            ready["total_ms"] = startup[-1]["total_ms"]
        return {"elapsed_ms": round(elapsed, 1), "ready": ready, **readout}
    finally:
        if idle is not None:
            idle.close()
            idle._thread.join(timeout=15)


def gui_once(app, path, log, recent=False):
    from PyQt5.QtCore import QCoreApplication, QEvent
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    coordinator = window._imports
    try:
        window.show()
        window._confirm_heavy_load = lambda *args, **kwargs: True
        window.confirm_leave_unsaved_project = lambda *args, **kwargs: True
        window._wwt_import._ask_layout = lambda *args: True
        if recent:
            coordinator._install_idle_readers()
            coordinator.prepare_open()
            until = time.monotonic() + 40
            while time.monotonic() < until:
                app.processEvents()
                time.sleep(.05)
        before = len(window.files)
        log.clear()
        started = time.perf_counter()
        if recent:
            window._open_recent_path(str(path))
        else:
            window._open_paths([str(path)])
        app.processEvents()
        while coordinator.busy:
            if time.perf_counter() - started > 300:
                raise RuntimeError(f"GUI import timed out: {path.name}")
            app.processEvents()
            time.sleep(.002)
        if len(window.files) == before:
            raise RuntimeError(f"GUI did not register {path.name}")
        return {"elapsed_ms": round((time.perf_counter() - started) * 1000, 1),
                "registered": len(window.files) - before,
                "imports": [timing_fields(row) for row in log if row.startswith("Import timing")]}
    finally:
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()


def compare_graph(expected, actual, path="$"):
    if type(expected) is type(actual) and isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if key not in expected or key not in actual:
                yield f"{path}/{key}: missing key on one side"
            else:
                yield from compare_graph(expected[key], actual[key], f"{path}/{key}")
    elif isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            yield f"{path}: length {len(expected)} → {len(actual)}"
        for i, (left, right) in enumerate(zip(expected, actual)):
            yield from compare_graph(left, right, f"{path}/{i}")
    elif type(expected) is not type(actual) or expected != actual:
        yield f"{path}: {expected!r} → {actual!r}"


def run(args, samples, output_dir):
    from mf4_analyzer.io import import_process
    from mf4_analyzer.io.import_process import run_import

    if getattr(args, "worker_exe", None):
        # Same broker, but parsing runs in the packaged reader process.
        worker = str(args.worker_exe.resolve(strict=True))
        import_process._worker_command = lambda request: [
            worker, "--import-worker-request", str(request)]

    real = [(name, method, args.fixtures / name) for name, method in REAL + SUPPLEMENTAL]
    inputs = real + [(name, method, samples / name) for name, method in SYNTHETIC]
    if args.command == "gui" and args.recent:
        inputs = [item for item in inputs if item[:2] == ("testdoc/test1.mf4", "load_mf4")]
    if getattr(args, "match", None):
        inputs = [item for item in inputs if any(s in f"{item[1]}:{item[0]}" for s in args.match)]
    payload = {"missing": [f"{method}:{name}" for name, method, path in inputs if not path.is_file()],
               "samples": {}}
    if args.command in {"timing", "gui"}:
        payload["environment"] = {"platform": platform.platform(), "python": platform.python_version()}
        os.environ["TRACELAB_IMPORT_TIMINGS"] = "1"
    if args.command == "gui":
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from PyQt5.QtWidgets import QApplication
        from probe_can_log_open import _isolated_settings, _no_modal_dialogs

        app = QApplication([])
        _isolated_settings(output_dir)
        _no_modal_dialogs()
    with timing_log() as log:
        for name, method, path in inputs:
            if not path.is_file():
                continue
            key = f"{method}:{name}"
            print(key, file=sys.stderr, flush=True)
            if args.command in {"oracle", "compare"}:
                graph = GraphDigest(path).summarize(run_import(method, path))
                payload["samples"][key] = graph
                continue
            modes = (args.idle or ["cold", "light", "mdf"]) if args.command == "timing" else ["gui"]
            metrics = {}
            for mode in modes:
                if mode == "gui" and method == "load_mf4_native":
                    continue  # GUI uses the actual selected default route.
                runs = [gui_once(app, path, log, args.recent) if mode == "gui"
                        else broker_once(method, path, mode, log) for _ in range(args.reps)]
                elapsed = [row["elapsed_ms"] for row in runs]
                metrics[mode] = {"median_ms": statistics.median(elapsed),
                                 "slowest_ms": max(elapsed), "runs": runs}
            if metrics:
                payload["samples"][key] = metrics
    return payload


def write_payload(output, payload, *, compact):
    options = {"ensure_ascii": False, "sort_keys": True, "allow_nan": False}
    if compact:
        # One independent graph per line keeps generated evidence compact.
        missing = json.dumps(payload["missing"], **options)
        samples = ",\n".join(
            f"    {json.dumps(key, **options)}: {json.dumps(value, **options, separators=(',', ':'))}"
            for key, value in sorted(payload["samples"].items()))
        output.write_text(f'{{\n  "missing": {missing},\n  "samples": {{\n{samples}\n  }}\n}}\n',
                          encoding="utf-8")
    else:
        output.write_text(json.dumps(payload, **options, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("samples").add_argument("--out", type=Path, required=True)
    for name in ("oracle", "compare", "timing", "gui"):
        command = commands.add_parser(name)
        command.add_argument("--fixtures", type=Path, default=ROOT)
        command.add_argument("--samples", type=Path)
        if name == "compare":
            command.add_argument("reference", type=Path)
        else:
            command.add_argument("--out", type=Path)
        if name in {"timing", "gui"}:
            command.add_argument("--reps", type=int, default=5 if name == "timing" else 3)
            command.add_argument("--match", action="append", help="retain matching sample or method")
        if name == "timing":
            command.add_argument("--idle", choices=("cold", "light", "mdf"), action="append")
            command.add_argument("--worker-exe", type=Path,
                                 help="parse in this packaged TraceLab EXE of the same commit")
        if name == "gui":
            command.add_argument("--recent", action="store_true", help="open test1.mf4 after 40 s idle")
    args = parser.parse_args()
    if args.command == "samples":
        make_samples(args.out)
        return 0
    if getattr(args, "reps", 1) < 1:
        parser.error("--reps must be positive")
    args.fixtures = args.fixtures.resolve()
    keep = args.command != "compare" and args.out is None
    directory = tempfile.mkdtemp(prefix="tracelab-format-probe-") if keep else None
    with tempfile.TemporaryDirectory(prefix="tracelab-format-scratch-") as scratch:
        samples = args.samples.resolve() if args.samples else Path(scratch) / "samples"
        if not args.samples:
            make_samples(samples)
        payload = run(args, samples, scratch)
        if args.command == "compare":
            expected = json.loads(args.reference.read_text(encoding="utf-8"))
            differences = list(compare_graph(expected, payload))
            for difference in differences[:40]:
                print(difference, file=sys.stderr)
            print(f"{len(payload['samples'])} samples, {len(payload['missing'])} missing, "
                  f"{len(differences)} differences")
            return int(bool(differences))
        output = args.out or Path(directory) / f"{args.command}.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        write_payload(output, payload, compact=args.command == "oracle")
        print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
