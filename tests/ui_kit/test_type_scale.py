"""Desktop typography gate. Keep exceptions local to controls with measured limits."""
import re

from tests.ui_kit._qss_parse import PACKAGE_ROOT, iter_qss_rule_blocks, split_selector_list

_ROOT = PACKAGE_ROOT / "ui_kit/resources/qss"
_SIZES = {11, 12, 13, 15}
_EXCEPTIONS = {
    ("dialogs/dbc_choice.qss", "QLabel#DbcChoiceFileIcon", 8):
        "The fixed 24x16 DBC glyph has only 22px for its three bold capitals.",
    ("charts/cursor.qss", "QLabel#cursorDisplayPopoverGroup", 10):
        "At 11px the popover grows 289 to 291 and shifts all subsequent options.",
    ("batch/file_manager.qss", "QLabel#BatchFileFacts", 9):
        "11px needs 16px in the 13px metadata row.",
    ("batch/parameters.qss", "QLabel#BatchParamLabel", 10):
        "11px raises each parameter row from 14 to 16px.",
    ("inspector/db_reference.qss", "#dbReferenceModeBadge", 9):
        "The 16px circle with a 2px rim has 12px of text space.",
    ("inspector/presets.qss", "QLabel#presetRecommendBadge", 9):
        "The 14px recommendation badge has a 12px inner height.",
}


def test_desktop_type_scale():
    failures = []
    seen = set()
    for path in sorted(_ROOT.rglob("*.qss")):
        rel = path.relative_to(_ROOT).as_posix()
        if path.parent.name in {"ultraview", "cockpit"} or rel in {
            "analyzer/toast.qss", "charts/toolbar.qss", "charts/toolbar_choices.qss",
            "charts/navigation_button.qss", "charts/markup_toolbar.qss",
        }:
            continue
        for selectors, body in iter_qss_rule_blocks(path.read_text(encoding="utf-8")):
            for selector in split_selector_list(selectors):
                if "#fileRow" in selector:
                    continue
                for prop, value in re.findall(r"font-(weight|size)\s*:\s*([^;}]+)", body):
                    value = value.strip()
                    if prop == "weight":
                        if value in {"400", "600"}:
                            continue
                    elif value.endswith("px"):
                        size = float(value[:-2])
                        if size in _SIZES:
                            continue
                        key = rel, selector, size
                        if _EXCEPTIONS.get(key):
                            seen.add(key)
                            continue
                    failures.append(f"{rel} {selector} {prop}={value}")
    assert not failures, "\n" + "\n".join(failures)
    assert seen == _EXCEPTIONS.keys()
