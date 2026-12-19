#!/usr/bin/env python3
"""Review an official asammdf release before changing the requirements pin."""
from __future__ import annotations

import argparse
from datetime import date
import difflib
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from packaging.version import Version

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "mf4_analyzer/io/asammdf_reviewed.json"
WORK = ROOT / ".state/asammdf-review"
FILES = ("cutils.c", "mdf_v4.py", "v4_blocks.py")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def fetch_sdist(version, work):
    with urlopen(f"https://pypi.org/pypi/asammdf/{version}/json", timeout=30) as response:
        release = json.load(response)
    sdist, = (artifact for artifact in release["urls"] if artifact["packagetype"] == "sdist")
    filename = f"asammdf-{version}.tar.gz"
    if sdist["filename"] != filename:
        raise ValueError(f"Unexpected sdist name: {sdist['filename']}")
    expected = sdist["digests"]["sha256"]
    path = work / version / filename
    if not path.is_file() or sha256(path.read_bytes()) != expected:
        with urlopen(sdist["url"], timeout=60) as response:
            content = response.read()
        if sha256(content) != expected:
            raise ValueError(f"PyPI sdist digest mismatch: {filename}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return path


def source_files(version, archive_path):
    with tarfile.open(archive_path, "r:gz") as archive:
        result = {}
        for name in FILES:
            member = archive.getmember(f"asammdf-{version}/src/asammdf/blocks/{name}")
            if not member.isfile():
                raise ValueError(f"Expected a regular sdist member: {member.name}")
            with archive.extractfile(member) as stream:
                result[name] = stream.read()
        return result


def probe_wheel(version, work, hashes):
    # The candidate lives ahead of the current pin. The calling environment
    # supplies its dependencies, and no candidate files enter that environment.
    with TemporaryDirectory(prefix="wheel-", dir=work / version) as directory:
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "install", "--no-input", "--no-deps",
            "--only-binary=:all:", "--index-url", "https://pypi.org/simple",
            "--target", directory, f"asammdf=={version}",
        ], check=True, timeout=180)
        code = """
import hashlib, json, sys
from pathlib import Path
target, root = map(Path, sys.argv[1:3])
sys.path[:0] = [str(target), str(root)]
from mf4_analyzer.signal._envelope_cutils import _load_cutils
extension = _load_cutils()
if (not callable(getattr(extension, "positions", None))
        or not Path(extension.__file__).resolve().is_relative_to(target.resolve())
        or "asammdf" in sys.modules or "pandas" in sys.modules):
    raise SystemExit("Candidate lacks standalone cutils.positions")
import asammdf
from mf4_analyzer.io.asammdf_compat import ensure_array_factors
package = Path(asammdf.__file__).resolve().parent
if asammdf.__version__ != sys.argv[3] or not package.is_relative_to(target.resolve()):
    raise SystemExit('Probe did not load the candidate wheel')
for name, expected in json.loads(sys.argv[4]).items():
    if hashlib.sha256((package / 'blocks' / name).read_bytes()).hexdigest() != expected:
        raise SystemExit(f'Wheel source differs from the reviewed sdist: {name}')
print(ensure_array_factors())
"""
        probe_hashes = {name: hashes[name] for name in ("mdf_v4.py", "v4_blocks.py")}
        result = subprocess.run(
            [sys.executable, "-I", "-c", code, directory, str(ROOT), version, json.dumps(probe_hashes)],
            check=True, capture_output=True, text=True, timeout=45,
        )
        return result.stdout.strip()


def review_release(version, manifest, work, *, accepted_source=None):
    version = str(Version(version))
    reviews = json.loads(manifest.read_text(encoding="utf-8"))
    baseline = version if version in reviews else max(reviews, key=Version)
    candidate_path = fetch_sdist(version, work)
    candidate = source_files(version, candidate_path)
    hashes = {name: sha256(data) for name, data in candidate.items()}
    if hashes != reviews[baseline]["files"]:
        reference = source_files(baseline, fetch_sdist(baseline, work))
        if {name: sha256(data) for name, data in reference.items()} != reviews[baseline]["files"]:
            raise ValueError(f"Reference sdist {baseline} does not match the review list")
        for name in FILES:
            if reference[name] != candidate[name]:
                sys.stdout.writelines(difflib.unified_diff(
                    reference[name].decode().splitlines(keepends=True),
                    candidate[name].decode().splitlines(keepends=True),
                    fromfile=f"{baseline}/{name}", tofile=f"{version}/{name}",
                ))
        digest = sha256(candidate_path.read_bytes())
        if accepted_source != digest:
            print(f"Manual review required. After reviewing the diff, rerun with --accept-reviewed-source {digest}")
            return False

    status = probe_wheel(version, work, hashes)
    if status not in {"upstream_ok", "corrected"}:
        print(f"Array stride probe failed: {status}")
        return False
    record = {"reviewed_on": date.today().isoformat(), "files": hashes, "probe": status}
    if reviews.get(version) != record:
        reviews[version] = record
        ordered = {key: reviews[key] for key in sorted(reviews, key=Version)}
        manifest.write_text(json.dumps(ordered, indent=2) + "\n", encoding="utf-8")
    print(f"asammdf {version}: {status}")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--accept-reviewed-source", metavar="SDIST_SHA256",
                        help="accept the exact sdist after manual review of its printed diff")
    args = parser.parse_args()
    try:
        return 0 if review_release(args.version, MANIFEST, WORK,
                                   accepted_source=args.accept_reviewed_source) else 1
    except subprocess.CalledProcessError as exc:
        print(exc.stderr or exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.TimeoutExpired) as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
