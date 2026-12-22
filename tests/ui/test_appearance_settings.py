from PyQt5.QtWidgets import QToolButton

from mf4_analyzer.ui.main_window import MainWindow
from mf4_analyzer.ui_kit.motion import POLICY_OFF
from mf4_analyzer.ui_kit import theme_toggle


def test_appearance_action_is_left_of_logo_and_keeps_the_mode_zone_centered(qtbot):
    from PyQt5.QtWidgets import QWidget

    from mf4_analyzer.ui.toolbar import Toolbar

    toolbar = Toolbar()
    qtbot.addWidget(toolbar)
    toolbar.show()
    toggle = toolbar.findChild(QToolButton, "toolbarThemeToggle")
    zone = toolbar.findChild(QWidget, "toolbarModeZone")
    for width in (1080, 1200, 1440):
        toolbar.resize(width, toolbar.sizeHint().height())
        qtbot.waitUntil(lambda: abs(zone.geometry().center().x() - toolbar.rect().center().x()) <= 2)
        logo = toolbar._logo_label
        assert toggle.geometry().right() < logo.geometry().left()
        assert toggle.width() == toggle.height() == 28
    assert toggle.accessibleName() == toggle.toolTip() == "切换到夜曲"
    assert theme_toggle.switching_message("graphite") == "正在切换到「夜曲」…"
    assert theme_toggle.switching_message("precision_light") == "正在切换到「浮光」…"


def test_preference_write_failure_keeps_action_available_and_reports_restart_theme(qtbot, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    window.toolbar.set_motion_policy(POLICY_OFF)
    button = window.findChild(QToolButton, "toolbarThemeToggle")
    messages = []

    def simulate_switch(_app, name, *, progress=None, present=None):
        assert name == "graphite"
        assert not button.isEnabled()
        return False

    monkeypatch.setattr(theme_toggle, "switch_theme", simulate_switch)
    monkeypatch.setattr(theme_toggle.theme_choice, "read_theme_preference", lambda: "precision_light")
    monkeypatch.setattr(window._toast, "show_message", lambda *args, **kwargs: messages.append(args))
    button.click()
    assert button.isEnabled()
    assert "未能保存" in messages[-1][0]
    assert "「浮光」" in messages[-1][0]
