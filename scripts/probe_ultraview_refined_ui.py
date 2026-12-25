"""Capture a synthetic 20-card UltraView page and time its pan / zoom paints.

TMPDIR=/tmp QT_QPA_PLATFORM=cocoa PYTHONPATH=. .venv/bin/python \
    scripts/probe_ultraview_refined_ui.py --baseline --out .state/uv25/before
Repeat with --compare .state/uv25/before --out .state/uv25/after after T4.
Use --pre-card with --compare after T3 (new palette, existing card footer).

The previews are synthetic fixtures. The card and overlay widgets, layout,
camera and paints are the application's. QWidget captures do not certify
physical display presentation or packaged builds.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from types import SimpleNamespace

import qtawesome  # noqa: F401  Load before the first timed layout.
import numpy as np
from PyQt5.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QColor, QFont, QImage, QMouseEvent, QPainter, QPen, QPolygonF

from scripts.probe_analysis_stability import _app, wait


SECTIONS = ("time", "fft", "fft_time", "order", "frf")
TITLES = ("转向力矩", "振动频谱", "加速扫频", "阶次跟踪", "传递特性")
SIGNALS = ("Torque", "Accel Y", "Accel Z", "RPM", "FRF X/Y")
AXES = (("time", "s", 10), ("frequency", "Hz", 500), ("time_freq", "s", 10),
        ("order", "ord", 10), ("frequency", "Hz", 500))
THEMES = ("precision_light", "graphite")


def _chart(section, index, dark):
    """Deterministic example pixels. Never request a source render or job."""
    image = QImage(960, 480, QImage.Format_RGB32)
    image.fill(QColor("#202124" if dark else "#ffffff"))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    try:
        painter.setFont(QFont("Arial", 15))
        _, unit, limit = AXES[SECTIONS.index(section)]
        ink = QColor("#bcbec3" if dark else "#536779")
        for i in range(6):
            x, y = 60 + 174*i, 24 + 80*i
            painter.setPen(QPen(QColor("#3c3e43" if dark else "#e3eaee"), 1.5))
            painter.drawLine(x, 24, x, 424)
            painter.drawLine(60, y, 930, y)
            painter.setPen(ink)
            painter.drawText(QRect(x - 30, 432, 60, 35), Qt.AlignCenter, str(i*limit//5))
            painter.drawText(QRect(2, y - 15, 48, 30), Qt.AlignCenter, f"{1-i*.2:.1f}")
        painter.drawText(8, 457, unit)
        t = np.linspace(0, 1, 871)
        if section == "fft_time":
            y = np.linspace(1, 0, 400)[:, None]
            z = 0.06 + 0.11 * np.random.default_rng(index).random((400, len(t)))
            for k in range(1, 6):
                ridge = (0.03 + t**1.45 * .21) * k
                z += (1.1 - .1*k) * np.exp(-((y-ridge)/.016)**2)
            colors = np.array([[19, 34, 73], [34, 80, 136], [44, 159, 172],
                               [142, 208, 148], [250, 219, 105], [239, 111, 65]])
            rgb = np.stack([np.interp(z, np.linspace(0, 1, 6), c) for c in colors.T], -1)
            data = np.ascontiguousarray(rgb, dtype=np.uint8)
            painter.drawImage(60, 24, QImage(data.data, 871, 400, data.strides[0], QImage.Format_RGB888))
        else:
            colors = ("#89b8fa", "#e6a16f") if dark else ("#306fc2", "#bf663a")
            for j, color in enumerate(colors):
                x = t + j*.013 + index*.001
                if section == "time":
                    wave = np.sin(2*np.pi*(x*3 + x*x*3))
                    values = .5 + .33*wave*(.7 + .3*np.sin(x*10)) + .044*np.sin(x*94)
                    if index % 2:
                        values = .45 + np.exp(-6*x)*.44*np.cos(x*72) + .052*np.sin(x*24)
                elif section == "frf":
                    values = .15 + .7/(1 + ((x-.37)/.085)**2) + .35/(1 + ((x-.74)/.06)**2)
                elif section == "order":
                    values = .4 + .2*np.cos(11*x) + .28*np.sin(6*x)**4 + .015*np.sin(130*x)
                else:
                    values = .02 + np.random.default_rng(index+j).random(len(t))*.07
                    for peak, amp in ((.16, .48), (.32, .82), (.48, .4), (.8, .22)):
                        values += amp * np.exp(-((x-peak)/.008)**2)
                painter.setPen(QPen(QColor(color), 3.6))
                painter.drawPolyline(QPolygonF([QPointF(60+i, 424-400*v) for i, v in enumerate(values)]))
    finally:
        painter.end()
    return image


def _objects():
    from mf4_analyzer.ui.chart_stack.ultraview.author_style import STICKY_PALETTE_TOKENS
    from mf4_analyzer.ultraview_core.model import (
        BoardBox, BoardPoint, ConnectorEndpoint, ConnectorObject, ShapeObject,
        StickyObject, StrokeObject, TextObject,
    )

    yield TextObject("title", "text", text="转向系统  /  工况对比", font_size=24,
                     bold=True, box=BoardBox(0, -1.2, 9, 1))
    notes = ("采集", "校零", "起步", "加速", "稳态", "回正", "转向", "制动",
             "低速", "高速", "左转", "右转", "信号", "幅值", "相位", "复核")
    for i, token in enumerate(STICKY_PALETTE_TOKENS):
        yield StickyObject(f"note{i}", "sticky", palette=token, text=notes[i], font_size=16,
                           box=BoardBox(2.6*(i//2), 29 + 2.4*(i%2), 2.35, 2.1))
    for i, shape in enumerate(("rectangle", "rounded_rectangle", "oval", "rhombus", "triangle")):
        yield ShapeObject(f"shape{i}", "shape", shape=shape, box=BoardBox(22+i*3.2, 29, 2.6, 2),
                          stroke_width=3, stroke_palette="blue", fill_palette="blue")
    for i in range(4):
        x = 22+i*3.2
        yield ConnectorObject(f"link{i}", "connector", route="elbow" if i > 1 else "straight",
                              end_head="arrow" if i % 2 else "none", stroke_width=3,
                              start=ConnectorEndpoint(BoardPoint(x, 31.5)),
                              end=ConnectorEndpoint(BoardPoint(x+2.5, 32.6)))
    for i, tool in enumerate(("pen", "highlighter")):
        yield StrokeObject(tool, "stroke", tool=tool, palette=("teal", "yellow")[i],
                           width_px_100=(5, 17)[i], points=tuple(
                               BoardPoint(22+k*.12, 33.4+i*.5+.12*np.sin(k*.3)) for k in range(100)))


def build_page():
    from mf4_analyzer.theme_choice import active_theme_name
    from mf4_analyzer.ui.chart_stack.ultraview.page import UltraViewPage
    from mf4_analyzer.ui.ultraview_state import (
        FreeGridPlacement, GridRect, UltraViewRef, default_workspace,
    )
    from mf4_analyzer.ui_kit.ultraview_style import ULTRAVIEW_PALETTE

    workspace = default_workspace()
    board = workspace.boards[0]
    board.name = "转向试验"
    board.author_objects.extend(_objects())
    page = UltraViewPage()
    rows = []
    with page.projection_batch():
        for i in range(20):
            kind = (i + 3*(i//5)) % 5
            section = SECTIONS[kind]
            ref = UltraViewRef(section, f"synthetic-{i}")
            row, col = divmod(i, 5)
            board.free_grid.append(FreeGridPlacement(
                ref, GridRect(col*7 + (4 if col >= 3 else 0), row*6 + (4 if row >= 2 else 0), 7, 6)))
            if i in (0, 15):
                board.locked_refs.add(ref)
            status = {6: "stale", 14: "missing", 18: "stale"}.get(i, "fresh")
            name = f"{TITLES[kind]} · {'ABCD'[row]}"
            summary = SIGNALS[kind]
            tab_color = ULTRAVIEW_PALETTE[section]
            rows.append(dict(section=section, view_id=ref.view_id, name=name, tab_color=tab_color,
                             status=status, on_board=True, source_summary=summary))
            axis, unit, end = AXES[kind]
            pixels = None if status == "missing" else _chart(section, i, active_theme_name() == "graphite")
            record = SimpleNamespace(ref=ref, image=pixels, title=name, tab_color=tab_color,
                                     axis_kind=axis, x_unit=unit, x_range=(0., float(end)),
                                     source_summary=f"run-{'ABCD'[row]}.mf4",
                                     captured_digest=None if pixels is None else ref.view_id)
            page.apply_preview_and_status(ref, record, status, True)
        page.set_library_rows(rows)
        page.set_workspace(workspace)
    return page


def expected_metrics(theme, baseline, pre_card=False):
    dark = theme == "graphite"
    if baseline:
        return dict(header=34, footer=24, canvas="#202124" if dark else "#F7F8F7",
                    ink="#E3E1DC" if dark else "#183039")
    return dict(header=34, footer=24 if pre_card else 0, canvas="#202124" if dark else "#F3F4F3",
                ink="#E3E1DC" if dark else "#1D2A2E")


def check_metrics(actual, expected):
    return {k: dict(expected=v, actual=actual.get(k)) for k, v in expected.items()
            if actual.get(k) != v}


def _detail(page):
    # Frame the first two rows of three cards, leaving the other 14 on the Board.
    page.set_board_zoom(1.0)
    wait(80)
    a = page.card_widget("time", "synthetic-0")
    b = page.card_widget("time", "synthetic-7")
    bounds = a.geometry().united(b.geometry())
    zoom = min((page.width()-145)/bounds.width(), (page.height()-310)/bounds.height())
    page.set_board_zoom(zoom)
    wait(180)
    center = a.geometry().united(b.geometry()).center()
    scroll = page.board_scroll_area()
    delta = a.parentWidget().mapTo(scroll.viewport(), center) - scroll.viewport().rect().center()
    scroll.horizontalScrollBar().setValue(scroll.horizontalScrollBar().value() + delta.x() - 24)
    scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().value() + delta.y() + 28)
    wait(200)


class _FrameCounter(QObject):
    count = 0

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Paint:
            self.count += 1
        return False


def _timings(app, page, count):
    """Time camera change plus its synchronous backing-store paint; no PNG or idle wait."""
    scroll = page.board_scroll_area()
    viewport = scroll.viewport()
    origin = viewport.rect().center()
    zoom = page.board_zoom()
    counter = _FrameCounter(page)
    page.card_widget("time", "synthetic-0").installEventFilter(counter)
    result = {}
    for gesture in ("pan", "zoom"):
        samples = []
        first = scroll.horizontalScrollBar().value()
        if gesture == "pan":
            down = QMouseEvent(QEvent.MouseButtonPress, origin, viewport.mapToGlobal(origin),
                               Qt.MiddleButton, Qt.MiddleButton, Qt.NoModifier)
            if not page.begin_board_pan(down, viewport):
                raise RuntimeError("Pan did not start")
        try:
            for index in range(count + 6):
                pos = origin + (QPoint(14, 7) if index % 2 == 0 else QPoint())
                move = QMouseEvent(QEvent.MouseMove, pos, viewport.mapToGlobal(pos),
                                   Qt.NoButton, Qt.MiddleButton, Qt.NoModifier)
                before = scroll.horizontalScrollBar().value(), page.board_zoom()
                count_before = counter.count
                started = perf_counter_ns()
                if gesture == "pan":
                    page.update_board_pan(move)
                else:
                    page.set_board_zoom(zoom * (1.05 if index % 2 == 0 else 1))
                app.sendPostedEvents(None, QEvent.UpdateRequest)
                elapsed = (perf_counter_ns() - started)/1e6
                after = scroll.horizontalScrollBar().value(), page.board_zoom()
                if counter.count == count_before:
                    raise RuntimeError(f"Card did not paint during {gesture}")
                if after == before:
                    raise RuntimeError(f"Camera did not move during {gesture}")
                if index >= 6:
                    samples.append(round(elapsed, 4))
                app.processEvents()
        finally:
            if gesture == "pan":
                page.end_board_pan()
                if scroll.horizontalScrollBar().value() != first:
                    raise RuntimeError("Pan did not return to start")
        result[gesture] = dict(median_ms=median(samples), frames_ms=samples)
        wait(220)
    return result


def _panels(page):
    rail = page.tool_rail()
    for name in ("library", "layout", "filter", "unplaced"):
        yield name, rail.panel_button(name).click
    yield "boards", page.board_island().menu_button().click
    yield "display", page.global_island().display_button().click
    yield "export", page.global_island().export_button().click
    yield "author_pointer", page._show_pointer_popover
    for tool in ("sticky", "shapes", "draw"):
        yield "author_" + tool, rail.tool_button(tool).click


def _review_shots(page, output):
    from PyQt5.QtWidgets import QLabel
    from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import board_box_to_pixels
    from mf4_analyzer.ui.chart_stack.ultraview.author_style import contrast_ratio
    from mf4_analyzer.ui.chart_stack.ultraview.tool_rail import PANEL_UNPLACED
    from mf4_analyzer.ultraview_core.model import BoardBox, TextObject

    box = (0, -1.2, 9, 1)
    sample = TextObject("sample", "text", text="转向系统工况对比", font_size=14,
                        box=BoardBox(*box))
    board = page.board()
    board.author_objects[:] = [sample]
    page.set_board(board)
    ink = {}
    for zoom in (100, 50, 40):
        page.set_board_zoom(zoom / 100)
        wait(180)
        layer = page._free_grid.author_paint_layer()
        model = layer.model()
        x, y, w, h = board_box_to_pixels(box, model.metrics, origin_offset=model.origin_offset)
        crop = layer.grab(QRect(round(x), round(y), round(w), round(h)))
        if not crop.save(str(output / f"text-{zoom}.png")):
            raise RuntimeError("Cannot save text sample")
        image = crop.toImage().convertToFormat(QImage.Format_RGBA8888)
        pixels = np.frombuffer(image.constBits().asstring(image.sizeInBytes()), dtype=np.uint8)
        mask = pixels.reshape(image.height(), image.width(), 4)[:, :, 3] > 64
        ys, xs = np.where(mask)
        dpr = crop.devicePixelRatioF()
        ink[zoom] = dict(scale=model.metrics.scale,
                         width=float(np.ptp(xs) + 1) / dpr if xs.size else 0,
                         height=float(np.ptp(ys) + 1) / dpr if ys.size else 0,
                         bottom=float(image.height() - 1 - ys.max()) / dpr if ys.size else 0)

    rail = page.tool_rail()
    rail.set_badge(PANEL_UNPLACED, 8)
    rail.set_stale_count(2)
    wait(120)
    if not rail.grab().save(str(output / "badges.png")):
        raise RuntimeError("Cannot save rail")
    badges = {}
    for name, button in (("SyncAll", rail.sync_all_button()),
                         ("Unplaced", rail.panel_button(PANEL_UNPLACED))):
        badge = rail.findChild(QLabel, f"ultraViewRail{name}Badge")
        rect = QRect(button.mapTo(rail, QPoint()), button.size())
        icon = QRect(QPoint(), button.iconSize())
        icon.moveCenter(rect.center())
        overlap = icon.intersected(badge.geometry())
        palette = badge.palette()
        badges[name] = dict(size=[badge.width(), badge.height()], visible=badge.isVisible(),
                            corner=badge.geometry().topRight() == rect.topRight(),
                            overlap=overlap.width()*overlap.height() / (icon.width()*icon.height()),
                            contrast=contrast_ratio(palette.windowText().color().getRgb()[:3],
                                                    palette.window().color().getRgb()[:3]))
    return ink, badges


def check_review_shots(ink, badges):
    errors = {}
    for zoom, sample in ink.items():
        scale = zoom / 100
        # Qt rounds the font to integer pixels before laying out the string.
        ratio = round(14 * scale) / 14
        if (abs(sample["scale"] - scale) > .001 or sample["bottom"] <= 0
                or sample["width"] <= 0 or sample["height"] <= 0
                or abs(sample["width"] - ink[100]["width"] * ratio) > 4
                or abs(sample["height"] - ink[100]["height"] * ratio) > 2):
            errors[f"text-{zoom}"] = sample
    for name, badge in badges.items():
        if (not badge["visible"] or not badge["corner"] or badge["size"] != [14, 14]
                or badge["overlap"] > .25 or badge["contrast"] < 4.5):
            errors[f"badge-{name}"] = badge
    return errors


def _run(app, args, theme):
    from mf4_analyzer.ui_kit.theme_runtime import switch_theme
    from mf4_analyzer.ui_kit.ultraview_style import ULTRAVIEW_PALETTE
    from mf4_analyzer.theme_choice import active_theme_name

    if active_theme_name() != theme and not switch_theme(app, theme):
        raise RuntimeError(f"Could not activate {theme}")
    output = args.out / theme
    output.mkdir(parents=True, exist_ok=True)
    page = build_page()
    page.setWindowTitle(f"UltraView · {theme}")
    page.resize(1360, 820)
    page.show()
    page.raise_()
    page.activateWindow()
    wait(350)

    def shot(name):
        if not page.grab().save(str(output / f"{name}.png")):
            raise RuntimeError(f"Could not save {name}")

    try:
        if not page.windowHandle().isExposed():
            raise RuntimeError("Window was not exposed")
        page.zoom_fit()
        wait(350)
        shot("overview")
        page.set_board_zoom(.75)
        wait(180)
        scroll = page.board_scroll_area()
        card = page.card_widget("frf", "synthetic-15")
        bottom = card.mapTo(scroll.viewport(), card.rect().bottomLeft())
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().value() + bottom.y() - 350)
        wait(190)
        shot("authors")
        _detail(page)
        shot("board")
        card = page.card_widget("time", "synthetic-0")
        metrics = dict(header=card.header_height(), footer=card.footer_height(),
                       card_size=[card.width(), card.height()], zoom=page.board_zoom(),
                       rail_button=page.tool_rail().panel_button("library").width(),
                       **{k: ULTRAVIEW_PALETTE[k].upper()
                          for k in ("canvas", "ink", "surface_solid", "selected", *SECTIONS)})
        expected = expected_metrics(theme, args.baseline, args.pre_card)
        errors = check_metrics(metrics, expected)
        negative = check_metrics(dict(expected, header=33, ink="#000000"), expected)
        if set(negative) != {"header", "ink"}:
            raise RuntimeError("Color and dimension negative controls failed")
        timings = _timings(app, page, args.frames)
        panels = {}
        review = {}
        if not args.timing_only:
            for name, trigger in _panels(page):
                trigger()
                wait(260)
                host = page.canvas_host()
                panel = host.overlay(name)
                if host.active_overlay() != name or not panel or not panel.isVisible():
                    raise RuntimeError(f"{name} not visible, active overlay {host.active_overlay()}")
                panels[name] = panel.geometry().getRect()
                shot(name)
                host.close_active_overlay(restore_focus=False)
                wait(40)
            if not args.baseline and not args.pre_card:
                ink, badges = _review_shots(page, output)
                review = dict(ink=ink, badges=badges)
                errors.update(check_review_shots(ink, badges))
        return dict(metrics=metrics, timings=timings, errors=errors, panels=panels, review=review,
                    size=[page.width(), page.height()], dpr=page.devicePixelRatioF(),
                    negative_control=negative)
    finally:
        page.hide()
        page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", type=Path)
    stage = parser.add_mutually_exclusive_group()
    stage.add_argument("--baseline", action="store_true")
    stage.add_argument("--pre-card", action="store_true")
    parser.add_argument("--timing-only", action="store_true")
    parser.add_argument("--frames", type=int, default=32)
    args = parser.parse_args()
    if args.frames < 2 or args.frames % 2:
        parser.error("--frames must be a positive even number")
    baseline = None
    if args.compare:
        baseline = json.loads((args.compare / "report.json").read_text(encoding="utf-8"))
    with TemporaryDirectory() as tmp:
        app = _app(Path(tmp))
        app.setQuitOnLastWindowClosed(False)
        report = dict(platform=app.platformName(), themes={})
        for theme in THEMES:
            row = _run(app, args, theme)
            report["themes"][theme] = row
            if baseline:
                before = baseline["themes"][theme]
                if (baseline["platform"], before["size"], before["dpr"]) != (
                        report["platform"], row["size"], row["dpr"]):
                    raise RuntimeError("Platform, window size or DPR did not match baseline")
                for key, timed in row["timings"].items():
                    ratio = timed["median_ms"]/before["timings"][key]["median_ms"]
                    timed["ratio"] = ratio
                    if ratio > 1.1:
                        row["errors"][key] = f"{ratio:.3f} times baseline exceeds 1.1"
            print(theme, row["metrics"], {k: v["median_ms"] for k, v in row["timings"].items()},
                  row["errors"], flush=True)
    (args.out / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    if any(row["errors"] for row in report["themes"].values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
