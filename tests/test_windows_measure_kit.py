from datetime import datetime
import importlib
import json
import subprocess
import sys
from types import ModuleType, SimpleNamespace
import zipfile

import pytest

from tools import fluency_log, fluency_process, measure_settings
from tools import make_windows_measure_kit as kit
from tools import measure_windows_machine as machine


def _run(**changes):
    steps = [{"step": n, "ms": 100.0 + n, "ping_ms": [5, 120]} for n in range(1, 24)]
    steps[14]["ms"] = None
    return {"steps": steps, "exit_code": 0, **changes}


def test_failed_runs_are_reported_and_left_out_of_the_medians():
    good = machine.fluency_row(_run())
    crashed = machine.fluency_row(_run(exit_code=3221225477))
    assert good["ok"] and not crashed["ok"]
    assert good["actions"]["fft"] == [114.0, None]
    assert good["over_100"] == 23 and good["over_250"] == 0
    crashed["actions"]["view"] = [9999.0]
    report = machine.render_report({
        "fluency": [{**good, "target": "exe"}, {**crashed, "target": "exe"}],
        "problems": ["EXE fluency 第 2 轮：3221225477"],
    })
    assert "| 切 View | 104 | 未测到 |" in report
    assert "| 计算 FFT | 114 | 未测到 |" in report
    assert "- EXE：完成 1 轮，共试 2 轮。没完成的原因：退出码 3221225477" in report
    assert "- EXE fluency 第 2 轮：3221225477" in report


def test_first_launch_is_kept_apart_from_later_launches():
    def row(ms, first, target):
        marks = [{"stage": "python_entry", "mono_ns": 0}, {"stage": "gui_modules_imported", "mono_ns": 7e8}]
        return {**machine.startup_row({"ok": True, "marks": marks, "interactive_ns_from_spawn": ms * 1e6}),
                "target": target, "first": first}

    report = machine.render_report({"startup": [
        row(9000, True, "exe"), row(3000, False, "exe"), row(3200, False, "exe"), row(5000, True, "source")]})
    assert "| 第一次启动 | 9000 | 5000 |" in report
    assert "| 之后的中位数 | 3100 | — |" in report
    assert "| 其中 加载界面模块 | 700 | — |" in report


def test_order_alternates_between_rounds():
    assert list(machine.alternating(3)) == [
        (1, "source"), (1, "exe"), (2, "exe"), (2, "source"), (3, "source"), (3, "exe")]


def test_kit_has_its_own_interpreter_name_and_keeps_the_committed_product(tmp_path):
    app = tmp_path / "TraceLabAnalyzer9"
    (app / "_internal").mkdir(parents=True)
    (app / "TraceLabAnalyzer9.exe").write_bytes(b"exe")
    python, source = tmp_path / "py.zip", tmp_path / "src.zip"
    with zipfile.ZipFile(python, "w") as z:
        for name in ("py/python.exe", "py/Lib/os.py", "py/Lib/site-packages/numpy/a.py",
                     "py/Lib/site-packages/pip/a.py", "py/Lib/site-packages/matplotlib-3.dist-info/METADATA",
                     "py/Doc/a.txt"):
            z.writestr(name, name)
    with zipfile.ZipFile(source, "w") as z:
        z.writestr("mf4_analyzer/app.py", "committed")
        z.writestr("tools/measure_windows_fluency.py", "old tool")
    out = tmp_path / "kit.zip"
    kit.build(app, python, source, "abc123", out)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert len(names) == len(set(names))
        assert {n for n in names if n.startswith("py/")} == {
            "py/python.exe", "py/TraceLabSource.exe", "py/Lib/os.py", "py/Lib/site-packages/numpy/a.py"}
        assert z.read("src/mf4_analyzer/app.py") == b"committed"
        assert z.read("src/tools/measure_windows_fluency.py") != b"old tool"
        assert z.read("commit.txt") == b"abc123\n"
        # The driver must not run under the name that it checks for.
        assert b'"py\\python.exe"' in z.read("一键测量.bat")
        assert b"--restore" in z.read("恢复设置.bat") and b"%*" not in z.read("恢复设置.bat")
        # Everything the runner and the driver import travels along.
        assert {f"src/tools/{name}.py" for name in (
            "measure_windows_machine", "measure_windows_startup", "measure_samples", "measure_settings",
            "fluency_drop", "fluency_log", "fluency_process", "fluency_scene", "fluency_win32")} <= set(names)
        assert "src/scripts/probe_format_open_speed.py" not in names
        assert not any(name.startswith("app_old/") for name in names)

    old = tmp_path / "TraceLabAnalyzer8"
    old.mkdir()
    (old / "TraceLabAnalyzer8.exe").write_bytes(b"old")
    kit.build(app, python, source, "abc123", tmp_path / "pair.zip", old)
    with zipfile.ZipFile(tmp_path / "pair.zip") as z:
        assert z.read("app_old/TraceLabAnalyzer8.exe") == b"old"
        assert z.read("app/TraceLabAnalyzer9.exe") == b"exe"


# Lines of the first real run (old) and of the resident reader (new), with short ids and paths.
OLD_OPEN = """\
2026-12-23 12:51:31,172 INFO [mf4-import-prewarm] mf4_analyzer.io.import_process: MF4 prewarm timing total_ms=1719.0 bootstrap_ms=531.0 decoder_ms=203.0 can_ms=None family_ms=None family_error=None
2026-12-23 12:51:35,731 INFO [Dummy-1] mf4_analyzer.io.import_process: Import timing gui_request=a5 worker_request=92 method=load_mf4 warm=True queue_ms=0.0 setup_ms=32.0 child_ms=234.0 close_ms=0.0 receive_ms=531.0 output_bytes=17616064 output_files=2 status_read_conflicts=0 worker_timings_ms={'transport_and_admission': 16.0, 'runtime': 0.0}
2026-12-23 12:51:35,760 INFO [Dummy-1] mf4_analyzer.ui.main_window.import_coordinator: Import timing gui_request=a5 prepare_file_data_ms=16.0
2026-12-23 12:51:35,775 INFO [MainThread] mf4_analyzer.ui.main_window._project_io_mixin: Import request=a5 path=D:/Kit/scene/mf4-1.mf4 registered 1 groups in 0.015s
"""
NEW_OPEN = """\
2026-12-23 14:09:32,927 INFO [import-reader] mf4_analyzer.io.resident_reader: MF4 prewarm timing total_ms=371.5 bootstrap_ms=148.4 decoder_ms=79.6
2026-12-23 14:09:33,928 INFO [import-reader] mf4_analyzer.io.resident_reader: Import reader libraries loaded_ms={'tabular': 5.5} missing={}
2026-12-23 14:09:35,732 INFO [Dummy-1] mf4_analyzer.io.import_process: Import timing gui_request=b1 worker_request=f8 method=load_mf4 warm=True queue_ms=0.0 setup_ms=13.5 child_ms=24.2 close_ms=0.1 receive_ms=128.8 output_bytes=1423967 output_files=2 status_read_conflicts=0 reader_wait_ms=0.1 reader_request=1 reader_replaced=none worker_timings_ms={'runtime': 0.0}
2026-12-23 14:09:35,740 INFO [MainThread] mf4_analyzer.ui.main_window._project_io_mixin: Import request=b1 path=C:/Kit/pool/A4-mf4-1.mf4 registered 1 groups in 0.004s
2026-12-23 14:09:35,762 INFO [Dummy-2] mf4_analyzer.io.import_process: Import timing gui_request=b2 worker_request=88 method=load_mf4 warm=True queue_ms=0.0 setup_ms=0.6 child_ms=27.2 close_ms=0.1 receive_ms=1.3 output_bytes=1237695 output_files=2 status_read_conflicts=0 reader_wait_ms=0.1 reader_request=2 reader_replaced=none worker_timings_ms={'runtime': 0.0}
2026-12-23 14:09:35,769 INFO [MainThread] mf4_analyzer.io.resident_reader: Import reader retired: reason=request_failed requests=3
2026-12-23 14:09:35,800 INFO [MainThread] mf4_analyzer.ui.main_window._project_io_mixin: Import request=b2 path=C:/Kit/pool/A4-mf4-2.mf4 registered 1 groups in 0.004s
"""
REASON = "导入资源超过预算：MDF shared-axis conversion/alignment/frame，请求 638,740,162，上限 453,508,096；未截断或补造数据。"
BROKER_FAILED = r"""2026-12-23 12:59:42,518 ERROR [Dummy-1] mf4_analyzer.io.import_process: Import dc failed: method=load_mf4 path=D:\Kit\scene\yours-1.mf4 code=resource_limit exit=1 stage=初始化读取器 runtime={'python': '3.12.10'}
"""
FAILED = BROKER_FAILED + f"""\
2026-12-23 12:59:42,534 ERROR [Dummy-1] mf4_analyzer.ui.main_window.import_coordinator: Import request=e9 path=D:/Kit/scene/yours-1.mf4 method=load_mf4 code=resource_limit stage=初始化读取器 failed
Traceback (most recent call last):
  File "mf4_analyzer\\io\\import_process.py", line 1, in run_import
mf4_analyzer.io.import_process.ImportProcessError: {REASON}
"""
AFTER_DIALOG = f"""\
2026-12-23 13:01:55,121 ERROR [MainThread] mf4_analyzer.ui.main_window.import_coordinator: Import request=e9 path=D:/Kit/scene/yours-1.mf4 format=.mf4 code=resource_limit stage=初始化读取器: {REASON}
"""


def _at(text):
    return datetime.fromisoformat(f"2026-12-23 {text}").timestamp()


def test_log_gives_the_time_from_release_for_old_and_new_builds():
    old = fluency_log.open_outcome(OLD_OPEN, ["mf4-1.mf4"], _at("12:51:34.775"))
    assert (old["state"], old["ms"], old["warm"], old["child_ms"]) == ("opened", 1000, True, 234.0)
    names = ["A4-mf4-1.mf4", "A4-mf4-2.mf4"]
    new = fluency_log.open_outcome(NEW_OPEN, names, _at("14:09:35.500"))
    assert new["ms"] == 300 and new["each_ms"] == [240, 300]
    assert [row["reader_request"] for row in new["imports"]] == [1, 2]
    # Undecided while one is missing, and an earlier opening never counts.
    assert fluency_log.open_outcome(NEW_OPEN, [*names, "A4-mf4-3.mf4"], _at("14:09:35.500")) is None
    assert fluency_log.open_outcome(OLD_OPEN, ["mf4-1.mf4"], _at("12:51:36")) is None


def test_log_tells_how_the_reader_behaved():
    old, new = fluency_log.reader_facts(OLD_OPEN), fluency_log.reader_facts(NEW_OPEN)
    assert old == {"ready_ms": [1719.0], "retired": [], "exited": 0, "resident": False}
    assert new == {"ready_ms": [371.5], "retired": ["request_failed"], "exited": 0, "resident": True}


def test_log_gives_the_final_reason_of_a_failure():
    released = _at("12:59:36")
    found = fluency_log.open_outcome(FAILED, ["yours-1.mf4"], released)
    assert found == {"state": "failed", "name": "yours-1.mf4", "code": "resource_limit",
                     "stage": "初始化读取器", "reason": REASON}
    # A refused CAN file is only logged in this second form.
    assert fluency_log.open_outcome(AFTER_DIALOG, ["yours-1.mf4"], released) == found
    # The broker may try again, and sizing a refused file is a request of its own.
    assert fluency_log.open_outcome(BROKER_FAILED, ["yours-1.mf4"], released) is None
    sizing = FAILED.replace("method=load_mf4 code", "method=estimate_import_memory code")
    assert fluency_log.open_outcome(sizing, ["yours-1.mf4"], released) is None
    # The reason may not be written yet; the failure is already certain.
    assert fluency_log.open_outcome(FAILED.split("Traceback")[0], ["yours-1.mf4"], released)["reason"] == ""


class _Registry:
    def __init__(self, values):
        self.values, self.running = values, None

    def read(self, _paths):
        return {key: dict(rows) for key, rows in self.values.items()}

    def write(self, _paths, settings):
        self.values = settings

    def in_use(self, _stems):
        return self.running


SETTINGS = {r"Software\MF4Analyzer\DataAnalyzer": {
    "geometry": (b"\x00\xff\x01", 3), "recent": ("C:/数据/a.mf4", 1), "count": (3, 4), "list": (["a", "b"], 7)}}


def test_settings_are_on_disk_first_and_restored_after_an_error(tmp_path):
    registry, backup, said = _Registry(dict(SETTINGS)), tmp_path / "settings-backup.json", []
    with pytest.raises(KeyError):
        with measure_settings.kept_settings(backup, ["App"], registry, report=said.append,
                                            stop_own=lambda: said.append("stopped")):
            assert measure_settings.read_backup(backup)[1] == SETTINGS
            registry.values = {"changed": {}}
            raise KeyError
    assert registry.values == SETTINGS and not backup.exists()
    assert said == ["stopped", "done"]


def test_an_interrupted_run_is_restored_at_the_next_start(tmp_path):
    backup = tmp_path / "settings-backup.json"
    measure_settings.write_backup(backup, measure_settings.roots(["App"]), SETTINGS)
    registry = _Registry({"changed": {}})
    registry.running = "TraceLab is still running"
    # Somebody's own TraceLab would overwrite it, so the copy has to survive.
    assert measure_settings.restore_backup(backup, ["App"], registry) == "busy"
    assert backup.exists() and registry.values == {"changed": {}}
    registry.running = None
    assert measure_settings.restore_backup(backup, ["App"], registry) == "done"
    assert registry.values == SETTINGS and not backup.exists()
    assert measure_settings.restore_backup(backup, ["App"], registry) == "none"


def test_a_failed_restore_keeps_the_copy(tmp_path):
    registry, backup = _Registry(dict(SETTINGS)), tmp_path / "settings-backup.json"
    registry.write = lambda *_: (_ for _ in ()).throw(RuntimeError("verification failed"))
    with pytest.raises(RuntimeError, match="verification"):
        with measure_settings.kept_settings(backup, ["App"], registry):
            pass
    assert measure_settings.read_backup(backup)[1] == SETTINGS
    with pytest.raises(RuntimeError):  # Never overwritten by a second run.
        with measure_settings.kept_settings(backup, ["App"], registry):
            pass


class _Windows:
    def __init__(self, running):
        self.running, self.ended = running, []

    def created(self, pid):
        return self.running.get(pid)

    def end(self, pid, created):
        assert self.running[pid] == created
        self.ended.append(pid)
        del self.running[pid]
        return True


def test_only_recorded_processes_are_ended(tmp_path):
    folder = tmp_path / "run"
    folder.mkdir()
    windows = _Windows({10: 100, 11: 999, 12: 300})
    owned = fluency_process.Owned(folder / "owned.json", windows)
    owned.add(10, 100)
    owned.add(11, 200)  # This number now belongs to a different process.
    owned.add(13, None)  # Gone before it could be read.
    assert owned.alive() == [10]
    # A later start reads the record of an interrupted run.
    assert fluency_process.end_recorded(tmp_path, windows) == [10]
    assert windows.running == {11: 999, 12: 300} and not (folder / "owned.json").exists()


def test_a_reused_number_is_not_a_child():
    table = {1: (0, 100), 2: (1, 110), 3: (2, 120), 4: (1, 50), 5: (4, 60), 6: (9, 130)}
    assert sorted(fluency_process.family(table, 1)) == [2, 3]


@pytest.fixture
def driver(monkeypatch):
    """The Windows driver with its system calls replaced."""
    win32 = ModuleType("fluency_win32")
    for name in ("_ancestor", "_window_at", "activate_new_window", "click", "client_box", "focus", "key",
                 "native_windows", "type_text", "user32", "wait_for", "wt"):
        setattr(win32, name, None)
    win32.native_windows = lambda pid: []
    capture, resize = ModuleType("fluency_capture"), ModuleType("fluency_resize")
    capture.capture = resize.drag_resize = None
    resize.EDGES = {}
    for name, module in (("fluency_win32", win32), ("fluency_capture", capture), ("fluency_resize", resize)):
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.syspath_prepend(str(machine.TOOLS))
    before = set(sys.modules)
    yield importlib.import_module("measure_windows_fluency")
    for name in set(sys.modules) - before:
        if name.startswith(("fluency_", "measure_")):
            del sys.modules[name]


def _session(driver, tmp_path, drops):
    """A session whose drops write the log that TraceLab would write."""
    windows = SimpleNamespace(children=lambda pid: {}, free_memory_mib=lambda: 4000)
    proc = SimpleNamespace(pid=1, returncode=None, poll=lambda: None)
    session = driver.Session(proc, None, tmp_path, {"steps": [], "skipped": []}, images=False,
                             windows=windows, owned=None)
    session.appeared = _at("12:00:00")
    session.dismissed = []
    session.dismiss = lambda seconds: session.dismissed.append(seconds) or ["导入失败"]
    answers = iter(drops)

    def drop(paths, _hover):
        answer = next(answers)
        if isinstance(answer, Exception):
            raise answer
        log, answer = answer
        with (tmp_path / "tracelab.log").open("a", encoding="utf-8") as stream:
            stream.write(log)
        return answer

    session.drop = drop
    return session


def _plan(*names, **changes):
    return {"idle_until_s": 100, "stop_on_failure": False, "steps": [
        {"scenario": "A2", "sample": name, "hover": .5, "idle": 0, "timeout": 5, "choose_dbc": False,
         "files": [f"D:/Kit/scene/{name}"], "spare": [f"D:/Kit/scene/again-{name}"]} for name in names], **changes}


def _dropped(at):
    return {"attempts": 1, "misses": [], "released": _at(at), "accepted": True, "returned": True}


def test_a_failed_file_is_recorded_closed_and_followed_by_the_next(driver, tmp_path):
    drops = [(FAILED, _dropped("12:59:36")), (OLD_OPEN, _dropped("12:51:34.775"))]
    session = _session(driver, tmp_path, drops)
    session.open_files(_plan("yours-1.mf4", "mf4-1.mf4"))
    first, second = session.report["steps"]
    assert (first["ok"], first["reason"], first["closed"]) == (False, REASON, ["导入失败"])
    assert (second["ok"], second["ms"]) == (True, 1000)
    # Kept after every file, in case the driver itself is stopped.
    assert len(json.loads((tmp_path / "run.json").read_text(encoding="utf-8"))["steps"]) == 2

    session = _session(driver, tmp_path, drops)
    session.open_files(_plan("yours-1.mf4", "mf4-1.mf4", stop_on_failure=True))
    assert len(session.report["steps"]) == 1


def test_a_drag_that_never_started_is_repeated_once_with_its_evidence(driver, tmp_path):
    missed = {"attempts": 2, "misses": [{"pressed": True}, {"pressed": True}]}
    late = OLD_OPEN.replace("mf4-1.mf4", "again-mf4-1.mf4")
    session = _session(driver, tmp_path, [("", missed), (late, _dropped("12:51:34.775"))])
    session.open_files(_plan("mf4-1.mf4"))
    assert session.report["steps"][0]["ok"] and len(session.report["steps"][0]["drops"]) == 2

    session = _session(driver, tmp_path, [("", missed), TimeoutError("covered")])
    session.open_files(_plan("mf4-1.mf4"))
    step = session.report["steps"][0]
    assert not step["ok"] and "没有拖放" in step["reason"] and step["drops"] == [missed]


def test_idle_waits_get_short_once_the_reader_has_outlived_a_full_one(driver, tmp_path, monkeypatch):
    now = [0.0]
    monkeypatch.setattr(driver, "CLOCK", lambda: now[0])
    monkeypatch.setattr(driver.time, "sleep", lambda seconds: now.__setitem__(0, now[0] + seconds))
    session = _session(driver, tmp_path, [])
    session.readers = lambda: {7: 150}
    assert session.idle(40) == {"s": 40.0, "reader_alive": True, "reader_mib": 150}
    assert session.idle(40)["s"] == 4
    old = _session(driver, tmp_path, [])
    old.readers = lambda: {} if now[0] - start > 31 else {7: 100}
    start = now[0]
    assert old.idle(40) == {"s": 31.5, "reader_alive": False, "reader_mib": None}
    start = now[0]
    assert old.idle(40)["s"] == 31.5


def test_a_window_that_stays_open_is_ended_and_its_children_too(driver, tmp_path, monkeypatch):
    monkeypatch.setattr(driver.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(driver, "import_folders", lambda: {"tracelab-import-old", "tracelab-import-new"})
    windows = _Windows({1: 5, 2: 6, 3: 7})
    windows.children = lambda pid: {2: 6}
    owned = fluency_process.Owned(tmp_path / "owned.json", windows)
    owned.add(1, 5)

    class Proc:
        pid, returncode = 1, None

        def poll(self):
            return self.returncode

        def kill(self):
            self.returncode = 1
            del windows.running[1]

        def wait(self, _seconds):
            return self.returncode

    def close():
        raise subprocess.TimeoutExpired("app", 5)

    report = {}
    driver.finish(SimpleNamespace(proc=Proc(), close=close), windows, owned, {"tracelab-import-old"}, report)
    assert report["ended"] == "forced" and report["exit_code"] == 1
    assert report["leftover_processes"] == 1 and report["leftover_folders"] == 1
    assert windows.running == {3: 7}


def test_plan_stays_inside_the_time_limit_and_spreads_the_formats(tmp_path):
    for names, resident in ((("source", "exe"), set()), (("old", "exe"), {"exe"})):
        for own in (False, True):
            plan = machine.make_plan(names, resident, own)
            assert plan["minutes"] <= machine.LIMIT_MINUTES
            assert plan["a1"] == {name: 3 if name in resident else 2 for name in names}
    for rounds in (2, 3):
        sessions = [machine.session_steps(tmp_path, number, rounds) for number in range(machine.SESSIONS)]
        found = {}
        for steps in sessions:
            assert steps[0]["scenario"] == "A2"  # Right after the window appears.
            keys = [(step["scenario"], step["sample"]) for step in steps]
            files = [path for step in steps for path in step["files"] + step["spare"]]
            assert len(keys) == len(set(keys)) and len(files) == len(set(files))
            for step in steps:
                found.setdefault(step["scenario"], []).append(step["sample"])
        assert sorted(found.pop("A1")) == sorted([key for key, *_ in machine.SMALL] * rounds)
        assert {name: len(samples) for name, samples in found.items()} == dict.fromkeys(
            ("A2", "A3", "A4", "A5", "A6", "A7", "A8"), 3)


def test_opening_report_compares_with_both_limits_and_names_what_is_missing(tmp_path):
    steps = machine.session_steps(tmp_path, 0, 3)

    def run(ms, **changes):
        rows = [{"scenario": step["scenario"], "sample": step["sample"], "ok": True, "ms": ms, "warm": True}
                for step in steps]
        return {"steps": rows, **changes}

    fast, slow = run(500), run(1300)
    failed = next(row for row in slow["steps"] if row["scenario"] == "A7")
    failed.update(ok=False, ms=None, reason="资源不足", code="resource_limit")
    slow["steps"] = [row for row in slow["steps"] if row["scenario"] != "A6"]
    slow["error"] = "已停止"
    large = next(row for row in slow["steps"] if row["scenario"] == "A8")
    large["ms"] = 450
    opens = machine.open_rows(fast, steps, "old") + machine.open_rows(slow, steps, "exe")
    report = machine.render_report({"opens": opens, "targets": machine.PAIR, "sessions": [
        {"target": "old", "ended": "closed", "leftover_processes": 0, "leftover_folders": 1},
        {"target": "exe", "ended": "forced", "leftover_processes": 2, "leftover_folders": 0}]})
    assert "| 500 / 500（1 次） | 达到目标 | 1300 / 1300（1 次） | 达到必须线 |" in report  # A2
    assert "| 1300 / 1300（1 次） | 超过必须线 |" in report  # A3
    assert "| 500 / 500（1 次） | — | 450 / 450（1 次） | 不慢于旧版 |" in report  # A8
    assert "- 新版 A7 sheet 打开失败：资源不足" in report
    assert "- 新版 A6 many 未测：已停止" in report
    assert "| 关闭窗口 1 秒后残留的进程 | 0 个（1 次关闭） | 2 个（1 次关闭） |" in report
    assert "| 没能正常关闭、由工具结束 | 0 | 1 |" in report


def test_verdict_uses_the_slowest_for_the_limit_and_the_median_for_the_goal():
    def rows(*values):
        return [{"ok": value is not None, "ms": value} for value in values]

    assert machine.verdict(rows(500, 550, 990), 1000, 600) == "达到目标"
    assert machine.verdict(rows(500, 700, 990), 1000, 600) == "达到必须线"
    assert machine.verdict(rows(500, 550, 1001), 1000, 600) == "超过必须线"
    assert machine.verdict(rows(500, None), 1000, 600) == "达到目标，另有 1 次没打开"
    assert machine.verdict(rows(None), 1000, 600) == "未测到"


def test_archive_has_no_names_paths_settings_or_measurement_files(tmp_path):
    out = tmp_path / "20261223-120000"
    for name in ("scene", "samples", "pool", "open-1-exe"):
        (out / name).mkdir(parents=True)
        (out / name / "data.mf4").write_bytes(b"x")
    run = out / "open-1-exe"
    (run / "tracelab.log").write_text(
        "path=D:/Kit/pool/a.mf4 D:\\Kit\\app C:\\Users\\Li Ming\\AppData c:/users/other/x on PC-77 by Li Ming",
        encoding="utf-8")
    (run / "run.json").write_text(json.dumps({"exe": "D:\\Kit\\app\\T.exe", "yours": "E:\\测试\\车型 A.mf4",
                                             "text": "车型 A failed"}), encoding="utf-8")
    (run / "settings-backup.json").write_text("secret", encoding="utf-8")
    (run / "owned.json").write_text("{}", encoding="utf-8")
    (run / "failed-1.png").write_bytes(b"png")
    (out / "报告.md").write_text("ok", encoding="utf-8")
    scrubber = machine.Scrubber(
        [("D:\\Kit", "<测量包>"), ("C:\\Users\\Li Ming", "<用户目录>"), ("E:\\测试\\车型 A.mf4", "<你的 MF4>")],
        [("Li Ming", "<用户名>"), ("PC-77", "<电脑名>"), ("车型 A", "<你的 MF4>"), (None, "")])
    with zipfile.ZipFile(machine.pack(out, scrubber)) as z:
        assert {name.split("/", 1)[1] for name in z.namelist()} == {
            "open-1-exe/tracelab.log", "open-1-exe/run.json", "open-1-exe/failed-1.png", "报告.md"}
        text = "".join(z.read(name).decode() for name in z.namelist())
    for private in ("Kit", "Li Ming", "PC-77", "车型", "测试", "other"):
        assert private not in text
    assert "<测量包>/pool/a.mf4" in text


def test_a_tool_that_hangs_is_stopped_with_what_it_started(tmp_path):
    for name in ("app", "results"):
        (tmp_path / name).mkdir()
    (tmp_path / "app" / "TraceLabAnalyzer9.exe").write_bytes(b"")
    windows = _Windows({20: 5, 21: 6})
    windows.children = lambda pid: {20: 5}
    runner = machine.Runner(tmp_path, tmp_path / "results", windows)
    assert runner.call("ok", [sys.executable, "-c", "raise SystemExit(3)"], 60) == 3
    assert windows.ended == []
    assert runner.call("hang", [sys.executable, "-c", "import time; time.sleep(60)"], .3) is None
    assert windows.ended == [20] and windows.running == {21: 6}
