"""Foreground Windows EXE benchmark for the 23-step fluency specification.

Run fluency_scene.py once in a new directory on a local disk. Example:
  python tools/measure_windows_fluency.py --exe PATH --scene DIR --out A1 --variant A --pair 1

For a separate native border measurement add --case resize, resize-empty or resize-fft
and --edge bottom. Add --capture-box L T R B in physical screen pixels only
for the independent image run. Inspect its resize.npz with fluency_resize.

To measure the source tree instead of a package, pass its interpreter as --exe and
the launcher script as --launcher. The interpreter needs a file name of its own
(copy python.exe), because the driver refuses to run while that name is in use.
--fit shrinks the window on displays smaller than the standard benchmark size.

--case open drops files as described by --steps, a JSON file written by
measure_windows_machine.py, and reads the times from TraceLab's own log. A file that
fails is recorded with its reason, its message is closed, and the next one follows.

This driver owns a single new instance. It records external image and message
timings, never assumes that a matching frame proves a calculation was accepted, so
"valid" stays False for the 23 steps. "ok" of an opened file is confirmed by the log.
If the instance does not close, only that process and its children are ended.
Keep the desktop free during the run. Use a new output directory per run.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

from fluency_capture import capture
from fluency_log import open_outcome, reader_facts
from fluency_process import Owned, current, import_folders
from fluency_resize import drag_resize, EDGES
from fluency_win32 import (
    _ancestor, _window_at, activate_new_window, click, client_box, focus, key, native_windows,
    type_text, user32, wait_for, wt,
)
from measure_settings import Registry, roots, write_backup

HERE = Path(__file__).resolve().parent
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


class Dropper:
    """The drag source in its own process, ready before the window appears."""

    def __init__(self):
        self.start()

    def start(self):
        self.proc = subprocess.Popen(
            [sys.executable, str(HERE/"fluency_drop.py")], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True, encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW)
        self.answers = queue.Queue()
        threading.Thread(target=self.read, args=(self.proc.stdout, self.answers), daemon=True).start()
        self.answer(30)

    @staticmethod
    def read(stream, answers):
        for line in stream:
            answers.put(json.loads(line))
        answers.put(None)

    def answer(self, seconds):
        try:
            answer = self.answers.get(timeout=seconds)
        except queue.Empty:
            answer = None
        return answer

    def drop(self, paths, x, y, hover):
        request = {"paths": [str(path) for path in paths], "x": x, "y": y, "hover": hover}
        self.proc.stdin.write(json.dumps(request)+"\n")
        self.proc.stdin.flush()
        answer = self.answer(hover+45)
        if answer is None or answer.get("returned") is False:
            self.stop()  # It still waits for the target. Our own process.
            self.start()
        return answer or {"error": "拖放程序没有响应"}

    def stop(self):
        self.proc.kill()
        self.proc.wait(10)


class Session:
    def __init__(self, proc, server, out, report, fit=False, images=True, dropper=None,
                 windows=None, owned=None):
        self.dropper = dropper
        self.windows = windows
        self.owned = owned
        self.resident = False
        self.fit = fit
        self.images = images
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

    def place(self, height):
        """Size the window to the benchmark width and a logical height."""
        dpi = self.report["dpi"]
        w, h = round(1458*dpi/96), round(height*dpi/96)
        x = y = 60
        screen = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        if w+100 > screen[0] or h+100 > screen[1]:
            if not self.fit:
                raise RuntimeError("Display too small for benchmark window")
            # The topmost window may cover the taskbar. Keep the right border
            # on screen, so that the resize case can grab it.
            x = y = 0
            w, h = min(w, screen[0]-20), min(h, screen[1])
        user32.SetWindowPos(self.hwnd, -1, x, y, w, h, 0x0040)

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
        self.appeared = time.time()
        self.report["dpi"] = user32.GetDpiForWindow(hwnd)
        if case == "open":
            # Only keep it on top. The first file follows at once.
            user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0043)  # NOSIZE, NOMOVE, SHOWWINDOW
            return
        user32.ShowWindow(hwnd, 9)
        self.place(880)
        time.sleep(.3)
        activate_new_window(hwnd, self.proc.pid)
        self.report["box"] = client_box(hwnd)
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

    def dialogs(self):
        """Titled windows with a caption in front of the main window."""
        return [(handle, title) for handle, title in native_windows(self.proc.pid)
                if handle != self.hwnd and title
                and user32.GetWindowLongW(wt.HWND(handle), -16) & 0xC00000 == 0xC00000]

    def dismiss(self, seconds):
        """Ask every message window to close, as its close button does.

        Waits up to seconds for the first one, and up to 6 s for them to go.
        """
        closed = []
        first = CLOCK()+seconds
        last = None
        while CLOCK() < (last or first):
            open_now = self.dialogs()
            if not open_now and closed:
                time.sleep(.4)
                if not self.dialogs():
                    break
                continue
            for handle, title in open_now:
                last = last or CLOCK()+6
                if title not in closed:
                    closed.append(title)
                user32.PostMessageW(handle, 16, 0, 0)
            time.sleep(.3)
        return closed

    def log(self):
        path = self.out/"tracelab.log"
        return path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""

    def readers(self):
        """{pid: MiB} of the import reader. Everything seen is recorded as ours."""
        found = {}
        for pid, created in self.windows.children(self.proc.pid).items():
            self.owned.add(pid, created)
            # The start panel is a child too. The source run uses the module name.
            command = self.windows.command(pid)
            if "--import-worker-request" in command or "import_worker" in command:
                found[pid] = self.windows.working_set_mib(pid) or 0
        return found

    def idle(self, seconds):
        """Leave the window alone until its reader has reached its idle state.

        Older releases end the reader 30 s after it became ready. Once a reader
        has outlived the full wait, later waits in this session can be short.
        """
        full = not self.resident
        start = CLOCK()
        while True:
            time.sleep(.5)
            waited = CLOCK()-start
            found = self.readers()
            if waited >= (seconds if full else min(seconds, 4)) or (full and waited >= 20 and not found):
                break
        if full and found:
            self.resident = True
        return {"s": round(waited, 1), "reader_alive": bool(found),
                "reader_mib": max(found.values(), default=None)}

    def reachable(self, point):
        return _ancestor(_window_at(wt.POINT(*point)), 2) == self.hwnd

    def drop(self, paths, hover):
        if self.dialogs():
            self.dismiss(0.1)
        left, top, right, bottom = client_box(self.hwnd)
        point = (left+right)//2, (top+bottom)//2
        wait_for(lambda: self.reachable(point), 15)  # The start panel may still cover it.
        return self.dropper.drop(paths, *point, hover)

    def choose_dbc(self, dialog):
        """Press the preselected set's button, and return the click time."""
        controls = read_controls(self.server, dialog)
        # Windows may refuse to bring it forward for us; then its title bar is clicked.
        activate_new_window(dialog, self.proc.pid)
        time.sleep(.6)  # Windows holds the window for a moment after a title bar click.
        clicked = time.time()
        click(dialog, *center(controls["Button", "打开"]))
        return clicked

    def await_open(self, names, released, seconds, choose):
        """Wait for the log. Returns its outcome, with the time spent on a choice."""
        deadline = released+seconds
        seen = None
        choice = 0
        while True:
            outcome = open_outcome(self.log(), names, released)
            if outcome and outcome["state"] == "failed" and not outcome["reason"]:
                time.sleep(.5)  # The reason is written right after the first line.
                outcome = open_outcome(self.log(), names, released)
            if outcome:
                break
            if self.proc.poll() is not None:
                return failure("exited", f"TraceLab 已退出，退出码 {self.proc.returncode}")
            now = time.time()
            if now > deadline:
                return failure("no_result", f"{seconds:g} 秒内没有打开")
            dialogs = self.dialogs()
            if dialogs and choose and dialogs[0][1] == "选择 DBC" and not choice:
                try:
                    choice = self.choose_dbc(dialogs[0][0])-now
                except UNREACHABLE as exc:
                    return failure("dialog", f"没能在“选择 DBC”里点“打开”：{exc!r}")
                continue
            seen = (seen or now) if dialogs else None
            if dialogs and now-seen > 3:
                return failure("dialog", f"出现窗口“{dialogs[0][1]}”")
            time.sleep(.02 if choose else .05)
        if choice and outcome["state"] == "opened":
            outcome.update(ms=round(outcome["ms"]-choice*1000, 1), choice_ms=round(choice*1000, 1))
        return outcome

    def open_step(self, step):
        """One measurement. Never raises for a file that cannot be opened."""
        record = {key: step[key] for key in ("scenario", "sample", "hover")}
        record.update(step=len(self.report["steps"])+1, ok=False, drops=[])
        self.report["steps"].append(record)
        if step["idle"]:
            record["idle"] = self.idle(step["idle"])
        record["free_mib"] = self.windows.free_memory_mib()
        # The spare is a different copy, so a late first drop cannot be mistaken for it.
        for paths in filter(None, (step["files"], step["spare"])):
            try:
                answer = self.drop(paths, step["hover"])
            except UNREACHABLE as exc:
                outcome = failure("drop", f"窗口被挡住或没有响应，没有拖放：{exc!r}")
                continue
            record["drops"].append(answer)
            if answer.get("accepted"):
                record["window_age_s"] = round(answer["released"]-self.appeared, 2)
                outcome = self.await_open([Path(path).name for path in paths], answer["released"],
                                          step["timeout"], step["choose_dbc"])
                break
            outcome = failure("drop", drop_problem(answer))
        record.update(outcome, ok=outcome["state"] == "opened")
        if not record["ok"]:
            # The DBC window may list the person's own sets.
            if self.images and not step["choose_dbc"]:
                self.grab(f"failed-{record['step']}")
            record["closed"] = self.dismiss(10 if outcome["code"] not in ("drop", "exited") else .5)
        else:
            record["reader_mib"] = max(self.readers().values(), default=None)
        print(record["scenario"], record["sample"], record.get("ms"), record.get("reason", ""), flush=True)
        return record

    def open_files(self, plan):
        stop = CLOCK()+plan["idle_until_s"]
        for step in plan["steps"]:
            if step["idle"] and CLOCK() > stop:
                self.report["skipped"].append([step["scenario"], step["sample"]])
                continue
            record = self.open_step(step)
            self.save()
            if record.get("code") == "exited" or not record["ok"] and plan["stop_on_failure"]:
                break

    def save(self):
        """Keep what is done, in case this driver itself is stopped."""
        (self.out/"run.json").write_text(json.dumps(self.report, ensure_ascii=False, indent=2),
                                         encoding="utf-8")

    def grab(self, name):
        """What the screen shows there now, without changing the focus."""
        from PIL import ImageGrab
        frame = ImageGrab.grab(bbox=client_box(self.hwnd))
        frame.thumbnail((1100, 680))
        frame.save(self.out / f"{name}.png")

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
        prep_height = min(user32.GetSystemMetrics(1)*96/dpi-180*96/dpi, 1230)
        if prep_height > 880:
            self.place(prep_height)
            time.sleep(.35)
        self.prepare(targets)
        if prep_height > 880:
            self.place(880)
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
        # The options glyph has no accessible text. It is the last tool before
        # the separator and the copy button; older versions had Save next to it.
        controls = self.controls()
        if ("Button", "复制为图片") in controls:
            x, y, w, h = controls["Button", "复制为图片"]
            options = round(x-w), round(y+h/2)
        else:
            x, y, w, h = controls["Button", "Save"]
            options = round(x-w*.55), round(y+h/2)
        self.dialog("图表选项", options, 1.25)
        self.dialog("批处理分析", batch, 2.1)

    def close(self):
        """Close the window normally. Raises TimeoutExpired if it stays open."""
        if self.proc.poll() is not None:
            return
        deadline = CLOCK()+15
        asked = {}
        discarded = False
        while self.proc.poll() is None and CLOCK() < deadline:
            dialogs = self.dialogs()
            prompt = next((h for h, title in native_windows(self.proc.pid)
                           if title in ("未保存的项目", "关闭项目")), None)
            if prompt and not discarded:
                activate_new_window(prompt, self.proc.pid)
                controls = read_controls(self.server, prompt)
                discard = next(rect for (kind, name), rect in controls.items()
                               if kind == "Button" and name.startswith("不保存"))
                click(prompt, *center(discard))
                discarded = True
            # A message in front keeps the main window from closing, so it goes first.
            for handle in ([h for h, _ in dialogs if h != prompt] or
                           [self.hwnd] * bool(self.hwnd and not prompt)):
                if CLOCK()-asked.get(handle, 0) > 3:
                    asked[handle] = CLOCK()
                    user32.PostMessageW(handle, 16, 0, 0)
            time.sleep(.1)
        self.proc.wait(timeout=5)


# What the Windows helpers raise when a window is gone, covered or not in front.
UNREACHABLE = (TimeoutError, RuntimeError, OSError, LookupError, ValueError)


def failure(code, reason):
    return {"state": "failed", "code": code, "reason": reason}


def drop_problem(answer):
    if "released" not in answer:
        return answer.get("error") or "按下鼠标后拖动没有开始，已重试一次"
    if not answer.get("returned"):
        return "松手后 TraceLab 没有响应"
    return "TraceLab 没有接收拖入的文件"


def finish(session, windows, owned, folders, report):
    """Close TraceLab, or end the processes this run started. Then look for leftovers."""
    proc = session.proc
    for pid, created in windows.children(proc.pid).items():
        owned.add(pid, created)
    report["ended"] = "closed"
    try:
        session.close()
    except (*UNREACHABLE, subprocess.TimeoutExpired, StopIteration) as exc:
        report["close_problem"] = repr(exc)
    finally:
        if proc.poll() is None:
            report["ended"] = "forced"
            proc.kill()  # Uses the handle of our own child.
            proc.wait(10)
    report["exit_code"] = proc.returncode
    time.sleep(1)
    report["leftover_processes"] = len(owned.alive())
    owned.end()
    report["leftover_folders"] = len(import_folders()-folders)


@contextmanager
def restored_settings(stem, out, report):
    """Give every run the same settings, and put them back after it."""
    registry = Registry()
    busy = registry.in_use([stem])
    if busy:
        raise RuntimeError(busy)
    paths = roots([stem])
    before = registry.read(paths)
    try:
        yield
    finally:
        if registry.in_use([stem]):
            # Our own process is gone, so this one belongs to the person.
            write_backup(out/"settings-backup.json", paths, before)
            report["settings"] = "busy"
        else:
            registry.write(paths, before)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--launcher", type=Path, help="Source launcher run by --exe")
    parser.add_argument("--fit", action="store_true", help="Shrink the window to a small display")
    parser.add_argument("--scene", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--variant", choices=("A", "B"), required=True)
    parser.add_argument("--pair", type=int, required=True)
    parser.add_argument("--case", choices=("empty", "project", "batch", "cycle", "full",
                                           "resize", "resize-empty", "resize-fft", "open"),
                        default="full")
    parser.add_argument("--steps", type=Path, help="Plan for --case open")
    parser.add_argument("--no-images", action="store_true", help="No screenshots of failed files")
    parser.add_argument("--edge", choices=EDGES, default="bottom")
    parser.add_argument("--distance", type=int, default=180, help="Physical pixels, positive inward")
    parser.add_argument("--capture-box", type=int, nargs=4, metavar=("L", "T", "R", "B"))
    parser.add_argument("--resize-theme", choices=("precision_light", "graphite"))
    args = parser.parse_args()
    resize = args.case.startswith("resize")
    if (args.capture_box or args.resize_theme) and not resize:
        parser.error("--capture-box and --resize-theme require a resize case")
    if (args.case == "open") != bool(args.steps):
        parser.error("--case open and --steps belong together")
    exe = args.exe.resolve(strict=True)
    target = [str(exe)]
    if args.launcher:
        target.append(str(args.launcher.resolve(strict=True)))
    scene = args.scene.resolve(strict=True)
    out = args.out.resolve()
    project = scene/"ramp.tlproj"
    data = scene/"ramp.csv"
    if digest(data) != "02e2b42211b24d1f4489a28931fa0fde7ae7fa91865747a753f202c54a1cd1e6":
        parser.error("Use the generated fluency scene")
    out.mkdir(parents=True, exist_ok=False)
    report = dict(run_id=out.name, variant=args.variant, pair=args.pair,
                  case=args.case, clock="perf_counter", status="unverified",
                  exe=digest(exe), source=bool(args.launcher), project=digest(project), steps=[],
                  skipped=[])
    env = dict(os.environ, TRACELAB_LOG_DIR=str(out), TRACELAB_THEME=args.resize_theme or "precision_light",
               TRACELAB_IMPORT_TIMINGS="1", TRACELAB_STARTUP_TIMING="1",
               TRACELAB_STARTUP_PERF_DIR=str(out), TRACELAB_STARTUP_RUN_ID="startup")
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(Path(__file__).with_name("fluency_controls.ps1"))]
    windows = current()
    owned = Owned(out/"owned.json", windows)
    folders = import_folders()
    dropper = None
    try:
        if args.case == "open":
            dropper = Dropper()
        with restored_settings(exe.stem, out, report), subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
        ) as server:
            report["free_mib"] = windows.free_memory_mib()
            launched = CLOCK()
            proc = subprocess.Popen(target, cwd=Path(target[-1]).parent, env=env)
            report["pid"] = proc.pid
            owned.add(proc.pid, windows.created(proc.pid))
            session = Session(proc, server, out, report, fit=args.fit, images=not args.no_images,
                              dropper=dropper, windows=windows, owned=owned)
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
                    if args.case == "open":
                        session.open_files(json.loads(args.steps.read_text(encoding="utf-8")))
                    else:
                        session.run(args.case)
            except Exception:
                if not resize and session.hwnd and user32.GetForegroundWindow() == session.hwnd:
                    if session.images:
                        session.screenshot("error")
                raise
            finally:
                report["reader"] = reader_facts(session.log())
                finish(session, windows, owned, folders, report)
                if proc.returncode != 0:
                    report["status"] = "failed"
    except Exception as exc:
        report["error"] = repr(exc)
        raise
    finally:
        if dropper:
            dropper.stop()
        (out/"run.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    print(out, report["status"], report.get("exit_code"))
    return int(report["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
