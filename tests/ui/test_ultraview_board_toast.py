"""UltraView feedback must target one specific undo entry on the active Board."""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication, QPushButton

from mf4_analyzer.ui.chart_stack.ultraview.page import UltraViewPage
from mf4_analyzer.ui.main_window.ultraview_workspace_controller import UltraViewWorkspaceController
from mf4_analyzer.ui.ultraview_state import (
    active_board,
    add_ref,
    capture_board_placement,
    default_workspace,
    make_ref,
    membership_set,
)


def _workspace(qtbot):
    page = UltraViewPage()
    qtbot.addWidget(page)
    page.resize(1000, 650)
    workspace = default_workspace()
    board = active_board(workspace)
    for name in ("A", "B", "C"):
        add_ref(board, make_ref("time", name))
    page.set_workspace(workspace)
    page.show()
    QApplication.processEvents()
    controller = UltraViewWorkspaceController(
        workspace,
        is_inactive=lambda: False,
        refresh_projection=lambda: page.set_workspace(workspace),
        toast=page.show_board_feedback,
        page=lambda: page,
        preview_fit_image_size=lambda ref: None,
        on_active_board_changed=lambda: None,
    )
    return page, controller


def _undo(page):
    buttons = [button for button in page._board_toast.findChildren(QPushButton)
               if button.isVisible() and button.isEnabled()]
    assert len(buttons) == 1 and buttons[0].text() == "撤销"
    assert buttons[0].focusPolicy() & Qt.TabFocus
    assert buttons[0].accessibleName() and buttons[0].toolTip()
    return buttons[0]


def test_feedback_top_center_resizes_and_coalesces(qtbot):
    page, _ = _workspace(qtbot)
    page.show_board_feedback("请重新选择卡片", "warning")
    toast = page._board_toast
    for width in (1000, 800):
        page.resize(width, 580)
        QApplication.processEvents()
        assert toast.isVisible()
        assert abs(toast.x() * 2 + toast.width() - page.width()) <= 1
        assert toast.y() == 14
        assert toast._hide_timer.interval() == 4000
        assert not toast.action_labels()
        page.show_board_feedback("请重新选择卡片", "warning")
        assert page.findChildren(type(toast)) == [toast]


def test_replace_same_kind_undo_never_targets_next_removal(qtbot):
    page, controller = _workspace(qtbot)
    controller._on_remove_ref("time", "A")
    old = _undo(page)
    before_second = capture_board_placement(controller.board)
    controller._on_remove_ref("time", "B")
    current = _undo(page)
    assert old is not current
    old.click()
    assert make_ref("time", "B") not in membership_set(controller.board)
    current.click()
    current.click()
    assert capture_board_placement(controller.board) == before_second
    assert not page._board_toast.isVisible()


def test_non_history_mutation_and_expiry_invalidate_offer(qtbot, monkeypatch):
    page, controller = _workspace(qtbot)
    controller._on_remove_ref("time", "A")
    old = _undo(page)
    controller._on_show_titles(False)
    assert not old.isEnabled()
    old.click()
    assert make_ref("time", "A") not in membership_set(controller.board)
    controller._on_remove_ref("time", "B")
    expired = _undo(page)
    toast = page._board_toast
    monkeypatch.setattr(toast, "_deadline", 0)
    expired.click()
    assert make_ref("time", "B") not in membership_set(controller.board)
    assert not toast.isVisible()


def test_template_and_arrangement_undo_restore_exact_placement(qtbot):
    page, controller = _workspace(qtbot)
    before = capture_board_placement(controller.board)
    controller._on_layout("grid_2x2")
    assert capture_board_placement(controller.board) != before
    _undo(page).click()
    assert capture_board_placement(controller.board) == before
    controller._on_auto_arrange_free_grid()
    assert capture_board_placement(controller.board) != before
    _undo(page).click()
    assert capture_board_placement(controller.board) == before


def test_sheet_feedback_uses_one_page_surface_and_expires_on_close(qapp, qtbot):
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    win.show()
    qtbot.waitExposed(win)
    win.open_ultraview()
    qapp.processEvents()
    page = win.chart_stack.page_ultraview
    sheet = win._ultraview_sheet
    uv = win._ultraview
    uv._capture._toast("更新失败 · 请先打开源 View", "warning")
    toast = page._board_toast
    assert toast.isVisible() and toast.window() is sheet
    assert sheet._own_toast is None
    ref = make_ref("time", str(win.view_manager.get(0).view_id))
    uv._apply_add_ref(ref)
    before = capture_board_placement(uv.board)
    uv._on_remove_ref(ref.section, ref.view_id)
    assert "Ctrl/Cmd+Z" not in toast._full_message
    _undo(page).click()
    assert capture_board_placement(uv.board) == before
    uv._on_remove_ref(ref.section, ref.view_id)
    stale = _undo(page)
    sheet.hide()
    assert not toast.isVisible()
    assert not toast._hide_timer.isActive()
    stale.click()
    assert ref not in membership_set(uv.board)


def test_old_or_missing_entry_cannot_undo_a_different_step(qtbot):
    page, controller = _workspace(qtbot)
    controller._on_remove_ref("time", "A")
    old = _undo(page)
    board = controller.board
    history = controller._grid_history(board)
    entry = history.undo[-1]
    controller._on_remove_ref("time", "B")
    controller._undo_feedback_entry(board, entry)
    assert make_ref("time", "B") not in membership_set(board)
    controller._on_create_board()
    old.click()
    assert controller.board is not board
    controller._undo_feedback_entry(board, entry)
    assert make_ref("time", "A") not in membership_set(board)
