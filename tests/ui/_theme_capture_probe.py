"""One theme process for preview-sidecar and screen-copy checks (graphite plan T6c/T6d).

Run as a script with ``TRACELAB_THEME`` set; ``tests/ui/test_theme_capture_boundary.py``
drives it. Commands (argv[1]):

- ``save <project> <workspace.json>``: publish one solid preview and save the sidecar;
  print the descriptor and the manifest's recorded themes.
- ``open <project> <workspace.json> <descriptor.json>``: open/restore the sidecar into an
  empty store; print loaded / skipped / rejected refs and warning codes.
- ``seams``: compose two plot-background pixmaps through ``_combined_split_pixmap`` and
  ``_compose_pixmaps``; print the seam pixel colors and output sizes.
- ``batch <dir>``: render one batch time chart on white / transparent / dark and print
  each PNG's size, corner pixel and pixel hash (the UI theme must not reach Batch).
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

from PyQt5.QtGui import QColor, QImage, QPixmap
from PyQt5.QtWidgets import QApplication, QWidget

app = QApplication([])

from mf4_analyzer.ui.chart_stack.ultraview import preview_sidecar as sidecar  # noqa: E402
from mf4_analyzer.ui.chart_stack.ultraview.preview_store import PreviewStore  # noqa: E402
from mf4_analyzer.ui.ultraview_state import PreviewMeta, make_ref  # noqa: E402
from mf4_analyzer.ui_kit.themes.active import PLOT_COLORS, theme_id  # noqa: E402

REF = make_ref("time", "view-a")


def _meta():
    return PreviewMeta(ref=REF, captured_at=1.0, axis_kind="time", x_unit="s",
                       x_range=(0.0, 1.0), y_unit="Nm", title="t",
                       source_summary="s", tab_color="#335577")


def _image():
    image = QImage(32, 24, QImage.Format_ARGB32)
    image.fill(QColor(PLOT_COLORS["PLOT_BG"]))
    return image


def save(project, workspace_path):
    store = PreviewStore()
    assert store.publish(REF, _image(), digest="d", meta=_meta())
    workspace = json.loads(Path(workspace_path).read_text())
    saved = sidecar.save_preview_sidecar(project, workspace, store)
    assert saved.ok and saved.descriptor is not None
    archive = Path(project).parent / saved.descriptor["path"]
    with zipfile.ZipFile(archive) as bundle:
        manifest = json.loads(bundle.read("manifest.json"))
    themes = [entry["meta"].get("theme") for entry in manifest["entries"]]
    return {"theme": theme_id(), "descriptor": saved.descriptor, "themes": themes}


def open_(project, workspace_path, descriptor_path):
    workspace = json.loads(Path(workspace_path).read_text())
    descriptor = json.loads(Path(descriptor_path).read_text())
    opened = sidecar.open_preview_sidecar(project, workspace, descriptor)
    store = PreviewStore()
    restored = sidecar.restore_preview_sidecar(project, workspace, store, descriptor)
    return {
        "theme": theme_id(),
        "ok": opened.ok,
        "images": [item.ref.view_id for item in opened.images],
        "skipped": [ref.view_id for ref in opened.theme_skipped_refs],
        "rejected": [ref.view_id for ref in opened.rejected_refs],
        "warnings": [w.code for w in opened.warnings + restored.warnings],
        "loaded": [ref.view_id for ref in restored.loaded_refs],
        "in_store": store.get(REF) is not None,
    }


def _solid(width, height):
    pix = QPixmap(width, height)
    pix.fill(QColor(PLOT_COLORS["PLOT_BG"]))
    return pix


def seams():
    from mf4_analyzer.ui.analysis_section_page import AnalysisSectionPage
    from mf4_analyzer.ui.chart_stack import stack as stack_module

    left, right = _solid(40, 30), _solid(50, 20)

    class _Card:
        canvas = QWidget()

    class _Stack:
        canvas_time = QWidget()
        _secondary_card = _Card()

        def split_active(self):
            return True

        def _flush_pinned_layout(self):
            pass

        def _composite_cursor_pill_onto(self, pixmap, canvas):
            pass

    grabs = iter((left, right))
    stack_module._grab_pixmap_hidpi = lambda canvas, scale: next(grabs)
    split = stack_module.ChartStack._combined_split_pixmap(_Stack()).toImage()
    composed = AnalysisSectionPage._compose_pixmaps(None, [left, right], 1.0).toImage()
    return {
        "theme": theme_id(),
        "plot_bg": QColor(PLOT_COLORS["PLOT_BG"]).name(),
        "split_size": [split.width(), split.height()],
        "split_seam": QColor(split.pixel(44, 5)).name(),
        "split_pad": QColor(split.pixel(70, 25)).name(),
        "composed_size": [composed.width(), composed.height()],
        "composed_seam": QColor(composed.pixel(41, 5)).name(),
        "composed_pad": QColor(composed.pixel(70, 25)).name(),
    }


def batch(out_dir):
    import hashlib

    from mf4_analyzer.batch_image_options import BatchRenderOptions
    from tests.test_batch_render_qt import _context, _qt_api, _time_spec

    *_, render_batch_image, _ = _qt_api()
    result = {"theme": theme_id()}
    for background in ("white", "transparent", "dark"):
        target = Path(out_dir) / f"{theme_id()}-{background}.png"
        render_batch_image(("time", _time_spec(count=1)), target,
                           options=BatchRenderOptions(width_px=480, height_px=320, dpi=96,
                                                      background=background),
                           context=_context())
        image = QImage(str(target)).convertToFormat(QImage.Format_ARGB32)
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        result[background] = {
            "size": [image.width(), image.height()],
            "corner": QColor.fromRgba(image.pixel(1, 1)).name(QColor.HexArgb),
            "pixels": hashlib.sha256(bytes(bits)).hexdigest(),
        }
    return result


if __name__ == "__main__":
    command = sys.argv[1]
    if command == "save":
        result = save(sys.argv[2], sys.argv[3])
    elif command == "open":
        result = open_(sys.argv[2], sys.argv[3], sys.argv[4])
    elif command == "batch":
        result = batch(sys.argv[2])
    else:
        result = seams()
    print(json.dumps(result))
