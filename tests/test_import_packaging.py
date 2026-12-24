import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.version import Version


ROOT = Path(__file__).resolve().parents[1]
BUILDERS = ("build_windows_folder.ps1", "build_windows_folder_lite.ps1",
            "build_windows_folder_lite_modular.ps1")


@pytest.mark.parametrize("name", BUILDERS)
def test_official_wheel_install_and_preflight_precede_packaging(name):
    script = (ROOT / "tools" / name).read_text(encoding="utf-8")
    install_start = script.index("if (-not $SkipInstall) {")
    install_end = script.index("\n}", install_start)
    requirements_arg = "$LiteRequirements" if name == BUILDERS[1] else "$Requirements"
    install = script.index(f'"--only-binary=asammdf", "-c", $BuildLock, "-r", {requirements_arg}')
    preflight = script.index("preflight(strict=True)")
    packaging = script.index("Write-Step \"Preparing output directories\"") if name != BUILDERS[0] else script.index("if (-not $KeepPrevious)")
    assert install_start < install < install_end < preflight < packaging
    assert all(old not in script for old in ("$MdfWheel", "$MdfSourceArchive", "--find-links", "_require_fixed_arrays"))
    assert "asammdf-preflight.json" in script
    assert all(module in script for module in ("mf4_analyzer.io.import_worker",
                                               "mf4_analyzer.io.import_transport",
                                               "mf4_analyzer.ui.main_window.import_coordinator"))


@pytest.mark.parametrize("name", BUILDERS)
def test_every_install_uses_the_version_lock(name):
    script = (ROOT / "tools" / name).read_text(encoding="utf-8")
    assert '$BuildLock = Join-Path $RepoRoot "requirements-windows-build.lock"' in script
    installs = [line for line in script.splitlines() if re.search(r"pip\W+install\b", line)]
    assert len(installs) >= 3
    for line in installs:
        assert "$BuildLock" in line, line
        # Only the emptied vendor targets may replace what is there.
        assert "--upgrade" not in line or "--target" in line, line
    # Outside the install block, so a reused environment is checked as well.
    block = script.index("if (-not $SkipInstall) {")
    assert script.index("\n}", block) < script.index('"--check-lock"' if name != BUILDERS[0] else "--check-lock")


def test_version_lock_pins_every_declared_dependency():
    from tools.windows_runtime_dependencies import _package_key

    locked = {}
    for line in (ROOT / "requirements-windows-build.lock").read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            assert _package_key(name) not in locked, name
            locked[_package_key(name)] = Version(version)
    declared = [Requirement("pyinstaller"), Requirement("pip"), Requirement("setuptools")]
    for name in ("requirements.txt", "requirements-windows-acquisition.txt"):
        for line in (ROOT / name).read_text(encoding="utf-8").splitlines():
            if line.partition("#")[0].strip():
                declared.append(Requirement(line.partition("#")[0].strip()))
    for requirement in declared:
        version = locked[_package_key(requirement.name)]
        assert requirement.specifier.contains(version, prereleases=True), requirement


def test_version_lock_covers_amd64_only_dependencies():
    # asammdf and SQLAlchemy require these behind a platform_machine marker, so
    # a lock exported on Windows on ARM drops them and every AMD64 build stops.
    lock = (ROOT / "requirements-windows-build.lock").read_text(encoding="utf-8")
    for name in ("deflate", "greenlet", "isal"):
        assert re.search(rf"^{name}==\d", lock, re.MULTILINE), name


def test_lock_check_reports_every_difference(tmp_path):
    from tools.windows_runtime_dependencies import lock_differences

    lock = tmp_path / "build.lock"
    lock.write_text("# note\nPyQt5_sip==12.19.0\nnumpy==2.5.2\npytest==9.1.1\n", encoding="utf-8")
    # A package missing from the environment is left to the installer.
    assert lock_differences(lock, {"PyQt5-sip": "12.19.0", "NumPy": "2.5.2"}) == []
    assert lock_differences(lock, {"numpy": "2.5.5", "extra": "1.0"}) == [
        "extra is 1.0, lock has no entry", "numpy is 2.5.5, lock has 2.5.2",
    ]


def test_lite_lock_check_ignores_only_the_media_it_never_installs(tmp_path):
    # Lite skips PyAV, so pip cannot refresh a copy an earlier build left in the
    # shared environment. That stale copy must not stop a Lite build.
    from tools.windows_runtime_dependencies import lock_differences

    lock = tmp_path / "build.lock"
    lock.write_text("av==18.1.1\nnumpy==2.5.2\n", encoding="utf-8")
    installed = {"av": "18.1.0", "numpy": "2.5.5"}
    assert lock_differences(lock, installed, flavor="lite") == ["numpy is 2.5.5, lock has 2.5.2"]
    assert "av is 18.1.0, lock has 18.1.1" in lock_differences(lock, installed)

    lite, full = ((ROOT / "tools" / name).read_text(encoding="utf-8") for name in (BUILDERS[1], BUILDERS[0]))
    assert '"--check-lock", $BuildLock, "--flavor", "lite")' in lite
    check = next(line for line in full.splitlines() if "--check-lock" in line)
    assert "lite" not in check


@pytest.mark.parametrize("name", BUILDERS)
def test_mdf_preflight_command_writes_evidence_outside_repo(name, tmp_path):
    script = (ROOT / "tools" / name).read_text(encoding="utf-8")
    invocation = next(line for line in script.splitlines() if "preflight(strict=True)" in line)
    repo = tmp_path / "project with spaces"
    package = repo / "mf4_analyzer/io"
    package.mkdir(parents=True)
    (package.parent / "__init__.py").touch()
    (package / "__init__.py").touch()
    (package / "asammdf_compat.py").write_text(
        "def preflight(*, strict):\n    assert strict\n    return {'array_factor_fix': 'corrected'}\n",
        encoding="utf-8",
    )
    evidence = tmp_path / "build evidence.json"
    env = {key: value for key, value in os.environ.items() if key.upper() != "PYTHONPATH"}

    if sys.platform == "win32":
        helper = ""
        if name != BUILDERS[0]:
            helper = script[script.index("function Invoke-LoggedNative"):
                            script.index("function ConvertTo-Win32ArgumentList")]
        evidence = tmp_path / "asammdf-preflight.json"

        def literal(path):
            return "'" + str(path).replace("'", "''") + "'"

        probe = tmp_path / "probe.ps1"
        probe.write_text("\n".join([
            "$ErrorActionPreference = 'Stop'", helper,
            "$RepoRoot = " + literal(repo), "$VenvPython = " + literal(sys.executable),
            "$BuildEvidenceDir = " + literal(tmp_path), invocation,
            "exit $LASTEXITCODE",
        ]), encoding="utf-8")
        command = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(probe)]
    else:
        python = invocation.split('"')[3] if name != BUILDERS[0] else invocation.split('"')[1]
        command = [sys.executable, "-c", python, str(repo), str(evidence)]

    result = subprocess.run(command, cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(evidence.read_text(encoding="utf-8")) == {"array_factor_fix": "corrected"}
