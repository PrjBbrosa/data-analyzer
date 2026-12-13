"""Restart-only interface for the application appearance preference."""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QActionGroup, QLabel, QMenu, QWidgetAction

from .. import theme_choice
from .menu_button import make_menu_button
from .menus import apply_rounded_menu_chrome


def make_appearance_settings_button(parent, notify):
    menu = apply_rounded_menu_chrome(QMenu(parent), gutter="check")
    menu.setObjectName("appearanceSettingsMenu")
    summary = QLabel(menu)
    summary.setObjectName("appearanceThemeSummary")
    summary.setTextFormat(Qt.PlainText)
    summary.setContentsMargins(10, 5, 12, 5)
    summary_action = QWidgetAction(menu)
    summary_action.setDefaultWidget(summary)
    menu.addAction(summary_action)
    menu.addSeparator()

    choices = QActionGroup(menu)
    choices.setExclusive(True)
    for theme_id, label in theme_choice.THEME_LABELS.items():
        action = menu.addAction(label)
        action.setCheckable(True)
        action.setData(theme_id)
        choices.addAction(action)

    def refresh(preference=None):
        active = theme_choice.active_theme_name()
        saved = preference or theme_choice.read_theme_preference() or theme_choice.DEFAULT_THEME
        override = theme_choice.environment_theme_override()
        status = f"重启后偏好 · {theme_choice.THEME_LABELS[saved]}"
        if override and override != saved:
            status += f"（环境设为 {theme_choice.THEME_LABELS[override]}）"
        summary.setText(f"当前外观 · {theme_choice.THEME_LABELS[active]}\n{status}")
        for action in choices.actions():
            action.setChecked(action.data() == saved)

    def select(action):
        name = action.data()
        previous = theme_choice.read_theme_preference() or theme_choice.DEFAULT_THEME
        if not theme_choice.write_theme_preference(name):
            refresh(previous)
            notify("未能保存外观设置，请确认应用有权写入设置后重试。", "error")
            return
        refresh(name)
        label = theme_choice.THEME_LABELS[name]
        override = theme_choice.environment_theme_override()
        if override and override != name:
            notify(f"已保存 {label}。设置了环境覆盖时，重启仍使用 {theme_choice.THEME_LABELS[override]}。")
        elif name == theme_choice.active_theme_name():
            notify(f"已保存外观偏好 · {label}。")
        else:
            notify(f"已选择 {label}，重启 TraceLab 后生效。")

    choices.triggered.connect(select)
    menu.aboutToShow.connect(refresh)
    refresh()
    return make_menu_button(parent, "设置", menu, object_name="surfaceAppearanceSettings",
                            caret=True, chrome=False)
