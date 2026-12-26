"""UltraView compositor, clipboard, PNG export, and signal receivers."""
from __future__ import annotations

import ast
from pathlib import Path

from PyQt5.QtGui import QColor, QImage
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.ui.chart_stack.ultraview.compositor import (
    board_bg,
    BOARD_PADDING,
    TITLE_BAND,
    ComposeError,
    MAX_EXPORT_EDGE,
    MAX_EXPORT_PIXELS,
    compose_board,
    composed_slot_rects,
    free_grid_output_size,
    image_sha256,
    output_size,
    save_composed_png,
)
from mf4_analyzer.ui.chart_stack.ultraview.feedback import format_export_too_large
from mf4_analyzer.ui.chart_stack.ultraview.free_grid import (
    export_grid_metrics,
    rect_to_pixels,
)
from mf4_analyzer.ui.chart_stack.ultraview.preview_store import PreviewStore
from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui.ultraview_state import (
    STATUS_MISSING,
    STATUS_ORPHANED,
    STATUS_STALE,
    UltraViewRef,
    add_ref,
    default_board,
    make_ref,
    set_free_grid_rect,
    set_layout,
    template_to_free_grid,
    GridRect as _GridRect,
    GRID_COLUMNS,
    GRID_RESOLUTION,
)
from tests.ui.ultraview_fakes import ComputeProbe
from tests.ui.test_ultraview_preview_store import _image, _meta

_COMPOSITOR = (
    Path(__file__).resolve().parents[2]
    / "mf4_analyzer"
    / "ui"
    / "chart_stack"
    / "ultraview"
    / "compositor.py"
)


def GridRect(column: int, row: int, column_span: int, row_span: int) -> _GridRect:
    """Lift historical free-grid fixtures into schema-5 micro-grid units."""
    return _GridRect(
        column * GRID_RESOLUTION,
        row * GRID_RESOLUTION,
        column_span * GRID_RESOLUTION,
        row_span * GRID_RESOLUTION,
    )


def test_compositor_does_not_import_main_window_or_grab_widgets():
    source = _COMPOSITOR.read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert "main_window" not in alias.name
                assert alias.name != "PyQt5.QtWidgets"
        if isinstance(node, ast.ImportFrom) and node.module:
            assert "main_window" not in node.module
            assert node.module != "PyQt5.QtWidgets"
    assert "QWidget" not in source
    assert ".grab(" not in source
    assert "grab_pixmap" not in source
    assert "grab_combined" not in source
    assert "desired_extent" not in source
    assert "expand_extent" not in source
    assert "HALO_MIN_CELLS" not in source
    assert "EDGE_PAN_BAND_PX" not in source
    assert "from .viewport" not in source
    assert "from .page" not in source


def test_compose_board_fixed_sizes_and_show_flags(qapp):
    board = default_board()
    board.name = "合成验收"
    set_layout(board, "grid_2x2")
    live = make_ref("time", "live")
    ghost = make_ref("fft", "ghost")
    add_ref(board, live)
    add_ref(board, ghost)
    store = PreviewStore()
    store.publish(live, _image(64, 48, color="#cc1122"), digest="a", meta=_meta(live, title="Live"))
    records = {live: store.get(live), ghost: None}
    statuses = {live: "fresh", ghost: STATUS_MISSING}
    one = compose_board(board, records, statuses, scale=1)
    two = compose_board(board, records, statuses, scale=2)
    assert (one.width(), one.height()) == output_size(1) == (1600, 900)
    assert (two.width(), two.height()) == output_size(2) == (3200, 1800)
    assert abs(one.devicePixelRatio() - 1.0) < 1e-6
    assert abs(two.devicePixelRatio() - 1.0) < 1e-6
    hashes = []
    for show_titles, show_sources in (
        (True, True),
        (True, False),
        (False, True),
        (False, False),
    ):
        board.show_titles = show_titles
        board.show_sources = show_sources
        hashes.append(image_sha256(compose_board(board, records, statuses, scale=1)))
    assert len(set(hashes)) == 4


def test_missing_placeholder_and_stale_keep_old_image(qapp):
    board = default_board()
    set_layout(board, "split_horizontal")
    missing = make_ref("time", "missing")
    stale = make_ref("fft", "stale")
    add_ref(board, missing)
    add_ref(board, stale)
    store = PreviewStore()
    store.publish(stale, _image(80, 40, color="#1122cc"), digest="old", meta=_meta(stale))
    records = {missing: None, stale: store.get(stale)}
    statuses = {missing: STATUS_MISSING, stale: STATUS_STALE}
    image = compose_board(board, records, statuses, scale=1)
    assert image.width() == 1600
    # A 16×16 raw preview keeps its 1× share of the card at 2×, no more.
    tiny_ref = make_ref("frf", "tiny")
    board2 = default_board()
    set_layout(board2, "split_horizontal")
    add_ref(board2, tiny_ref)
    tiny = _image(16, 16, color="#ff00aa")
    store.publish(tiny_ref, tiny, digest="t", meta=_meta(tiny_ref))
    composed = compose_board(
        board2, {tiny_ref: store.get(tiny_ref)}, {tiny_ref: "fresh"}, scale=2
    )
    magenta = 0
    for y in range(composed.height()):
        for x in range(composed.width()):
            if QColor(composed.pixel(x, y)).name() == "#ff00aa":
                magenta += 1
    assert magenta == 32 * 32


def test_free_grid_export_includes_far_cards_not_live_viewport(qapp):
    board = default_board()
    add_ref(board, make_ref("time", "top"))
    add_ref(board, make_ref("fft", "bottom"))
    template_to_free_grid(board)
    bottom = make_ref("fft", "bottom")
    assert set_free_grid_rect(board, bottom, GridRect(6, 16, 6, 4)) == []
    image = compose_board(board, {}, {}, scale=1)
    assert (image.width(), image.height()) == free_grid_output_size(board, 1)
    assert image.height() > 900
    two = compose_board(board, {}, {}, scale=2)
    assert (two.width(), two.height()) == free_grid_output_size(board, 2)
    assert two.width() == image.width() * 2
    assert two.height() == image.height() * 2


def test_output_size_is_template_aware_and_keeps_small_layout_baseline(qapp):
    from mf4_analyzer.ui.chart_stack.ultraview.layouts import (
        BASE_BOARD_SIZE,
        logical_board_size,
    )

    assert output_size(1) == (1600, 900)
    assert output_size(1, "hero_left_4") == (1600, 900)
    assert output_size(1, "grid_2x2") == (1600, 900)
    assert output_size(1, "grid_4x3") == logical_board_size("grid_4x3", BASE_BOARD_SIZE)
    assert output_size(2, "grid_3x3") == tuple(
        2 * value for value in logical_board_size("grid_3x3", BASE_BOARD_SIZE)
    )
    board = default_board()
    set_layout(board, "grid_4x3")
    image = compose_board(board, {}, {}, scale=1)
    assert (image.width(), image.height()) == output_size(1, "grid_4x3")


def test_free_grid_short_board_export_crops_trailing_whitespace(qapp):
    board = default_board()
    add_ref(board, make_ref("time", "short"))
    template_to_free_grid(board)
    image = compose_board(board, {}, {}, scale=1)
    assert image.height() < 900
    assert image.width() < 1600
    untitled = compose_board(board, {}, {}, scale=1, title=False)
    assert untitled.height() < image.height()


def test_pathological_free_grid_2x_export_is_rejected(qapp):
    board = default_board()
    add_ref(board, make_ref("time", "anchor"))
    add_ref(board, make_ref("fft", "deep"))
    template_to_free_grid(board)
    assert set_free_grid_rect(board, make_ref("time", "anchor"), GridRect(0, 0, 4, 3)) == []
    assert set_free_grid_rect(board, make_ref("fft", "deep"), GridRect(0, 40, 4, 8)) == []
    width, height = free_grid_output_size(board, 2)
    assert width > MAX_EXPORT_EDGE or height > MAX_EXPORT_EDGE or width * height > MAX_EXPORT_PIXELS
    one = compose_board(board, {}, {}, scale=1)
    assert one.width() < 1600
    assert one.height() > 900
    try:
        compose_board(board, {}, {}, scale=2)
        raise AssertionError("2× tall content-union export should be rejected")
    except ComposeError as exc:
        assert exc.code == "export_too_large"
        assert exc.message == format_export_too_large(width, height)
        assert "改用 1× 或整理卡片" in exc.message
        assert str(MAX_EXPORT_EDGE) not in exc.message
        assert str(MAX_EXPORT_PIXELS) not in exc.message


def test_free_grid_export_crops_to_content_like_autofit(qapp):
    """A left-packed 2×2 must fill the PNG; the empty 12-column floor is omitted."""
    board = default_board()
    board.name = "全局对比"
    refs_and_rects = (
        (make_ref("time", "v1"), GridRect(0, 0, 4, 3)),
        (make_ref("fft", "v2"), GridRect(4, 0, 4, 3)),
        (make_ref("order", "v3"), GridRect(0, 3, 4, 3)),
        (make_ref("frf", "v4"), GridRect(4, 3, 4, 3)),
    )
    for ref, rect in refs_and_rects:
        add_ref(board, ref)
        assert set_free_grid_rect(board, ref, rect) == []
    one = compose_board(board, {}, {}, scale=1)
    two = compose_board(board, {}, {}, scale=2)
    metrics = export_grid_metrics(board.free_grid)
    expected_w = (
        2 * metrics.padding
        + 8 * metrics.column_width
        + 7 * metrics.gutter
    )
    expected_h = (
        TITLE_BAND
        + 2 * metrics.padding
        + 6 * metrics.row_height
        + 5 * metrics.gutter
    )
    assert (one.width(), one.height()) == (expected_w, expected_h)
    assert one.width() < 1600
    assert (two.width(), two.height()) == (expected_w * 2, expected_h * 2)
    rects = composed_slot_rects(board, scale=1, title=True)
    left = min(slot[0] for slot in rects.values())
    right = max(slot[0] + slot[2] for slot in rects.values())
    top = min(slot[1] for slot in rects.values())
    bottom = max(slot[1] + slot[3] for slot in rects.values())
    assert left == metrics.padding
    assert right == one.width() - metrics.padding
    assert top == TITLE_BAND + metrics.padding
    assert bottom == one.height() - metrics.padding
    assert BOARD_PADDING == metrics.padding


def test_free_grid_export_keeps_gaps_between_cards(qapp):
    """Fit-to-content crops the outer floor, not the empty cells inside the union."""
    board = default_board()
    left = make_ref("time", "left")
    right = make_ref("fft", "right")
    add_ref(board, left)
    add_ref(board, right)
    assert set_free_grid_rect(board, left, GridRect(0, 0, 4, 3)) == []
    assert set_free_grid_rect(board, right, GridRect(8, 0, 4, 3)) == []
    image = compose_board(board, {}, {}, scale=1, title=False)
    metrics = export_grid_metrics(board.free_grid)
    assert image.width() == (
        2 * metrics.padding
        + (GRID_COLUMNS // GRID_RESOLUTION) * metrics.column_width
        + (GRID_COLUMNS // GRID_RESOLUTION - 1) * metrics.gutter
    )
    rects = composed_slot_rects(board, scale=1, title=False)
    left_slot = rects[f"grid:{left.section}:{left.view_id}"]
    right_slot = rects[f"grid:{right.section}:{right.view_id}"]
    gap = right_slot[0] - (left_slot[0] + left_slot[2])
    assert gap == 4 * metrics.column_width + 5 * metrics.gutter


def test_base_frame_export_pixel_positions_stay_on_1600_pitch(qapp):
    board = default_board()
    left = make_ref("time", "left")
    right = make_ref("fft", "right")
    add_ref(board, left)
    add_ref(board, right)
    template_to_free_grid(board)
    assert set_free_grid_rect(board, left, GridRect(0, 0, 4, 3)) == []
    assert set_free_grid_rect(board, right, GridRect(8, 0, 4, 3)) == []
    metrics = export_grid_metrics(board.free_grid)
    assert metrics.board_width == 1600
    expected = {}
    for ref, rect in ((left, GridRect(0, 0, 4, 3)), (right, GridRect(8, 0, 4, 3))):
        x, y, width, height = rect_to_pixels(rect, metrics)
        expected[f"grid:{ref.section}:{ref.view_id}"] = (
            x,
            y + TITLE_BAND,
            width,
            height,
        )
    assert composed_slot_rects(board, scale=1, title=True) == expected
    image = compose_board(board, {}, {}, scale=1)
    assert (image.width(), image.height()) == free_grid_output_size(board, 1)
    assert image.width() == (
        2 * metrics.padding
        + (GRID_COLUMNS // GRID_RESOLUTION) * metrics.column_width
        + (GRID_COLUMNS // GRID_RESOLUTION - 1) * metrics.gutter
    )
    assert [item.rect for item in board.free_grid] == [
        GridRect(0, 0, 4, 3),
        GridRect(8, 0, 4, 3),
    ]


def test_negative_column_card_is_present_in_export(qapp):
    board = default_board()
    ref = make_ref("time", "signed")
    add_ref(board, ref)
    template_to_free_grid(board)
    placed = GridRect(-4, 0, 4, 3)
    assert set_free_grid_rect(board, ref, placed) == []
    store = PreviewStore()
    store.publish(ref, _image(48, 32, color="#cc1122"), digest="n", meta=_meta(ref))
    image = compose_board(board, {ref: store.get(ref)}, {ref: "fresh"}, scale=1)
    assert image.width() < 1600
    metrics = export_grid_metrics(board.free_grid)
    slot = composed_slot_rects(board, scale=1, title=True)[f"grid:{ref.section}:{ref.view_id}"]
    assert slot[0] == metrics.padding
    assert slot[0] + slot[2] == image.width() - metrics.padding
    ink = 0
    bg = board_bg().rgb()
    for y in range(slot[1], slot[1] + slot[3]):
        for x in range(slot[0], slot[0] + slot[2]):
            if image.pixel(x, y) != bg:
                ink += 1
    assert ink > 0
    assert board.free_grid[0].rect == placed


def test_compositor_does_not_import_halo_or_session_extent():
    source = _COMPOSITOR.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.append(node.module)
            for alias in node.names:
                imported.append(alias.name)
    assert "content_bounds" in imported
    assert "desired_extent" not in imported
    assert "expand_extent" not in imported
    assert "HALO_MIN_CELLS" not in imported
    assert "edge_pan_velocity" not in imported


def test_save_png_atomic_replace_and_failure_leaves_no_empty_file(qapp, tmp_path, monkeypatch):
    board = default_board()
    image = compose_board(board, {}, {}, scale=1)
    target = tmp_path / "board.png"
    save_composed_png(image, target)
    assert target.exists() and target.stat().st_size > 0

    def _fail_save(self, *_a, **_k):
        return False

    monkeypatch.setattr(QImage, "save", _fail_save)
    broken = tmp_path / "broken.png"
    try:
        save_composed_png(image, broken)
        raise AssertionError("save should fail")
    except ComposeError as exc:
        assert exc.code == "save_failed"
    assert not broken.exists()
    leftovers = list(tmp_path.glob(".broken.png*.tmp"))
    assert leftovers == []


def test_page_signals_have_one_receiver_until_shutdown(qapp, qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    page = win.chart_stack.page_ultraview
    slots = [slot for _obj, _signal, slot in uv._page_hooks]
    assert uv.copy_board_to_clipboard in slots
    assert uv._on_copy_card in slots
    assert uv.choose_and_export_png in slots
    assert uv._on_board_name in slots
    assert uv._on_free_grid_geometry in slots
    assert uv._on_free_grid_group_geometry in slots
    assert uv._on_free_grid_undo in slots
    compose_calls = {"n": 0}
    orig = uv._compose_board

    def wrapped(scale=1):
        compose_calls["n"] += 1
        return orig(scale)

    uv._compose_board = wrapped
    page.copy_board_requested.emit()
    assert compose_calls["n"] == 1
    uv.reset_project_state()
    page.copy_board_requested.emit()
    assert compose_calls["n"] == 2
    uv.shutdown()
    page.copy_board_requested.emit()
    page.copy_card_image_requested.emit("time", "v1")
    page.export_png_requested.emit(1)
    assert compose_calls["n"] == 2


def test_clipboard_matches_compositor_and_card_copy_touches(qapp, qtbot, tmp_path, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    time_id = str(win.view_manager.get(0).view_id)
    ref = UltraViewRef("time", time_id)
    add_ref(uv.board, ref)
    image = _image(48, 32, color="#2266aa")
    uv.store.publish(ref, image, digest="clip", meta=_meta(ref, title="Time"))
    uv.refresh_page()
    before = uv.store.get(ref).last_access
    assert uv.copy_board_to_clipboard() is True
    clip = QApplication.clipboard().image()
    composed = uv.compose_board_image(1)
    assert image_sha256(clip) == image_sha256(composed)
    assert uv.store.get(ref).last_access > before
    png = tmp_path / "out.png"
    monkeypatch.setattr(
        "mf4_analyzer.ui.main_window.ultraview_coordinator.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(png), "PNG (*.png)"),
    )
    assert uv.choose_and_export_png(1) is True
    assert png.exists() and png.stat().st_size > 0
    probe = ComputeProbe().install(win)
    try:
        uv.compose_board_image(2)
        assert probe.compute_total == 0
        assert probe.job_total == 0
        assert probe.store_new_key_writes == 0
    finally:
        probe.restore()


def test_library_status_query_does_not_touch_lru(qapp, qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    time_id = str(win.view_manager.get(0).view_id)
    fft_id = str(win.analysis_managers["fft"].get(0).view_id)
    time_ref = UltraViewRef("time", time_id)
    fft_ref = UltraViewRef("fft", fft_id)
    uv.store.publish(time_ref, _image(32, 24), digest="t", meta=_meta(time_ref))
    uv.store.publish(fft_ref, _image(32, 24), digest="f", meta=_meta(fft_ref))
    time_access = uv.store.get(time_ref).last_access
    fft_access = uv.store.get(fft_ref).last_access
    uv.refresh_page()
    assert uv.store.get(time_ref).last_access == time_access
    assert uv.store.get(fft_ref).last_access == fft_access
    add_ref(uv.board, time_ref)
    uv.refresh_page()
    assert uv.store.get(time_ref).last_access > time_access
    assert uv.store.get(fft_ref).last_access == fft_access


def test_free_grid_undo_redo_is_per_board_and_reset_drops_history(qapp, qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    ref = UltraViewRef("time", str(win.view_manager.get(0).view_id))
    add_ref(uv.board, ref)
    uv._on_free_grid_toggled(True)
    before = uv.board.free_grid[0].rect
    uv._on_free_grid_geometry(ref.section, ref.view_id, 0, 6, 4, 3, "test")
    assert uv.board.free_grid[0].rect.row == 6
    uv._on_free_grid_undo()
    assert uv.board.free_grid[0].rect == before
    uv._on_free_grid_redo()
    assert uv.board.free_grid[0].rect.row == 6
    board_id = uv.board.board_id
    uv.reset_project_state()
    assert board_id not in uv._grid_histories


def test_free_grid_preset_collision_toasts_and_skips_history(qapp, qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    toasts = []
    monkeypatch.setattr(win, "toast", lambda msg, level="info": toasts.append((msg, level)))
    time_ref = UltraViewRef("time", str(win.view_manager.get(0).view_id))
    fft_ref = UltraViewRef("fft", str(win.analysis_managers["fft"].get(0).view_id))
    add_ref(uv.board, time_ref)
    add_ref(uv.board, fft_ref)
    uv._on_free_grid_toggled(True)
    first = uv.board.free_grid[0]
    before = first.rect
    uv._on_free_grid_preset(first.ref.section, first.ref.view_id, "banner")
    assert uv.board.free_grid[0].rect == before
    assert ("目标位置与其他卡片重叠 · 请移到空白处或缩小卡片", "warning") in toasts
    history = uv._grid_histories.get(uv.board.board_id)
    assert history is None or history.undo == []


def test_free_grid_undo_keeps_history_when_membership_changes(qapp, qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    toasts = []
    monkeypatch.setattr(win, "toast", lambda msg, level="info": toasts.append((msg, level)))
    time_ref = UltraViewRef("time", str(win.view_manager.get(0).view_id))
    fft_ref = UltraViewRef("fft", str(win.analysis_managers["fft"].get(0).view_id))
    add_ref(uv.board, time_ref)
    uv._on_free_grid_toggled(True)
    before = uv.board.free_grid[0].rect
    uv._on_free_grid_geometry(time_ref.section, time_ref.view_id, 0, 6, 4, 3, "test")
    history = uv._grid_histories[uv.board.board_id]
    assert history.undo
    add_ref(uv.board, fft_ref)
    uv._after_board_mutation()
    uv._on_free_grid_undo()
    assert uv.board.free_grid[0].rect == before
    assert history.redo
    assert not any("撤销记录已清除" in msg for msg, _ in toasts)


def test_free_grid_group_geometry_is_one_undo_entry(qapp, qtbot):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    time_ref = UltraViewRef("time", str(win.view_manager.get(0).view_id))
    fft_ref = UltraViewRef("fft", str(win.analysis_managers["fft"].get(0).view_id))
    add_ref(uv.board, time_ref)
    add_ref(uv.board, fft_ref)
    uv._on_free_grid_toggled(True)
    first = uv.board.free_grid[0]
    second = uv.board.free_grid[1]
    first_before = first.rect
    second_before = second.rect
    uv._on_free_grid_group_geometry(
        (
            (
                first.ref.section,
                first.ref.view_id,
                first.rect.column,
                first.rect.row + 1,
                first.rect.column_span,
                first.rect.row_span,
            ),
            (
                second.ref.section,
                second.ref.view_id,
                second.rect.column,
                second.rect.row + 1,
                second.rect.column_span,
                second.rect.row_span,
            ),
        )
    )
    assert uv.board.free_grid[0].rect.row == first_before.row + 1
    assert uv.board.free_grid[1].rect.row == second_before.row + 1
    history = uv._grid_histories[uv.board.board_id]
    assert len(history.undo) == 1
    uv._on_free_grid_undo()
    assert uv.board.free_grid[0].rect == first_before
    assert uv.board.free_grid[1].rect == second_before
    assert len(history.redo) == 1


def test_layout_expand_and_shrink_toast_both_directions(qapp, qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    board = uv.board
    set_layout(board, "grid_2x2")
    for index in range(12):
        add_ref(board, make_ref("time", f"v{index}"))
    toasts = []
    monkeypatch.setattr(win, "toast", lambda msg, level="info": toasts.append((msg, level)))
    uv._on_layout("grid_4x3")
    assert ("已从托盘补位 8 张", "info") in toasts
    toasts.clear()
    uv._on_layout("grid_2x2")
    assert ("8 张已移入未放置", "info") in toasts


def test_export_too_large_toasts_dimensions_and_limits(qapp, qtbot, monkeypatch):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    toasts = []
    monkeypatch.setattr(win, "toast", lambda msg, level="info": toasts.append((msg, level)))
    ref = UltraViewRef("time", str(win.view_manager.get(0).view_id))
    add_ref(uv.board, ref)
    uv._on_free_grid_toggled(True)
    extra = UltraViewRef("fft", str(win.analysis_managers["fft"].get(0).view_id))
    add_ref(uv.board, extra)
    assert set_free_grid_rect(uv.board, ref, GridRect(0, 0, 4, 3)) == []
    assert set_free_grid_rect(uv.board, extra, GridRect(0, 40, 4, 8)) == []
    assert uv._compose_or_toast(scale=2, action="导出 PNG") is None
    assert toasts
    message, level = toasts[-1]
    assert level == "warning"
    width, height = free_grid_output_size(uv.board, 2)
    assert format_export_too_large(width, height) in message
    assert "改用 1× 或整理卡片" in message
    assert str(MAX_EXPORT_EDGE) not in message
    assert str(MAX_EXPORT_PIXELS) not in message


def test_export_canvas_matches_unzoomed_screen_in_both_themes(qtbot):
    from mf4_analyzer.ui.chart_stack.ultraview.canvas_host import CanvasHost
    from mf4_analyzer.ui_kit import theme_runtime
    from mf4_analyzer.ui_kit.themes.active import theme_id

    previous = theme_id()
    host = CanvasHost()
    qtbot.addWidget(host)
    host.resize(120, 80)
    host.show()
    try:
        for theme, base, dot in (
            ("precision_light", "#F3F4F3", "#CDD3D2"),
            ("graphite", "#202124", "#3A3B3F"),
        ):
            theme_runtime._activate(theme)
            host.refresh_theme()
            screen = host.grab().toImage()
            dpr = host._canvas_dpr()
            for scale in (1, 2):
                image = compose_board(default_board(), {}, {}, scale=scale, title=False)
                for x, y, color in ((0, 0, base), (10, 10, dot), (30, 10, dot), (65, 25, base)):
                    assert screen.pixelColor(int(x * dpr), int(y * dpr)) == QColor(color)
                    assert image.pixelColor(x, y) == QColor(color)
    finally:
        theme_runtime._activate(previous)


def test_export_and_overview_match_screen_card_reading_box(qapp, qtbot):
    from PyQt5.QtCore import QRect
    from mf4_analyzer.ui_kit import load_stylesheet
    from mf4_analyzer.ui_kit.ultraview_style import titanium_color
    from mf4_analyzer.ui.chart_stack.ultraview.board_aux_widgets import BoardOverview
    from mf4_analyzer.ui.chart_stack.ultraview.card_widgets import CardViewModel, UltraViewCard

    load_stylesheet(qapp)
    board = default_board()
    set_layout(board, "grid_2x2")
    ref = make_ref("time", "speed")
    add_ref(board, ref)
    key = board.placements[0].slot_id
    x, y, w, h = composed_slot_rects(board, title=False)[key]
    ink = QColor("#ED018A")
    raw = _image(2 * (w - 12), 2 * (h - 46), color=ink.name())
    model = CardViewModel(key, ref.section, ref.view_id, title="Speed", image=raw,
                          status="fresh", source_summary="run.mf4")
    card = UltraViewCard(model)
    qtbot.addWidget(card)
    card.resize(w, h)
    card.show()
    qapp.processEvents()
    box = QRect(6, 40, w - 12, h - 46)

    overview = BoardOverview()
    qtbot.addWidget(overview)
    overview.set_board(board.layout_id, board.primary_ratio, {key: model})
    overview.show()
    qapp.processEvents()
    panel = QColor(titanium_color("surface_solid"))
    for factor in (1, 2):
        output = compose_board(board, {ref: model}, {ref: model.status}, scale=factor, title=False)
        slot = output.copy(x * factor, y * factor, w * factor, h * factor)
        if factor == 1:
            assert overview._image.copy(x, y, w, h) == slot
        left, top = box.x() * factor, box.y() * factor
        right, bottom = left + box.width() * factor, top + box.height() * factor
        for px, py in ((left, top), (right - 1, bottom - 1)):
            assert slot.pixelColor(px, py) == ink
        for px, py in ((left - 1, top), (left, top - 1), (right, top), (left, bottom)):
            assert slot.pixelColor(px, py) == panel
    assert card.header_height() == 34
    assert card._image.contentsRect().translated(card._image.pos()) == box


def test_export_card_status_summary_and_lock_preserve_the_preview(qapp):
    from mf4_analyzer.ui.chart_stack.ultraview.card_widgets import CardViewModel
    from mf4_analyzer.ui_kit.ultraview_style import titanium_color

    board = default_board()
    ref = make_ref("time", "speed")
    add_ref(board, ref)
    template_to_free_grid(board)
    key = f"grid:{ref.section}:{ref.view_id}"
    x, y, w, h = composed_slot_rects(board, title=False)[key]
    model = CardViewModel(key, ref.section, ref.view_id, title="Speed",
                          source_summary="run.mf4", image=_image(100, 60))

    def capture(status):
        image = compose_board(board, {ref: model}, {ref: status}, title=False)
        return image.copy(x, y, w, 34), image.copy(x + 6, y + 40, w - 12, h - 46)

    header, preview = capture("fresh")
    progress = QColor(titanium_color("selected"))
    for status in (STATUS_STALE, "updating", STATUS_ORPHANED, "timeout"):
        changed, old = capture(status)
        assert changed != header
        assert old == preview
        if status == STATUS_ORPHANED:
            assert changed.pixelColor(0, 17) == QColor(titanium_color("warning"))
        if status == "updating":
            assert changed.pixelColor(5, 32) != progress
            assert changed.pixelColor(6, 32) == progress
            assert changed.pixelColor(w // 2, 31) != progress
            assert changed.pixelColor(w // 2, 32) == progress
            assert changed.pixelColor(w // 2, 33) == progress
    assert capture(STATUS_MISSING)[1] != preview
    board.show_sources = False
    no_file, unchanged = capture("fresh")
    assert no_file != header
    assert unchanged == preview
    model.signal_summary = "EngineSpeed"
    with_signal, unchanged = capture("fresh")
    assert with_signal != no_file
    assert unchanged == preview
    board.locked_refs.add(ref)
    locked, unchanged = capture("fresh")
    assert locked.copy(w - 22, 9, 16, 16) != with_signal.copy(w - 22, 9, 16, 16)
    assert unchanged == preview


def test_export_card_edges_and_opaque_panel_follow_theme(qapp):
    from mf4_analyzer.ui_kit import theme_runtime
    from mf4_analyzer.ui_kit.themes.active import theme_id

    previous = theme_id()
    board = default_board()
    ref = make_ref("fft", "signal")
    add_ref(board, ref)
    template_to_free_grid(board)
    x, y, w, h = composed_slot_rects(board, title=False)["grid:fft:signal"]
    try:
        for theme, edge, surface in (
            ("precision_light", "#DCE1E1", "#FFFFFF"),
            ("graphite", "#3C3D41", "#2D2E31"),
        ):
            theme_runtime._activate(theme)
            image = compose_board(board, {}, {}, title=False)
            assert image.pixelColor(x, y + h // 2) == QColor(edge)
            assert image.pixelColor(x + w - 1, y + h // 2) == QColor(edge)
            assert image.pixelColor(x + 3, y + h // 2) == QColor(surface)
    finally:
        theme_runtime._activate(previous)


def test_export_tracks_live_header_without_overwriting_captured_metadata(qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import ultraview_coordinator

    window = MainWindow()
    qtbot.addWidget(window)
    uv = window._ultraview
    state = window.view_manager.get(0)
    ref = UltraViewRef("time", state.view_id)
    add_ref(uv.board, ref)
    state.checked = [("source-a", "Torque")]
    uv.store.publish(ref, _image(160, 90), digest="previous", meta=_meta(ref, title="Old"))
    uv.board.locked_refs.add(ref)
    uv._sync_work_queue.append((ref, state))
    uv._push_preview(ref)
    result = {}

    def capture(board, records, statuses, *, scale):
        result.update(record=records[ref], status=statuses[ref])
        return QImage()

    monkeypatch.setattr(ultraview_coordinator, "compose_board", capture)
    uv._compose_board(1)
    record = result["record"]
    assert result["status"] == record.status == "updating"
    assert record.title == state.name
    assert record.signal_summary == "Torque"
    assert record.source_summary == "file.mf4"
    assert record.locked
    assert uv.store.get(ref).title == "Old"
    assert uv.store.get(ref).image.cacheKey() == record.image.cacheKey()


def test_export_narrow_header_shortens_status_to_a_mark(qapp):
    """An exported image has no tooltip or Update button to report stale data."""
    from PyQt5.QtGui import QPainter
    from mf4_analyzer.ui_kit.ultraview_style import titanium_color
    from mf4_analyzer.ui.chart_stack.ultraview.compositor import _draw_header

    def header(width, status, title="转向力矩对比"):
        image = QImage(width, 34, QImage.Format_ARGB32)
        image.fill(0)
        with QPainter(image) as painter:
            _draw_header(painter, "time", width, title, "", status, False)
        return image

    def warning_columns(image):
        wanted = QColor(titanium_color("warning"))

        def matches(color):
            # Thin antialiased text never reaches full opacity.
            return color.alpha() > 100 and max(
                abs(color.red() - wanted.red()), abs(color.green() - wanted.green()),
                abs(color.blue() - wanted.blue())) <= 8

        return [x for x in range(image.width())
                if any(matches(image.pixelColor(x, y)) for y in range(image.height()))]

    long_title = "2024_3_17_低速转向_方向盘扭矩_电机转速_左右极限往返"
    for image in (header(128, STATUS_STALE), header(420, STATUS_STALE, long_title)):
        columns = warning_columns(image)
        assert columns and columns[-1] - columns[0] < 16
        assert columns[0] > image.width() - 32
    # The full wording still wins whenever the title leaves room for it.
    columns = warning_columns(header(320, STATUS_STALE))
    assert columns[-1] - columns[0] > 30
    assert header(128, "updating") != header(128, STATUS_STALE)
    for status in ("fresh", "updating", STATUS_MISSING):
        assert not warning_columns(header(128, status))


def test_original_copy_and_png_use_retained_pixels_without_changing_preview(qapp, qtbot, tmp_path):
    win = MainWindow()
    qtbot.addWidget(win)
    uv = win._ultraview
    set_layout(uv.board, "grid_2x2")
    ref = make_ref("time", str(win.view_manager.get(0).view_id))
    add_ref(uv.board, ref)
    source = _image(1920, 1080, color="#ff00aa")
    uv.store.publish(ref, source, digest="clip", meta=_meta(ref))
    preview = uv.store.get(ref).image
    assert preview.width() == 1600
    assert uv.copy_board_to_clipboard()
    clip = QApplication.clipboard().image()
    assert clip.width() > 3200
    path = tmp_path / "native.png"
    assert uv.export_png_to_path(path)
    assert image_sha256(QImage(str(path))) == image_sha256(clip)
    import numpy as np

    pixels = np.frombuffer(clip.constBits().asstring(clip.byteCount()), dtype=np.uint32)
    yy, xx = np.where(pixels.reshape(clip.height(), clip.width()) == 0xffff00aa)
    assert np.ptp(xx) + 1 == source.width()
    assert np.ptp(yy) + 1 == source.height()
    assert uv.copy_card_to_clipboard(ref)
    assert QApplication.clipboard().image().size() == source.size()
    assert uv.store.get(ref).image is preview
    assert uv.compose_board_image(4).size().width() == 6400


def test_original_free_grid_uses_source_resolution_with_bounded_output(qapp, monkeypatch):
    board = default_board()
    ref = make_ref("time", "native")
    add_ref(board, ref)
    template_to_free_grid(board)
    store = PreviewStore()
    store.publish(ref, _image(1600, 900), digest="a", meta=_meta(ref))
    image = compose_board(board, {ref: store.get(ref)}, {ref: "fresh"}, scale=0)
    assert image.width() >= 1600
    assert image.width() * image.height() <= MAX_EXPORT_PIXELS
    assert max(image.width(), image.height()) <= MAX_EXPORT_EDGE
    assert not image.text("UltraViewLimited")
    monkeypatch.setattr("mf4_analyzer.ui.chart_stack.ultraview.compositor.MAX_EXPORT_EDGE", 900)
    limited = compose_board(board, {ref: store.get(ref)}, {ref: "fresh"}, scale=0)
    assert max(limited.width(), limited.height()) == 900
    assert limited.text("UltraViewLimited") == "1"


def test_original_can_render_live_chart_without_publishing_or_switching(qapp, qtbot):
    from types import SimpleNamespace
    from tests.ui.test_ultraview_capture import FakeCanvas, _make_coord

    window, uv = _make_coord()
    window.view_manager.get(0).view_id = "live"
    canvas = FakeCanvas()
    qtbot.addWidget(canvas)
    ref = make_ref("time", "live")
    uv.bind_canvas(canvas, ref)
    calls = []

    def grab(target, *, scale, cancel_page_transition):
        calls.append((target, scale, cancel_page_transition))
        return target.grab_pixmap(scale=scale)

    window.chart_stack = SimpleNamespace(grab_presentation_pixmap=grab)
    uv.store.publish(ref, _image(64, 48), digest=uv.current_digest_for(ref), meta=_meta(ref),
                     revision=uv.presentation_revision_for(ref))
    cached = uv.store.get(ref).image
    assert uv._capture.export_image(ref, fresh=True).width() == 128
    assert calls == [(canvas, 2.0, False)]
    assert uv.store.get(ref).image is cached
    assert uv._capture.export_image(ref, fresh=False) is cached
    canvas.has_result = lambda: False
    assert uv._capture.export_image(ref, fresh=True) is cached
    canvas.has_result = lambda: True
    uv.bind_canvas(canvas, make_ref("time", "different"))
    assert uv._capture.export_image(ref, fresh=True) is cached
    assert len(calls) == 1
    uv.shutdown()


def test_original_frf_uses_live_render_and_keeps_displayed_ranges(qtbot):
    from tests.ui.test_ultraview_capture import _shown_frf_window, _wait_frf_interaction_idle

    win, page, canvas, capture, ref, _ = _shown_frf_window(qtbot)
    _wait_frf_interaction_idle(canvas, qtbot)
    assert capture._try_publish_now(ref, page, "idle")
    before = canvas.get_visible_xlim()
    preview = capture.store.get(ref).image
    image = capture.export_image(ref, fresh=True)
    assert image.width() > preview.width()
    assert image.height() > preview.height()
    assert capture.store.get(ref).image is preview
    assert canvas.get_visible_xlim() == before
    assert win.chart_stack.current_mode() == "frf"


def test_cached_cards_keep_their_share_beside_a_live_redraw(qapp):
    import numpy as np

    board = default_board()
    set_layout(board, "split_horizontal")
    live, cached = make_ref("time", "live"), make_ref("time", "cached")
    add_ref(board, live)
    add_ref(board, cached)
    store = PreviewStore()
    store.publish(live, _image(1600, 900, color="#ff0000"), digest="a", meta=_meta(live))
    store.publish(cached, _image(1600, 900, color="#00ff00"), digest="b", meta=_meta(cached))
    records = {ref: store.get(ref) for ref in (live, cached)}
    # The live View is redrawn at twice the cached density for this export.
    records[live].image = _image(3200, 1800, color="#ff0000")

    def drawn(image, argb):
        raw = image.constBits().asstring(image.byteCount())
        yy, xx = np.where(np.frombuffer(raw, np.uint32).reshape(image.height(), image.width()) == argb)
        return int(np.ptp(xx)) + 1, int(np.ptp(yy)) + 1

    for scale in (0, 1, 2, 4):
        image = compose_board(board, records, dict.fromkeys(records, "fresh"), scale=scale)
        # Smooth scaling may blend the outermost column with the card.
        assert np.allclose(drawn(image, 0xffff0000), drawn(image, 0xff00ff00), atol=2), scale
    native = compose_board(board, records, dict.fromkeys(records, "fresh"), scale=0)
    assert drawn(native, 0xffff0000) == (3200, 1800)
