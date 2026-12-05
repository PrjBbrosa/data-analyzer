import json
import os
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
BUILDERS = ("build_windows_folder.ps1", "build_windows_folder_lite.ps1",
            "build_windows_folder_lite_modular.ps1")


@pytest.mark.parametrize("name", BUILDERS)
def test_official_wheel_install_and_preflight_precede_packaging(name):
    script = (ROOT / "tools" / name).read_text(encoding="utf-8")
    install_start = script.index("if (-not $SkipInstall) {")
    install_end = script.index("\n}", install_start)
    install = script.index('"--only-binary=asammdf", "-r", $Requirements')
    preflight = script.index("preflight(strict=True)")
    packaging = script.index("Write-Step \"Preparing output directories\"") if name != BUILDERS[0] else script.index("if (-not $KeepPrevious)")
    assert install_start < install < install_end < preflight < packaging
    assert all(old not in script for old in ("$MdfWheel", "$MdfSourceArchive", "--find-links", "_require_fixed_arrays"))
    assert "asammdf-preflight.json" in script
    assert all(module in script for module in ("mf4_analyzer.io.import_worker",
                                               "mf4_analyzer.io.import_transport",
                                               "mf4_analyzer.ui.main_window.import_coordinator"))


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
