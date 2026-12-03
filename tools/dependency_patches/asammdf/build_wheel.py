"""Build the pinned TraceLab MDF reader without modifying the caller's runtime.

Usage: python tools/dependency_patches/asammdf/build_wheel.py --output DIR
Requires git and a native C compiler. Install the resulting wheel separately.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import urllib.request
import venv


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def patch_bytes(path):
    """LF patch bytes. Windows autocrlf rewrites the working tree to CRLF."""
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def _env_value(env, name, default=None):
    """Windows variable names are case-insensitive; a copied dict is not.

    ``os.environ`` on Windows reports most keys upper-cased (``PROGRAMFILES(X86)``),
    so a mixed-case lookup in the plain copy would silently miss them.
    """
    if name in env:
        return env[name]
    folded = name.upper()
    for key, value in env.items():
        if key.upper() == folded:
            return value
    return default


def _probe_msvc(env, target):
    compiler = shutil.which("cl.exe", path=_env_value(env, "PATH", ""))
    if not compiler:
        return None, "cl.exe is missing from PATH"
    architecture = {"x86": "_M_IX86", "x64": "_M_X64", "arm64": "_M_ARM64"}[target]
    with tempfile.TemporaryDirectory(prefix="tracelab-msvc-") as work:
        (Path(work) / "probe.c").write_text(
            f"#include <windows.h>\n#ifndef {architecture}\n#error Wrong MSVC target\n#endif\n"
            "int main(void) { return (int)GetCurrentProcessId() == 0; }\n",
            encoding="ascii",
        )
        result = subprocess.run(
            [compiler, "/nologo", "probe.c"], cwd=work, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )
    return (compiler if result.returncode == 0 else None,
            result.stdout.decode("utf-8", errors="replace").strip())


def _windows_compiler_env(env):
    target = {"win32": "x86", "win-amd64": "x64", "win-arm64": "arm64"}.get(
        sysconfig.get_platform().lower()
    )
    if target is None:
        raise RuntimeError(f"Unsupported Windows Python target: {sysconfig.get_platform()}")

    compiler, initial_detail = _probe_msvc(env, target)
    if compiler:
        print(f"MSVC target={target}, compiler={compiler} (active environment)", flush=True)
        return env

    installer = Path(_env_value(env, "ProgramFiles(x86)", r"C:\Program Files (x86)"))
    vswhere = installer / "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    component = "ARM64" if target == "arm64" else "x86.x64"
    if not vswhere.is_file():
        raise RuntimeError(f"MSVC for {target} is unavailable: {initial_detail}. Install C++ Build Tools and a Windows SDK.")
    instance = subprocess.check_output(
        [str(vswhere), "-latest", "-products", "*", "-requires",
         f"Microsoft.VisualStudio.Component.VC.Tools.{component}", "-property",
         "installationPath", "-utf8"], encoding="utf-8", timeout=30,
    ).strip()
    devcmd = Path(instance) / "Common7" / "Tools" / "VsDevCmd.bat"
    if not instance or not devcmd.is_file():
        raise RuntimeError(f"No Visual Studio C++ Build Tools instance for {target}: {initial_detail}")

    # Match the Python process, including x64 Python on Windows ARM64. Capture
    # the environment from CMD itself to avoid a temporary batch file on disk.
    launch_env = {key: value for key, value in env.items() if not key.upper().startswith("VSCMD_")}
    launch_env["TRACELAB_VSDEVCMD"] = str(devcmd)
    cmd = _env_value(env, "COMSPEC")
    if not cmd:
        raise RuntimeError("COMSPEC is not set; cannot activate VsDevCmd")
    result = subprocess.run(
        f'"{cmd}" /d /u /s /c "call "%TRACELAB_VSDEVCMD%" -no_logo '
        f'-arch={target} -host_arch={target} >nul && set"',
        executable=cmd, cwd=tempfile.gettempdir(), env=launch_env,
        stdout=subprocess.PIPE, timeout=60,
    )
    if result.returncode:
        raise RuntimeError(f"VsDevCmd failed for {target} in {instance} (exit {result.returncode})")
    activated = {}
    for line in result.stdout.decode("utf-16-le").splitlines():
        key, sep, value = line.partition("=")
        if key and sep:
            activated[key.upper()] = value
    activated.pop("TRACELAB_VSDEVCMD", None)
    compiler, detail = _probe_msvc(activated, target)
    if not compiler:
        raise RuntimeError(f"MSVC/Windows SDK probe for {target} failed in {instance}: {detail}")
    print(f"MSVC target={target}, instance={instance}, compiler={compiler}", flush=True)
    return activated


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    here = Path(__file__).resolve().parent
    lock = json.loads((here / 'source.lock.json').read_text())
    env = {**os.environ, 'SOURCE_DATE_EPOCH': '1792195200'}
    wheel_settings = []
    if os.name == "nt":
        env = _windows_compiler_env(env)
        # Use the Ninja pinned by the build lock and the release CPython ABI.
        env["CMAKE_GENERATOR"] = "Ninja"
        wheel_settings = [
            "--config-settings=cmake.build-type=Release",
            "--config-settings=cmake.define.CMAKE_BUILD_TYPE=Release",
            "--config-settings=cmake.define.CMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL",
        ]
    with tempfile.TemporaryDirectory(prefix='tracelab-mdf-build-') as tmp:
        tmp = Path(tmp)
        archive = tmp / 'source.tar.gz'
        urllib.request.urlretrieve(lock['source']['url'], archive)
        if digest(archive) != lock['source']['sha256']:
            raise RuntimeError('asammdf source hash mismatch')
        with tarfile.open(archive) as tar:
            tar.extractall(tmp / 'source', filter='data')
        source, = (tmp / 'source').iterdir()
        for name, expected in lock['source_files'].items():
            if digest(source / name) != expected:
                raise RuntimeError(f'Unreviewed source: {name}')
        for name, expected in lock['patches'].items():
            payload = patch_bytes(here / name)
            if hashlib.sha256(payload).hexdigest() != expected:
                raise RuntimeError(f'Patch hash mismatch: {name}')
            # Apply the LF form. A CRLF working copy still matches the lock,
            # and git apply then sees the same bytes the source tree uses.
            normalized = tmp / name
            normalized.write_bytes(payload)
            # Zero-context patches avoid whitespace-only context lines in Git.
            # Exact source hashes above prevent applying to a shifted source.
            subprocess.run(['git', 'apply', '--unidiff-zero', '--check', str(normalized)], cwd=source, check=True)
            subprocess.run(['git', 'apply', '--unidiff-zero', str(normalized)], cwd=source, check=True)
        build_env = tmp / 'venv'
        venv.EnvBuilder(with_pip=True).create(build_env)
        python = build_env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        subprocess.run([str(python), '-m', 'pip', 'install', '--require-hashes',
                        '--only-binary=:all:', '-r', str(here / 'build-requirements.lock')], check=True)
        if os.name == "nt":
            env["PATH"] = os.pathsep.join((str(python.parent), env["PATH"]))
        subprocess.run([str(python), '-m', 'pip', 'wheel', '--no-deps',
                        '--no-build-isolation', *wheel_settings,
                        '--wheel-dir', str(output), str(source)],
                       env=env, check=True)
        wheels = list(output.glob('asammdf-8.8.32+tracelab.1-*.whl'))
        if len(wheels) != 1:
            raise RuntimeError('Use a separate output directory per Python/platform build')
        wheel = wheels[0]
        report = {'wheel': wheel.name, 'sha256': digest(wheel), 'source': lock,
                  'python': sys.version, 'platform': platform.platform(),
                  'machine': platform.machine(), 'source_date_epoch': env['SOURCE_DATE_EPOCH'],
                  'build_lock_sha256': digest(here / 'build-requirements.lock'),
                  'patched_files': {name: digest(source / name) for name in lock['source_files']},
                  'build_packages': subprocess.check_output(
                      [str(python), '-m', 'pip', 'freeze'], text=True).splitlines()}
        (output / (wheel.name + '.json')).write_text(json.dumps(report, indent=2) + '\n')
        # Retain the exact modified LGPL source and license for distribution.
        with tarfile.open(output / 'asammdf-8.8.32+tracelab.1-source.tar.gz', 'w:gz') as tar:
            tar.add(source, arcname='asammdf-8.8.32+tracelab.1',
                    filter=lambda info: None if '/build/' in info.name else info)
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
