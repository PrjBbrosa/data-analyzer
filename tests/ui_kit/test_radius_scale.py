"""Keep the desktop QSS radius scale small and its exceptions explicit."""
import re

from tests.ui_kit._qss_parse import PACKAGE_ROOT, iter_qss_rule_blocks

_ROOT = PACKAGE_ROOT / "ui_kit/resources/qss"
# Round indicators, full-height pills, and the inner edge of a 6px field.
_EXCEPTIONS = {
    ("analyzer/view_template_rail.qss", "QFrame#viewTemplatePopup QRadioButton::indicator"): 8,
    ("batch/chart_statistics.qss", "QWidget#BatchChartStatistics QCheckBox#BatchChartStatisticsMetric"): 14,
    ("batch/file_manager.qss", "QLabel#BatchFileReadyPill"): 9,
    ("charts/hints.qss", "QFrame#chartHintBar QToolButton#chartHintQuickrefButton"): 8,
    ("charts/popovers.qss", "QFrame#TickDensitySurface QSlider::handle:horizontal"): 7,
    ("dialogs/dbc_choice.qss", "QLabel#DbcChoiceRadio"): 8,
    ("inspector/db_reference.qss", "#dbReferenceModeBadge"): 8,
    ("inspector/presets.qss", "QLabel#presetRecommendBadge"): 7,
    ("controls/input_subcontrols.qss", "QComboBox::drop-down"): 5,
    ("controls/input_subcontrols.qss", "QSpinBox::up-button, QDoubleSpinBox::up-button"): 5,
    ("controls/input_subcontrols.qss", "QSpinBox::down-button, QDoubleSpinBox::down-button"): 5,
}


def _rules():
    for file in sorted(_ROOT.rglob("*.qss")):
        path = file.relative_to(_ROOT).as_posix()
        if file.parent.name in {"ultraview", "cockpit"} or path in {
            "analyzer/toast.qss", "charts/toolbar.qss", "charts/toolbar_choices.qss",
            "charts/navigation_button.qss",
        }:
            continue
        for selector, body in iter_qss_rule_blocks(file.read_text(encoding="utf-8")):
            if "#fileRow" in selector:
                continue
            key = path, " ".join(selector.split())
            for value in re.findall(r"border(?:-\w+-\w+)?-radius\s*:\s*([\d.]+)px", body):
                yield key, float(value), body


def test_radius_scale():
    seen = set()
    for key, radius, _ in _rules():
        if radius > 3 and radius not in {4, 6, 10}:
            assert _EXCEPTIONS.get(key) == radius, (key, radius)
            seen.add(key)
    assert seen == _EXCEPTIONS.keys()


def test_radius_fits_fixed_height():
    for key, radius, body in _rules():
        values = {name: int(value) for name, value in re.findall(
            r"(?:^|;)\s*([\w-]+)\s*:\s*(\d+)px", body
        )}
        height = values.get("height")
        if values.get("min-height") == values.get("max-height") and "min-height" in values:
            height = values["min-height"]
        if height is not None:
            # Qt height describes the content box, excluding border and padding.
            edge = values.get("border", values.get("border-width", 0))
            assert radius * 2 <= height + 2 * (edge + values.get("padding", 0)), key
