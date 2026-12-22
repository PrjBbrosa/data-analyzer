"""Drive one packaged Windows EXE through the release acceptance steps.

  python tools/verify_windows_package.py --exe PATH --out NEW_DIR --cycles 10

It opens a copy of a sample project from tests/fixtures/projects, visits and
computes all five pages, saves the picture and the project, imports a file, then
repeats "open project, visit every page, close". Every process must exit with 0
and the saved project must still hold everything the sample held.

Computed pictures are kept as screenshots. This tool does not judge them.
It uses the real mouse and keyboard, so keep the desktop free during the run.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import time

from fluency_win32 import (
    _Input, _Mouse, _pid, _send, _Value, _window_at, activate_new_window, client_box, focus, key,
    native_windows, preserved_settings, type_text, user32, wait_for, wt,
)
from measure_windows_fluency import COMPUTE, MODES, Session, center, digest

SAMPLES = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "projects"
SAMPLE = "v5.tlproj"  # Splits, a comparison, a pin and a derived channel.


class Package(Session):
    def start(self, project):
        self.hwnd = wait_for(lambda: next(
            (h for h, title in native_windows(self.proc.pid) if "TraceLab v" in title), None), 90)
        user32.ShowWindow(self.hwnd, 9)
        scale = user32.GetDpiForWindow(self.hwnd) / 96
        width = min(round(1458 * scale), user32.GetSystemMetrics(0) - 20)
        # Tall enough that every compute button is in view without scrolling.
        height = min(round(1360 * scale), user32.GetSystemMetrics(1))
        user32.SetWindowPos(self.hwnd, -1, 0, 0, width, height, 0x0040)
        self.report.update(dpi=round(96 * scale), window=(width, height))
        time.sleep(1.8)
        activate_new_window(self.hwnd, self.proc.pid)
        if project is not None:
            self.file_dialog(lambda: key(0x4F, ctrl=True), project)
            wait_for(lambda: project.name in dict(native_windows(self.proc.pid)).get(self.hwnd, ""), 60)
            time.sleep(1.2)

    def file_dialog(self, open_it, path, skip=None):
        """Type ``path`` into the file dialog that ``open_it`` shows."""
        before = {handle for handle, _title in native_windows(self.proc.pid)}
        open_it()
        dialog = wait_for(lambda: next(
            (h for h, title in native_windows(self.proc.pid) if h not in before and h != skip and title), None), 15)
        time.sleep(.6)
        focus(dialog)
        type_text(str(path))
        time.sleep(.3)
        key(13)
        wait_for(lambda: dialog not in dict(native_windows(self.proc.pid)), 15)
        activate_new_window(self.hwnd, self.proc.pid)

    def mouse(self, position, flags):
        """One button press. A menu belongs to the process, not to the main window."""
        user32.SetCursorPos(*position)
        time.sleep(.1)
        if _pid(_window_at(wt.POINT(*position))) != self.proc.pid:
            raise RuntimeError(f"Another program covers {position}")
        _send([_Input(0, _Value(mouse=_Mouse(flags=flag))) for flag in flags])

    def export_picture(self, path):
        """Right-click the chart and use its export entry."""
        focus(self.hwnd)
        before = {handle for handle, _title in native_windows(self.proc.pid)}
        left, top, right, bottom = client_box(self.hwnd)
        self.mouse((round(left + (right - left) * .33), round(top + (bottom - top) * .5)), (8, 16))
        menu = wait_for(lambda: next(
            (h for h, _title in native_windows(self.proc.pid) if h not in before), None), 10)
        time.sleep(.5)
        # UI Automation does not see inside this menu. The entry is its last row.
        left, _top, right, bottom = client_box(menu)
        entry = (left + right) // 2, bottom - round(30 * self.report["dpi"] / 96)
        self.file_dialog(lambda: self.mouse(entry, (2, 4)), path, skip=menu)

    def visit(self, name, compute=False):
        self.press(center(self.controls()["CheckBox", name]))
        time.sleep(1.2)
        if compute and name != "时域":
            label = COMPUTE[MODES.index(name)]
            controls = self.controls()
            if ("Button", label) not in controls:
                raise RuntimeError(f"{label} is not visible")
            self.press(center(controls["Button", label]))
            time.sleep(3)
        self.screenshot(f"{self.report['name']}-{name}")
        # A stray message box would be a second titled window.
        extra = [title for h, title in native_windows(self.proc.pid) if h != self.hwnd and title]
        if extra:
            raise RuntimeError(f"unexpected window after {name}: {extra}")


def lost(old, new, where=""):
    """Everything ``old`` holds that ``new`` misses or changed."""
    if isinstance(old, dict) and isinstance(new, dict):
        return [row for k, v in old.items() if k not in ("path_abs", "ylims")
                for row in ([f"{where}.{k} is gone"] if k not in new else lost(v, new[k], f"{where}.{k}"))]
    if isinstance(old, list) and isinstance(new, list) and len(old) == len(new):
        return [row for i, pair in enumerate(zip(old, new)) for row in lost(*pair, f"{where}[{i}]")]
    if isinstance(old, float) and isinstance(new, (int, float)):
        return [] if abs(new - old) <= 1e-6 * max(1, abs(old)) else [f"{where}: {old} -> {new}"]
    return [] if old == new else [f"{where}: {old!r} -> {new!r}"]


def content(path):
    """The parts of a project that describe data and Views, not window state."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    views = [{k: v for k, v in view.items() if k in (
        "name", "view_id", "checked", "colors", "pinned_cursors", "attached_fids")} for view in raw["views"]]
    sections = {name: [{"panes": [{k: v for k, v in pane.items() if "source" in k} for pane in view["panes"]],
                        "view_id": view["view_id"]} for view in section["views"]]
                for name, section in raw["analysis_views"].items()}
    comparisons = {name: section.get("comparisons") for name, section in raw["analysis_views"].items()}
    files = [{k: row.get(k) for k in ("fid", "path_rel", "fs", "channel_edits")} for row in raw["files"]]
    return {"files": files, "views": views, "analysis": sections, "comparisons": comparisons}


def run(exe, server, out, name, project, work):
    """One process from start to exit. ``work`` gets the running session."""
    report = {"name": name}
    env = dict(os.environ, TRACELAB_LOG_DIR=str(out / name), TRACELAB_THEME="precision_light")
    started = time.perf_counter()
    proc = subprocess.Popen([str(exe)], cwd=exe.parent, env=env)
    session = Package(proc, server, out, report)
    try:
        session.start(project)
        work(session)
    except Exception as exc:
        report["error"] = repr(exc)
        try:
            session.screenshot(f"{name}-error")
        except Exception as shot:
            report["screenshot_error"] = repr(shot)
    finally:
        try:
            session.close()
        except Exception as exc:
            report["close_error"] = repr(exc)
        report["exit_code"] = proc.poll()
        if proc.poll() is None:
            proc.kill()  # Our own child. The missing exit code fails the run.
            proc.wait(10)
    report["seconds"] = round(time.perf_counter() - started, 1)
    report["ok"] = report["exit_code"] == 0 and not any(k.endswith("error") for k in report)
    print(name, report["exit_code"], report.get("error", ""), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cycles", type=int, default=10)
    args = parser.parse_args()
    exe, out = args.exe.resolve(strict=True), args.out.resolve()
    (out / "scene").mkdir(parents=True)
    for name in ("left.csv", "right.csv", SAMPLE):
        shutil.copyfile(SAMPLES / name, out / "scene" / name)
    project, picture = out / "scene" / SAMPLE, out / "exported.png"
    runs = []
    result = {"exe": exe.name, "sha256": digest(exe), "runs": runs}
    command = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
               str(Path(__file__).with_name("fluency_controls.ps1"))]

    def everything(session):
        for mode in MODES:
            session.visit(mode, compute=True)
        session.export_picture(picture)
        wait_for(lambda: picture.exists() and picture.stat().st_size > 10_000, 20)
        written = project.stat().st_mtime_ns
        focus(session.hwnd)
        key(0x53, ctrl=True)
        wait_for(lambda: project.stat().st_mtime_ns != written, 20)
        time.sleep(1)
        result["dpi"] = session.report["dpi"]

    def pages(session):
        for mode in MODES:
            session.visit(mode)

    def import_file(session):
        focus(session.hwnd)
        session.file_dialog(lambda: key(0x4F, ctrl=True), out / "scene" / "right.csv")
        wait_for(lambda: any("right" in name for _kind, name in session.controls()), 30)
        time.sleep(1)
        session.screenshot("import")

    with preserved_settings(exe.stem), subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        text=True, encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
    ) as server:
        runs.append(run(exe, server, out, "everything", project, everything))
        result["lost"] = lost(content(SAMPLES / SAMPLE), content(project))
        runs.append(run(exe, server, out, "reopened", project,
                        lambda session: [session.visit(mode, compute=True) for mode in MODES]))
        runs.append(run(exe, server, out, "import", None, import_file))
        for index in range(args.cycles):
            runs.append(run(exe, server, out, f"cycle{index + 1:02}", project, pages))
        server.stdin.close()
    result["ok"] = all(row["ok"] for row in runs) and not result["lost"] and picture.exists()
    (out / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS" if result["ok"] else "FAIL", result["lost"], [row["exit_code"] for row in runs])
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
