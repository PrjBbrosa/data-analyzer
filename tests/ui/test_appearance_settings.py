from PyQt5.QtWidgets import QLabel, QToolButton

from mf4_analyzer import theme_choice
from mf4_analyzer.ui.main_window import MainWindow


def _actions(window):
    button = window.findChild(QToolButton, "surfaceAppearanceSettings")
    assert button is not None and button.property("menuCaret") == "true"
    menu = button.menu()
    assert menu.property("gutter") == "check"
    return menu, {action.data(): action for action in menu.actions() if action.data()}


def test_settings_menu_saves_preference_without_restyling(qtbot, qapp, monkeypatch):
    monkeypatch.delenv(theme_choice.ENV_VAR, raising=False)
    window = MainWindow()
    qtbot.addWidget(window)
    messages = []
    monkeypatch.setattr(window._toast, "show_message", lambda *a, **kw: messages.append(a))
    menu, actions = _actions(window)
    before = qapp.styleSheet()
    active = theme_choice.active_theme_name()
    active_label = theme_choice.THEME_LABELS[active]
    saved_id = next(theme for theme in theme_choice.THEME_IDS if theme != active)
    actions[saved_id].trigger()
    assert theme_choice.read_theme_preference() == saved_id
    assert theme_choice.active_theme_name() == active
    assert qapp.styleSheet() == before
    assert actions[saved_id].isChecked()
    summary = menu.findChild(QLabel, "appearanceThemeSummary").text()
    assert summary.splitlines()[0] == f"当前外观 · {active_label}"
    assert theme_choice.THEME_LABELS[saved_id] in summary.splitlines()[1]
    assert "重启 TraceLab 后生效" in messages[-1][0]


def test_settings_write_error_keeps_previous_choice_and_reports_error(qtbot, monkeypatch):
    from mf4_analyzer.ui_kit.appearance_menu import make_appearance_settings_button
    from PyQt5.QtWidgets import QWidget

    parent = QWidget()
    qtbot.addWidget(parent)
    notices = []
    button = make_appearance_settings_button(parent, lambda *args: notices.append(args))
    menu = button.menu()
    actions = {action.data(): action for action in menu.actions() if action.data()}
    previous = theme_choice.read_theme_preference() or theme_choice.DEFAULT_THEME
    choice = next(theme for theme in theme_choice.THEME_IDS if theme != previous)

    class FailedWrite:
        NoError = 0

        def value(self, _key):
            return previous

        def setValue(self, _key, _value):
            pass

        def sync(self):
            pass

        def status(self):
            return 1

    monkeypatch.setattr(theme_choice, "_settings", FailedWrite)
    actions[choice].trigger()
    assert actions[previous].isChecked() and not actions[choice].isChecked()
    assert notices[-1][1] == "error" and "未能保存" in notices[-1][0]
