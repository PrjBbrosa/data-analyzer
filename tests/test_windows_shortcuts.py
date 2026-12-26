"""Windows shortcuts follow the theme without overriding the user's own icons."""
import subprocess
import sys
import threading

import pytest

from mf4_analyzer import windows_shortcuts as shortcuts

EXE = r"C:\Apps\TraceLab\TraceLab.exe"
DARK = r"C:\Apps\TraceLab\_internal\assets\icons\tracelab_graphite.ico"


@pytest.mark.parametrize("target, current, wanted, expected", [
    (EXE, ("", 0), DARK, (DARK, 0)),
    (EXE, (EXE, 0), DARK, (DARK, 0)),
    (EXE.upper(), ("", 0), DARK, (DARK, 0)),
    (EXE, (DARK, 0), DARK, None),
    (EXE, (DARK, 0), None, (EXE, 0)),
    (EXE, ("", 0), None, None),
    (EXE, (EXE, 0), None, None),
    # Icons the user picked, including another one from the EXE.
    (EXE, (r"D:\mine.ico", 0), DARK, None),
    (EXE, (r"D:\mine.ico", 0), None, None),
    (EXE, (EXE, 1), DARK, None),
    # Other programs, other TraceLab versions, and links with no file target.
    (r"C:\Apps\Other\Other.exe", ("", 0), DARK, None),
    (r"C:\Apps\TraceLab-old\TraceLab.exe", ("", 0), DARK, None),
    ("", ("", 0), DARK, None),
])
def test_next_icon(target, current, wanted, expected):
    assert shortcuts.next_icon(target, current, (EXE,), (DARK,), wanted) == expected


def test_native_launcher_shortcuts_open_the_public_exe():
    runtime = r"C:\Apps\TraceLab\TraceLab-runtime.exe"
    assert shortcuts.program_paths(runtime) == (runtime, EXE)
    assert shortcuts.program_paths(EXE) == (EXE,)


class _FakeShell:
    def __init__(self, links):
        self.links = links

    def read(self, path):
        if self.links[path] is None:
            raise OSError("damaged")
        return self.links[path]

    def write_icon(self, path, icon, index):
        self.links[path] = (self.links[path][0], (icon, index))


def test_switching_there_and_back_restores_the_exe_icon_and_skips_bad_links():
    shell = _FakeShell({"bad": None, "app": (EXE, ("", 0)), "other": (r"C:\x.exe", ("", 0))})
    links = list(shell.links)
    assert shortcuts.sync_shortcuts(shell, links, (EXE,), (DARK,), DARK) == 1
    assert shell.links["app"] == (EXE, (DARK, 0))
    assert shortcuts.sync_shortcuts(shell, links, (EXE,), (DARK,), None) == 1
    assert shell.links["app"] == (EXE, (EXE, 0))
    assert shell.links["other"] == (r"C:\x.exe", ("", 0))


def test_source_runs_never_touch_shortcuts(monkeypatch):
    monkeypatch.setattr(shortcuts, "_sync", lambda theme: pytest.fail("must not run"))
    monkeypatch.setattr(shortcuts.sys, "platform", "win32")
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert shortcuts.request_sync("graphite") is False
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(shortcuts.sys, "platform", "darwin")
    assert shortcuts.request_sync("graphite") is False


def test_quick_switches_end_on_the_last_theme(monkeypatch):
    applied, entered, release = [], threading.Event(), threading.Event()

    def sync(theme):
        applied.append(theme)
        entered.set()
        assert release.wait(5)
        if len(applied) == 1:
            raise OSError("first attempt fails")

    monkeypatch.setattr(shortcuts, "_sync", sync)
    monkeypatch.setattr(shortcuts.sys, "platform", "win32")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert shortcuts.request_sync("graphite")
    worker = next(t for t in threading.enumerate() if t.name == "shortcut-icons")
    assert entered.wait(5)
    assert shortcuts.request_sync("precision_light")
    assert shortcuts.request_sync("graphite")
    assert shortcuts.request_sync("precision_light")
    release.set()
    worker.join(5)
    assert applied == ["graphite", "precision_light"]
    assert shortcuts._running is False


@pytest.mark.skipif(sys.platform != "win32", reason="needs the Windows shell")
def test_real_shortcut_keeps_its_target_and_arguments(tmp_path):
    """Windows Script Host creates and reads the file; our code only edits it."""
    link = tmp_path / "图标 测试.lnk"
    icon = tmp_path / "dark.ico"
    icon.write_bytes(b"")

    def script(body):
        code = f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{link}');{body}"
        return subprocess.run(["powershell", "-NoProfile", "-Command", code],
                              check=True, capture_output=True, text=True).stdout.split("|")

    script(f"$s.TargetPath='{sys.executable}';$s.Arguments='--flag';$s.Save()")
    with shortcuts._Shell() as shell:
        args = (shell, [link], (sys.executable,), (str(icon),))
        assert shortcuts.sync_shortcuts(*args, str(icon)) == 1
        assert shortcuts.sync_shortcuts(*args, str(icon)) == 0
        read = "Write-Host -NoNewline ($s.TargetPath+'|'+$s.Arguments+'|'+$s.IconLocation)"
        assert script(read) == [sys.executable, "--flag", f"{icon},0"]
        assert shortcuts.sync_shortcuts(*args, None) == 1
        assert script(read) == [sys.executable, "--flag", f"{sys.executable},0"]
