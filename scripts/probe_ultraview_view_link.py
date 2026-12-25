"""Exercise UltraView's live editor and source View links on a synthetic project.

PYTHONPATH=. .venv/bin/python scripts/probe_ultraview_view_link.py --out trace.json
For a pre-fix reference pass add --baseline. Frames are Qt card paint events,
not a screen recording. No data files or existing preferences are required.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from PyQt5.QtCore import QCoreApplication, QEvent, QObject, QPoint, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest

from scripts._switch_probe_inputs import make_csv
from scripts.probe_analysis_stability import _app, wait


@contextmanager
def _window():
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    win.resize(1320, 820)
    win.show()
    wait(250)
    try:
        yield win
    finally:
        if win._ultraview_sheet:
            win._ultraview_sheet.close()
        win.hide()
        win._imports.shutdown()
        win.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def _prepare(project):
    from tests._helpers.import_tasks import wait_for_imports

    path = project.with_suffix(".csv")
    make_csv(path, 20_000, 6, 1000)
    with _window() as win:
        win.load_file(str(path))
        wait_for_imports(win)
        fid, = win.files
        for i in range(4):
            if i:
                win._on_view_new()
                wait(150)
            win._attach_files_to_focused_view([fid])
            win.navigator.set_checked_channels([(fid, f"ch{i}")])
            win.plot_time()
            wait(250)
            win._capture_current_view()
        win._switch_view(0)
        wait(350)
        if not win.save_project(project):
            raise RuntimeError("Could not save synthetic project")


def _text(uv):
    from mf4_analyzer.ui.chart_stack.ultraview.chrome import AUTHOR_TOOL_TEXT

    page = uv.page()
    QTest.mouseClick(page.tool_rail().tool_button(AUTHOR_TOOL_TEXT), Qt.LeftButton)
    wait(50)
    board = page._free_grid
    start = board.visibleRegion().boundingRect().center()
    finish = start + QPoint(-110, 125)
    QTest.mouseClick(board, Qt.LeftButton, Qt.NoModifier, start)
    wait(50)
    editor = board.author_text_editor()
    if not editor.is_editing():
        raise RuntimeError("Editor did not open")
    expected = "滑动后保留文字"
    editor.setPlainText(expected)
    QCoreApplication.sendEvent(board, QMouseEvent(
        QEvent.MouseMove, finish, board.mapToGlobal(finish), Qt.NoButton,
        Qt.NoButton, Qt.NoModifier,
    ))
    QTest.mouseClick(board, Qt.LeftButton, Qt.NoModifier, finish)
    wait(150)
    objects = uv.board.author_objects
    return dict(count=len(objects), committed=len(objects) == 1 and objects[0].text == expected,
                editor_open=editor.is_editing())


def _active(win):
    return [win.chart_stack.current_mode(), win.view_manager.active]


class PaintTrace(QObject):
    def __init__(self, win, refs):
        super().__init__(win)
        from mf4_analyzer.ui.chart_stack.ultraview.card_widgets import UltraViewCard

        self.card_cls = UltraViewCard
        self.win = win
        self.refs = refs
        self.frames = []
        self.phase = "add"
        self.started = perf_counter()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Paint and isinstance(obj, self.card_cls):
            page = self.win._ultraview.page()
            for i, ref in enumerate(self.refs, start=1):
                if page.card_widget(ref.section, ref.view_id) is obj:
                    self.frames.append(dict(
                        ms=round(1000 * (perf_counter() - self.started), 2),
                        phase=self.phase, view=i, active=_active(self.win),
                        status=obj.property("status"), rect=obj.geometry().getRect(),
                    ))
                    break
        return False


def _snapshot(uv, ref):
    card = uv.page().card_widget(ref.section, ref.view_id)
    record = uv.store.get(ref)
    current = uv.current_digest_for(ref)
    return dict(status=card.property("status"), rect=card.geometry().getRect(),
                current=current, captured=record.captured_digest if record else None,
                has_image=bool(record and record.image and not record.image.isNull()))


def _links(app, win):
    from mf4_analyzer.ui.ultraview_state import UltraViewRef

    uv = win._ultraview
    page = uv.page()
    refs = [UltraViewRef("time", v.view_id) for v in win.view_manager.views[1:]]
    if len(refs) != 3 or win.view_manager.active != 0:
        raise RuntimeError("Expected four time Views, first active")
    if any(uv.store.get(ref) for ref in refs):
        raise RuntimeError("Expected three unvisited Views with empty preview store")
    initial = _active(win)
    trace = PaintTrace(win, refs)
    app.installEventFilter(trace)
    try:
        for ref in refs:
            page.set_library_visible(True)
            wait(250)
            row = next(item for item in page.library_panel().row_widgets()
                       if item.row().view_id == ref.view_id and item.row().section == ref.section)
            if not row._add.isVisible() or row.row().on_board:
                raise RuntimeError("Missing library add button")
            QTest.mouseClick(row._add, Qt.LeftButton)
            wait(50)
        page.set_library_visible(False)
        wait(2000)
        added = [_snapshot(uv, ref) for ref in refs]
        after_add = _active(win)
        trace.phase = "visit"
        win._switch_view(1)
        wait(700)
        before_idle = _snapshot(uv, refs[0])
        trace.phase = "idle"
        win.canvas_time.restore_visible_xlim((1.0, 10.0))
        wait(750)
        before_edit = _snapshot(uv, refs[0])
        trace.phase = "leave"
        fid, = win.files
        win.navigator.set_checked_channels([(fid, "ch4")])
        win.plot_time()
        started = perf_counter()
        win._switch_view(0)
        switch_ms = round(1000 * (perf_counter() - started), 2)
        wait(1000)
        left = _snapshot(uv, refs[0])
        return dict(initial=initial, added=added, after_add=after_add,
                    before_idle=before_idle, before_edit=before_edit,
                    switch_ms=switch_ms, left=left, frames=trace.frames)
    finally:
        app.removeEventFilter(trace)


def _placements(win):
    """Drive the remaining placement signals with a different unseen View each time."""
    from mf4_analyzer.ui.ultraview_state import GridAnchor, UltraViewRef

    uv, manager = win._ultraview, win.view_manager
    page = uv.page()
    origin = manager.get(manager.active)
    old = UltraViewRef("time", origin.view_id)
    fid, = win.files
    results = {}
    for entry in ("free_grid_insert", "free_grid_replace", "rebind_ref", "replace_slot",
                  "place_from_unplaced", "place_free_grid_from_unplaced", "layout"):
        page.create_board_requested.emit()
        view = manager.get(manager.new_view(activate=False))
        view.attached_file_ids = [fid]
        view.checked = [(fid, "ch5")]
        ref = UltraViewRef("time", view.view_id)
        if entry in ("replace_slot", "place_from_unplaced"):
            page.layout_changed.emit("grid_2x2")
        if entry in ("free_grid_replace", "rebind_ref", "replace_slot", "place_from_unplaced"):
            uv._apply_add_ref(old)
        if entry in ("place_from_unplaced", "place_free_grid_from_unplaced", "layout"):
            uv._apply_add_ref(ref)
            page.move_to_unplaced_requested.emit(ref.section, ref.view_id)
            if ref not in uv.board.unplaced:
                raise RuntimeError(f"{entry}: expected View in tray")
        if uv.store.get(ref) or manager.get(manager.active) is not origin:
            raise RuntimeError(f"{entry}: expected unvisited View")
        if entry == "free_grid_insert":
            page.free_grid_insert_requested.emit("time", view.view_id, GridAnchor(7, 10))
        elif entry == "free_grid_replace":
            page.free_grid_replace_requested.emit("time", old.view_id, "time", view.view_id)
        elif entry == "rebind_ref":
            page.rebind_ref_requested.emit("time", old.view_id, "time", view.view_id)
        elif entry == "replace_slot":
            page.replace_slot_requested.emit(uv.board.placements[0].slot_id, "time", view.view_id)
        elif entry == "place_from_unplaced":
            page.place_from_unplaced_requested.emit(uv.board.placements[0].slot_id, "time", view.view_id)
        elif entry == "place_free_grid_from_unplaced":
            page.place_free_grid_from_unplaced_requested.emit("time", view.view_id)
        else:
            page.layout_changed.emit("grid_2x2")
        deadline = perf_counter() + 5
        while uv._sync_nav_busy or uv._sync_work_queue or uv._navigation or uv._pump_waiting:
            if perf_counter() > deadline:
                raise RuntimeError(f"{entry}: preview queue did not drain")
            wait(25)
        results[entry] = dict(_snapshot(uv, ref), active=_active(win),
                              restored=manager.get(manager.active) is origin)
    return results


def _checks(report):
    from mf4_analyzer.ui.ultraview_state import STATUS_FRESH

    def fresh(row):
        return bool(row["has_image"] and row["status"] == STATUS_FRESH and row["current"]
                    and row["current"] == row["captured"])

    frames = report["frames"]
    sizes = [{f["rect"][2:] for f in frames if f["view"] == i and f["phase"] in ("add", "visit")}
             for i in range(1, 4)]
    return dict(
        text_saved=report["text"]["committed"] and not report["text"]["editor_open"],
        restored=report["initial"] == report["after_add"],
        all_fresh=all(map(fresh, report["added"])),
        steady_size=all(len(values) == 1 for values in sizes),
        steady_idle=fresh(report["before_idle"]) and fresh(report["before_edit"])
                    and report["before_idle"]["current"] != report["before_edit"]["current"]
                    and all(f["status"] == STATUS_FRESH for f in frames
                            if f["phase"] == "idle" and f["view"] == 1),
        latest_on_leave=fresh(report["left"]) and fresh(report["before_edit"])
                        and report["left"]["current"] != report["before_edit"]["current"],
        **{entry: fresh(row) and row["restored"] and row["active"] == report["initial"]
           for entry, row in report["placements"].items()},
    )


def main():
    from tests._helpers.import_tasks import wait_for_imports

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        directory = Path(tmp)
        app = _app(directory)
        project = directory / "views.tlproj"
        _prepare(project)
        with _window() as win:
            win.open_project(project)
            wait_for_imports(win)
            wait(650)
            win.open_ultraview()
            wait(400)
            report = dict(platform=app.platformName(), dpr=win.devicePixelRatioF(),
                          text=_text(win._ultraview))
            report.update(_links(app, win))
            report["placements"] = _placements(win)
            report["checks"] = _checks(report)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(report["platform"], report["checks"])
        if not args.baseline and not all(report["checks"].values()):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
