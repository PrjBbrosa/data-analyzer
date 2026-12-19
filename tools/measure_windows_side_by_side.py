"""Windows foreground switch diagnostics, run from the checkout on a test PC.

python -m tools.side_switch_scene NEW_DIRECTORY
python -m tools.measure_windows_side_by_side run --exe PATH --project NEW_DIRECTORY/W0-time.tlproj
    --region 280 90 1350 830 --hz 60 --out A1 --package Full --variant A --pair 1
python -m tools.measure_windows_side_by_side report A1/run.json B1/run.json

Run each command on one line. Use a fresh output folder. The initial run
maximizes the EXE. Supply actual chart bounds in client pixels, excluding the
sidebars. Use --fixed to size the window manually before confirming. Leave
the foreground unobscured. Use a test project only. Explicitly compute both
views in each analysis via the normal UI and confirm the reference images.

An optional separate --action trial sends one real gesture at --at ms from
navigation, e.g. --only time fft --action wheel --side B1 --at 200. Use a
pilot time plus 0/50/150/300 ms. Keep the chart centre clear and verify the
response separately. The output includes absolute input times to correlate
with an independent recording. GDI does not count presented frames, prove
Qt bindings, or generate a queue receipt. These runs remain unverified.
"""

from __future__ import annotations

import argparse
import ctypes as ct
import hashlib
import json
import math
import platform
import subprocess
import threading
import time
from collections import defaultdict
from pathlib import Path

from tools.fluency_capture import _grid
from tools.side_switch_metrics import classifier, compare, evaluate
from tools.side_switch_scene import SCENES, SECTIONS, routes

CLOCK = time.perf_counter
LABELS = dict(zip(SECTIONS, ("时域", "频谱", "时频", "阶次", "频响")))
SIZE = 256


def physical_box(client, region):
    left, top, right, bottom = client
    x, y, r, b = region
    if not (0 <= x < r <= right - left and 0 <= y < b <= bottom - top):
        raise ValueError("Region outside physical client area")
    return left + x, top + y, left + r, top + b


def _digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _point(w, hwnd, xy):
    """Preposition and verify native ownership outside the timed click."""
    p = w.wt.POINT()
    if not w._move(*xy) or not w._cursor_position(ct.byref(p)) or (p.x, p.y) != xy:
        raise RuntimeError("Cursor not positioned")
    if w._ancestor(w._window_at(p), 2) != hwnd:
        raise RuntimeError("Unowned point")


def _mouse(w, *events):
    w._send([w._Input(0, w._Value(mouse=w._Mouse(flags=f, data=d))) for f, d in events])


def _gesture(w, hwnd, xy, action):
    start = CLOCK()
    _point(w, hwnd, xy)
    if action == "wheel":
        start = CLOCK()
        _mouse(w, (0x0800, 120))
    elif action == "drag":
        start = CLOCK()
        _mouse(w, (2, 0))
        try:
            for dx in (4, 8, 12, 16):
                _point(w, hwnd, (xy[0] + dx, xy[1]))
                time.sleep(0.008)
        finally:
            _mouse(w, (4, 0))
    return start, CLOCK()


def _sample(w, hwnd, frame, ping, point, box, args):
    _point(w, hwnd, point)
    time.sleep(0.10)
    pings, images = [], []
    stop = threading.Event()

    def heartbeat():
        while not stop.is_set():
            t = CLOCK()
            ok = ping(hwnd)
            pings.append((t, (CLOCK() - t) * 1000, ok))
            stop.wait(0.008)

    thread = threading.Thread(target=heartbeat, daemon=True)
    thread.start()
    try:
        initial = frame()
        _point(w, hwnd, point)
        gesture = None
        start = CLOCK()
        _mouse(w, (2, 0), (4, 0))
        while CLOCK() - start < 2.05:
            if args.action and not gesture and 1000 * (CLOCK() - start) >= args.at:
                x = round(box[0] + (box[2] - box[0]) * (0.25 if args.side == "A1" else 0.75))
                y = (box[1] + box[3]) // 2
                a, b = _gesture(w, hwnd, (x, y), args.action)
                gesture = {
                    "start_ms": (a - start) * 1000,
                    "last_ms": (b - start) * 1000,
                    "action": args.action,
                    "side": args.side,
                }
            data = frame()
            images.append(((CLOCK() - start) * 1000, data))
            if w.user32.GetForegroundWindow() != hwnd:
                raise RuntimeError("Test window lost focus")
            time.sleep(0.005)
    finally:
        stop.set()
        thread.join(5.1)
    if thread.is_alive():
        raise TimeoutError("Heartbeat still running")
    return (
        start,
        initial,
        images,
        [(1000 * (t - start), ms, ok) for t, ms, ok in pings if t >= start],
        gesture,
    )


def _targets(server, hwnd):
    server.stdin.write(f"{hwnd}\n")
    server.stdin.flush()
    rows = json.loads(server.stdout.readline())
    if not isinstance(rows, list):
        raise TypeError(rows)
    return {
        name: (round(x + width / 2), round(y + height / 2))
        for kind, name, x, y, width, height in rows
        if kind == "CheckBox"
    }


def _confirm(prompt, w, hwnd, pid):
    if input(prompt + " Type READY and return to the test window: ") != "READY":
        raise InterruptedError("Not confirmed")
    w.wait_for(lambda: w.user32.GetForegroundWindow() == hwnd, 60)
    w.focus(hwnd)
    w._require_foreground(hwnd, pid)


def _run(w, hwnd, pid, server, args, report):
    from PIL import Image

    if not args.fixed:
        w.user32.ShowWindow(hwnd, 3)
    _confirm(f"Open {args.project}. Compute each side and verify focus {args.focus}.", w, hwnd, pid)
    client = w.client_box(hwnd)
    box = physical_box(client, args.region)
    report.update(
        dpi=w.user32.GetDpiForWindow(hwnd),
        box=client,
        region=args.region,
        sizing="fixed" if args.fixed else "maximized",
        focus=args.focus,
    )
    path = routes(args.project.stem)
    if args.only:
        if tuple(args.only) not in path:
            raise ValueError("Not a timed route in this project")
        path = [tuple(args.only)]

    def verify():
        w._require_foreground(hwnd, pid)
        if args.project.name not in dict(w.native_windows(pid)).get(hwnd, ""):
            raise RuntimeError("Test project changed")
        if w.client_box(hwnd) != client or w.user32.GetDpiForWindow(hwnd) != report["dpi"]:
            raise RuntimeError("Changed geometry or DPI")
        for x in (box[0], (box[2] + box[0]) // 2, box[2] - 1):
            for y in (box[1], (box[3] + box[1]) // 2, box[3] - 1):
                if w._ancestor(w._window_at(w.wt.POINT(x, y)), 2) != hwnd:
                    raise RuntimeError("Chart obscured")

    def show(key):
        verify()
        w.click(hwnd, *_targets(server, hwnd)[LABELS[key]])
        time.sleep(1.5)
        verify()

    def save(name, image):
        Image.fromarray(image[:, :, ::-1]).save(args.out / f"{name}.png")

    with _grid(box, size=SIZE) as (frame, ping):
        refs = {}
        for dst in sorted({d for _, d in path}):
            show(dst)
            refs[dst] = frame()
            save(dst, refs[dst])
        _confirm(f"Check reference images in {args.out} for the correct two panes.", w, hwnd, pid)
        regions = [(0, 0, SIZE // 2, SIZE), (SIZE // 2, 0, SIZE, SIZE)]
        for cycle in range(-1, args.cycles):
            for src, dst in path:
                show(src)
                op = f"{args.out.name}-{cycle}-{src}-{dst}"
                target = _targets(server, hwnd)[LABELS[dst]]
                start, old, images, pings, gesture = _sample(w, hwnd, frame, ping, target, box, args)
                verify()
                check = classifier(old, refs[dst], regions)
                frames = [
                    (t, None, check(img)) for t, img in images if not gesture or t < gesture["start_ms"]
                ]
                row = {
                    "op": op,
                    "source": src,
                    "target": dst,
                    "cycle": cycle,
                    "t0": start,
                    "frames": frames,
                    "period_ms": 1000 / args.hz,
                    "presented": False,
                    "pings": pings,
                    "gesture": gesture,
                    "ping_ms": [ms for t, ms, _ in pings if t < 2000],
                }
                row.update(evaluate(row))
                if any(not ok for _, _, ok in pings):
                    row["status"] = "failed"
                    row["failures"].append("message_timeout")
                report["rows"].append(row)
                save(op + "-source", old)
                save(op + "-end", images[-1][1])
                if gesture:
                    row["gesture_frames_ms"] = []
                    for t, img in images:
                        if 0 <= t - gesture["start_ms"] <= 250:
                            row["gesture_frames_ms"].append(t)
                            save(f"{op}-gesture-{t:.2f}", img)
                seen = set()
                for (_, _, labels), (_, img) in zip(frames, images):
                    if tuple(labels) not in seen:
                        seen.add(tuple(labels))
                        save(op + "-" + "-".join(labels), img)
                print(op, row["visible_ms"], row["status"], flush=True)


def live(args):
    from tools import fluency_win32 as w

    exe = args.exe.resolve(strict=True)
    project = args.project.resolve(strict=True)
    if project.stem not in SCENES or project.suffix != ".tlproj":
        raise ValueError("Use a generated test project")
    data = project.with_name("side.csv" if project.stem.startswith("W0") else "ramp.csv")
    report = {
        "machine": platform.node(),
        "os": platform.platform(),
        "project": _digest(project),
        "data": _digest(data),
        "exe": _digest(exe),
        "scene": project.stem,
        "package": args.package,
        "hz": args.hz,
        "variant": args.variant,
        "pair": args.pair,
        "clock": "perf_counter",
        "rows": [],
        "status": "unverified",
    }
    args.out.mkdir(parents=True, exist_ok=False)
    command = [
        "powershell.exe",
        "-NoProfile",
        "-File",
        str(Path(__file__).with_name("fluency_controls.ps1")),
    ]
    try:
        with (
            w.preserved_settings(exe.stem),
            subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf8",
                creationflags=subprocess.CREATE_NO_WINDOW,
            ) as server,
        ):
            proc = subprocess.Popen([str(exe)], cwd=exe.parent)
            try:
                hwnd = w.wait_for(
                    lambda: next((h for h, t in w.native_windows(proc.pid) if "TraceLab v" in t), None),
                    60,
                )
                _run(w, hwnd, proc.pid, server, args, report)
            finally:
                if proc.poll() is None:
                    print("Close the test EXE without saving.", flush=True)
                report["exit_code"] = proc.wait(timeout=120)
                if proc.returncode:
                    report["status"] = "failed"
    except Exception as error:
        report["error"] = repr(error)
        raise
    finally:
        (args.out / "run.json").write_text(json.dumps(report, indent=2), encoding="utf8")


def summarize(runs):
    groups = defaultdict(list)
    issues = []
    for run in runs:
        if run.get("error") or run.get("exit_code") != 0:
            issues.append(
                {
                    "variant": run["variant"],
                    "pair": run["pair"],
                    "error": run.get("error"),
                    "exit_code": run.get("exit_code"),
                }
            )
            continue
        for row in run["rows"]:
            if row["cycle"] < 0:
                continue
            gesture = row.get("gesture") or {}
            key = [
                run[k]
                for k in (
                    "machine",
                    "os",
                    "package",
                    "scene",
                    "project",
                    "data",
                    "dpi",
                    "sizing",
                    "box",
                    "region",
                    "hz",
                )
            ]
            key += [
                run.get("focus"),
                row["source"],
                row["target"],
                gesture.get("action"),
                gesture.get("side"),
            ]
            groups[json.dumps(key)].append(
                dict(row, variant=run["variant"], pair=run["pair"], exe=run.get("exe"))
            )
    failed = any(i["exit_code"] not in (None, 0) for i in issues)
    failed |= any(r["status"] == "failed" for rows in groups.values() for r in rows)
    return {
        "status": "failed" if failed else "unverified",
        "issues": issues,
        "groups": {k: compare(v) for k, v in groups.items()},
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="cmd", required=True)
    report = commands.add_parser("report")
    report.add_argument("files", nargs="+", type=Path)
    run = commands.add_parser("run")
    for key in ("exe", "project", "out"):
        run.add_argument("--" + key, type=Path, required=True)
    run.add_argument("--package", choices=("Full", "Lite"), required=True)
    run.add_argument("--pair", type=int, required=True)
    run.add_argument("--variant", choices=("A", "B"), required=True)
    run.add_argument("--region", type=int, nargs=4, required=True)
    run.add_argument("--hz", type=float, required=True)
    run.add_argument("--fixed", action="store_true")
    run.add_argument("--focus", choices=("A1", "B1"), default="A1")
    run.add_argument("--cycles", type=int, default=4)
    run.add_argument("--only", choices=SECTIONS, nargs=2)
    run.add_argument("--action", choices=("wheel", "drag", "cursor"))
    run.add_argument("--side", choices=("A1", "B1"), default="A1")
    run.add_argument("--at", type=float, default=200)
    args = parser.parse_args()
    if args.cmd == "report":
        print(
            json.dumps(
                summarize([json.loads(p.read_text(encoding="utf8")) for p in args.files]),
                indent=2,
                allow_nan=False,
            )
        )
    elif (
        args.pair < 1
        or args.cycles < 1
        or not math.isfinite(args.hz)
        or args.hz <= 0
        or (args.action and (not args.only or not 0 <= args.at <= 1500))
    ):
        parser.error("Use positive pair/cycles/hz and --only with gesture --at 0..1500")
    else:
        live(args)


if __name__ == "__main__":
    main()
