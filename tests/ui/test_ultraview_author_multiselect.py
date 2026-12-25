"""M7: one selection truth, one toolbar capability resolver, one history funnel."""
from __future__ import annotations

from dataclasses import replace

import pytest
from PyQt5.QtCore import QPoint, Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QLineEdit, QToolButton

from mf4_analyzer.ui.chart_stack.ultraview.author_chrome import SelectionToolbar
from mf4_analyzer.ui.chart_stack.ultraview.author_edits import (
    apply_author_align,
    apply_author_batch_style,
    apply_author_delete,
    apply_author_distribute,
    apply_author_duplicate,
    apply_author_intent,
    apply_author_lock,
    apply_author_nudge,
    apply_author_z_order,
    copy_author_objects,
    paste_author_objects,
)
from mf4_analyzer.ui.chart_stack.ultraview.author_selection import (
    INDETERMINATE,
    NUDGE_STEP,
    NUDGE_STEP_SHIFT,
    next_style_changes,
    resolve_selection_capabilities,
)
from mf4_analyzer.ui.chart_stack.ultraview.author_tools import (
    AuthorAlignIntent,
    AuthorBatchStyleIntent,
    AuthorClipboardPayload,
    AuthorDistributeIntent,
    AuthorDuplicateIntent,
    AuthorKey,
    AuthorLockIntent,
    AuthorNudgeIntent,
    AuthorPasteIntent,
    AuthorZOrderIntent,
    CardKey,
    SelectionDeleteIntent,
    SelectionNudgeIntent,
)
from mf4_analyzer.ui.main_window import ultraview_coordinator as coord_mod
from mf4_analyzer.ui.ultraview_state import (
    GRID_RESOLUTION,
    SAFETY_COLUMN_MIN,
    AnchorTarget,
    BoardBox,
    BoardEditEntry,
    BoardPoint,
    ConnectorEndpoint,
    ConnectorObject,
    GridRect,
    ShapeObject,
    ShapeTextStyle,
    StickyObject,
    StrokeObject,
    TextObject,
    UnknownAuthorObject,
    apply_board_edit_entry,
    board_edit_entry_byte_cost,
    board_to_payload,
    capture_board_placement,
    default_board,
    free_grid_placement_for,
    make_ref,
    normalize_board_payload,
    set_free_grid_rects,
)
from tests.ui.test_ultraview_page import _Harness, _prepare_free_grid


class _MultiSink:
    """Coordinator stand-in: one BoardEditEntry per batch or mixed action."""

    def __init__(self, page, board) -> None:
        self.page = page
        self.board = board
        self.undo: list[BoardEditEntry] = []
        self.redo: list[BoardEditEntry] = []
        self.dirty = False
        self.warnings: list[str] = []
        page.author_create_requested.connect(self._on_create)
        page.author_update_requested.connect(self._on_update)
        page.author_delete_requested.connect(self._on_delete)
        page.author_batch_requested.connect(self._on_batch)
        page.free_grid_undo_requested.connect(self._on_undo)
        page.free_grid_redo_requested.connect(self._on_redo)

    def _commit(self, mutation, label: str, *, placement_before=None) -> None:
        self.warnings.extend(mutation.warnings)
        placement_after = None
        if placement_before is not None:
            placement_after = capture_board_placement(self.board)
            if placement_after == placement_before and not mutation.changed:
                return
        elif not mutation.changed:
            return
        self.undo.append(
            BoardEditEntry(
                label,
                placement_before,
                placement_after,
                tuple(mutation.patches),
            )
        )
        self.redo.clear()
        self.dirty = True
        self.page.set_board(self.board)

    def _on_create(self, intent) -> None:
        self._commit(apply_author_intent(self.board, intent), "author-create")

    def _on_update(self, intent) -> None:
        self._commit(apply_author_intent(self.board, intent), "author-edit")

    def _on_delete(self, intent) -> None:
        self._commit(apply_author_delete(self.board, intent), "author-delete")

    def _on_batch(self, intent) -> None:
        if isinstance(intent, SelectionDeleteIntent):
            self._mixed_delete(intent)
            return
        if isinstance(intent, SelectionNudgeIntent):
            self._mixed_nudge(intent)
            return
        label = {
            AuthorBatchStyleIntent: "author-style",
            AuthorAlignIntent: "author-align",
            AuthorDistributeIntent: "author-distribute",
            AuthorDuplicateIntent: "author-duplicate",
            AuthorLockIntent: "author-lock",
            AuthorZOrderIntent: "author-z-order",
            AuthorNudgeIntent: "author-nudge",
            AuthorPasteIntent: "author-paste",
        }.get(type(intent), "author-batch")
        self._commit(apply_author_intent(self.board, intent), label)

    def _mixed_delete(self, intent: SelectionDeleteIntent) -> None:
        from mf4_analyzer.ui.ultraview_edits import commit_selection_delete

        self._commit_plan(commit_selection_delete(self.board, intent))

    def _mixed_nudge(self, intent: SelectionNudgeIntent) -> None:
        from mf4_analyzer.ui.ultraview_edits import commit_selection_nudge

        self._commit_plan(commit_selection_nudge(self.board, intent))

    def _commit_plan(self, plan) -> None:
        self.warnings.extend(plan.warnings)
        if plan.rejected:
            return
        entry = plan.as_entry()
        if entry is None:
            return
        self.undo.append(entry)
        self.redo.clear()
        self.dirty = True
        self.page.set_board(self.board)

    def _on_undo(self) -> None:
        if not self.undo:
            return
        entry = self.undo.pop()
        apply_board_edit_entry(self.board, entry, forward=False)
        self.redo.append(entry)
        self.page.set_board(self.board)

    def _on_redo(self) -> None:
        if not self.redo:
            return
        entry = self.redo.pop()
        apply_board_edit_entry(self.board, entry, forward=True)
        self.undo.append(entry)
        self.page.set_board(self.board)


def _sticky(object_id: str, *, x: float = 1.0, y: float = 1.0, palette: str = "yellow", locked: bool = False) -> StickyObject:
    return StickyObject(
        object_id,
        "sticky",
        locked=locked,
        box=BoardBox(x, y, 4.0, 3.0),
        text="便签",
        palette=palette,
    )


def _shape(object_id: str, *, x: float = 2.0, y: float = 2.0, fill: str | None = "blue") -> ShapeObject:
    return ShapeObject(
        object_id,
        "shape",
        box=BoardBox(x, y, 4.0, 3.0),
        shape="rectangle",
        fill_palette=fill,
        stroke_palette="ink",
        stroke_width=1,
        line_style="solid",
    )


def _text(object_id: str, *, x: float = 8.0, y: float = 1.0) -> TextObject:
    return TextObject(object_id, "text", box=BoardBox(x, y, 6.0, 2.0), text="文字")


def _stroke(object_id: str, *, x: float = 12.0, y: float = 12.0) -> StrokeObject:
    return StrokeObject(
        object_id,
        "stroke",
        points=(BoardPoint(x, y), BoardPoint(x + 2.0, y + 1.0)),
        tool="pen",
        palette="ink",
        width_px_100=2,
    )


def _connector(object_id: str, *, start_id: str | None = None, end_id: str | None = None) -> ConnectorObject:
    start_target = AnchorTarget("author", object_id=start_id, anchor="e") if start_id else None
    end_target = AnchorTarget("author", object_id=end_id, anchor="w") if end_id else None
    return ConnectorObject(
        object_id,
        "connector",
        start=ConnectorEndpoint(BoardPoint(5.0, 2.5), start_target),
        end=ConnectorEndpoint(BoardPoint(10.0, 2.5), end_target),
        route="straight",
        end_head="arrow",
    )


def _unknown(object_id: str = "future-1") -> UnknownAuthorObject:
    return UnknownAuthorObject(
        {"id": object_id, "kind": "widget", "label": "便签", "payload": {"nested": True}}
    )


def _select_authors(page, *object_ids: str) -> None:
    page.interaction().set_selection(AuthorKey(object_id) for object_id in object_ids)
    page._free_grid.sync_selection_projection()
    page._refresh_author_toolbar()
    QApplication.processEvents()


def _item(board, object_id: str):
    for item in board.author_objects:
        if getattr(item, "object_id", "") == object_id:
            return item
        raw = getattr(item, "raw", None)
        if isinstance(raw, dict) and raw.get("id") == object_id:
            return item
    return None


def test_resolver_homogeneous_mixed_and_indeterminate():
    board = default_board()
    board.author_objects = [
        _shape("a", fill="blue"),
        _shape("b", fill="red"),
        _sticky("note"),
        _unknown(),
    ]
    same = resolve_selection_capabilities(
        board, (AuthorKey("a"), AuthorKey("b"))
    )
    assert same.kind == "shape"
    assert same.spine == "SHAPE"
    fill = next(control for control in same.controls if control.key == "fill")
    assert fill.mixed is True
    assert fill.visible_text == ""
    assert same.can_align is True
    assert same.can_style is True

    mixed = resolve_selection_capabilities(
        board, (AuthorKey("a"), AuthorKey("note"))
    )
    assert mixed.kind == "mixed"
    assert mixed.spine == "MIXED"
    keys = {control.key for control in mixed.controls}
    assert "fill" not in keys
    assert "align_left" in keys
    assert "distribute_h" in keys
    assert "duplicate" not in keys
    assert mixed.can_duplicate is True
    assert mixed.can_style is False
    assert mixed.can_align is True

    with_unknown = resolve_selection_capabilities(
        board, (AuthorKey("a"), AuthorKey("future-1"))
    )
    assert "future-1" in with_unknown.skipped_unknown
    assert with_unknown.can_style is False
    assert "future-1" in {key.object_id for key in with_unknown.selection if isinstance(key, AuthorKey)}


def test_resolver_card_author_mixed_is_safe_actions_only():
    board = default_board()
    ref = make_ref("time", "card-a")
    board.author_objects = [_sticky("note"), _shape("box")]
    caps = resolve_selection_capabilities(
        board, (CardKey(ref), AuthorKey("note"), AuthorKey("box"))
    )
    assert caps.kind == "card_author"
    assert caps.spine == "MIXED"
    keys = {control.key for control in caps.controls}
    assert "fill" not in keys
    assert "palette" not in keys
    assert "align_left" not in keys
    assert "lock" in keys
    assert "duplicate" not in keys
    assert caps.can_duplicate is True
    assert caps.can_style is False
    assert caps.can_align is False
    assert caps.can_delete is True
    assert caps.can_lock is True
    assert not caps.can_z_order
    board.locked_refs.add(ref)
    mixed = resolve_selection_capabilities(board, caps.selection)
    assert mixed.lock_state is None
    assert len(mixed.controls) == 1 and mixed.controls[0].mixed
    assert mixed.controls[0].key == "lock"


@pytest.mark.parametrize(("item", "expected"), [
    (_sticky("note"), "palette font_size lock"),
    (_text("t"), "font_role font_size bold italic underline align list_style text_palette fill_palette link lock"),
    (_shape("s"), "shape fill stroke width dash corner text font_size bold italic underline align text_palette lock"),
    (_connector("c"), "route color width dash start_head end_head label lock"),
    (_stroke("p"), "tool color width lock"),
])
def test_toolbar_resolves_single_author_actions_in_display_order(item, expected):
    board = default_board()
    board.author_objects = [item]
    caps = resolve_selection_capabilities(board, (AuthorKey(item.object_id),))
    assert [c.key for c in caps.controls] == expected.split()


@pytest.mark.parametrize(("item", "limit", "field"), [
    (_shape("shape"), 32, "stroke_width"),
    (_connector("line"), 32, "stroke_width"),
    (_stroke("pen"), 64, "width_px_100"),
])
def test_style_width_preserves_nonpreset_and_rejects_invalid_values(qtbot, item, limit, field):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    saved = replace(item, **{field: 7})
    harness.board.author_objects = [saved]
    harness.page.set_board(harness.board)
    _select_authors(harness.page, saved.object_id)
    caps = harness.page._selection_capabilities()
    assert next(c for c in caps.controls if c.key == "width").value == 7
    assert not sink.undo
    for invalid in (False, True, None, 0, limit + 1, 2.5, "3"):
        assert next_style_changes(saved, "width", invalid) == {}
    for width in (limit, 1, 7):
        harness.page._on_selection_format_requested("width", width)
        assert getattr(_item(harness.board, saved.object_id), field) == width
    assert len(sink.undo) == 3


def test_shape_label_style_edit_undo_and_round_trip(qtbot):
    from mf4_analyzer.ui.chart_stack.ultraview.author_style import active_author_theme, ink_color
    from mf4_analyzer.ui.chart_stack.ultraview.compositor import compose_board

    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    item = replace(_shape("box"), text="转速", stroke_width=7)
    harness.board.author_objects = [item]
    harness.page.set_board(harness.board)
    _select_authors(harness.page, "box")
    changes = dict(font_size=24, bold=True, italic=True, underline=True,
                   align="right", text_palette="purple")
    for key, value in changes.items():
        button = harness.page.selection_toolbar().button(key)
        assert button.isVisible()
        QTest.mouseClick(button, Qt.LeftButton)
        QApplication.processEvents()
        if not button.isCheckable():
            picker = harness.page.format_picker()
            assert picker.isVisible()
            choice = next(
                chip for chip in picker.findChildren(QToolButton)
                if chip.isVisible() and chip.property("choiceValue") == value
            )
            QTest.mouseClick(choice, Qt.LeftButton)
            QApplication.processEvents()
    assert len(sink.undo) == len(changes)
    expected = replace(item, text_style=ShapeTextStyle(**changes))
    assert _item(harness.board, "box") == expected
    reopened, warnings = normalize_board_payload(board_to_payload(harness.board))
    assert warnings == []
    assert _item(reopened, "box") == expected
    controls = {c.key: c for c in harness.page._selection_capabilities().controls}
    assert all(controls[key].value == value for key, value in changes.items())
    ink = ink_color("purple", active_author_theme())
    layer = harness.page._free_grid.author_paint_layer()
    for image in (layer.grab().toImage(), compose_board(reopened, {}, {}, scale=1, title=False)):
        pixels = image.convertToFormat(image.Format_RGBA8888)
        assert pixels.constBits().asstring(pixels.sizeInBytes()).count(bytes((*ink, 255))) > 4
    harness.page.pointer_router().begin_shape_label_edit(expected, replace=False)
    editor = harness.page._free_grid.author_text_editor()
    assert editor.is_editing() and editor.font().bold() and editor.font().italic()
    editor.cancel()
    harness.page.free_grid_undo_requested.emit()
    assert _item(harness.board, "box").text_style == replace(expected.text_style, text_palette="ink")


def test_mixed_label_color_only_changes_shared_fields_in_one_step(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    label = replace(_shape("s"), text_style=ShapeTextStyle(font_size=18, bold=True))
    text = replace(_text("t"), text_palette="orange", italic=True)
    harness.board.author_objects = [label, text]
    harness.page.set_board(harness.board)
    _select_authors(harness.page, "s", "t")
    controls = {c.key: c for c in harness.page._selection_capabilities().controls}
    assert controls["fill"].mixed and controls["text_palette"].mixed
    assert "width" not in controls and "bold" not in controls
    assert not sink.undo
    harness.page._on_selection_format_requested("text_palette", "gray")
    assert len(sink.undo) == 1
    assert _item(harness.board, "s") == replace(
        label, text_style=replace(label.text_style, text_palette="gray")
    )
    assert _item(harness.board, "t") == replace(text, text_palette="gray")
    harness.page.free_grid_undo_requested.emit()
    assert harness.board.author_objects == [label, text]


def test_text_legacy_palette_and_explicit_no_fill(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    saved = replace(_text("t"), fill_palette="orange", text_palette="magenta")
    harness.board.author_objects = [saved]
    harness.page.set_board(harness.board)
    _select_authors(harness.page, "t")
    button = harness.page.selection_toolbar().button("fill_palette")
    QTest.mouseClick(button, Qt.LeftButton)
    QApplication.processEvents()
    picker = harness.page.format_picker()
    chips = [chip for chip in picker.findChildren(QToolButton) if chip.isVisible()]
    assert len(chips) == 9
    assert [chip.property("choiceValue") for chip in chips if chip.isChecked()] == ["orange"]
    assert not sink.undo
    QTest.mouseClick(next(chip for chip in chips if chip.property("choiceValue") is None), Qt.LeftButton)
    QApplication.processEvents()
    assert len(sink.undo) == 1
    assert _item(harness.board, "t").text_palette == "magenta"
    controls = harness.page._selection_capabilities().controls
    assert next(c for c in controls if c.key == "fill_palette").value is None
    harness.page.free_grid_undo_requested.emit()
    assert _item(harness.board, "t") == saved


def test_mixed_outline_color_does_not_change_other_style_fields():
    board = default_board()
    shape, line, pen = _shape("s"), _connector("c"), _stroke("p")
    board.author_objects = [shape, line, pen]
    caps = resolve_selection_capabilities(board, tuple(AuthorKey(k) for k in ("s", "c", "p")))
    assert caps.controls[0].key == "color"
    assert apply_author_batch_style(board, caps.author_ids, "color", "teal").changed
    assert board.author_objects == [
        replace(shape, stroke_palette="teal"),
        replace(line, stroke_palette="teal"),
        replace(pen, palette="teal"),
    ]


def test_resolver_locked_and_unknown_are_not_edited_or_dropped():
    board = default_board()
    board.author_objects = [
        _sticky("free"),
        _sticky("held", locked=True),
        _unknown("ghost"),
    ]
    caps = resolve_selection_capabilities(
        board, (AuthorKey("free"), AuthorKey("held"), AuthorKey("ghost"))
    )
    assert "held" in caps.skipped_locked
    assert "ghost" in caps.skipped_unknown
    assert [
        item.raw.get("id") if isinstance(item, UnknownAuthorObject) else item.object_id
        for item in board.author_objects
    ] == ["free", "held", "ghost"]
    mutation = apply_author_batch_style(board, ("free", "held", "ghost"), "palette", "teal")
    assert _item(board, "held").palette == "yellow"
    assert isinstance(_item(board, "ghost"), UnknownAuthorObject)
    assert _item(board, "ghost").raw.get("id") == "ghost"
    assert mutation.changed is True
    assert _item(board, "free").palette == "teal"


def test_toolbar_applies_resolver_not_kind_scatter(qtbot):
    toolbar = SelectionToolbar()
    qtbot.addWidget(toolbar)
    board = default_board()
    board.author_objects = [_shape("a", fill="blue"), _sticky("note")]
    caps = resolve_selection_capabilities(
        board, (AuthorKey("a"), AuthorKey("note"))
    )
    toolbar.apply_capabilities(caps)
    toolbar.show()
    assert toolbar.kind() == "mixed"
    assert toolbar.height() == 48
    assert toolbar.button("fill") is None
    assert toolbar.button("duplicate") is None
    assert toolbar.button("lock") is not None
    assert toolbar.button("align_left") is not None
    assert toolbar.button("distribute_v") is not None


def test_batch_style_align_distribute_z_order_are_one_history_each():
    board = default_board()
    board.author_objects = [
        _shape("left", x=1.0, y=4.0, fill="blue"),
        _shape("mid", x=6.0, y=1.0, fill="red"),
        _shape("right", x=12.0, y=7.0, fill="green"),
    ]
    styled = apply_author_batch_style(board, ("left", "mid", "right"), "fill", "orange")
    assert styled.changed
    assert [item.fill_palette for item in board.author_objects] == [
        "orange",
        "orange",
        "orange",
    ]
    assert len(styled.patches) == 3

    distributed = apply_author_distribute(board, ("left", "mid", "right"), "horizontal")
    assert distributed.changed
    centers = sorted(item.box.x + item.box.width / 2.0 for item in board.author_objects)
    gap0 = centers[1] - centers[0]
    gap1 = centers[2] - centers[1]
    assert abs(gap0 - gap1) < 1e-6

    aligned = apply_author_align(board, ("left", "mid", "right"), "left")
    assert aligned.changed
    xs = {item.box.x for item in board.author_objects}
    assert len(xs) == 1
    assert len(aligned.patches) >= 1

    before_order = [item.object_id for item in board.author_objects]
    assert before_order == ["left", "mid", "right"]
    zed = apply_author_z_order(board, ("left",), "front")
    assert zed.changed
    assert [item.object_id for item in board.author_objects] == ["mid", "right", "left"]
    assert len(zed.patches) >= 1
    zed_back = apply_author_z_order(board, ("left",), "back")
    assert zed_back.changed
    assert [item.object_id for item in board.author_objects] == ["left", "mid", "right"]
    assert len(zed_back.patches) >= 1


def test_duplicate_lock_and_nudge_skip_locked_unknown():
    board = default_board()
    board.author_objects = [
        _sticky("free", x=2.0, y=2.0),
        _sticky("held", x=8.0, y=2.0, locked=True),
        _unknown("ghost"),
    ]
    locked = apply_author_lock(board, ("free", "held", "ghost"), locked=True)
    assert _item(board, "free").locked is True
    assert _item(board, "held").locked is True
    assert isinstance(_item(board, "ghost"), UnknownAuthorObject)
    assert locked.changed

    apply_author_lock(board, ("free",), locked=False)
    duplicated = apply_author_duplicate(board, ("free", "held", "ghost"))
    ids = [
        item.raw.get("id") if isinstance(item, UnknownAuthorObject) else item.object_id
        for item in board.author_objects
    ]
    assert "free" in ids and "held" in ids and "ghost" in ids
    assert duplicated.changed
    clones = [item for item in board.author_objects if item is not _item(board, "free") and isinstance(item, StickyObject) and not item.locked]
    assert any(item.object_id != "free" and item.text == "便签" for item in clones)

    nudged = apply_author_nudge(board, ("free", "held", "ghost"), 1.0, 0.0)
    assert _item(board, "free").box.x == 3.0
    assert _item(board, "held").box.x == 8.0
    assert _item(board, "ghost").raw.get("id") == "ghost"
    assert nudged.changed


def test_batch_style_failure_leaves_no_half_state():
    board = default_board()
    board.author_objects = [_shape("ok", fill="blue"), _shape("also", fill="red")]
    before = [item.fill_palette for item in board.author_objects]
    result = apply_author_intent(
        board,
        AuthorBatchStyleIntent(("missing",), "fill", True),
    )
    assert result.changed is False
    assert [item.fill_palette for item in board.author_objects] == before


def test_copy_paste_uses_typed_payload_and_new_ids():
    board = default_board()
    board.author_objects = [
        _sticky("one", x=1.0),
        _sticky("two", x=8.0),
        _connector("line", start_id="one", end_id="two"),
    ]
    payload = copy_author_objects(board, ("one", "two", "line"))
    assert isinstance(payload, AuthorClipboardPayload)
    assert {item["id"] for item in payload.objects} == {"one", "two", "line"}
    assert all(item.get("kind") in {"sticky", "connector"} for item in payload.objects)
    texts = [item.get("text") for item in payload.objects if item.get("kind") == "sticky"]
    assert texts == ["便签", "便签"]
    pasted = paste_author_objects(board, payload)
    assert pasted.changed
    ids = [item.object_id for item in board.author_objects]
    assert "one" in ids and "two" in ids and "line" in ids
    assert len([item for item in board.author_objects if isinstance(item, StickyObject)]) == 4
    clones = [
        item
        for item in board.author_objects
        if isinstance(item, ConnectorObject) and item.object_id != "line"
    ]
    assert len(clones) == 1
    clone = clones[0]
    assert clone.start.target is not None
    assert clone.start.target.object_id not in {"one", "two"}
    assert clone.end.target is not None
    assert clone.end.target.object_id not in {"one", "two"}


def test_cross_board_paste_remaps_internal_and_degrades_external_targets():
    source = default_board()
    source.author_objects = [
        _sticky("keep", x=1.0),
        _sticky("gone", x=8.0),
        _connector("line", start_id="keep", end_id="gone"),
    ]
    payload = copy_author_objects(source, ("keep", "line"))
    dest = default_board()
    dest.board_id = "other"
    pasted = paste_author_objects(dest, payload)
    assert pasted.changed
    stickies = [item for item in dest.author_objects if isinstance(item, StickyObject)]
    lines = [item for item in dest.author_objects if isinstance(item, ConnectorObject)]
    assert len(stickies) == 1
    assert stickies[0].object_id != "keep"
    assert len(lines) == 1
    assert lines[0].start.target is not None
    assert lines[0].start.target.object_id == stickies[0].object_id
    assert lines[0].end.target is None
    assert lines[0].end.point is not None


def test_history_budget_constants_stay_observable():
    assert coord_mod._PLACEMENT_HISTORY_CAP == 100
    assert coord_mod._BOARD_HISTORY_BYTE_BUDGET == 32 * 1024 * 1024
    board = default_board()
    board.author_objects = [_sticky("a", y=1.0), _sticky("b", x=8.0, y=6.0)]
    mutation = apply_author_align(board, ("a", "b"), "top")
    assert mutation.changed
    entry = BoardEditEntry("author-align", None, None, tuple(mutation.patches))
    assert 0 < board_edit_entry_byte_cost(entry) < coord_mod._BOARD_HISTORY_BYTE_BUDGET


def test_page_toolbar_mixed_and_batch_style_one_history(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    harness.board.author_objects = [
        _shape("a", x=1.0, fill="blue"),
        _shape("b", x=8.0, fill="red"),
    ]
    harness.page.set_board(harness.board)
    _select_authors(harness.page, "a", "b")
    toolbar = harness.page.selection_toolbar()
    assert toolbar.isVisible()
    assert toolbar.kind() == "shape"
    fill = toolbar.button("fill")
    assert fill is not None
    assert fill.property("mixed") == "true"
    assert INDETERMINATE in fill.accessibleName()
    assert sink.undo == []
    QTest.mouseClick(fill, Qt.LeftButton)
    QApplication.processEvents()
    picker = harness.page.format_picker()
    assert picker.isVisible()
    assert not any(chip.isChecked() for chip in picker.findChildren(QToolButton))
    assert not sink.undo
    chips = [
        child
        for child in picker.findChildren(QToolButton)
        if child.property("choiceValue") == "teal"
    ]
    assert chips
    QTest.mouseClick(chips[0], Qt.LeftButton)
    QApplication.processEvents()
    assert len(sink.undo) == 1
    assert sink.undo[0].label == "author-style"
    assert [item.fill_palette for item in harness.board.author_objects] == [
        "teal",
        "teal",
    ]


def test_page_align_duplicate_lock_are_one_history(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    harness.board.author_objects = [
        _sticky("a", x=1.0, y=3.0),
        _sticky("b", x=9.0, y=8.0),
    ]
    harness.page.set_board(harness.board)
    _select_authors(harness.page, "a", "b")
    toolbar = harness.page.selection_toolbar()
    align = toolbar.button("align_left")
    assert align is not None
    QTest.mouseClick(align, Qt.LeftButton)
    QApplication.processEvents()
    assert len(sink.undo) == 1
    assert {item.box.x for item in harness.board.author_objects} == {_item(harness.board, "a").box.x}
    free = harness.page._free_grid
    free.setFocus(Qt.OtherFocusReason)
    QTest.keyClick(free, Qt.Key_D, Qt.ControlModifier)
    QApplication.processEvents()
    assert len(sink.undo) == 2
    assert len(harness.board.author_objects) == 4
    QTest.mouseClick(toolbar.button("lock"), Qt.LeftButton)
    QApplication.processEvents()
    assert len(sink.undo) == 3
    assert all(item.locked for item in harness.board.author_objects if isinstance(item, StickyObject) and item.object_id in {"a", "b"})


def test_mixed_delete_unplaces_cards_deletes_authors_and_restores_atomically(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    free, (card,) = _prepare_free_grid(harness, qtbot, "mix-card")
    ref = make_ref("time", "mix-card")
    harness.board.author_objects = [_sticky("note", x=20.0, y=20.0)]
    harness.page.set_board(harness.board)
    harness.page.interaction().set_selection((CardKey(ref), AuthorKey("note")))
    free.sync_selection_projection()
    QApplication.processEvents()
    QTest.keyClick(free, Qt.Key_Delete)
    QApplication.processEvents()
    assert _item(harness.board, "note") is None
    assert ref in harness.board.unplaced
    assert free_grid_placement_for(harness.board, ref) is None
    assert len(sink.undo) == 1
    assert sink.undo[0].placement_before is not None
    harness.page.free_grid_undo_requested.emit()
    QApplication.processEvents()
    assert _item(harness.board, "note") is not None
    assert free_grid_placement_for(harness.board, ref) is not None
    assert ref not in harness.board.unplaced


def test_keyboard_duplicate_copy_paste_nudge_and_editor_guard(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    harness.board.author_objects = [
        _sticky("a", x=2.0, y=2.0),
        _text("t", x=10.0, y=2.0),
    ]
    harness.page.set_board(harness.board)
    free = harness.page._free_grid
    _select_authors(harness.page, "a")
    free.setFocus(Qt.OtherFocusReason)
    QTest.keyClick(free, Qt.Key_D, Qt.ControlModifier)
    QApplication.processEvents()
    assert len([item for item in harness.board.author_objects if isinstance(item, StickyObject)]) == 2
    assert len(sink.undo) == 1

    QTest.keyClick(free, Qt.Key_C, Qt.ControlModifier)
    QApplication.processEvents()
    QTest.keyClick(free, Qt.Key_V, Qt.ControlModifier)
    QApplication.processEvents()
    assert len([item for item in harness.board.author_objects if isinstance(item, StickyObject)]) >= 3

    before_x = _item(harness.board, "a").box.x
    _select_authors(harness.page, "a")
    QTest.keyClick(free, Qt.Key_Right)
    QApplication.processEvents()
    assert _item(harness.board, "a").box.x == before_x + NUDGE_STEP
    QTest.keyClick(free, Qt.Key_Right, Qt.ShiftModifier)
    QApplication.processEvents()
    assert _item(harness.board, "a").box.x == before_x + NUDGE_STEP + NUDGE_STEP_SHIFT

    editor = QLineEdit(harness.page)
    qtbot.addWidget(editor)
    editor.show()
    editor.setFocus(Qt.OtherFocusReason)
    QApplication.processEvents()
    count = len(harness.board.author_objects)
    QTest.keyClick(editor, Qt.Key_D, Qt.ControlModifier)
    QTest.keyClick(editor, Qt.Key_Delete)
    QApplication.processEvents()
    assert len(harness.board.author_objects) == count
    assert _item(harness.board, "a") is not None


def _span() -> tuple[int, int]:
    return 4 * GRID_RESOLUTION, 3 * GRID_RESOLUTION


def _place_adjacent(board, first, second) -> None:
    column_span, row_span = _span()
    assert (
        set_free_grid_rects(
            board,
            (
                (first, GridRect(0, 0, column_span, row_span)),
                (second, GridRect(column_span, 0, column_span, row_span)),
            ),
        )
        == []
    )


def test_mixed_nudge_moves_card_and_author_as_one_history(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-ok")
    ref = make_ref("time", "mix-ok")
    harness.board.author_objects = [_sticky("note", x=10.0, y=20.0)]
    harness.page.set_board(harness.board)
    before_rect = free_grid_placement_for(harness.board, ref).rect
    sink._mixed_nudge(SelectionNudgeIntent(("note",), (ref,), 1.0, 0.0))
    after = free_grid_placement_for(harness.board, ref)
    assert after is not None
    assert after.rect.column == before_rect.column + 1
    assert _item(harness.board, "note").box.x == 11.0
    assert len(sink.undo) == 1
    assert sink.undo[0].label == "mixed-nudge"
    assert sink.dirty is True


def test_mixed_nudge_collision_moves_neither_and_records_no_history(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-a", "mix-b")
    ref_a = make_ref("time", "mix-a")
    ref_b = make_ref("time", "mix-b")
    _place_adjacent(harness.board, ref_a, ref_b)
    harness.board.author_objects = [_sticky("note", x=10.0, y=10.0)]
    harness.page.set_board(harness.board)
    card_rect = free_grid_placement_for(harness.board, ref_a).rect
    note_x = _item(harness.board, "note").box.x
    sink._mixed_nudge(SelectionNudgeIntent(("note",), (ref_a,), 1.0, 0.0))
    assert free_grid_placement_for(harness.board, ref_a).rect == card_rect
    assert _item(harness.board, "note").box.x == note_x
    assert sink.undo == []
    assert sink.dirty is False
    assert any(str(code).split(":", 1)[0] == "grid_collision" for code in sink.warnings)


def test_mixed_nudge_past_safety_moves_neither(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-bound")
    ref = make_ref("time", "mix-bound")
    harness.board.author_objects = [_sticky("note", x=4.0, y=4.0)]
    harness.page.set_board(harness.board)
    card_rect = free_grid_placement_for(harness.board, ref).rect
    note_x = _item(harness.board, "note").box.x
    dx = float(SAFETY_COLUMN_MIN - card_rect.column - 4)
    sink._mixed_nudge(SelectionNudgeIntent(("note",), (ref,), dx, 0.0))
    assert free_grid_placement_for(harness.board, ref).rect == card_rect
    assert _item(harness.board, "note").box.x == note_x
    assert sink.undo == []
    assert sink.dirty is False
    assert any(str(code).split(":", 1)[0] == "invalid_grid_rect" for code in sink.warnings)


def test_mixed_nudge_locked_and_movable_rejects_without_history(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-lock")
    ref = make_ref("time", "mix-lock")
    harness.board.author_objects = [
        _sticky("free", x=2.0, y=2.0),
        _sticky("held", x=8.0, y=2.0, locked=True),
    ]
    harness.page.set_board(harness.board)
    before_rect = free_grid_placement_for(harness.board, ref).rect
    sink._mixed_nudge(SelectionNudgeIntent(("free", "held"), (ref,), 1.0, 0.0))
    assert free_grid_placement_for(harness.board, ref).rect == before_rect
    assert _item(harness.board, "free").box.x == 2.0
    assert _item(harness.board, "held").box.x == 8.0
    assert sink.undo == []
    assert sink.dirty is False
    assert any(str(code).split(":", 1)[0] == "author_locked" for code in sink.warnings)


def test_mixed_nudge_unknown_author_rejects_and_does_not_dangle_connector(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-ghost")
    ref = make_ref("time", "mix-ghost")
    harness.board.author_objects = [
        _sticky("note", x=10.0, y=10.0),
        _unknown("ghost"),
        _connector("line", start_id="note", end_id="ghost"),
    ]
    harness.page.set_board(harness.board)
    sink._mixed_nudge(
        SelectionNudgeIntent(("note", "ghost", "line"), (ref,), 1.0, 0.0)
    )
    assert _item(harness.board, "note").box.x == 10.0
    ghost = _item(harness.board, "ghost")
    assert isinstance(ghost, UnknownAuthorObject)
    assert ghost.raw.get("id") == "ghost"
    line = _item(harness.board, "line")
    assert isinstance(line, ConnectorObject)
    assert line.start.target is not None
    assert line.start.target.object_id == "note"
    assert line.end.target is not None
    assert line.end.target.object_id == "ghost"
    assert sink.undo == []
    assert sink.dirty is False
    assert any(str(code).split(":", 1)[0] == "unknown_author_object" for code in sink.warnings)


def test_mixed_nudge_missing_card_ref_rejects_without_history_or_dirty(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-present")
    present = make_ref("time", "mix-present")
    missing = make_ref("time", "mix-missing")
    harness.board.author_objects = [_sticky("note", x=10.0, y=10.0)]
    harness.page.set_board(harness.board)
    before_rect = free_grid_placement_for(harness.board, present).rect
    sink._mixed_nudge(SelectionNudgeIntent(("note",), (present, missing), 1.0, 0.0))
    assert free_grid_placement_for(harness.board, present).rect == before_rect
    assert _item(harness.board, "note").box.x == 10.0
    assert sink.undo == []
    assert sink.dirty is False
    assert any(str(code).split(":", 1)[0] == "missing_card_ref" for code in sink.warnings)


def test_mixed_delete_undo_redo_and_save_reopen_restore_membership(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-save")
    ref = make_ref("time", "mix-save")
    harness.board.author_objects = [
        _sticky("note", x=20.0, y=20.0),
        _connector("line", start_id="note"),
    ]
    harness.page.set_board(harness.board)
    before_payload = board_to_payload(harness.board)
    sink._mixed_delete(SelectionDeleteIntent(("note",), (ref,)))
    assert _item(harness.board, "note") is None
    assert ref in harness.board.unplaced
    assert free_grid_placement_for(harness.board, ref) is None
    assert len(sink.undo) == 1
    sink._on_undo()
    assert _item(harness.board, "note") is not None
    assert free_grid_placement_for(harness.board, ref) is not None
    assert ref not in harness.board.unplaced
    restored, warnings = normalize_board_payload(board_to_payload(harness.board))
    assert warnings == []
    assert restored.unplaced == harness.board.unplaced
    assert [item.object_id for item in restored.author_objects if not isinstance(item, UnknownAuthorObject)] == [
        item.object_id for item in harness.board.author_objects if not isinstance(item, UnknownAuthorObject)
    ]
    sink._on_redo()
    assert _item(harness.board, "note") is None
    assert ref in harness.board.unplaced
    sink._on_undo()
    reopened, reopen_warnings = normalize_board_payload(before_payload)
    assert reopen_warnings == []
    assert free_grid_placement_for(reopened, ref) is not None
    assert _item(reopened, "note") is not None


def test_repeated_key_nudge_records_only_accepted_intents(qtbot):
    harness = _Harness(qtbot)
    sink = _MultiSink(harness.page, harness.board)
    _prepare_free_grid(harness, qtbot, "mix-rep-a", "mix-rep-b")
    ref_a = make_ref("time", "mix-rep-a")
    ref_b = make_ref("time", "mix-rep-b")
    column_span, row_span = _span()
    assert (
        set_free_grid_rects(
            harness.board,
            (
                (ref_a, GridRect(0, 0, column_span, row_span)),
                (ref_b, GridRect(column_span + 1, 0, column_span, row_span)),
            ),
        )
        == []
    )
    harness.board.author_objects = [_sticky("note", x=1.0, y=1.0)]
    harness.page.set_board(harness.board)
    sink._mixed_nudge(SelectionNudgeIntent(("note",), (ref_a,), 1.0, 0.0))
    assert len(sink.undo) == 1
    assert free_grid_placement_for(harness.board, ref_a).rect.column == 1
    assert _item(harness.board, "note").box.x == 2.0
    card_rect = free_grid_placement_for(harness.board, ref_a).rect
    note_x = _item(harness.board, "note").box.x
    sink._mixed_nudge(SelectionNudgeIntent(("note",), (ref_a,), 1.0, 0.0))
    assert free_grid_placement_for(harness.board, ref_a).rect == card_rect
    assert _item(harness.board, "note").box.x == note_x
    assert len(sink.undo) == 1
    assert any(str(code).split(":", 1)[0] == "grid_collision" for code in sink.warnings)


class _Intents:
    def __init__(self) -> None:
        self.items: list[object] = []

    def add(self, intent) -> None:
        self.items.append(intent)


def _pixel_center(board, item) -> QPoint:
    from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import board_box_to_pixels

    box = item.box
    mapped = board_box_to_pixels(
        (box.x, box.y, box.width, box.height),
        board.metrics(),
        origin_offset=board.workspace_origin_offset(),
    )
    assert mapped is not None
    return QPoint(
        int(round(mapped[0] + mapped[2] / 2.0)),
        int(round(mapped[1] + mapped[3] / 2.0)),
    )


def _show_authors(harness, qtbot, objects):
    from tests.ui.test_ultraview_page import _prepare_free_grid

    free, _cards = _prepare_free_grid(harness, qtbot, "card-0")
    harness.board.author_objects = list(objects)
    harness.page.set_board(harness.board)
    QApplication.processEvents()
    return free


def test_marquee_selects_free_objects_with_the_card_intersection_rule(qtbot):
    from PyQt5.QtCore import QRect

    from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import pixel_rects_intersect
    from tests.ui.test_ultraview_page import _marquee

    harness = _Harness(qtbot)
    objects = [_shape(f"box-{index}", x=16.0 + index * 5.0, y=8.0) for index in range(5)]
    free = _show_authors(harness, qtbot, objects)
    controller = free.author_controller()
    bounds = [controller._item_pixel_rect(item) for item in objects]
    assert all(item is not None for item in bounds)
    samples = (
        ((0, 0, 10, 10), (9, 9, 4, 4)),
        ((0, 0, 10, 10), (10, 0, 4, 4)),
        ((0, 0, 10, 10), (0, 10, 4, 4)),
        ((2, 3, 0, 8), (0, 0, 6, 6)),
    )
    for left, right in samples:
        assert pixel_rects_intersect(left, right) is QRect(*left).intersects(QRect(*right))
    _marquee(
        free,
        QPoint(bounds[0][0] - 8, bounds[0][1] - 8),
        QPoint(bounds[-1][0] + bounds[-1][2] - 4, bounds[-1][1] + bounds[-1][3] - 4),
    )
    assert free.interaction().author_selection_ids() == {item.object_id for item in objects}

    free.interaction().clear_selection()
    partial = bounds[0]
    _marquee(
        free,
        QPoint(partial[0] + partial[2] + 8, partial[1] + 4),
        QPoint(partial[0] + partial[2] - 2, partial[1] + partial[3] - 4),
    )
    assert free.interaction().author_selection_ids() == {objects[0].object_id}

    free.interaction().clear_selection()
    _marquee(
        free,
        QPoint(partial[0] - 20, partial[1] + 4),
        QPoint(partial[0] - 4, partial[1] + partial[3] - 4),
    )
    assert free.interaction().author_selection_ids() == set()

    free.interaction().set_selection((AuthorKey(objects[0].object_id),))
    added = bounds[4]
    _marquee(
        free,
        QPoint(added[0] - 8, added[1] - 8),
        QPoint(added[0] + added[2] - 4, added[1] + added[3] - 4),
        shift=True,
    )
    assert free.interaction().author_selection_ids() == {
        objects[0].object_id,
        objects[4].object_id,
    }


def test_press_on_selected_author_moves_the_group_and_press_outside_replaces_it(qtbot):
    from mf4_analyzer.ui.chart_stack.ultraview.author_geometry import snap_board_point
    from mf4_analyzer.ui.chart_stack.ultraview.author_selection import translate_object
    from tests.ui.test_ultraview_page import _send_mouse_move

    harness = _Harness(qtbot)
    first = _shape("a", x=16.0, y=8.0)
    second = _shape("b", x=24.0, y=8.0)
    third = _shape("c", x=32.0, y=8.0)
    free = _show_authors(harness, qtbot, [first, second, third])
    ref = make_ref("time", "card-0")
    free.interaction().set_selection((CardKey(ref), AuthorKey("a"), AuthorKey("b")))
    intents = _Intents()
    free.author_update_requested.connect(intents.add)
    start = _pixel_center(free, first)
    pitch_x = free.metrics().exact_pitch()[0]
    drag = max(3, int(round(0.20 * pitch_x)))
    QTest.mousePress(free, Qt.LeftButton, Qt.NoModifier, start)
    selected_authors = {
        item.object_id for item in free.interaction().selection() if isinstance(item, AuthorKey)
    }
    assert selected_authors == {"a", "b"}
    assert CardKey(ref) in free.interaction().selection()
    assert free.author_controller().geometry_session["kind"] == "group-move"
    moved = QPoint(start.x() + drag, start.y())
    _send_mouse_move(free, moved)
    session = free.author_controller().geometry_session
    overrides = dict(free.author_paint_layer().model().geometry_overrides)
    raw_dx = overrides["a"][1][0] - first.box.x
    raw_dy = overrides["a"][1][1] - first.box.y
    snapped = snap_board_point((raw_dx, raw_dy))
    assert abs((overrides["b"][1][0] - second.box.x) - raw_dx) < 1e-9
    assert abs((overrides["b"][1][1] - second.box.y) - raw_dy) < 1e-9
    assert snapped == session["snapped_delta"]
    assert abs(raw_dx - snapped[0]) > 0.02 or abs(raw_dy - snapped[1]) > 0.02
    assert "c" not in overrides
    overlay = free.ghost_overlay()._selection_rects
    assert free.ghost_overlay()._handles_rect is None
    member = session["members"][0]
    drop = free.author_controller()._item_pixel_rect(
        translate_object(member, snapped[0], snapped[1])
    )
    live = free.author_controller()._item_pixel_rect(
        translate_object(member, raw_dx, raw_dy)
    )
    assert (overlay[0].x(), overlay[0].y(), overlay[0].width(), overlay[0].height()) == drop
    assert live != drop
    QTest.mouseRelease(free, Qt.LeftButton, Qt.NoModifier, moved)
    assert len(intents.items) == 1
    intent = intents.items[0]
    assert isinstance(intent, AuthorNudgeIntent)
    assert intent.object_ids == ("a", "b")
    assert (intent.dx, intent.dy) == snapped
    assert free.author_controller().geometry_session is None
    assert free.author_paint_layer().model().geometry_overrides == ()

    free.interaction().set_selection((AuthorKey("a"), AuthorKey("b")))
    QTest.mousePress(free, Qt.LeftButton, Qt.NoModifier, _pixel_center(free, third))
    assert free.interaction().author_selection_ids() == {"c"}
    QTest.mouseRelease(free, Qt.LeftButton, Qt.NoModifier, _pixel_center(free, third))

    free.interaction().set_selection((AuthorKey("a"),))
    QTest.mousePress(free, Qt.LeftButton, Qt.ShiftModifier, _pixel_center(free, second))
    assert free.interaction().author_selection_ids() == {"a", "b"}
    assert free.author_controller().geometry_session is None
    QTest.mouseRelease(free, Qt.LeftButton, Qt.ShiftModifier, _pixel_center(free, second))
