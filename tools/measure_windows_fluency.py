"""Foreground Windows EXE benchmark for the 23-step fluency specification.

Run fluency_scene.py once in a new directory on a local disk. Example:
  python tools/measure_windows_fluency.py --exe PATH --scene DIR --out A1 --variant A --pair 1

For a separate native border measurement add --case resize, resize-empty or resize-fft
and --edge bottom. Add --capture-box L T R B in physical screen pixels only
for the independent image run. Inspect its resize.npz with fluency_resize.

This driver owns a single new instance. It records external image and message
timings, never assumes that a matching frame proves a calculation was accepted.
Keep the desktop free during the run. Use a new output directory per run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from fluency_capture import capture
from fluency_resize import drag_resize, EDGES
from fluency_win32 import (
    activate_new_window, click, client_box, focus, key, native_windows, preserved_settings,
    type_text, user32, wait_for,
)

CLOCK = time.perf_counter
MODES = ("频谱", "时频", "阶次", "频响", "时域")
COMPUTE = ("计算 FFT", "计算时频图", "计算阶次图", "计算频响")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read_controls(server, hwnd):
    server.stdin.write(f"{hwnd}\n")
    server.stdin.flush()
    rows = json.loads(server.stdout.readline())
    if not isinstance(rows, list):
        raise RuntimeError(rows)
    controls = {}
    for kind, name, x, y, width, height in rows:
        controls.setdefault((kind, name), (x, y, width, height))
    return controls


def center(rect):
    x, y, w, h = rect
    return round(x+w/2), round(y+h/2)


class Session:
    def __init__(self, proc, server, out, report):
        self.proc = proc
        self.server = server
        self.out = out
        self.report = report
        self.hwnd = None

    def window(self, title):
        if self.proc.poll() is not None:
            raise RuntimeError(f"Process exited {self.proc.returncode}")
        return next((h for h, text in native_windows(self.proc.pid)
                     if text == title), None)

    def controls(self):
        return read_controls(self.server, self.hwnd)

    def press(self, position):
        focus(self.hwnd)
        click(self.hwnd, *position)
        # Do not leave the pointer on a tool button while waiting for UIA.
        time.sleep(.08)
        left, top, _, _ = client_box(self.hwnd)
        user32.SetCursorPos(left+4, top+4)

    def screenshot(self, name):
        from PIL import ImageGrab
        focus(self.hwnd)
        frame = ImageGrab.grab(bbox=client_box(self.hwnd))
        frame.thumbnail((1100, 680))
        frame.save(self.out / f"{name}.png")

    def start(self, launched, project, case):
        self.hwnd = wait_for(lambda: next((h for h, text in native_windows(self.proc.pid)
                                         if "TraceLab v" in text), None), 60)
        hwnd = self.hwnd
        user32.ShowWindow(hwnd, 9)
        dpi = user32.GetDpiForWindow(hwnd)
        w, h = round(1458*dpi/96), round(880*dpi/96)
        if w+100 > user32.GetSystemMetrics(0) or h+100 > user32.GetSystemMetrics(1):
            raise RuntimeError("Display too small for benchmark window")
        user32.SetWindowPos(hwnd, -1, 60, 60, w, h, 0x0040)
        time.sleep(.3)
        activate_new_window(hwnd, self.proc.pid)
        self.report.update(dpi=dpi, box=client_box(hwnd))
        if case in ("empty", "batch"):
            time.sleep(1.8)
            return
        key(0x4F, ctrl=True)
        dialog = wait_for(lambda: next((h for h, text in native_windows(self.proc.pid)
                                       if h != hwnd and text), None), 12)
        focus(dialog)
        time.sleep(.3)
        type_text(str(project))
        self.report["launch_to_path_ms"] = (CLOCK()-launched)*1000
        time.sleep(.16)
        start = CLOCK()
        key(13)
        wait_for(lambda: project.name in dict(native_windows(self.proc.pid)).get(hwnd, ""), 60)
        self.report["project_title_ms"] = (CLOCK()-start)*1000
        time.sleep(1.15)
        activate_new_window(hwnd, self.proc.pid)

    def dialog(self, name, point, seconds):
        self.measure(name, point, seconds, dialog=True)
        handle = wait_for(lambda: self.window(name), 5)
        from PIL import ImageGrab
        focus(handle)
        image = ImageGrab.grab(bbox=client_box(handle))
        image.thumbnail((900, 640))
        image.save(self.out / f"{name}.png")
        user32.PostMessageW(handle, 16, 0, 0)
        wait_for(lambda: not self.window(name), 5)
        time.sleep(.3)

    def measure(self, name, point, seconds, dialog=False):
        focus(self.hwnd)
        user32.SetCursorPos(*point)
        time.sleep(.10)
        left, top, right, bottom = client_box(self.hwnd)
        width, height = right-left, bottom-top
        zone = (.42, .35, .58, .55) if dialog else (.21, .11, .78, .88)
        box = tuple(round(base+scale*portion) for base, scale, portion in zip(
            (left, top, left, top), (width, height, width, height), zone))
        record = capture(self.hwnd, box, lambda: click(self.hwnd, *point), seconds)
        number = len(self.report["steps"]) + 1
        # The desktop observer cannot verify Qt result bindings. A screenshot
        # or WM_NULL alone must never pass the formal 23-step acceptance gate.
        record.update(step=number, action=name, valid=False)
        self.report["steps"].append(record)
        print(number, name, record["ms"], record["changed"], flush=True)
        if not dialog:
            self.screenshot(str(number))

    def prepare(self, targets):
        for mode, name in zip(MODES, COMPUTE):
            self.press(targets[mode])
            time.sleep(1.05)
            controls = self.controls()
            button = controls["Button", name]
            if button[1]+button[3] >= client_box(self.hwnd)[3]-40*self.report["dpi"]/96:
                # The expanded spectrogram editor can extend below the fold.
                # Collapse only its parameters, without modifying any values.
                title = "时频参数" if mode == "时频" else "谱参数"
                self.press(center(controls["CheckBox", title]))
                time.sleep(.45)
                button = self.controls()["Button", name]
            if button[1]+button[3] >= client_box(self.hwnd)[3]:
                raise RuntimeError(f"{name} outside the visible area")
            self.press(center(button))
            time.sleep(1.45)
            self.screenshot("prepare-"+mode)
            if mode == "频谱":
                current = self.controls()
                targets[name] = center(current["Button", name])
                for text in ("Linear", "dB"):
                    targets[text] = center(current["CheckBox", text])
        self.press(targets["时域"])
        time.sleep(1.2)

    def run(self, case):
        if case in ("empty", "project"):
            return
        controls = self.controls()
        batch = center(controls["Button", "批处理"])
        if case == "batch":
            for _ in range(2):
                self.dialog("批处理分析", batch, 2.1)
            return
        targets = {mode: center(controls["CheckBox", mode]) for mode in MODES}
        if case == "cycle":
            for mode in MODES:
                self.press(targets[mode])
                time.sleep(1.1)
            for _ in range(2):
                self.dialog("批处理分析", batch, 2.1)
            return
        dpi = self.report["dpi"]
        width, height = round(1458*dpi/96), round(880*dpi/96)
        prep_height = min(user32.GetSystemMetrics(1)-180, round(1230*dpi/96))
        if prep_height > height:
            user32.SetWindowPos(self.hwnd, -1, 60, 60, width, prep_height, 0x0040)
            time.sleep(.35)
        self.prepare(targets)
        if prep_height > height:
            user32.SetWindowPos(self.hwnd, -1, 60, 60, width, height, 0x0040)
            time.sleep(.6)
        controls = self.controls()
        for index in (2, 1)*3:
            name = f"View {index}"
            self.measure(name, center(controls["TabItem", name]), .85)
        controls = self.controls()
        if ("TreeItem", "channel4") not in controls:
            x, y, _, h = controls["TreeItem", "ramp"]
            self.press((round(x-h*.4), round(y+h/2)))
            time.sleep(.4)
            controls = self.controls()
        x, y, _, h = controls["TreeItem", "channel4"]
        for _ in range(4):
            self.measure("channel4", (round(x+h*.58), round(y+h/2)), .55)
        for name in ("叠加", "分屏"):
            self.measure(name, center(controls["CheckBox", name]), 1.35)
        self.measure("频谱", targets["频谱"], 1.1)
        for name in ("计算 FFT", "计算 FFT", "dB", "Linear"):
            self.measure(name, targets[name], 1.25)
        for mode in MODES[1:]:
            self.measure(mode, targets[mode], 1.3)
        # On the time toolbar the options glyph is adjacent to Save and
        # has no accessible text. Derive its center from that button's rect.
        x, y, w, h = self.controls()["Button", "Save"]
        self.dialog("图表选项", (round(x-w*.55), round(y+h/2)), 1.25)
        self.dialog("批处理分析", batch, 2.1)

    def close(self):
        if self.proc.poll() is not None:
            return
        if self.hwnd:
            user32.PostMessageW(self.hwnd, 16, 0, 0)
        deadline = CLOCK()+12
        while self.proc.poll() is None and CLOCK()<deadline:
            prompt = next((h for h, title in native_windows(self.proc.pid)
                           if title in ("未保存的项目", "关闭项目")), None)
            if prompt:
                focus(prompt)
                controls = read_controls(self.server, prompt)
                discard = next(rect for (kind, name), rect in controls.items()
                               if kind == "Button" and name.startswith("不保存"))
                click(prompt, *center(discard))
                break
            time.sleep(.1)
        self.proc.wait(timeout=12)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--variant", choices=("A", "B"), required=True)
    parser.add_argument("--pair", type=int, required=True)
    parser.add_argument("--case", choices=("empty", "project", "batch", "cycle", "full",
                                           "resize", "resize-empty", "resize-fft"),
                        default="full")
    parser.add_argument("--edge", choices=EDGES, default="bottom")
    parser.add_argument("--distance", type=int, default=180, help="Physical pixels, positive inward")
    parser.add_argument("--capture-box", type=int, nargs=4, metavar=("L", "T", "R", "B"))
    parser.add_argument("--resize-theme", choices=("precision_light", "graphite"))
    args = parser.parse_args()
    resize = args.case.startswith("resize")
    if (args.capture_box or args.resize_theme) and not resize:
        parser.error("--capture-box and --resize-theme require a resize case")
    exe = args.exe.resolve(strict=True)
    scene = args.scene.resolve(strict=True)
    out = args.out.resolve()
    project = scene/"ramp.tlproj"
    data = scene/"ramp.csv"
    if digest(data) != "02e2b42211b24d1f4489a28931fa0fde7ae7fa91865747a753f202c54a1cd1e6":
        parser.error("Use the generated fluency scene")
    out.mkdir(parents=True, exist_ok=False)
    report = dict(run_id=out.name, variant=args.variant, pair=args.pair,
                  case=args.case, clock="perf_counter", status="unverified",
                  exe=digest(exe), project=digest(project), steps=[])
    env = dict(os.environ, TRACELAB_LOG_DIR=str(out), TRACELAB_THEME=args.resize_theme or "precision_light",
               TRACELAB_IMPORT_TIMINGS="1", TRACELAB_STARTUP_TIMING="1",
               TRACELAB_STARTUP_PERF_DIR=str(out), TRACELAB_STARTUP_RUN_ID="startup")
    command = ["powershell.exe", "-NoProfile", "-File",
               str(Path(__file__).with_name("fluency_controls.ps1"))]
    try:
        with preserved_settings(exe.stem), subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
        ) as server:
            launched = CLOCK()
            proc = subprocess.Popen([str(exe)], cwd=exe.parent, env=env)
            report["pid"] = proc.pid
            session = Session(proc, server, out, report)
            try:
                session.start(launched, project, "empty" if args.case == "resize-empty" else args.case)
                if resize:
                    report["theme"] = env["TRACELAB_THEME"]
                    if args.case == "resize-fft":
                        session.press(center(session.controls()["CheckBox", "频谱"]))
                        time.sleep(1.2)
                        session.press(center(session.controls()["Button", "计算 FFT"]))
                        # Record the request only. Confirm the resulting plot
                        # separately, without capturing on the timing path.
                        time.sleep(4)
                    report["drag"] = drag_resize(
                        session.hwnd, args.edge, distance=args.distance, tail=1.02,
                        capture_box=args.capture_box,
                        frames_path=out / "resize.npz" if args.capture_box else None,
                    )
                    if not report["drag"]["valid"]:
                        report["status"] = "failed"
                else:
                    session.run(args.case)
            except Exception:
                if not resize and session.hwnd and user32.GetForegroundWindow() == session.hwnd:
                    session.screenshot("error")
                raise
            finally:
                try:
                    session.close()
                finally:
                    report["exit_code"] = proc.poll()
                    if proc.returncode != 0:
                        report["status"] = "failed"
    except Exception as exc:
        report["error"] = repr(exc)
        raise
    finally:
        (out/"run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    print(out, report["status"], report.get("exit_code"))
    return int(report["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
