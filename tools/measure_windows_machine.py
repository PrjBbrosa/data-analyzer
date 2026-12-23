"""One-click TraceLab measurement for a physical Windows computer.

Measures startup, the 23-step foreground operations, dragging the window border and
opening files (A1 to A8 of the instant-open spec), always from the release of the
mouse until TraceLab logs the file as registered. With one package it compares the
EXE with the source tree of the same commit. With two it compares the old and the new
EXE. It uses only generated data and restores the TraceLab settings it touches.

Expected layout, produced by make_windows_measure_kit.py:
  KIT/app/TraceLabAnalyzerX.exe      package under test
  KIT/app_old/TraceLabAnalyzerX.exe  optional earlier package
  KIT/py/TraceLabSource.exe          portable Python, renamed copy
  KIT/src/...                        source tree, contains this file
  KIT/results/RUN                    output, plus RUN.zip
  KIT/results/settings-backup.json   settings to put back; only while running

Every step is recorded separately, so one failure does not discard the rest.
"""
from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess
import sys
import time
import zipfile

if __package__:
    from .fluency_process import current, end_recorded
    from .measure_samples import DBC, OTHER, SMALL
    from .measure_settings import Registry, kept_settings, restore_backup
else:
    from fluency_process import current, end_recorded
    from measure_samples import DBC, OTHER, SMALL
    from measure_settings import Registry, kept_settings, restore_backup

TOOLS = Path(__file__).resolve().parent
SOURCE = TOOLS.parent
LAUNCHER = SOURCE / "MF4 Data Analyzer V1.py"
LABELS = {"exe": "EXE", "source": "源码"}
PAIR = {"old": "旧版", "exe": "新版"}
STAGES = (("python_entry", "gui_modules_imported", "加载界面模块"),
          ("gui_modules_imported", "qapplication_ready", "应用与主题准备"),
          ("qapplication_ready", "mainwindow_constructed", "构造主窗口"),
          ("mainwindow_constructed", "first_frame", "到首帧"))
ACTIONS = {"view": "切 View", "checkbox": "勾选通道", "layout": "叠加与分屏", "section": "切分析页",
           "fft": "计算 FFT", "units": "切换幅值单位", "options": "图表选项", "batch": "批处理窗口"}
# Scenario: title, limit for the slowest, goal for the median, in ms.
SCENARIOS = {
    "A1": ("普通小文件，闲置后快速拖入", 1000, 600),
    "A2": ("窗口刚出现就拖入", 1800, 1300),
    "A3": ("打开一个后马上再打开另一个，算第二个", 1000, 600),
    "A4": ("一次拖入 5 个小 MF4，全部出现", 1500, 800),
    "A5": ("2 MB BLF + DBC，已扣除选 DBC 的停留", 1200, 800),
    "A6": ("约 3400 通道的合成 MF4", 1600, 1200),
    "A7": ("5 万格 Excel", 1200, 900),
    "A8": ("40 MB MF4", None, None),
}
YOURS = (("刚启动", 0, .5), ("闲置后快速拖入", 40, .5), ("闲置后慢慢拖入", 40, 3))
PARTS = ("startup", "operate", "open")
LIMIT_MINUTES = 45
SESSIONS = 3
# Seconds one item takes on the first computer that was measured.
COST = {"prepare": 120, "startup": 11, "fluency": 100, "resize": 30, "session": 50,
        "idle": 40, "idle_short": 10, "yours": 100}


def _middle(values):
    values = [value for value in values if value is not None]
    return median(values) if values else None


def _text(value, digits=0):
    return "—" if value is None else f"{value:.{digits}f}"


def alternating(rounds, names=("source", "exe")):
    """Yield (round, target) with the order swapped every other round."""
    for number in range(1, rounds + 1):
        for name in (names if number % 2 else tuple(reversed(names))):
            yield number, name


def make_plan(names, resident, own_file=False, parts=PARTS):
    """Rounds per item and the expected minutes, inside LIMIT_MINUTES.

    resident names the targets whose reader stays alive. Their later idle waits
    are short, so they get three rounds of each A1 format instead of two.
    """
    plan = {"startup": 4, "fluency": 3, "resize": 3, "sessions": SESSIONS,
            "a1": {name: 3 if name in resident else 2 for name in names}}

    def minutes():
        each = 0
        if "startup" in parts:
            each += plan["startup"] * COST["startup"]
        if "operate" in parts:
            each += plan["fluency"] * COST["fluency"] + plan["resize"] * COST["resize"]
        if "open" in parts:
            each += SESSIONS * COST["session"] + own_file * COST["yours"]
        seconds = COST["prepare"] + len(names) * each
        for name in names if "open" in parts else ():
            waits = plan["a1"][name] * len(SMALL)
            seconds += (SESSIONS * COST["idle"] + (waits - SESSIONS) * COST["idle_short"]
                        if name in resident else waits * COST["idle"])
        return round(seconds / 60)

    for key, least in (("fluency", 2), ("resize", 2), ("startup", 3), ("fluency", 1)):
        if minutes() > LIMIT_MINUTES - 3:
            plan[key] = least
    plan["minutes"] = minutes()
    return plan


def smoke_plan(names):
    return {"startup": 1, "fluency": 1, "resize": 1, "sessions": 1, "smoke": True,
            "a1": {name: 1 for name in names}, "minutes": 5 * len(names)}


def _step(pool, scenario, sample, source, count=1, idle=0, timeout=60):
    """One drop. Every drop gets a file name of its own, and so does its retry."""
    suffix = Path(source).suffix
    names = [str(pool / f"{scenario}-{sample}-{index}{suffix}") for index in range(1, 2 * count + 1)]
    return {"scenario": scenario, "sample": sample, "source": source, "idle": idle, "hover": .5,
            "timeout": timeout, "choose_dbc": suffix == ".blf",
            "files": names[:count], "spare": names[count:]}


def session_steps(pool, number, rounds, smoke=False):
    """The files of one TraceLab session, in order. number counts from 0.

    The A1 formats are spread over the sessions, so that every format gets
    the same number of rounds and none comes twice in one session.
    """
    small = {key: name for key, name, _ in SMALL}
    other = {key: name for key, name, _ in OTHER}
    keys = list(small)
    waits = ["mf4", "csv"] if smoke else (keys * rounds)[number::SESSIONS]
    steps = [_step(pool, "A2", "mf4", small["mf4"])]
    for index, key in enumerate(waits):
        steps.append(_step(pool, "A1", key, small[key], idle=40))
        if not index:
            after = keys[(keys.index(key) + 1) % len(keys)]
            steps.append(_step(pool, "A3", after, small[after]))
    if smoke:
        # Not a file at all: the next one must still open.
        steps.append(_step(pool, "坏文件", "mf4", "broken.mf4"))
    steps += [_step(pool, "A4", "mf4", small["mf4"], count=5), _step(pool, "A5", "blf", other["blf"]),
              _step(pool, "A6", "many", other["many"]), _step(pool, "A7", "sheet", other["sheet"]),
              _step(pool, "A8", "large", other["large"], timeout=90)]
    return steps


def own_steps(pool, source):
    suffix = source.suffix.lower()
    return [{"scenario": "yours", "sample": title, "source": str(source), "idle": idle, "hover": hover,
             "timeout": 90, "choose_dbc": False, "files": [str(pool / f"yours-{index}{suffix}")],
             "spare": [str(pool / f"yours-{index}-again{suffix}")]}
            for index, (title, idle, hover) in enumerate(YOURS, 1)]


def startup_row(summary):
    marks = {row.get("stage"): row.get("mono_ns") for row in summary.get("marks") or []}
    phases = {}
    for start, end, label in STAGES:
        if marks.get(start) is not None and marks.get(end) is not None:
            phases[label] = (marks[end] - marks[start]) / 1e6
    total = summary.get("interactive_ns_from_spawn")
    return {"ok": bool(summary.get("ok")), "error": summary.get("error"),
            "ready_ms": total / 1e6 if total is not None else None, "phases": phases}


def fluency_row(run):
    """Group one 23-step run. Unconfirmed steps stay missing, never zero."""
    if __package__:
        from .fluency_results import _ACTIONS
    else:
        from fluency_results import _ACTIONS

    steps = {step["step"]: step for step in run.get("steps", [])}
    pings = [value for step in steps.values() for value in step.get("ping_ms") or []]
    return {
        "ok": len(steps) == 23 and run.get("exit_code") == 0 and not run.get("error"),
        "error": run.get("error"), "exit_code": run.get("exit_code"),
        "actions": {name: [steps[i].get("ms") for i in numbers if i in steps]
                    for name, numbers in _ACTIONS.items()},
        "over_100": sum(value > 100 for value in pings),
        "over_250": sum(value > 250 for value in pings),
        "longest_ms": max(pings, default=None),
    }


def why(row):
    return row.get("error") or f"退出码 {row.get('exit_code')}"


def open_rows(run, steps, target):
    """Results of one session. A planned file without a result keeps its reason."""
    done = run.get("steps", [])
    skipped = {tuple(item) for item in run.get("skipped", [])}
    rows = []
    for step in steps:
        key = step["scenario"], step["sample"]
        found = next((row for row in done if (row["scenario"], row["sample"]) == key), None)
        row = {"target": target, "scenario": key[0], "sample": key[1], "ok": bool(found and found.get("ok"))}
        if found:
            row.update({name: found[name] for name in (
                "ms", "warm", "child_ms", "choice_ms", "code", "reason", "free_mib", "reader_mib",
                "idle", "window_age_s", "imports") if name in found})
            row["drops"] = found.get("drops", [])
            if not row["ok"]:
                row.setdefault("reason", run.get("error") or "没有结果")
        else:
            row["reason"] = ("时间用完" if key in skipped else
                             run.get("error") or "前一个文件失败后没有继续")
            row["tried"] = False
        rows.append(row)
    return rows


def _speed(rows):
    values = [row["ms"] for row in rows if row["ok"]]
    return f"{median(values):.0f} / {max(values):.0f}（{len(values)} 次）" if values else "未测到"


def verdict(rows, limit, goal):
    """Judge one scenario of one target from its completed openings only."""
    values = [row["ms"] for row in rows if row["ok"]]
    failed = sum(not row["ok"] and row.get("tried", True) for row in rows)
    if not values:
        return "未测到"
    if max(values) > limit:
        text = "超过必须线"
    else:
        text = "达到目标" if median(values) <= goal else "达到必须线"
    return text + (f"，另有 {failed} 次没打开" if failed else "")


def _large_verdict(rows):
    """A8 has no fixed limit: the new package may lose 10 % or 0.1 s to the old one."""
    old, new = ([row["ms"] for row in rows if row["ok"] and row["target"] == name]
                for name in ("old", "exe"))
    if not old or not new:
        return "没有旧版对照"
    allowed = max(median(old) * 1.1, median(old) + 100)
    return "不慢于旧版" if median(new) <= allowed else "比旧版慢"


def _opening_report(rows, labels):
    names = [name for name in labels if any(row["target"] == name for row in rows)]
    lines = ["", "## 打开文件", "",
             "从松开鼠标到文件登记完成，ms。每格是“中位数 / 最慢（次数）”。",
             "“必须”对照最慢一次，“目标”对照中位数。次数不多，结论只供参考。", "",
             "| 编号 | 场景 | 必须 | 目标 | " + " | ".join(
                 f"{labels[name]} | {labels[name]}结论" for name in names) + " |",
             "|---|---|---:|---:|" + "---:|---|" * len(names)]
    for key, (title, limit, goal) in SCENARIOS.items():
        found = [row for row in rows if row["scenario"] == key]
        cells = []
        for name in names:
            mine = [row for row in found if row["target"] == name]
            if limit:
                result = verdict(mine, limit, goal)
            else:
                result = _large_verdict(found) if name == "exe" else "—"
            cells += [_speed(mine), result]
        lines.append(f"| {key} | {title} | {limit or '不慢于旧版'} | {goal or '—'} | " + " | ".join(cells) + " |")
    lines += ["", "A1 分格式。括号后是用上已准备好的读取进程的次数。", "",
              "| 格式 | " + " | ".join(labels[name] for name in names) + " |",
              "|---|" + "---:|" * len(names)]
    for sample, *_ in SMALL:
        cells = []
        for name in names:
            mine = [row for row in rows if row["scenario"] == "A1" and row["sample"] == sample
                    and row["target"] == name]
            good = [row for row in mine if row["ok"]]
            cells.append(_speed(mine) + (
                f"，{sum(row.get('warm') is True for row in good)}/{len(good)}" if good else ""))
        lines.append(f"| {sample.upper()} | " + " | ".join(cells) + " |")
    lines += ["", "- WWT、ZFD、HDF 无法合成样本，未测到。",
              "- A1 的闲置约 40 秒，不是 10 分钟：旧版读取进程准备好 30 秒后退出，"
              "新版一直保留。同一窗口里确认它活过 40 秒后，后面的闲置缩短到 4 秒。"]
    dwell = [row["choice_ms"] for row in rows if row.get("choice_ms") is not None]
    if dwell:
        lines.append(f"- A5 每次扣除选 DBC 窗口的停留，中位数 {median(dwell):.0f} ms。")
    retried = sum(len(row.get("drops", [])) > 1 or any(drop.get("misses") for drop in row.get("drops", []))
                  for row in rows)
    if retried:
        lines.append(f"- 有 {retried} 次拖放重试过，原因证据在 data.json 的 drops 里。")
    return lines


def _reader_report(rows, sessions, labels):
    names = [name for name in labels if any(row["target"] == name for row in sessions)]
    lines = ["", "## 读取进程", "", "| 项目 | " + " | ".join(labels[name] for name in names) + " |",
             "|---|" + "---:|" * len(names)]

    def line(title, value):
        lines.append(f"| {title} | " + " | ".join(value(name) for name in names) + " |")

    def memory(name):
        values = [row["reader_mib"] for row in rows if row["target"] == name and row.get("reader_mib")]
        return f"{median(values):.0f} / {max(values)}" if values else "未测到"

    def alive(name):
        # Only full waits answer the question; a shortened one follows from them.
        waits = [row["idle"] for row in rows if row["target"] == name and row.get("idle")
                 and row["idle"]["s"] >= 20]
        return f"{sum(wait['reader_alive'] for wait in waits)}/{len(waits)}" if waits else "未测到"

    def leftover(key):
        def text(name):
            counts = [row[key] for row in sessions if row["target"] == name and row.get(key) is not None]
            return f"{sum(counts)} 个（{len(counts)} 次关闭）" if counts else "未测到"
        return text

    line("打开文件后的内存，中位数 / 最大，MiB", memory)
    line("闲置约 40 秒后仍在运行", alive)
    line("关闭窗口 1 秒后残留的进程", leftover("leftover_processes"))
    line("关闭窗口 1 秒后新增的临时目录", leftover("leftover_folders"))
    line("没能正常关闭、由工具结束", lambda name: str(sum(
        row.get("ended") == "forced" for row in sessions if row["target"] == name)))
    return lines


def _missing(rows, labels):
    """One line per different reason, with how often it happened."""
    counts = {}
    for row in rows:
        if not row["ok"]:
            title = ("你的 MF4" if row["scenario"] == "yours" else row["scenario"]) + f" {row['sample']}"
            tried = "打开失败" if row.get("tried", True) else "未测"
            key = f"{labels[row['target']]} {title} {tried}：{row.get('reason') or '日志没有写原因'}"
            counts[key] = counts.get(key, 0) + 1
    return [text + (f"（{count} 次）" if count > 1 else "") for text, count in counts.items()]


def render_report(data):
    """Markdown summary of one run. A cell without a measurement says so."""
    machine = data.get("machine", {})
    labels = data.get("targets") or LABELS
    columns = " | ".join(labels.values())
    rule = "|---|" + "---:|" * len(labels)
    lines = ["# TraceLab 实体机测量结果", "",
             f"{data.get('started', '')} · 源码提交 `{data.get('commit', '未知')}`", "", "## 机器", ""]
    lines += [f"- {key}：{value}" for key, value in machine.items()]
    free = [row["free_mib"] for key in ("fluency", "resize", "opens") for row in data.get(key, [])
            if row.get("free_mib")]
    if free:
        lines.append(f"- 每次测量开始时的可用内存：{min(free)}–{max(free)} MiB")

    cpu = data.get("cpu")
    if cpu:
        lines += ["", "## 单核速度", "", "| 项目 | ms |", "|---|---:|"]
        lines += [f"| {name} | {_text(value, 1)} |" for name, value in cpu.items()]

    startup = data.get("startup", [])
    if startup:
        lines += ["", "## 启动", "", "从发出启动到窗口能响应操作。第一次单列，EXE 包含系统首次扫描和读盘；源码测量前已编译过。", "",
                  f"| 阶段 | {columns} |", rule]
        def rows(name, first):
            return [row for row in startup if row["target"] == name and row["first"] is first and row["ok"]]
        for title, first in (("第一次启动", True), ("之后的中位数", False)):
            lines.append(f"| {title} | " + " | ".join(
                _text(_middle([row["ready_ms"] for row in rows(name, first)])) for name in labels) + " |")
        for *_, label in STAGES:
            lines.append(f"| 其中 {label} | " + " | ".join(
                _text(_middle([row["phases"].get(label) for row in rows(name, False)]))
                for name in labels) + " |")

    def compare(key, items):
        """Lines of one section. items yields (title, values of one good row)."""
        good = {name: [row for row in data[key] if row["target"] == name and row["ok"]] for name in labels}
        for title, values in items:
            cells = []
            for name in labels:
                middle = _middle([value for row in good[name] for value in values(row)])
                cells.append("未测到" if not good[name] else "没有画面变化" if middle is None else _text(middle))
            yield f"| {title} | " + " | ".join(cells) + " |"
        yield ""
        for name, label in labels.items():
            tried = [row for row in data[key] if row["target"] == name]
            reasons = dict.fromkeys(why(row) for row in tried if not row["ok"])
            yield (f"- {label}：完成 {len(good[name])} 轮，共试 {len(tried)} 轮。"
                   + (f"没完成的原因：{'；'.join(reasons)}" if reasons else ""))

    if data.get("fluency"):
        lines += ["", "## 操作", "", "点击到画面稳定的中位数，ms。只算 23 步都做完的轮次。"
                  "工具只看画面是否变化，不核对图里的内容。", "", f"| 操作 | {columns} |", rule]
        lines += compare("fluency", [
            *((label, lambda row, key=key: row["actions"][key]) for key, label in ACTIONS.items()),
            ("每轮卡顿超过 100 ms 的次数", lambda row: [row["over_100"]]),
            ("每轮卡顿超过 250 ms 的次数", lambda row: [row["over_250"]]),
            ("每轮最长卡顿", lambda row: [row["longest_ms"]])])
    if data.get("resize"):
        lines += ["", "## 拖动窗口右边缘", "", f"| 指标 | {columns} |", rule]
        lines += compare("resize", [
            ("60 步输入中窗口实际变化次数", lambda row: [row["changes"]]),
            ("卡顿 P95，ms", lambda row: [row["ping_p95_ms"]]),
            ("最长卡顿，ms", lambda row: [row["ping_max_ms"]])])

    opens = data.get("opens", [])
    if opens:
        lines += _opening_report(opens, labels)
    own = [row for row in opens if row["scenario"] == "yours"]
    if own:
        lines += ["", "## 你的 MF4", "", f"文件大小 {data['yours_mb']:.1f} MB。中位数 / 最慢（次数），ms。", "",
                  f"| 场景 | {columns} |", rule]
        for title, *_ in YOURS:
            lines.append(f"| {title} | " + " | ".join(
                _speed([row for row in own if row["target"] == name and row["sample"] == title])
                for name in labels) + " |")
    if data.get("sessions"):
        lines += _reader_report(opens, data["sessions"], labels)

    lines += ["", "## 没有完成的项目", ""]
    problems = [*data.get("problems", []), *_missing(opens, labels)]
    lines += [f"- {text}" for text in problems] or ["无。"]
    if data.get("settings"):
        lines += ["", "## 设置", "", data["settings"]]
    return "\n".join(lines) + "\n"


class Scrubber:
    """Take names and folders of this computer out of everything that is sent."""

    def __init__(self, folders, words):
        # Longest first, so that a folder inside another keeps its own label.
        self.rules = [(re.compile(r"[\\/]+".join(re.escape(part) for part in re.split(r"[\\/]+", str(path))),
                                  re.I), label)
                      for path, label in sorted(folders, key=lambda item: -len(str(item[0]))) if str(path)]
        self.rules.append((re.compile(r"[a-z]:[\\/]+users[\\/]+[^\\/\"'\s<>|]+", re.I), "<用户目录>"))
        self.rules += [(re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.I), label)
                       for word, label in words if word and len(word) > 1]

    def text(self, value):
        for pattern, label in self.rules:
            value = pattern.sub(label, value)
        return value

    def value(self, value):
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.value(item) for item in value]
        if isinstance(value, dict):
            return {key: self.value(item) for key, item in value.items()}
        return value

    def file(self, path):
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            if path.suffix == ".json":
                return json.dumps(self.value(json.loads(text)), ensure_ascii=False, indent=2)
            if path.suffix == ".jsonl":
                return "\n".join(json.dumps(self.value(json.loads(line)), ensure_ascii=False)
                                 for line in text.splitlines() if line.strip()) + "\n"
        except ValueError:
            pass  # Cut short while it was written. Treat it as plain text.
        return self.text(text)


def pack(out, scrubber):
    """Zip the readable results only. Settings and measurement files stay here."""
    archive = out.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as target:
        for path in sorted(out.rglob("*")):
            name = path.relative_to(out)
            if (not path.is_file() or name.parts[0] in ("scene", "samples", "pool")
                    or path.name.startswith("settings-") or path.name == "owned.json"):
                continue
            if path.suffix in (".json", ".jsonl", ".log", ".md"):
                target.writestr(f"{out.name}/{name.as_posix()}", scrubber.file(path))
            elif path.suffix == ".png":
                target.write(path, f"{out.name}/{name.as_posix()}")
    return archive


def cpu_scores():
    """Small single-thread references that also run on macOS."""
    import numpy as np
    from PyQt5.QtCore import QPointF, Qt
    from PyQt5.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPolygonF

    def best(work):
        times = []
        for _ in range(5):
            start = time.perf_counter()
            work()
            times.append((time.perf_counter() - start) * 1000)
        return min(times)

    def python_loop():
        total = 0
        for value in range(3_000_000):
            total += value & 7
        return total

    samples = np.random.default_rng(1).random(2_000_000)
    x = np.linspace(0, 1500, 1500)
    y = 400 + 300 * np.sin(x * .2) * np.cos(x * .013)
    points = [QPointF(a, b) for a, b in zip(x, y)]
    path = QPainterPath()
    path.addPolygon(QPolygonF(points))
    image = QImage(1600, 900, QImage.Format_ARGB32_Premultiplied)

    def paint(smooth):
        painter = QPainter(image)
        painter.fillRect(image.rect(), Qt.white)
        painter.setRenderHint(QPainter.Antialiasing, smooth)
        painter.setPen(QPen(QColor("#1769e0"), 1.5))
        painter.drawPath(path) if smooth else painter.drawPolyline(QPolygonF(points))
        painter.end()

    return {"Python 循环 300 万次": best(python_loop), "NumPy 排序 200 万点": best(lambda: np.sort(samples)),
            "画一条普通曲线": best(lambda: paint(False)), "画一条抗锯齿曲线": best(lambda: paint(True))}


def _powershell(script):
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command",
         "[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false);" + script],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60,
        creationflags=subprocess.CREATE_NO_WINDOW)
    return result.stdout.strip()


def machine_info(folder):
    """Hardware and settings that affect speed. No user or computer names."""
    from fluency_win32 import user32

    queries = {
        "处理器": "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name",
        "核心 / 线程": "$p=Get-CimInstance Win32_Processor | Select-Object -First 1;"
                    "\"$($p.NumberOfCores) / $($p.NumberOfLogicalProcessors)\"",
        "内存 GiB": "[math]::Round((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory/1GB,1)",
        "机型": "$c=Get-CimInstance Win32_ComputerSystem; \"$($c.Manufacturer) $($c.Model)\"",
        "系统": "$o=Get-CimInstance Win32_OperatingSystem; \"$($o.Caption) $($o.BuildNumber) $($o.OSArchitecture)\"",
        "显卡": "(Get-CimInstance Win32_VideoController).Name -join '; '",
        "电源计划": "(powercfg /getactivescheme) -replace '^.*\\((.*)\\).*$','$1'",
        "实时防护": "(Get-MpComputerStatus -ErrorAction SilentlyContinue).RealTimeProtectionEnabled",
        "磁盘类型": f"(Get-Partition -DriveLetter {folder.drive[0]} | Get-Disk | Get-PhysicalDisk).MediaType",
    }
    info = {}
    for label, script in queries.items():
        try:
            info[label] = _powershell(script) or "未知"
        except (OSError, subprocess.SubprocessError):
            info[label] = "未知"
    status = (ctypes.c_ubyte * 12)()
    if ctypes.windll.kernel32.GetSystemPowerStatus(status):
        info["供电"] = {0: "电池", 1: "接通电源"}.get(status[0], "未知")
    info["屏幕"] = f"{user32.GetSystemMetrics(0)}×{user32.GetSystemMetrics(1)}，" \
                 f"缩放 {round(user32.GetDpiForSystem() / 96 * 100)}%"
    return info


class Runner:
    def __init__(self, kit, out, windows):
        self.kit, self.out, self.windows = kit, out, windows
        self.python = kit / "py" / "TraceLabSource.exe"
        self.exes = {"exe": self.package(kit / "app")}
        if (kit / "app_old").is_dir():
            self.exes["old"] = self.package(kit / "app_old")
        # With two packages the source column would only cost time.
        self.names = ("old", "exe") if "old" in self.exes else ("source", "exe")
        # The source tree belongs to the package in app.
        resident = (SOURCE / "mf4_analyzer" / "io" / "resident_reader.py").is_file()
        self.resident = set(self.names) - {"old"} if resident else set()
        self.stopped_at = None
        commit = kit / "commit.txt"
        self.data = {"started": time.strftime("%Y-%m-%d %H:%M"), "problems": [], "startup": [],
                     "fluency": [], "resize": [], "opens": [], "sessions": [],
                     "targets": PAIR if "old" in self.exes else LABELS,
                     "commit": commit.read_text(encoding="utf-8").strip() if commit.is_file() else "未知"}
        self.scrubber = Scrubber([(kit, "<测量包>")], [])

    @staticmethod
    def package(folder):
        found = sorted(folder.glob("TraceLab*.exe"))
        if len(found) != 1:
            raise SystemExit(f"{folder} 里应当只有一个 TraceLab 程序")
        return found[0]

    @property
    def stems(self):
        return [path.stem for path in (*self.exes.values(), self.python)]

    def begin(self, plan):
        self.plan = self.data["plan"] = plan
        self.stopped_at = time.monotonic() + LIMIT_MINUTES * 60

    def left(self):
        return self.stopped_at - time.monotonic()

    def fits(self, title, key):
        """Leave out what would end after the time limit, and say so once."""
        if self.left() >= COST[key]:
            return True
        self.problem(f"{title}：{LIMIT_MINUTES} 分钟用完，没有再测")
        return False

    def save(self):
        data = self.scrubber.value(self.data)
        (self.out / "data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        (self.out / "报告.md").write_text(render_report(data), encoding="utf-8")

    def problem(self, text):
        if text not in self.data["problems"]:
            print("  未完成：" + text, flush=True)
            self.data["problems"].append(text)

    def call(self, name, command, timeout):
        """Run one tool with its own log. Returns its exit code, or None if it hung."""
        env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(SOURCE))
        with (self.out / f"{name}.log").open("w", encoding="utf-8") as log:
            proc = subprocess.Popen([str(part) for part in command], cwd=SOURCE, env=env,
                                    stdout=log, stderr=subprocess.STDOUT)
            try:
                return proc.wait(timeout)
            except subprocess.TimeoutExpired:
                return None
            except KeyboardInterrupt:
                try:
                    proc.wait(40)  # The tool got the same Ctrl+C and is closing TraceLab.
                except subprocess.TimeoutExpired:
                    pass
                raise
            finally:
                if proc.poll() is None:
                    below = self.windows.children(proc.pid)  # TraceLab, if the tool still runs one.
                    proc.kill()
                    proc.wait(10)
                    for pid, created in below.items():
                        self.windows.end(pid, created)
                # Ends only what this tool recorded as its own.
                end_recorded(self.out, self.windows)

    def stage(self, title, work):
        print(f"\n{title}", flush=True)
        try:
            work()
        except Exception as exc:  # Keep the other stages; the reason is reported.
            self.problem(f"{title}：{exc!r}")
        self.save()

    def startup(self):
        seen = set()
        for number, name in alternating(self.plan["startup"], self.names):
            label = self.data["targets"][name]
            if not self.fits(f"{label} 启动", "startup"):
                continue
            run = f"start-{number}-{name}"
            print(f"  {label} 第 {number} 次", flush=True)
            command = [sys.executable, TOOLS / "measure_windows_startup.py", "--run-id", run,
                       "--perf-root", self.out / "startup", "--timeout", 120, "--qt-platform", "windows"]
            command += (["--package-type", "source", "--python", self.python] if name == "source"
                        else ["--package-type", "exe", "--exe", self.exes[name]])
            self.call(run, command, 300)
            path = self.out / "startup" / run / "summary.json"
            row = startup_row(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else {
                "ok": False, "error": "没有结果文件", "ready_ms": None, "phases": {}}
            row.update(target=name, first=name not in seen)
            seen.add(name)
            self.data["startup"].append(row)
            if not row["ok"]:
                self.problem(f"{label} 第 {number} 次启动：{row['error']}")

    def drive(self, run, name, number, case, extra=(), timeout=600):
        """One TraceLab session. Always returns a result, with an error if it broke."""
        command = [sys.executable, TOOLS / "measure_windows_fluency.py", "--scene", self.out / "scene", "--fit",
                   "--out", self.out / run, "--variant", "B" if name == "exe" else "A",
                   "--pair", number, "--case", case, "--edge", "right", *extra]
        command += (["--exe", self.python, "--launcher", LAUNCHER] if name == "source"
                    else ["--exe", self.exes[name]])
        code = self.call(run, command, timeout)
        path = self.out / run / "run.json"
        if not path.is_file():
            return {"error": f"{timeout} 秒没有结束，已停止" if code is None else f"没有结果，见 {run}.log"}
        result = json.loads(path.read_text(encoding="utf-8"))
        if code is None:  # The file holds what was done until then.
            result["error"] = f"{timeout} 秒没有结束，已停止"
        if "still running" in (result.get("error") or ""):
            result["error"] = "有别的 TraceLab 在运行，没有测"
        return result

    def foreground(self, title, case, key, convert):
        for number, name in alternating(self.plan[key], self.names):
            label = self.data["targets"][name]
            if not self.fits(f"{label} {title}", key):
                continue
            print(f"  {label} {title} 第 {number} 轮", flush=True)
            run = self.drive(f"{key}-{number}-{name}", name, number, case)
            row = {**convert(run), "target": name, "free_mib": run.get("free_mib")}
            self.data[key].append(row)
            if not row["ok"]:
                self.problem(f"{label} {title} 第 {number} 轮：{why(row)}")
            self.save()

    def session(self, run, name, number, steps, idle_until, stop_on_failure=False):
        """Open the files of one plan in one window, and keep every result."""
        label = self.data["targets"][name]
        for step in steps:
            for path in (*step["files"], *step["spare"]):
                if not Path(path).is_file():
                    shutil.copyfile(self.out / "samples" / step["source"], path)
        plan = self.out / f"{run}-steps.json"
        # The person's file is only named here by its copy.
        plan.write_text(json.dumps({"idle_until_s": idle_until, "stop_on_failure": stop_on_failure, "steps": [
            {key: value for key, value in step.items() if key != "source"} for step in steps]}), encoding="utf-8")
        extra = ["--steps", plan] + ["--no-images"] * stop_on_failure
        result = self.drive(run, name, number, "open", extra, 60 + idle_until + 180)
        rows = open_rows(result, steps, name)
        self.data["opens"] += rows
        self.data["sessions"].append({"target": name, "run": run, **{key: result.get(key) for key in (
            "ended", "exit_code", "error", "free_mib", "leftover_processes", "leftover_folders", "reader")}})
        if result.get("error"):
            self.problem(f"{label} {run}：{result['error']}")
        for row in rows:
            print(f"    {row['scenario']} {row['sample']}：" + (
                f"{row['ms']:.0f} ms" if row["ok"] else row["reason"][:80]), flush=True)
        self.save()

    def openings(self, reserve):
        pool = self.out / "pool"
        pool.mkdir()
        shutil.copyfile(self.out / "samples" / DBC, pool / DBC)
        (self.out / "samples" / "broken.mf4").write_bytes(b"not a measurement " * 1000)
        order = list(alternating(self.plan["sessions"], self.names))
        for index, (number, name) in enumerate(order):
            label = self.data["targets"][name]
            if not self.fits(f"{label} 打开文件第 {number} 轮", "session"):
                continue
            print(f"  {label} 第 {number} 轮", flush=True)
            steps = session_steps(pool, number - 1, self.plan["a1"][name], self.plan.get("smoke", False))
            waits = sum(step["idle"] > 0 for step in steps)
            others = COST["session"] * (len(order) - index)
            self.session(f"open-{number}-{name}", name, number, steps,
                         max(0, min(waits * 60, self.left() - reserve - others)))

    def own_file(self, source):
        self.data["yours_mb"] = source.stat().st_size / 1e6
        pool = self.out / "pool"
        for name in self.names:
            if self.fits(f"{self.data['targets'][name]} 你的 MF4", "yours"):
                print(f"  {self.data['targets'][name]}", flush=True)
                self.session(f"yours-1-{name}", name, 1, own_steps(pool, source), 100, stop_on_failure=True)


def resize_row(run):
    drag = run.get("drag") or {}
    ok = bool(drag.get("valid")) and run.get("exit_code") == 0 and not run.get("error")
    ping = (drag.get("summary") or {}).get("ping") or {}
    return {"ok": ok, "error": run.get("error") or drag.get("reasons"), "exit_code": run.get("exit_code"),
            "changes": drag.get("changes"), "ping_p95_ms": ping.get("p95_ms"),
            "ping_max_ms": ping.get("max_ms")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mf4", type=Path, nargs="?", help="your own MF4, dropped on the .bat file")
    parser.add_argument("--kit", type=Path, default=SOURCE.parent)
    parser.add_argument("--yes", action="store_true", help="start without waiting for Enter")
    parser.add_argument("--smoke", action="store_true",
                        help="one short round, with a file that must fail, to check the kit itself")
    parser.add_argument("--only", choices=PARTS, action="append",
                        help="run only these parts")
    parser.add_argument("--target", choices=("old", "exe", "source"), action="append",
                        help="run only these programs")
    parser.add_argument("--restore", action="store_true",
                        help="only put back settings that an interrupted run left behind")
    parser.add_argument("--cpu-only", action="store_true", help="print the single-core scores and exit")
    args = parser.parse_args()
    if args.cpu_only:
        print(json.dumps(cpu_scores(), ensure_ascii=False, indent=2))
        return 0
    if os.name != "nt":
        parser.error("This measurement runs on Windows")
    kit = args.kit.resolve()
    if args.mf4 and (not args.mf4.is_file() or args.mf4.suffix.lower() not in (".mf4", ".mdf")):
        print(f"不是可用的 MF4 文件：{args.mf4}")
        return 2
    if not str(kit).isascii():
        # Qt in the source run cannot find its plugins there under some system locales.
        print(f"请把文件夹放到只含英文的路径，例如 C:\\TraceLabMeasure。现在是：{kit}")
        return 2
    if ctypes.windll.kernel32.GetDriveTypeW(kit.anchor) != 3:  # DRIVE_FIXED
        print("请先把整个文件夹复制到电脑的本地硬盘，再运行。U 盘或网络盘会拖慢结果。")
        return 2

    windows, registry = current(), Registry()
    results = kit / "results"
    results.mkdir(exist_ok=True)
    backup = results / "settings-backup.json"
    out = results / time.strftime("%Y%m%d-%H%M%S")
    runner = Runner(kit, out, windows)
    end_recorded(results, windows)  # Processes of an interrupted run, by number and creation time.
    if registry.in_use(runner.stems):
        print("TraceLab 正在运行。请先保存并关闭它，再重新双击。")
        return 2
    if restore_backup(backup, runner.stems, registry) == "done":
        print("已恢复上次中断前的 TraceLab 设置。\n")
    elif args.restore:
        print("没有需要恢复的设置。")
    if args.restore:
        return 0

    if args.target:
        runner.names = tuple(name for name in runner.names if name in args.target)
        if not runner.names:
            parser.error("--target names no program of this kit")
        runner.data["targets"] = {name: runner.data["targets"][name] for name in runner.names}
    parts = args.only or PARTS
    plan = (smoke_plan(runner.names) if args.smoke
            else make_plan(runner.names, runner.resident, bool(args.mf4), parts))
    if not args.yes:
        print(f"将自动操作 TraceLab，预计约 {plan['minutes']} 分钟，最多约 {LIMIT_MINUTES} 分钟。\n\n"
              "开始前：接通电源，关闭 TraceLab，保存并关闭其他程序。\n"
              "运行中：不要碰鼠标和键盘，不要锁屏。要停止就按 Ctrl+C。\n")
        input("准备好后按回车开始……")

    out.mkdir()
    folders = [(kit, "<测量包>"), (os.environ.get("USERPROFILE", ""), "<用户目录>")]
    words = [(os.environ.get("USERNAME"), "<用户名>"), (os.environ.get("COMPUTERNAME"), "<电脑名>")]
    if args.mf4:
        folders.append((args.mf4.resolve(), "<你的 MF4>"))
        words.append((args.mf4.stem, "<你的 MF4>"))
    runner.scrubber = Scrubber([(path, label) for path, label in folders if str(path)], words)
    runner.begin(plan)
    # Keep the display on for this process only: continuous, system, display.
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)
    stopped = False

    def settled(state):
        runner.data["settings"] = {
            "done": "TraceLab 的设置已恢复原样。",
            "busy": "有一个不是本工具启动的 TraceLab 在运行，设置还没有恢复，已保存在本机。"
                    "关闭那个 TraceLab 后双击“恢复设置.bat”。"}[state]

    try:
        with kept_settings(backup, runner.stems, registry, report=settled,
                           stop_own=lambda: end_recorded(out, windows)):
            def compile_source():
                # A package ships compiled modules. Without this every source run compiles again.
                runner.call("compile", [sys.executable, "-m", "compileall", "-q", "-j", "0",
                                        kit / "py" / "Lib", SOURCE / "mf4_analyzer"], 900)
                probe = Path(importlib.util.cache_from_source(str(SOURCE / "mf4_analyzer" / "app.py")))
                if not probe.is_file():
                    raise RuntimeError("源码没有编译，源码一列会偏慢，见 compile.log")

            def machine():
                runner.data["machine"] = machine_info(kit)
                runner.data["cpu"] = cpu_scores()

            def prepare():
                if runner.call("scene", [sys.executable, TOOLS / "fluency_scene.py", out / "scene"], 300):
                    raise RuntimeError("合成工程生成失败，见 scene.log")
                if runner.call("samples", [sys.executable, TOOLS / "measure_samples.py", out / "samples"], 600):
                    raise RuntimeError("合成数据生成失败，见 samples.log")

            def operate():
                runner.foreground("操作", "full", "fluency", fluency_row)
                runner.foreground("拖动窗口", "resize", "resize", resize_row)

            if "source" in runner.names:
                runner.stage("准备源码", compile_source)
            # Startup comes next, so the first EXE row really is the first launch.
            if "startup" in parts:
                runner.stage("启动", runner.startup)
            runner.stage("机器信息", machine)
            runner.stage("生成合成数据", prepare)
            if "operate" in parts:
                runner.stage("操作和拖动窗口", operate)
            if "open" in parts:
                reserve = COST["yours"] * len(runner.names) if args.mf4 else 0
                runner.stage("打开文件", lambda: runner.openings(reserve))
                if args.mf4:
                    runner.stage("你的 MF4", lambda: runner.own_file(args.mf4.resolve()))
    except KeyboardInterrupt:
        stopped = True
        runner.problem("用户中途停止")
    except (OSError, RuntimeError) as exc:
        stopped = True
        runner.data["settings"] = "TraceLab 的设置没有恢复，备份还在本机。请双击“恢复设置.bat”。"
        runner.problem(f"设置恢复失败：{exc}")
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        runner.save()
        for name in ("scene", "samples", "pool"):
            shutil.rmtree(out / name, ignore_errors=True)
        archive = pack(out, runner.scrubber)
    print("\n已停止。" if stopped else "\n完成。")
    print(runner.data.get("settings", ""))
    print(f"把这个文件发回来：{archive}")
    return int(stopped)


if __name__ == "__main__":
    raise SystemExit(main())
