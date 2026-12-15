"""「选择 DBC」 dialog and the DBC library flows (review plan 2026-12-11 T3)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from mf4_analyzer.blf_dbc_choice import (
    SOURCE_LIBRARY, SOURCE_NEARBY, SOURCE_PROJECT, DbcChoice, build_candidate_views,
)
from mf4_analyzer.blf_dbc_candidates import dbc_candidate_identity
from mf4_analyzer.blf_dbc_library import DbcLibrary
from mf4_analyzer.ui.widgets.dbc_choice_dialog import DbcChoiceDialog, _CandidateCard


class _Settings(dict):
    def value(self, key, default=None):
        return self.get(key, default)

    def setValue(self, key, value):
        self[key] = value


def _library():
    settings = _Settings()
    return DbcLibrary.load(lambda: settings, now=datetime.now)


def _probe(strength, matched=100, total=100):
    return SimpleNamespace(strength=strength, is_match=strength != "none",
                           sampling_complete=True, total_frame_count=total,
                           matched_frame_count=matched, matched_frame_id_count=3,
                           total_frame_id_count=3, decoded_sample_count=matched,
                           decode_sample_count=total,
                           signal_names=("A", "B"), sample_decode_success_ratio=matched / total)


def _candidate(paths, *, probe=None, failure=None, sources=(SOURCE_NEARBY,), missing=()):
    paths = [str(path) for path in paths]
    return dict(paths=paths, identity=dbc_candidate_identity(paths), sources=set(sources),
                probe=probe, failure=failure, probe_attempted=probe is not None or bool(failure),
                missing=list(missing), recent_rank=0)


def _dbc(tmp_path, name):
    path = tmp_path / name
    path.write_text('VERSION ""\n', encoding="ascii")
    return str(path.resolve())


def _dialog(qtbot, candidates, *, library=None, folder=None, picks=None, note=""):
    picks = list(picks or [])
    dialog = DbcChoiceDialog(
        "log.blf", "1,000 帧 · 3 个 ID",
        lambda: build_candidate_views(candidates, library, folder=folder),
        library=library, folder=folder, note=note,
        pick_files=lambda: picks.pop(0) if picks else [],
    )
    qtbot.addWidget(dialog)
    return dialog


def _cards(dialog):
    return [item.widget() for item in
            (dialog._cards_layout.itemAt(i) for i in range(dialog._cards_layout.count()))
            if isinstance(item.widget(), _CandidateCard)]


def test_strong_card_is_preselected_and_open_returns_it(qtbot, tmp_path):
    weak = _candidate([_dbc(tmp_path, "weak.dbc")], probe=_probe("weak", 40))
    strong = _candidate([_dbc(tmp_path, "vehicle.dbc")], probe=_probe("strong"))
    dialog = _dialog(qtbot, [weak, strong])

    cards = _cards(dialog)
    assert [card.view.name for card in cards] == ["vehicle", "weak"]
    assert cards[0].view.tag == "推荐" and cards[1].view.status_text == "部分覆盖 40%"
    assert dialog._open.text() == "打开" and dialog._name.text() == "vehicle"

    dialog._name.setText("整车")
    dialog._open.click()
    assert dialog.choice == DbcChoice("open", tuple(strong["paths"]), remember=True,
                                      name="整车", rule=None)


def test_weak_card_says_open_anyway_and_rule_needs_a_full_match(qtbot, tmp_path):
    weak = _candidate([_dbc(tmp_path, "weak.dbc")], probe=_probe("weak", 40))
    dialog = _dialog(qtbot, [weak], folder=tmp_path)

    assert dialog._open.text() == "仍然打开"
    assert not dialog._rule.isEnabled()


def test_blocked_cards_are_grouped_and_cannot_be_opened(qtbot, tmp_path):
    broken = _candidate([_dbc(tmp_path, "broken.dbc")],
                        failure={"code": "dbc_conflict", "dbc_input_error": "0x123 定义不同",
                                 "path": str(tmp_path / "broken.dbc")})
    gone = _candidate([str(tmp_path / "gone.dbc")], missing=[str(tmp_path / "gone.dbc")])
    dialog = _dialog(qtbot, [broken, gone])

    cards = _cards(dialog)
    assert [card.view.status_text for card in cards] == ["有冲突", "找不到文件"]
    assert not dialog._open.isEnabled()
    cards[1].picked.emit(cards[1].view.identity)
    assert dialog._selected is None
    # A conflict card can be selected to read its conflicts, never opened as is.
    cards[0].picked.emit(cards[0].view.identity)
    assert dialog._selected == cards[0].view.identity and not dialog._open.isEnabled()


def test_conflict_panel_lists_folds_copies_and_offers_the_skip(qtbot, tmp_path):
    from PyQt5.QtWidgets import QApplication

    lines = [f"0x{0x100 + i:X} 有多个不同定义" for i in range(10)]
    failure = {"code": "dbc_conflict", "dbc_input_error": "…", "path": "",
               "conflicts": lines, "conflict_total": 11,
               "conflict_keys": list(range(0x100, 0x10B)), "keys_complete": True}
    pair = _candidate([_dbc(tmp_path, "a.dbc"), _dbc(tmp_path, "b.dbc")], failure=failure)
    dialog = _dialog(qtbot, [pair])
    _cards(dialog)[0].picked.emit(dialog._views[0].identity)

    text = dialog._conflict_text.toPlainText().splitlines()
    assert len(text) == 8 and text[0] == lines[0]
    assert dialog._expand_button.text() == "展开其余 3 条"
    dialog._on_expand_conflicts()
    assert dialog._conflict_text.toPlainText().splitlines()[-1] == "另有 1 处未列出"
    dialog._on_copy_conflicts()
    assert QApplication.clipboard().text().count("\n") == 10

    dialog._on_skip_conflicts(dialog._selected_view())
    assert dialog.choice.action == "open" and dialog.choice.skip_conflicts
    assert dialog.choice.paths == tuple(pair["paths"])


def test_no_skip_offer_when_the_key_list_is_incomplete(qtbot, tmp_path):
    failure = {"code": "dbc_conflict", "dbc_input_error": "…", "conflicts": ["x"],
               "conflict_total": 1, "conflict_keys": [1], "keys_complete": False}
    pair = _candidate([_dbc(tmp_path, "a.dbc")], failure=failure)
    view = build_candidate_views([pair])[0]
    assert view.state == "conflict" and view.skip_count == 0


def test_long_dbc_candidates_and_conflict_details_fit_viewport(qapp, qtbot, tmp_path):
    from PyQt5.QtCore import QPoint, Qt
    from PyQt5.QtWidgets import QLabel, QProgressBar, QScrollArea
    from mf4_analyzer.ui_kit import load_stylesheet

    qapp.setStyle("Fusion")
    load_stylesheet(qapp)
    paths = [_dbc(tmp_path, f"{'PublicCanBus_' * 9}{i}.dbc") for i in range(6)]
    library = _library()
    library.remember(paths[:1])
    weak = _candidate(paths[:1], probe=_probe("weak", 50))
    strong = _candidate(paths[1:2], probe=_probe("strong"))
    missing = _candidate([str(tmp_path / "missing.dbc")], missing=["missing.dbc"])
    conflict = _candidate(paths, failure={"code": "dbc_conflict", "conflicts": ["冲突"] * 12,
                                          "conflict_total": 12})
    folder = tmp_path / ("UnusuallyLongLoggingDirectoryName_" * 12)
    dialog = _dialog(qtbot, [weak, strong, missing, conflict], library=library, folder=folder)
    dialog.show()
    qapp.processEvents()
    scroll = dialog.findChild(QScrollArea, "DbcChoiceScroll")
    viewport = scroll.viewport()
    cards = _cards(dialog)
    label = cards[0].findChild(QLabel, "DbcChoiceCardName")
    if label.fontMetrics().horizontalAdvance(cards[0].view.name) <= viewport.width():
        pytest.skip("no usable font")
    assert dialog.width() == 520
    assert folder.name not in dialog._rule.text()
    assert dialog._rule.toolTip() == str(folder)
    assert scroll.horizontalScrollBar().maximum() == 0
    for card in cards:
        for widget in (card, card.findChild(QLabel, "DbcChoiceStatus"),
                       card.menu_button, card.locate_button, card.findChild(QProgressBar)):
            if widget is not None and widget.isVisible():
                x = widget.mapTo(viewport, QPoint()).x()
                assert 0 <= x <= viewport.width() - widget.width()
    for card, expected in zip(cards, (1.0, 0.5)):
        meter = card.findChild(QProgressBar)
        pixels = meter.grab().toImage()
        color = "#16a34a" if expected == 1.0 else "#d97706"
        fill = sum(pixels.pixelColor(x, pixels.height() // 2).name() == color
                   for x in range(pixels.width()))
        assert fill / pixels.width() == pytest.approx(expected, abs=0.025)
    # The selected card opens in place: its files sit inside the card, and the
    # candidate list stays the dialog's only scroll area.
    selected = dialog._cards[dialog._selected]
    assert selected.details.isVisible()
    assert selected.details.geometry().bottom() < selected.details_host.height()
    assert selected.height() >= selected.head.height() + selected.details.height()
    assert all(not card.details_host.isVisible() for card in cards if card is not selected)
    compact = label.text()
    dialog.resize(1000, dialog.height())
    qapp.processEvents()
    assert len(label.text()) > len(compact)
    dialog.resize(520, 520)
    qapp.processEvents()
    cards[-1].setFocus()
    qtbot.keyClick(cards[-1], Qt.Key_Return)
    qtbot.waitUntil(lambda: not dialog._conflict_reveal_pending)
    qapp.processEvents()
    assert dialog._expand_button.isHidden()
    heading = dialog._conflict_heading.mapTo(viewport, QPoint()).y()
    text = dialog._conflict_text
    text_bottom = text.mapTo(viewport, QPoint(0, text.height())).y()
    assert 0 <= heading and text_bottom <= viewport.height()
    # Opening a long conflicting set must not stretch the dialog (it did, to 551 × 616).
    assert (dialog.width(), dialog.height()) == (520, 520)
    assert dialog.rect().contains(dialog._open.mapTo(dialog, dialog._open.rect().bottomRight()))
    cards[0].picked.emit(cards[0].view.identity)
    qapp.processEvents()
    assert viewport.height() > cards[0].collapsed_height()


def test_dbc_keyboard_keeps_draft_and_distinguishes_same_names(qapp, qtbot, tmp_path):
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QLabel

    folders = [tmp_path / "north", tmp_path / "south"]
    for folder in folders:
        folder.mkdir()
    paths = [_dbc(folder, "Shared.dbc") for folder in folders]
    candidates = [_candidate([path], probe=_probe("strong")) for path in paths]
    blocked = _candidate(paths, failure={"code": "dbc_conflict", "conflicts": ["冲突"],
                                        "conflict_total": 1})
    library = _library()
    for path in paths:
        library.remember([path])
    dialog = _dialog(qtbot, candidates + [blocked], library=library)
    dialog.show()
    qapp.processEvents()
    first, second, conflict = _cards(dialog)
    assert [card.findChild(QLabel, "DbcChoiceCardFolder").text()
            for card in (first, second)] == ["north", "south"]
    assert first.focusPolicy() == Qt.StrongFocus
    qtbot.keyClicks(dialog._name, " draft")
    first.setFocus()
    qtbot.keyClick(first, Qt.Key_Down)
    assert dialog._selected == second.view.identity
    # Tab can leave focus on a card before it becomes the selection.
    conflict.setFocus()
    qtbot.keyClick(conflict, Qt.Key_Return)
    qapp.processEvents()
    assert dialog.isVisible() and dialog.choice is None and dialog._conflict_text.isVisible()
    qtbot.keyClick(conflict, Qt.Key_Up)
    qtbot.keyClick(second, Qt.Key_Up)
    assert dialog._name.text() == "Shared draft"
    dialog._on_pin(first.view)
    qapp.processEvents()
    first = next(card for card in _cards(dialog) if card.view.identity == first.view.identity)
    assert first.hasFocus()
    qtbot.keyClick(first, Qt.Key_Return)
    assert dialog.choice.paths == first.view.paths and dialog.choice.name == "Shared draft"

    dialog = _dialog(qtbot, candidates, library=library)
    dialog.show()
    qapp.processEvents()
    card = next(item for item in _cards(dialog) if item.view.paths == (paths[1],))
    qtbot.mouseDClick(card, Qt.LeftButton)
    assert dialog.choice.paths == (paths[1],)


def test_dbc_manage_long_folder_rules_keep_remove_and_each_rule_accessible(qapp, qtbot, tmp_path):
    from PyQt5.QtWidgets import QScrollArea, QToolButton
    from mf4_analyzer.ui_kit import load_stylesheet

    load_stylesheet(qapp)
    library = _library()
    path = _dbc(tmp_path, "a.dbc")
    record = library.remember([path])
    folders = [tmp_path / ("LongFolderName" * 8 + str(i)) for i in range(8)]
    for folder in folders:
        library.add_rule(record.id, folder)
    dialog = _dialog(qtbot, [_candidate([path], probe=_probe("strong"))], library=library)
    dialog.show()
    dialog._show_manage()
    qapp.processEvents()
    scroll = dialog._stack.currentWidget().findChild(QScrollArea)
    remove = scroll.findChild(QToolButton, "DbcLibraryRemove")
    if remove.fontMetrics().horizontalAdvance(folders[0].name) <= scroll.viewport().width():
        pytest.skip("no usable font")
    assert scroll.horizontalScrollBar().maximum() == 0
    rules = scroll.findChild(QToolButton, "DbcLibraryRule")
    assert len(rules.menu().actions()) == 8
    rule = next(action for action in rules.menu().actions() if str(folders[-1]) in action.toolTip())
    rule.trigger()
    assert len(library.get(record.id).folder_rules) == 7
    dialog._show_choose()
    assert dialog.findChild(QScrollArea, "DbcChoiceScroll").horizontalScrollBar().maximum() == 0


def test_pinning_candidate_keeps_scrolled_selection_in_view(qapp, qtbot, tmp_path):
    from PyQt5.QtCore import QPoint
    from PyQt5.QtWidgets import QScrollArea

    library = _library()
    candidates = []
    for i in range(18):
        path = _dbc(tmp_path, f"DBC-{i:02}.dbc")
        library.remember([path])
        candidates.append(_candidate([path], probe=_probe("strong")))
    dialog = _dialog(qtbot, candidates, library=library)
    dialog.show()
    qapp.processEvents()
    scroll = dialog.findChild(QScrollArea, "DbcChoiceScroll")
    last = _cards(dialog)[-1]
    identity = last.view.identity
    last.picked.emit(identity)
    # The picked card opens in place; read the range once that layout settles.
    qtbot.waitUntil(lambda: not dialog._selection_reveal_pending)
    qapp.processEvents()
    scrollbar = scroll.verticalScrollBar()
    scrollbar.setValue(scrollbar.maximum())
    previous = scrollbar.value()
    assert previous > 0
    dialog._on_pin(last.view)
    qapp.processEvents()
    qtbot.waitUntil(lambda: not dialog._restore_card_scroll.isActive())
    last = next(card for card in _cards(dialog) if card.view.identity == identity)
    viewport = scroll.viewport()
    assert dialog._selected == identity
    assert scrollbar.value() == previous
    assert viewport.rect().contains(last.mapTo(viewport, QPoint()))
    assert viewport.rect().contains(last.mapTo(viewport, last.rect().bottomRight()))


def test_an_incomplete_probe_is_selectable_and_says_so(qtbot, tmp_path):
    """A probe that stopped early proved nothing: not a mismatch (moved from the sync chain)."""
    probe = _probe("none")
    probe.sampling_complete = False
    view = build_candidate_views([_candidate([_dbc(tmp_path, "a.dbc")], probe=probe)])[0]
    assert view.usable and view.state == "incomplete" and view.status_text == "未完成"


def test_rule_and_remember_switches_follow_each_other(qtbot, tmp_path):
    """A folder rule belongs to a remembered set (2026-12-12 review)."""
    strong = _candidate([_dbc(tmp_path, "vehicle.dbc")], probe=_probe("strong"))
    dialog = _dialog(qtbot, [strong], folder=tmp_path)
    dialog._remember.setChecked(False)
    dialog._rule.setChecked(True)
    assert dialog._remember.isChecked()
    dialog._remember.setChecked(False)
    assert not dialog._rule.isChecked()
    dialog._rule.setChecked(True)
    dialog._open.click()
    assert dialog.choice.remember and dialog.choice.rule is True


def test_a_switch_that_could_not_be_used_leaves_the_rule_alone(qtbot, tmp_path):
    weak = _candidate([_dbc(tmp_path, "weak.dbc")], probe=_probe("weak", 40))
    dialog = _dialog(qtbot, [weak], folder=tmp_path)
    dialog._open.click()
    assert dialog.choice.rule is None


def test_new_set_and_editing_files_come_back_as_probe_requests(qtbot, tmp_path):
    a, b, c = (_dbc(tmp_path, name) for name in ("a.dbc", "b.dbc", "c.dbc"))
    pair = _candidate([a, b], probe=_probe("strong"))
    dialog = _dialog(qtbot, [pair], picks=[[c]])
    dialog._on_add_files(dialog._selected_view())
    assert dialog.choice.action == "probe" and dialog.choice.paths == (a, b, c)

    dialog = _dialog(qtbot, [pair])
    dialog._on_remove_file(dialog._selected_view(), b)
    assert dialog.choice == DbcChoice("probe", (a,), remember=True, name="", rule=None)

    dialog = _dialog(qtbot, [], picks=[[c]])
    assert dialog._selected is None and not dialog._open.isEnabled()
    dialog._on_new_set()
    assert dialog.choice.action == "probe" and dialog.choice.paths == (c,)


def test_menu_and_manage_page_edit_the_library(qtbot, tmp_path):
    library = _library()
    first = library.remember([_dbc(tmp_path, "first.dbc")])
    second = library.remember([_dbc(tmp_path, "second.dbc")])
    library.add_rule(second.id, tmp_path)
    candidates = [_candidate(record.files, probe=_probe("strong"), sources=(SOURCE_LIBRARY,))
                  for record in (first, second)]
    dialog = _dialog(qtbot, candidates, library=library, folder=tmp_path)

    assert dialog._selected_view().record_id == first.id and not dialog._rule.isChecked()
    dialog._on_card_picked(dbc_candidate_identity(second.files))
    view = dialog._selected_view()
    assert view.record_id == second.id and view.has_rule
    assert dialog._rule.isChecked() and dialog._manage_button.text() == "管理（2）"
    dialog._on_pin(view)
    assert library.get(view.record_id).pinned

    dialog._show_manage()
    assert dialog._stack.currentIndex() == 1
    dialog._on_manage_drop_rule(second.id, library.get(second.id).folder_rules[0])
    assert library.rule_for(tmp_path) is None
    dialog._on_clear_unpinned()
    assert [record.id for record in library.records] == [view.record_id]
    dialog._show_choose()
    assert dialog._stack.currentIndex() == 0


def test_locating_a_missing_file_relocates_the_set_and_probes_it(qtbot, tmp_path):
    library = _library()
    gone = str(tmp_path / "gone.dbc")
    record = library.remember([gone])
    moved = _dbc(tmp_path, "moved.dbc")
    candidate = _candidate([gone], missing=[gone], sources=(SOURCE_LIBRARY,))
    dialog = _dialog(qtbot, [candidate], library=library, picks=[[moved]])

    card = _cards(dialog)[0]
    assert card.locate_button is not None
    card.locate_button.click()
    assert library.get(record.id).files == (moved,)
    assert dialog.choice.action == "probe" and dialog.choice.paths == (moved,)


def test_locating_a_project_dbc_keeps_other_members_and_library_rules(qtbot, tmp_path):
    from PyQt5.QtWidgets import QPushButton

    library = _library()
    present = _dbc(tmp_path, "present.dbc")
    missing = str(tmp_path / "missing.dbc")
    moved = _dbc(tmp_path, "moved.dbc")
    record = library.remember([present, missing])
    library.add_rule(record.id, tmp_path)
    before = library.get(record.id)
    candidate = _candidate([present, missing], missing=[missing], sources=(SOURCE_PROJECT,))
    candidate["project_relocate"] = (missing,)

    dialog = DbcChoiceDialog(
        "log.blf", "10 帧 · 2 个 ID",
        lambda: build_candidate_views([candidate], library, folder=tmp_path),
        library=library, folder=tmp_path, restoring=True, pick_files=lambda: [moved],
    )
    qtbot.addWidget(dialog)
    dialog.show()

    card = _cards(dialog)[0]
    assert not card.menu_button.isVisible() and not dialog._rule.isVisible()
    assert dialog.findChild(QPushButton, "DbcChoiceSkipSource").isVisible()
    assert dialog.findChild(QPushButton, "DbcChoiceCancel").text() == "取消恢复"
    assert card.locate_button.isVisible() and card.locate_button.toolTip() == missing
    card.locate_button.click()
    assert library.get(record.id) == before
    assert dialog.choice.action == "relocate" and dialog.choice.paths == (present, moved)


# ---------------------------------------------------------------------------
# Workflow: remembering, folder rules, toast, change DBC
# ---------------------------------------------------------------------------

can = pytest.importorskip("can", reason="python-can not installed (win32-gated)")
pytest.importorskip("cantools", reason="cantools not installed")

from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc  # noqa: E402
from tests._helpers.dbc_choice import stub_dbc_dialog  # noqa: E402


@pytest.fixture
def _local_broker(monkeypatch):
    from mf4_analyzer.io import DataLoader
    from mf4_analyzer.ui.main_window import import_coordinator

    def run(method, path, *, kwargs=None, cancel_check=None, progress_callback=None,
            limits=None, **_unused):
        options = dict(kwargs or {})
        if method == "probe_can_summary":
            path = options.pop("summary")
        return getattr(DataLoader, method)(path, **options)

    monkeypatch.setattr(import_coordinator, "run_import", run)


def _open(qtbot, window, path, **kwargs):
    window._load_one(str(path), **kwargs)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)


def test_remember_name_and_folder_rule_then_rule_opens_without_asking(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    logs = tmp_path / "logs"
    logs.mkdir()
    first = write_sample_blf(logs / "a.blf", n=5)
    second = write_sample_blf(logs / "b.blf", n=5, t_start=3.0)
    window = MainWindow()
    qtbot.addWidget(window)

    stub_dbc_dialog(monkeypatch, window, DbcChoice("open", (str(dbc),), name="台架", rule=True))
    _open(qtbot, window, first)
    record = window._dbc_library.find([dbc])
    assert record.name == "台架" and record.last_log == "a.blf"
    assert window._dbc_library.rule_for(logs).id == record.id
    assert "已用 台架 解码" in window._toast._msg.text()
    assert window._toast.action_labels() == ["更换"]

    stub_dbc_dialog(monkeypatch, window)  # the rule must not ask
    _open(qtbot, window, second)
    assert len(window.files) == 2
    assert "自动使用 台架（logs 文件夹）" in window._toast._msg.text()
    assert window._toast.action_labels() == ["更换", "不再自动"]
    fd = window.files[sorted(window.files)[-1]]
    assert fd.source_metadata["dbc_auto"] is True
    assert fd.source_metadata["dbc_set_name"] == "台架"
    assert fd.source_metadata["dbc_match"] == "strong"
    assert fd.source_metadata["dbc_coverage"] == 1.0

    window._toast._action_buttons[1].click()
    assert window._dbc_library.rule_for(logs) is None
    assert window._toast._msg.text() == "已取消自动，本次解码不变"


def test_a_rule_whose_set_only_partly_matches_asks_and_says_why(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    from tests._helpers.blf_factory import write_engine_only_dbc
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    partial = write_engine_only_dbc(elsewhere / "engine.dbc")
    logs = tmp_path / "logs"
    logs.mkdir()
    blf = write_sample_blf(logs / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    record = window._dbc_library.remember([partial])
    window._dbc_library.add_rule(record.id, logs)

    dialog = stub_dbc_dialog(monkeypatch, window, None)
    _open(qtbot, window, blf)
    assert dialog.calls[0]["note"] == "自动规则未生效：只部分匹配"
    assert not window.files


def test_confirmed_folder_rule_cannot_open_eighty_percent_or_changed_dbc(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import write_raw_blf

    logs = tmp_path / "logs"
    logs.mkdir()
    dbc = tmp_path / "bus.dbc"
    definitions = 'VERSION ""\n\nBU_: ECU\n\n' + "".join(
        f'BO_ {key} Msg{key}: 8 ECU\n SG_ Value{key} : 0|8@1+ (1,0) [0|255] "" ECU\n'
        for key in range(256, 260)
    )
    dbc.write_text(definitions)
    frames = [(key, bytes(8), 1.0 + index * 0.1)
              for index, key in enumerate(range(256, 261))]
    full_log = write_raw_blf(logs / "full.blf", frames=frames[:4])
    partial_log = write_raw_blf(logs / "partial.blf", frames=frames)
    changed_log = write_raw_blf(logs / "changed.blf", frames=frames[:4])
    window = MainWindow()
    qtbot.addWidget(window)

    stub_dbc_dialog(monkeypatch, window, DbcChoice("open", (str(dbc),), rule=True))
    _open(qtbot, window, full_log)
    saved = window._dbc_library.rule_for(logs)
    assert saved.digests_for_rule(logs) is not None

    dialog = stub_dbc_dialog(monkeypatch, window, None)
    _open(qtbot, window, partial_log)
    assert dialog.calls[0]["note"] == "自动规则未生效：只部分匹配"
    assert dialog.calls[0]["views"][0].status_text == "部分覆盖 80%"
    assert not dialog.calls[0]["views"][0].auto_eligible
    assert len(window.files) == 1

    dbc.write_text(definitions.replace("(1,0)", "(2,0)"))
    dialog = stub_dbc_dialog(monkeypatch, window, None)
    _open(qtbot, window, changed_log)
    assert dialog.calls[0]["note"] == "自动规则未生效：DBC 内容已变化"
    assert len(window.files) == 1
    assert window._dbc_library.rule_for(logs) == saved


def test_unticking_remember_keeps_the_library_unchanged(qtbot, tmp_path, monkeypatch,
                                                        _local_broker):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, DbcChoice("open", (str(dbc),), remember=False))
    _open(qtbot, window, blf)
    assert len(window.files) == 1 and window._dbc_library.records == []


def test_a_set_with_missing_files_is_shown_not_probed_and_not_dropped(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    from mf4_analyzer.ui.main_window import MainWindow

    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    gone = tmp_path / "elsewhere" / "gone.dbc"
    window._dbc_library.remember([gone])
    assert window._auto_probe_dbc_sets(blf) == []

    dialog = stub_dbc_dialog(monkeypatch, window, None)
    _open(qtbot, window, blf)
    card = dialog.view(0, "gone.dbc")
    assert card.state == "missing" and card.record_id
    assert window._dbc_library.find([gone]) is not None


def test_two_partial_nearby_dbcs_are_offered_together(qtbot, tmp_path, monkeypatch,
                                                      _local_broker):
    from mf4_analyzer.ui.main_window import MainWindow

    # Each nearby DBC defines one of the log's two messages.
    (tmp_path / "engine.dbc").write_text(
        'VERSION ""\n\nBU_: ECU\n\nBO_ 291 Engine: 8 ECU\n'
        ' SG_ EngineSpeed : 0|16@1+ (1,0) [0|0] "rpm" ECU\n', encoding="ascii")
    (tmp_path / "vehicle.dbc").write_text(
        'VERSION ""\n\nBU_: ECU\n\nBO_ 256 Vehicle: 8 ECU\n'
        ' SG_ Speed : 0|16@1+ (0.01,0) [0|0] "km/h" ECU\n', encoding="ascii")
    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    dialog = stub_dbc_dialog(monkeypatch, window, "first")
    _open(qtbot, window, blf)

    combo = dialog.calls[0]["views"][0]
    assert combo.tag in {"组合", "推荐"} and len(combo.paths) == 2
    fd = next(iter(window.files.values()))
    assert {"EngineSpeed", "Speed"} <= set(fd.channels)


def test_change_dbc_from_the_file_card_replaces_the_source(qtbot, tmp_path, monkeypatch,
                                                           _local_broker):
    from mf4_analyzer.ui.file_navigator import _FileRow
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    other = write_two_message_dbc(elsewhere / "other.dbc")
    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, [dbc])
    _open(qtbot, window, blf)
    (old_fid,) = window.files
    row = next(row for row in window.navigator.findChildren(_FileRow))
    assert row._btn_dbc.text() == "DBC · bus"

    dialog = stub_dbc_dialog(monkeypatch, window, [other])
    row._on_dbc_change_clicked()
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)

    assert dialog.calls[0]["selected"] == dbc_candidate_identity([dbc])
    assert old_fid not in window.files and len(window.files) == 1
    fd = next(iter(window.files.values()))
    assert fd.source_metadata["dbc_paths"] == [str(Path(other).resolve())]


def test_skipping_conflicting_messages_decodes_the_rest_and_restores_from_the_project(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    import json
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    good = write_two_message_dbc(elsewhere / "bus.dbc")
    rival = elsewhere / "rival.dbc"
    rival.write_text('VERSION ""\n\nBU_: ECU\n\nBO_ 291 Rival: 8 ECU\n'
                     ' SG_ R : 0|8@1+ (10,0) [0|0] "mm" ECU\n', encoding="ascii")
    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    pair = (str(good), str(rival))
    dialog = stub_dbc_dialog(monkeypatch, window, list(pair),
                             DbcChoice("open", pair, skip_conflicts=True))
    _open(qtbot, window, blf)

    card = dialog.view(1, "rival.dbc")
    assert card.state == "conflict" and card.skip_count == 1
    fd = next(iter(window.files.values()))
    assert "Speed" in fd.channels and "EngineSpeed" not in fd.channels
    assert fd.source_metadata["dbc_excluded_keys"] == [0x123]
    assert any("跳过了 1 条" in line and "0x123" in line
               for line in fd.source_metadata["warnings"])

    project = tmp_path / "s.tlproj"
    window.save_project(project)
    saved = json.loads(project.read_text(encoding="utf-8"))
    assert saved["files"][0]["dbc_excluded_keys"] == [0x123]

    restored = MainWindow()
    qtbot.addWidget(restored)
    stub_dbc_dialog(monkeypatch, restored)  # the saved skip must not ask again
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fd = next(iter(restored.files.values()))
    assert "Speed" in fd.channels and "EngineSpeed" not in fd.channels
    assert fd.source_metadata["dbc_excluded_keys"] == [0x123]


def test_candidates_dedupe_equivalent_sets_and_keep_missing_ones(qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    a, b, c = (_dbc(tmp_path, name) for name in ("a.dbc", "b.dbc", "c.dbc"))
    gone = str(tmp_path / "gone.dbc")
    window = MainWindow()
    qtbot.addWidget(window)
    monkeypatch.setattr(window, "_candidate_blf_dbc_paths",
                        lambda _path: [[a, b], [b, a], [gone], [c]])

    candidates = window._dbc_candidates(tmp_path / "x.blf")
    assert [len(item["paths"]) for item in candidates] == [2, 1, 1]
    assert [bool(item["missing"]) for item in candidates] == [False, True, False]
    # Missing sets are never probed, so they do not use up the probe slots.
    assert window._auto_dbc_candidate_sets(tmp_path / "x.blf") == [[a, b], [c]]


def test_the_real_dialog_seam_builds_its_header_from_a_scan_summary(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    """The stub replaces ``_choose_dbc_for_log``; this runs the real one.

    ``CanScanSummary.id_values`` is a numpy array: testing its truth value
    raised "truth value of an array ... is ambiguous" as soon as a real log
    reached the dialog (2026-12-12, X13 BLF with a conflicting DBC folder).
    """
    import re
    from PyQt5.QtWidgets import QDialog, QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    shown, errors = [], []
    monkeypatch.setattr(DbcChoiceDialog, "exec_",
                        lambda dialog: shown.append(dialog._facts.text()) or QDialog.Rejected)
    monkeypatch.setattr(QMessageBox, "critical",
                        staticmethod(lambda *args, **kwargs: errors.append(args)))
    window = MainWindow()
    qtbot.addWidget(window)
    _open(qtbot, window, blf)

    assert errors == []
    assert len(shown) == 1 and re.fullmatch(r"[\d,]+ 帧 · \d+ 个 ID", shown[0]), shown
    assert window.files == {}



def _incomplete(probe):
    """What blf_format returns when the probe sample stops early."""
    import dataclasses

    return dataclasses.replace(
        probe, decode_sample_count=0, sampled_matched_frame_count=0,
        decoded_sample_count=0, discovery_decoded_count=0, signal_names=(),
        sampling_strategy="incomplete", sampling_complete=False,
        estimate_unavailable_reason="corrupt_sample")


def test_opening_an_incomplete_card_decodes_instead_of_asking_again(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    """The probe proved nothing either way; 「仍然打开」 decides (2026-12-12 review).

    Before, the dialog came back unchanged after every 打开.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    real = window._probe_dbc_steps

    def incomplete(path, summary, paths, phase, excluded_keys=()):
        probe = yield from real(path, summary, paths, phase, excluded_keys)
        return probe if isinstance(probe, dict) else _incomplete(probe)

    monkeypatch.setattr(window, "_auto_probe_dbc_sets", lambda *_a, **_k: [])
    monkeypatch.setattr(window, "_probe_dbc_steps", incomplete)
    dialog = stub_dbc_dialog(monkeypatch, window, [str(dbc)])
    _open(qtbot, window, blf)

    assert [view.state for view in dialog.calls[0]["views"]] == ["incomplete"]
    assert len(dialog.calls) == 1 and len(window.files) == 1


def test_opening_the_rule_set_on_a_partial_match_keeps_the_folder_rule(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    """The rule switch is disabled for a partial match; that must not mean "remove"."""
    from PyQt5.QtWidgets import QDialog
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import write_engine_only_dbc

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    engine = write_engine_only_dbc(elsewhere / "engine.dbc")
    logs = tmp_path / "logs"
    logs.mkdir()
    blf = write_sample_blf(logs / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    record = window._dbc_library.remember([str(engine)])
    window._dbc_library.add_rule(record.id, logs)
    seen = []

    def open_the_rule_set(dialog):
        view = next(v for v in dialog._views if v.record_id == record.id)
        dialog._on_card_picked(view.identity)
        seen.append((view.state, dialog._rule.isEnabled(), dialog._open.text()))
        dialog._on_open()
        return QDialog.Accepted

    monkeypatch.setattr(DbcChoiceDialog, "exec_", open_the_rule_set)
    _open(qtbot, window, blf)

    assert seen == [("weak", False, "仍然打开")]
    assert len(window.files) == 1
    assert window._dbc_library.rule_for(logs).id == record.id


def test_a_rule_asked_for_without_remember_still_remembers_the_set(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    from mf4_analyzer.ui.main_window import MainWindow

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    dbc = write_two_message_dbc(elsewhere / "bus.dbc")
    logs = tmp_path / "logs"
    logs.mkdir()
    blf = write_sample_blf(logs / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window,
                    DbcChoice("open", (str(dbc),), remember=False, rule=True))
    _open(qtbot, window, blf)

    rule = window._dbc_library.rule_for(logs)
    assert rule is not None and [Path(item).name for item in rule.files] == ["bus.dbc"]


def test_a_filled_copy_opens_without_a_conflict_and_the_details_say_why(
    qtbot, tmp_path, monkeypatch, _local_broker,
):
    """2026-12-12: X13's SBW DBC and its _Filled copy only differ by reserve signals."""
    from mf4_analyzer.ui.main_window import MainWindow
    from tests.test_can_multi_dbc import _RESERVE, _engine_variant

    elsewhere = tmp_path / "dbc"
    elsewhere.mkdir()
    plain = write_two_message_dbc(elsewhere / "bus.dbc")
    filled = _engine_variant(elsewhere / "bus_Filled.dbc", extra=_RESERVE)
    blf = write_sample_blf(tmp_path / "a.blf", n=5)
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window)  # a supplied set that matches: no dialog
    _open(qtbot, window, blf, blf_dbc_paths=[str(plain), str(filled)])

    fd = next(iter(window.files.values()))
    assert {"EngineSpeed", "Throttle", "EngineData_Reserve0"} <= set(fd.channels)
    assert any("0x123（EngineData）" in line and "bus_Filled.dbc 解码" in line
               for line in fd.source_metadata["warnings"])
