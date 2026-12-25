from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from tests.ui.test_ultraview_page import _Harness, FakePreview, _image, add_ref, make_ref
from mf4_analyzer.ui.chart_stack.ultraview.author_tools import TOOL_TEXT, TOOL_STICKY


def test_axis_warning_takes_priority_and_opens_filter(qtbot):
    harness = _Harness(qtbot)
    page = harness.page
    status = page.status_island()
    refs = [make_ref("time", f"t{i}") for i in range(2)]
    for ref in refs:
        add_ref(harness.board, ref)
    page.set_board(harness.board)

    def set_range(ref, end):
        page.set_preview(ref, FakePreview(
            ref=ref, image=_image(), axis_kind="time", x_unit="s", x_range=(0., end),
        ))

    set_range(refs[0], 1.)
    set_range(refs[1], 10.)
    assert page.tool_rail().filter_warning()
    assert "范围不一致" in status.message_label().full_text()
    page.interaction().set_active_tool(TOOL_TEXT)
    page._sync_tool_rail_from_controller()
    assert "范围不一致" in status.message_label().full_text()
    QTest.mouseClick(status.message_label(), Qt.LeftButton)
    assert page.canvas_host().active_overlay() == "filter"
    page._close_active_panel()
    set_range(refs[1], 1.)
    assert not page.tool_rail().filter_warning()
    page.interaction().set_active_tool(TOOL_STICKY)
    page._sync_tool_rail_from_controller()
    assert "便签" in status.message_label().full_text()


def test_panel_fade_respects_motion_and_removes_effect_on_close(qtbot, monkeypatch):
    from mf4_analyzer.ui import startup_splash
    from mf4_analyzer.ui_kit.motion import POLICY_LIGHT, POLICY_REDUCED

    page = _Harness(qtbot).page
    host = page.canvas_host()
    panel = host.overlay("display")
    monkeypatch.setattr(startup_splash, "detect_system_reduced_motion", lambda: False)
    host.set_motion_policy(POLICY_LIGHT)
    page._open_panel("display")
    assert panel.graphicsEffect() is not None
    assert host._fade.duration() == 220
    box = panel.geometry()
    qtbot.waitUntil(lambda: panel.graphicsEffect() is None, timeout=1200)
    assert panel.geometry() == box
    page._close_active_panel()
    page._open_panel("display")
    page._close_active_panel()
    assert panel.graphicsEffect() is None
    host.set_motion_policy(POLICY_REDUCED)
    page._open_panel("display")
    assert panel.graphicsEffect() is None


def test_keyboard_focus_ring_tracks_button_without_reflow(qtbot):
    from mf4_analyzer.ui.chart_stack.ultraview.chrome_common import ButtonFocusRing, uv_selected

    page = _Harness(qtbot).page
    page.activateWindow()
    button = page.global_island().display_button()
    button.setFocus(Qt.TabFocusReason)
    qtbot.waitUntil(button.hasFocus)
    box = button.geometry()
    ring = button.findChild(ButtonFocusRing)
    assert ring is not None and ring.isVisible() and ring.geometry() == button.rect()
    image = button.grab().toImage()
    x = image.width() // 2
    assert all(image.pixelColor(x, y) == uv_selected() for y in range(round(2 * image.devicePixelRatio())))
    page.global_island().export_button().setFocus(Qt.TabFocusReason)
    assert not ring.isVisible()
    assert button.geometry() == box
