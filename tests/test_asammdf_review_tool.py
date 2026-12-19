from io import BytesIO
import json
import tarfile

import pytest

from tools import review_asammdf_release as review


@pytest.fixture
def releases(tmp_path, monkeypatch):
    original = {name: b"baseline\n" for name in review.FILES}

    def sdist(version, **overrides):
        path = tmp_path / f"{version}.tar.gz"
        with tarfile.open(path, "w:gz") as archive:
            for name, data in (original | overrides).items():
                member = tarfile.TarInfo(f"asammdf-{version}/src/asammdf/blocks/{name}")
                member.size = len(data)
                archive.addfile(member, BytesIO(data))
        return path

    sdist("8.8.35")
    manifest = tmp_path / "reviewed.json"
    manifest.write_text(json.dumps({"8.8.35": {
        "files": {name: review.sha256(data) for name, data in original.items()},
        "probe": "corrected", "reviewed_on": "2026-12-05",
    }}))
    monkeypatch.setattr(review, "fetch_sdist", lambda version, work: work / f"{version}.tar.gz")
    return manifest, sdist


def test_unchanged_sources_still_require_the_candidate_wheel_probe(releases, tmp_path, monkeypatch):
    manifest, sdist = releases
    sdist("8.8.36")
    calls = []

    def probe(version, work, hashes):
        calls.append((version, hashes))
        return "upstream_ok"

    monkeypatch.setattr(review, "probe_wheel", probe)
    assert review.review_release("8.8.36", manifest, tmp_path)
    recorded = json.loads(manifest.read_text())
    assert recorded["8.8.36"]["probe"] == "upstream_ok"
    assert calls == [("8.8.36", recorded["8.8.35"]["files"])]


def test_changed_sources_print_diff_and_require_exact_manual_acceptance(
    releases, tmp_path, monkeypatch, capsys,
):
    manifest, sdist = releases
    candidate = sdist("8.8.36", **{"cutils.c": b"new version\n"})
    before = manifest.read_bytes()
    calls = []

    def probe(version, work, hashes):
        calls.append(version)
        return "corrected"

    monkeypatch.setattr(review, "probe_wheel", probe)
    assert not review.review_release("8.8.36", manifest, tmp_path)
    assert not review.review_release("8.8.36", manifest, tmp_path, accepted_source="0" * 64)
    assert manifest.read_bytes() == before
    assert calls == []
    output = capsys.readouterr().out
    assert "--- 8.8.35/cutils.c" in output and "+new version" in output
    digest = review.sha256(candidate.read_bytes())
    assert f"--accept-reviewed-source {digest}" in output
    assert review.review_release("8.8.36", manifest, tmp_path, accepted_source=digest)
    assert calls == ["8.8.36"]


def test_failed_probe_leaves_review_list_untouched(releases, tmp_path, monkeypatch):
    manifest, sdist = releases
    sdist("8.8.36")
    before = manifest.read_bytes()
    monkeypatch.setattr(review, "probe_wheel", lambda *args: "unavailable")
    assert not review.review_release("8.8.36", manifest, tmp_path)
    assert manifest.read_bytes() == before


def test_wheel_with_missing_standalone_positions_is_rejected(tmp_path, monkeypatch):
    import subprocess

    version = "8.8.36"
    (tmp_path / version).mkdir()
    run = subprocess.run

    def install_stub_or_run_probe(cmd, **kwargs):
        if "pip" in cmd:
            package = review.Path(cmd[cmd.index("--target") + 1]) / "asammdf"
            package.mkdir()
            # Importing the parent package first would mask an invalid probe.
            (package / "__init__.py").write_text("raise RuntimeError('unexpected package import')")
            return
        return run(cmd, **kwargs)

    monkeypatch.setattr(review.subprocess, "run", install_stub_or_run_probe)
    with pytest.raises(subprocess.CalledProcessError) as error:
        review.probe_wheel(version, tmp_path, {"mdf_v4.py": "", "v4_blocks.py": ""})
    assert "standalone cutils.positions" in error.value.stderr
