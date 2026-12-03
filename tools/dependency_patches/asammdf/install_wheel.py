"""Install, or check, the MDF reader wheel that build_wheel.py just produced.

Usage (run with the build environment's Python):
  python tools/dependency_patches/asammdf/install_wheel.py --wheel-dir DIR --install
  python tools/dependency_patches/asammdf/install_wheel.py --wheel-dir DIR [--evidence DIR]

A reused build environment can already hold ``asammdf==8.8.32+tracelab.1``
from an earlier build. ``pip install --find-links`` then reports "already
satisfied" and keeps the old files, while the build record would copy the new
wheel's report. This tool selects the one wheel in DIR, checks it against its
report, force-reinstalls only that distribution from that file, and then
compares every installed file with the wheel's RECORD. Without ``--install``
it only compares, which is what ``-SkipInstall`` builds run.
"""
from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile


DISTRIBUTION = "asammdf"
VERSION = "8.8.32+tracelab.1"  # Same pin as build_wheel.py and requirements.txt.
WHEEL_GLOB = f"{DISTRIBUTION}-{VERSION}-*.whl"


class WheelMismatch(RuntimeError):
    pass


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def select_wheel(wheel_dir):
    """The single built wheel and its report; the report must name its bytes."""
    wheel_dir = Path(wheel_dir)
    wheels = sorted(wheel_dir.glob(WHEEL_GLOB))
    if len(wheels) != 1:
        raise WheelMismatch(
            f"Expected exactly one {WHEEL_GLOB} in {wheel_dir}, found {len(wheels)}; "
            "rebuild the MDF reader into a clean output directory")
    wheel = wheels[0]
    report_path = wheel.with_name(wheel.name + ".json")
    if not report_path.is_file():
        raise WheelMismatch(f"Build report is missing for {wheel.name}")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    actual = _sha256(wheel)
    if report.get("wheel") != wheel.name or report.get("sha256") != actual:
        raise WheelMismatch(
            f"Build report does not describe {wheel.name} (report sha256="
            f"{report.get('sha256')}, wheel sha256={actual}); rebuild the MDF reader")
    return wheel, report_path, report


def _record_hashes(wheel):
    """{relative path: urlsafe-b64 sha256} for every hashed file in the wheel."""
    with zipfile.ZipFile(wheel) as archive:
        records = [name for name in archive.namelist()
                   if name.endswith(".dist-info/RECORD") and name.count("/") == 1]
        if len(records) != 1:
            raise WheelMismatch(f"{wheel.name} has no single RECORD")
        text = archive.read(records[0]).decode("utf-8")
    hashes = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) >= 2 and row[1].startswith("sha256="):
            hashes[row[0]] = row[1][len("sha256="):]
    if not hashes:
        raise WheelMismatch(f"{wheel.name} RECORD lists no hashes")
    return hashes


def _file_hash(path):
    digest = hashlib.sha256(Path(path).read_bytes()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def installed_mismatches(wheel):
    """Files whose installed bytes differ from the wheel; empty means it is this wheel."""
    from importlib import metadata

    try:
        dist = metadata.distribution(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return [f"{DISTRIBUTION} is not installed"]
    if dist.version != VERSION:
        return [f"installed {DISTRIBUTION} {dist.version} != {VERSION}"]
    problems = []
    for relative, expected in sorted(_record_hashes(wheel).items()):
        target = Path(dist.locate_file(relative))
        if not target.is_file():
            problems.append(f"missing {relative}")
        elif _file_hash(target) != expected:
            problems.append(f"differs {relative}")
    return problems


def _extensions(wheel):
    """Native modules of the wheel as SHA-256 hex, comparable with Get-FileHash
    on the installed and frozen copies."""
    return {name: base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).hex()
            for name, value in _record_hashes(wheel).items()
            if name.endswith((".pyd", ".so"))}


def install(wheel):
    # Only this distribution is reinstalled, only from this file.
    subprocess.run([sys.executable, "-m", "pip", "install", "--force-reinstall",
                    "--no-deps", "--no-index", str(wheel)], check=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--wheel-dir", type=Path, required=True)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args(argv)
    try:
        wheel, report_path, report = select_wheel(args.wheel_dir)
        if args.install:
            install(wheel)
            # A fresh interpreter reads the reinstalled metadata, not a cache.
            result = subprocess.run([sys.executable, str(Path(__file__).resolve()),
                                     "--wheel-dir", str(args.wheel_dir)])
            return result.returncode
        problems = installed_mismatches(wheel)
        if problems:
            raise WheelMismatch(
                f"Installed {DISTRIBUTION} is not {wheel.name} ({'; '.join(problems[:5])}). "
                "Run the build without -SkipInstall to install the selected wheel.")
    except WheelMismatch as exc:
        print(f"MDF reader wheel check failed: {exc}", file=sys.stderr)
        return 1
    facts = {"wheel": wheel.name, "sha256": report["sha256"],
             "installed": "matches wheel RECORD", "extensions": _extensions(wheel)}
    if args.evidence is not None:
        args.evidence.mkdir(parents=True, exist_ok=True)
        shutil.copy2(report_path, args.evidence / report_path.name)
        (args.evidence / "asammdf-installed-wheel.json").write_text(
            json.dumps(facts, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(facts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
