"""CLI bridge from the frozen-import dependency contract to PowerShell.

It intentionally imports only the standard library plus the contract module,
so it is safe to run before PyInstaller and before optional import packages are
installed in a fresh Windows build virtual environment.
"""
from __future__ import annotations

import argparse
from importlib import metadata
import json
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mf4_analyzer.io.runtime_dependencies import (  # noqa: E402
    DEFAULT_DEPENDENCY_PROFILE,
    LITE_MEDIA_EXCLUDED_MODULES,
    pyinstaller_collection_args,
    validate_windows_packaging_contract,
)


def _package_key(name: str) -> str:
    return name.strip().lower().replace("_", "-").replace(".", "-")


def lock_differences(
    lock: Path, installed: dict[str, str] | None = None, *, flavor: str = "full",
) -> list[str]:
    """Installed packages whose version is not the one recorded in ``lock``.

    The build environment is shared. Lite never installs or bundles the media
    packages, so a copy left there by another build is not its concern.
    """
    if installed is None:
        installed = {d.metadata["Name"]: d.version for d in metadata.distributions()}
    locked = {}
    for line in lock.read_text(encoding="utf-8").splitlines():
        line = line.partition("#")[0].strip()
        if line:
            name, _, version = line.partition("==")
            locked[_package_key(name)] = version
    ignored = set()
    if flavor == "lite":
        ignored = {_package_key(name) for name in LITE_MEDIA_EXCLUDED_MODULES}
    return [
        f"{name} is {version}, lock has {locked.get(_package_key(name), 'no entry')}"
        for name, version in sorted(installed.items())
        if _package_key(name) not in ignored and locked.get(_package_key(name)) != version
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pyinstaller-args-json", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--requirements", type=Path)
    parser.add_argument("--build-script", type=Path, action="append", default=[])
    parser.add_argument("--check-lock", type=Path)
    parser.add_argument("--require-installed", action="store_true")
    parser.add_argument("--flavor", choices=("full", "lite"), default="full")
    parser.add_argument(
        "--profile",
        choices=("bundled", "modular"),
        default=DEFAULT_DEPENDENCY_PROFILE,
    )
    args = parser.parse_args(argv)

    if args.pyinstaller_args_json:
        print(
            json.dumps(
                pyinstaller_collection_args(args.flavor, args.profile),
                ensure_ascii=False,
            )
        )

    if args.verify:
        if args.requirements is None or not args.build_script:
            parser.error("--verify requires --requirements and at least one --build-script")
        failures = validate_windows_packaging_contract(
            args.requirements,
            args.build_script,
            require_installed=args.require_installed,
        )
        if failures:
            for failure in failures:
                print(f"Windows packaging contract: {failure}", file=sys.stderr)
            return 1
        print("Windows packaging contract: OK")

    if args.check_lock is not None:
        differences = lock_differences(args.check_lock, flavor=args.flavor)
        if differences:
            for difference in differences:
                print(f"Windows build lock: {difference}", file=sys.stderr)
            return 1
        print("Windows build lock: OK")

    if not (args.pyinstaller_args_json or args.verify or args.check_lock):
        parser.error("choose --pyinstaller-args-json, --verify and/or --check-lock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
