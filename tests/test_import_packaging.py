import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("name", ["build_windows_folder.ps1", "build_windows_folder_lite.ps1",
                                   "build_windows_folder_lite_modular.ps1"])
def test_native_reader_build_precedes_requirement_install_and_worker_is_collected(name):
    text = (ROOT / "tools" / name).read_text(encoding="utf-8")
    assert "dependency_patches\\asammdf\\build_wheel.py" in text
    wheel_build = text.index('"--output", $MdfWheelDir')
    assert wheel_build < text.index('"--find-links", $MdfWheelDir')
    pip_upgrade = ('--upgrade pip setuptools' if name == "build_windows_folder.ps1"
                   else '"--upgrade", "pip"')
    assert wheel_build < text.index(pip_upgrade)
    # The reused venv gets this build's wheel, not a same-version leftover.
    find_links = text.index('"--find-links", $MdfWheelDir')
    install = text.index('$MdfWheelInstaller, "--wheel-dir", $MdfWheelDir, "--install"'
                         if name != "build_windows_folder.ps1"
                         else '$MdfWheelInstaller @("--wheel-dir", $MdfWheelDir, "--install")')
    skip_block_end = text.index("}", install)
    assert find_links < install < skip_block_end
    assert text.index("if (-not $SkipInstall)") < install
    # Every mode, -SkipInstall included, checks the venv against the selected wheel
    # before the array marker check and records the selected report.
    verify = text.index('"--wheel-dir", $MdfWheelDir, "--evidence", $BuildEvidenceDir')
    assert skip_block_end < verify < text.index("_require_fixed_arrays()")
    assert '"*.whl.json"' not in text
    assert "mf4_analyzer.io.import_worker" in text
    assert "mf4_analyzer.io.import_transport" in text
    assert "mf4_analyzer.ui.main_window.import_coordinator" in text
    assert "asammdf-8.8.32+tracelab.1-source.tar.gz" in text
    assert "_require_fixed_arrays" in text


def _asammdf_build_wheel():
    path = ROOT / "tools" / "dependency_patches" / "asammdf" / "build_wheel.py"
    spec = importlib.util.spec_from_file_location("asammdf_build_wheel", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_asammdf_patch_lock_accepts_crlf_working_copy(tmp_path):
    module = _asammdf_build_wheel()
    root = ROOT / "tools" / "dependency_patches" / "asammdf"
    lock = json.loads((root / "source.lock.json").read_text(encoding="utf-8"))
    for name, expected in lock["patches"].items():
        payload = module.patch_bytes(root / name)
        assert b"\r" not in payload
        assert hashlib.sha256(payload).hexdigest() == expected
        copied = tmp_path / name
        copied.write_bytes(payload.replace(b"\n", b"\r\n"))
        assert module.patch_bytes(copied) == payload


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launch contract")
def test_lite_mdf_preflight_imports_from_repo_when_launched_elsewhere(tmp_path):
    text = (ROOT / "tools/build_windows_folder_lite.ps1").read_text(encoding="utf-8")
    invocation = next(line for line in text.splitlines() if "_require_fixed_arrays()" in line)
    helper = text[text.index("function Invoke-LoggedNative"):text.index("function ConvertTo-Win32ArgumentList")]
    repo = tmp_path / "project with spaces"
    package = repo / "mf4_analyzer/io"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "mdf_reader.py").write_text(
        "def _require_fixed_arrays():\n    print('MDF_PREFLIGHT_OK')\n", encoding="utf-8"
    )
    def literal(path):
        return "'" + str(path).replace("'", "''") + "'"
    probe = tmp_path / "probe.ps1"
    probe.write_text("\n".join([
        "$ErrorActionPreference = 'Stop'", helper,
        "$RepoRoot = " + literal(repo),
        "$VenvPython = " + literal(sys.executable), invocation,
    ]), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if key.upper() != "PYTHONPATH"}
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe)],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "MDF_PREFLIGHT_OK" in result.stdout


def _install_wheel_tool():
    path = ROOT / "tools" / "dependency_patches" / "asammdf" / "install_wheel.py"
    spec = importlib.util.spec_from_file_location("asammdf_install_wheel", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, path


def _fake_reader_wheel(directory, marker, *, report=True):
    """A same-version reader wheel whose module says ``marker``; returns its path."""
    import base64
    import zipfile

    tool, _ = _install_wheel_tool()
    directory.mkdir(parents=True, exist_ok=True)
    info = f"asammdf-{tool.VERSION}.dist-info"
    files = {
        "asammdf/__init__.py": f"MARKER = {marker!r}\n__version__ = {tool.VERSION!r}\n".encode(),
        "asammdf/blocks/cutils.so": f"native {marker}".encode(),
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: asammdf\nVersion: {tool.VERSION}\n".encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    rows = []
    for name, payload in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(payload).digest()).rstrip(b"=").decode()
        rows.append(f"{name},sha256={digest},{len(payload)}")
    rows.append(f"{info}/RECORD,,")
    wheel = directory / f"asammdf-{tool.VERSION}-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, payload in files.items():
            archive.writestr(name, payload)
        archive.writestr(f"{info}/RECORD", "\n".join(rows) + "\n")
    if report:
        (directory / (wheel.name + ".json")).write_text(json.dumps(
            {"wheel": wheel.name, "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest()}))
    return wheel


@pytest.fixture
def build_venv(tmp_path):
    import venv

    root = tmp_path / "build venv"
    venv.EnvBuilder(with_pip=True).create(root)
    python = root / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"PYTHONPATH", "PIP_REQUIRE_VIRTUALENV"}}
    env["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"

    def run(*args):
        return subprocess.run([str(python), *map(str, args)], capture_output=True,
                              text=True, env=env, cwd=tmp_path, timeout=120)

    return run


def _marker(run):
    result = run("-c", "import asammdf; print(asammdf.MARKER)")
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_reused_venv_gets_this_builds_same_version_reader(tmp_path, build_venv):
    _, tool = _install_wheel_tool()
    old = _fake_reader_wheel(tmp_path / "previous build", "old")
    assert build_venv("-m", "pip", "install", "--no-deps", "--no-index", old).returncode == 0
    wheels = tmp_path / "wheels"
    _fake_reader_wheel(wheels, "new")

    # What the scripts did before: the same version counts as satisfied.
    naive = build_venv("-m", "pip", "install", "--no-index", "--find-links", wheels,
                       "asammdf==" + _install_wheel_tool()[0].VERSION)
    assert naive.returncode == 0 and "already satisfied" in naive.stdout.lower()
    assert _marker(build_venv) == "old"

    # -SkipInstall: the stale venv is reported, not recorded as the new wheel.
    evidence = tmp_path / "evidence"
    stale = build_venv(tool, "--wheel-dir", wheels, "--evidence", evidence)
    assert stale.returncode == 1
    assert "without -SkipInstall" in stale.stderr
    assert not evidence.exists()

    installed = build_venv(tool, "--wheel-dir", wheels, "--install")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    assert _marker(build_venv) == "new"

    # -SkipInstall on a matching venv passes and records the selected wheel.
    matched = build_venv(tool, "--wheel-dir", wheels, "--evidence", evidence)
    assert matched.returncode == 0, matched.stderr
    facts = json.loads((evidence / "asammdf-installed-wheel.json").read_text())
    native = hashlib.sha256(b"native new").hexdigest()
    assert facts["extensions"] == {"asammdf/blocks/cutils.so": native}
    assert (evidence / (next(wheels.glob("*.whl")).name + ".json")).is_file()


def test_reader_wheel_report_must_name_the_selected_bytes(tmp_path, build_venv):
    _, tool = _install_wheel_tool()
    old = _fake_reader_wheel(tmp_path / "previous build", "old")
    assert build_venv("-m", "pip", "install", "--no-deps", "--no-index", old).returncode == 0
    wheels = tmp_path / "wheels"
    wheel = _fake_reader_wheel(wheels, "new")
    report = wheels / (wheel.name + ".json")
    report.write_text(json.dumps({"wheel": wheel.name, "sha256": "0" * 64}))
    refused = build_venv(tool, "--wheel-dir", wheels, "--install")
    assert refused.returncode == 1 and "does not describe" in refused.stderr
    assert _marker(build_venv) == "old"

    report.unlink()
    missing = build_venv(tool, "--wheel-dir", wheels, "--install")
    assert missing.returncode == 1 and "report is missing" in missing.stderr

    _fake_reader_wheel(wheels, "new")
    (wheels / "asammdf-0.0-py3-none-any.whl").touch()
    (wheels / wheel.name.replace("py3-none-any", "cp312-none-any")).write_bytes(wheel.read_bytes())
    ambiguous = build_venv(tool, "--wheel-dir", wheels, "--install")
    assert ambiguous.returncode == 1 and "found 2" in ambiguous.stderr
    assert _marker(build_venv) == "old"


def _windows_target(monkeypatch, module, probes):
    monkeypatch.setattr(module.sysconfig, "get_platform", lambda: "win-amd64")
    monkeypatch.setattr(module, "_probe_msvc", lambda env, target: probes.pop(0))


def test_wheel_builder_finds_vswhere_under_upper_case_program_files(tmp_path, monkeypatch):
    module = _asammdf_build_wheel()
    installer = tmp_path / "D drive" / "Program Files (x86)"
    vswhere = installer / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    vswhere.parent.mkdir(parents=True)
    vswhere.touch()
    instance = tmp_path / "BuildTools"
    devcmd = instance / "Common7" / "Tools" / "VsDevCmd.bat"
    devcmd.parent.mkdir(parents=True)
    devcmd.touch()
    calls = []

    def check_output(args, **kwargs):
        calls.append(args)
        return str(instance) + "\n"

    def run(command, **kwargs):
        calls.append(kwargs["env"]["TRACELAB_VSDEVCMD"])
        activated = "PATH=C:\\VC\\bin\r\nINCLUDE=C:\\VC\\include\r\n"
        return subprocess.CompletedProcess(command, 0, stdout=activated.encode("utf-16-le"))

    monkeypatch.setattr(module.subprocess, "check_output", check_output)
    monkeypatch.setattr(module.subprocess, "run", run)
    _windows_target(monkeypatch, module, [(None, "cl.exe is missing from PATH"),
                                          ("C:\\VC\\bin\\cl.exe", "")])
    # os.environ on Windows reports these keys upper-cased.
    env = module._windows_compiler_env({"PROGRAMFILES(X86)": str(installer),
                                        "COMSPEC": "C:\\Windows\\system32\\cmd.exe",
                                        "PATH": "C:\\Windows"})
    assert calls[0][0] == str(vswhere)
    assert calls[1] == str(devcmd)
    assert env["INCLUDE"] == "C:\\VC\\include"


def test_wheel_builder_still_reports_missing_build_tools(tmp_path, monkeypatch):
    module = _asammdf_build_wheel()
    monkeypatch.setattr(module.subprocess, "check_output",
                        lambda *a, **k: pytest.fail("vswhere must not run"))
    _windows_target(monkeypatch, module, [(None, "cl.exe is missing from PATH")])
    with pytest.raises(RuntimeError, match="Install C\\+\\+ Build Tools"):
        module._windows_compiler_env({"PROGRAMFILES(X86)": str(tmp_path / "empty"),
                                      "PATH": ""})
    # Without any Program Files key the default directory is still where it looks.
    assert module._env_value({}, "ProgramFiles(x86)", "C:\\Program Files (x86)") == \
        "C:\\Program Files (x86)"
    assert module._env_value({"ProgramFiles(x86)": "mixed"}, "PROGRAMFILES(X86)") == "mixed"
