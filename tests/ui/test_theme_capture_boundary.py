"""Previews and screen copies keep to the theme they were made in (graphite plan T6c/T6d).

The theme is frozen per process, so the cross-theme halves run
``_theme_capture_probe.py`` in fresh ``TRACELAB_THEME`` processes.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from PyQt5.QtCore import QBuffer, QIODevice
from PyQt5.QtGui import QColor, QImage

from mf4_analyzer.ui.chart_stack.ultraview.preview_sidecar import (
    SIDECAR_FORMAT,
    SidecarImagePayload,
    canonical_ref_hash,
    open_preview_sidecar,
    publish_sidecar_image,
    restore_preview_sidecar,
    save_preview_sidecar,
)
from mf4_analyzer.ui.chart_stack.ultraview.preview_store import PreviewStore
from mf4_analyzer.ui.ultraview_state import PreviewMeta, make_ref

_REPO = Path(__file__).resolve().parents[2]
_PROBE = Path(__file__).with_name("_theme_capture_probe.py")
_REF = make_ref("time", "view-a")
_OTHER = make_ref("fft", "view-b")


def _workspace(*refs):
    return {"schema": 2, "workspace": {"boards": [{
        "placements": [{"slot_id": f"s{i}", **ref.to_dict()} for i, ref in enumerate(refs)],
        "unplaced": [],
    }]}}


def _png(color="#335577"):
    image = QImage(32, 24, QImage.Format_ARGB32)
    image.fill(QColor(color))
    buffer = QBuffer()
    assert buffer.open(QIODevice.WriteOnly)
    assert image.save(buffer, "PNG")
    return bytes(buffer.data())


def _meta_raw(view_id, theme):
    meta = {"captured_at": 1.0, "axis_kind": "time", "x_unit": "s", "x_range": [0.0, 1.0],
            "y_unit": "Nm", "title": view_id, "source_summary": "s", "tab_color": "#123456"}
    if theme is not ...:
        meta["theme"] = theme
    return meta


def _write_archive(tmp_path, themes):
    """Hand-built sidecar: one entry per ``(ref, theme)``; ``...`` omits the field."""
    project = tmp_path / "session.tlproj"
    sidecar_dir = Path(f"{project}.ultraview")
    sidecar_dir.mkdir()
    generation = "generation123"
    archive = sidecar_dir / f"{generation}.uvpz"
    entries, images = [], {}
    for ref, theme in themes:
        png = _png()
        name = f"images/{canonical_ref_hash(ref)}.png"
        images[name] = png
        entries.append({"ref": ref.to_dict(), "image": name, "captured_digest": ref.view_id,
                        "meta": _meta_raw(ref.view_id, theme), "width": 32, "height": 24,
                        "bytes": len(png), "sha256": hashlib.sha256(png).hexdigest()})
    manifest = json.dumps({"format": SIDECAR_FORMAT, "generation": generation, "entries": entries},
                          ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", manifest)
        for name, png in images.items():
            bundle.writestr(name, png)
    descriptor = {"format": SIDECAR_FORMAT, "path": archive.relative_to(tmp_path).as_posix(),
                  "generation": generation, "manifest_sha256": hashlib.sha256(manifest).hexdigest()}
    return project, descriptor


@pytest.mark.parametrize("theme", ["graphite", "no-such-theme", 7, None])
def test_light_refuses_previews_of_another_or_unknown_theme_without_a_warning(qapp, tmp_path, theme):
    project, descriptor = _write_archive(tmp_path, [(_REF, ...), (_OTHER, theme)])
    opened = open_preview_sidecar(project, _workspace(_REF, _OTHER), descriptor)
    assert opened.ok
    assert [item.ref for item in opened.images] == [_REF]  # legacy entry = light
    assert opened.theme_skipped_refs == (_OTHER,)
    assert opened.rejected_refs == () and opened.warnings == ()

    store = PreviewStore()
    restored = restore_preview_sidecar(project, _workspace(_REF, _OTHER), store, descriptor)
    assert restored.loaded_refs == (_REF,)
    assert store.get(_OTHER) is None  # never published: the card keeps its empty state


def test_refused_preview_is_not_carried_into_the_next_save(qapp, tmp_path):
    project, descriptor = _write_archive(tmp_path, [(_REF, "precision_light"), (_OTHER, "graphite")])
    store = PreviewStore()
    restore_preview_sidecar(project, _workspace(_REF, _OTHER), store, descriptor)
    saved = save_preview_sidecar(project, _workspace(_REF, _OTHER), store, generation="nextgen01")
    assert saved.ok and saved.saved_refs == (_REF,)
    with zipfile.ZipFile(tmp_path / saved.descriptor["path"]) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
    assert [entry["meta"]["theme"] for entry in manifest["entries"]] == ["precision_light"]


def test_batched_publish_rechecks_the_payload_theme(qapp):
    meta = PreviewMeta(ref=_REF, captured_at=1.0, axis_kind="time", x_unit="s",
                       x_range=(0.0, 1.0), y_unit="Nm", title="t",
                       source_summary="s", tab_color="#123456")
    store = PreviewStore()
    payload = SidecarImagePayload(ref=_REF, image_bytes=_png(), captured_digest="d",
                                  meta=meta, width=32, height=24, theme="graphite")
    with pytest.raises(ValueError):  # the capture coordinator's queue catches ValueError
        publish_sidecar_image(store, payload)
    assert store.get(_REF) is None


def _probe(theme, *args):
    env = dict(os.environ, PYTHONPATH=str(_REPO), QT_QPA_PLATFORM="offscreen", TMPDIR="/tmp")
    env.pop("TRACELAB_THEME", None)
    if theme:
        env["TRACELAB_THEME"] = theme
    result = subprocess.run([sys.executable, str(_PROBE), *map(str, args)], cwd=_REPO, env=env,
                            capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_previews_round_trip_light_graphite_light_only_within_their_theme(tmp_path):
    workspace = tmp_path / "workspace.json"
    workspace.write_text(json.dumps(_workspace(_REF)))
    for saver, opener, expect_loaded in (
        (None, "graphite", False),
        ("graphite", "graphite", True),
        ("graphite", None, False),
        (None, None, True),
    ):
        folder = tmp_path / f"{saver}-{opener}"
        folder.mkdir()
        project = folder / "session.tlproj"
        saved = _probe(saver, "save", project, workspace)
        assert saved["themes"] == [saved["theme"]]
        descriptor = folder / "descriptor.json"
        # Descriptor paths are relative to the project folder; workspace is shared.
        descriptor.write_text(json.dumps(saved["descriptor"]))
        opened = _probe(opener, "open", project, workspace, descriptor)
        assert opened["warnings"] == [], (saver, opener, opened)
        assert opened["rejected"] == []
        assert opened["in_store"] is expect_loaded, (saver, opener, opened)
        assert opened["skipped"] == ([] if expect_loaded else ["view-a"])


@pytest.mark.parametrize("theme", [None, "graphite"])
def test_screen_copy_seams_follow_the_plot_background(theme):
    result = _probe(theme, "seams")
    expected = "#ffffff" if theme is None else "#202124"
    assert result["plot_bg"] == expected
    # Sizes unchanged: 40 + 8 + 50 by the taller 30 (split) / 40 + 4 + 50 (compose).
    assert result["split_size"] == [98, 30]
    assert result["composed_size"] == [94, 30]
    for key in ("split_seam", "split_pad", "composed_seam", "composed_pad"):
        assert result[key] == expected, (key, result)


def test_batch_png_output_ignores_the_ui_theme(tmp_path):
    light = _probe(None, "batch", tmp_path)
    graphite = _probe("graphite", "batch", tmp_path)
    assert light["white"]["corner"] == "#ffffffff"
    assert light["transparent"]["corner"].startswith("#00")
    for background in ("white", "transparent", "dark"):
        assert light[background] == graphite[background], background
