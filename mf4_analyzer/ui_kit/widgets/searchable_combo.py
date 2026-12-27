"""Drop-in replacement for QComboBox that supports type-to-filter search.

Usage:
    cb = SearchableComboBox(parent)
    cb.addItems(channel_names)

The completer matches anywhere in the string (substring), case-insensitive.
Ordinary model changes re-bind the completer immediately; a dedicated,
nested candidate-replacement batch defers that settlement to its outer exit.
"""
import functools
import re
from contextlib import contextmanager

from PyQt5.QtCore import QSortFilterProxyModel, QSize, Qt, QVariant
from PyQt5.QtGui import QColor, QFont, QPainter, QPalette
from PyQt5.QtWidgets import QComboBox, QCompleter, QLineEdit, QStyledItemDelegate, QStyle

from ..combo_popup_shell import prepare_combo_popup
from ..themes.active import WORKSPACE_COLORS


_TOKEN_SPLIT_RE = re.compile(r"[\s_\-:./\\|,;()[\]{}]+")

# Paint-path caches: delegate paint runs per visible row per frame, so
# (text, query) highlight work and label splits must not redo tokenization
# and casefold on every call. These are pure functions of their inputs —
# performance only (E9); GC safety is E7/E8's job, not allocation reduction.
_HIGHLIGHT_CACHE_MAX = 512
_SPLIT_CACHE_MAX = 512


def _normalized_tokens(text):
    return [
        token for token in _TOKEN_SPLIT_RE.split(str(text).casefold())
        if token
    ]


def _normalized_text(text):
    return " ".join(_normalized_tokens(text))


def _token_matches(text, token):
    normalized = _normalized_text(text)
    if not token:
        return True
    if token in normalized:
        return True
    pos = 0
    for ch in normalized:
        if ch == token[pos]:
            pos += 1
            if pos == len(token):
                return True
    return False


@functools.lru_cache(maxsize=_HIGHLIGHT_CACHE_MAX)
def _highlight_char_indexes(text, query):
    text = str(text)
    indexes = set()
    # casefold once per call (not per token) — hot paint path.
    lowered = text.casefold()
    for token in _normalized_tokens(query):
        start = lowered.find(token)
        if start >= 0:
            indexes.update(range(start, start + len(token)))
            continue

        best_match = None
        for chunk, chunk_indexes in _search_chunks(text):
            matched = _fuzzy_indexes_in_chunk(chunk, chunk_indexes, token)
            if matched is None:
                continue
            span = matched[-1] - matched[0] if matched else 0
            if best_match is None or span < best_match[0]:
                best_match = (span, matched)
        if best_match is not None:
            indexes.update(best_match[1])
            continue

        matched = _fuzzy_indexes_in_chunk(text, list(range(len(text))), token)
        if matched is not None:
            indexes.update(matched)
    return frozenset(indexes)


def _search_chunks(text):
    chunks = []
    chars = []
    indexes = []

    def flush():
        if chars:
            chunks.append(("".join(chars), list(indexes)))
            chars.clear()
            indexes.clear()

    for i, ch in enumerate(str(text)):
        if not _normalized_text(ch):
            flush()
            continue
        if (
            chars
            and ch.isupper()
            and (chars[-1].islower() or chars[-1].isdigit())
        ):
            flush()
        chars.append(ch)
        indexes.append(i)
    flush()
    return chunks


def _fuzzy_indexes_in_chunk(chunk, chunk_indexes, token):
    pos = 0
    matched = []
    # token is already casefolded by _normalized_tokens; casefold chunk chars
    # once via a parallel lowered view when chunk is long — but chunk is a
    # CamelCase fragment, so per-char casefold stays cheap. Still avoid
    # re-casefolding the *query* token (already folded).
    for local_i, ch in enumerate(chunk):
        if ch.casefold() == token[pos]:
            matched.append(chunk_indexes[local_i])
            pos += 1
            if pos == len(token):
                return matched
    return None


@functools.lru_cache(maxsize=_SPLIT_CACHE_MAX)
def _split_combo_label(text):
    raw = str(text)
    prefix = ""
    rest = raw
    if raw.startswith("[") and "]" in raw:
        end = raw.index("]")
        prefix = raw[: end + 1]
        rest = raw[end + 1:].strip()
    if ":" in rest:
        head, tail = rest.rsplit(":", 1)
        main = tail.strip() or rest
        meta = f"{prefix} {head.strip()}".strip()
    else:
        main = rest or raw
        meta = prefix
    return main, meta


class _FuzzyProxyModel(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._tokens = []

    def setFilterText(self, text):
        self._tokens = _normalized_tokens(text)
        self.invalidateFilter()

    def filterAcceptsRow(self, source_row, source_parent):
        if not self._tokens:
            return True
        idx = self.sourceModel().index(source_row, self.filterKeyColumn(), source_parent)
        text = idx.data(Qt.DisplayRole) or ""
        return all(_token_matches(text, token) for token in self._tokens)


class _FuzzyCompleter(QCompleter):
    def __init__(self, proxy_model, parent=None):
        super().__init__(proxy_model, parent)
        self._proxy_model = proxy_model

    def splitPath(self, path):
        self._proxy_model.setFilterText(path)
        return [""]


class _TwoLineChannelDelegate(QStyledItemDelegate):
    ROW_HEIGHT = 48
    # Class-level color constants — avoid per-row QColor() in paint().
    @property
    def _MAIN_COLOR(self):
        return QColor(WORKSPACE_COLORS["WORKSPACE_SEARCHABLE_COMBO_MAIN_TEXT"])
    @property
    def _META_COLOR(self):
        return QColor(WORKSPACE_COLORS["WORKSPACE_SEARCHABLE_COMBO_META_TEXT"])
    @property
    def _HIGHLIGHT_COLOR(self):
        return QColor(WORKSPACE_COLORS["WORKSPACE_SEARCHABLE_COMBO_MATCH_TEXT"])
    @property
    def _META_SELECTED(self):
        return QColor(WORKSPACE_COLORS["WORKSPACE_SEARCHABLE_COMBO_META_SELECTED_TEXT"])
    @property
    def _HIGHLIGHT_SELECTED(self):
        return QColor(WORKSPACE_COLORS["WORKSPACE_SEARCHABLE_COMBO_MATCH_SELECTED_TEXT"])

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        return QSize(size.width(), max(size.height(), self.ROW_HEIGHT))

    def _query_text(self):
        parent = self.parent()
        if parent is not None and hasattr(parent, "lineEdit"):
            line_edit = parent.lineEdit()
            if line_edit is not None:
                return line_edit.text()
        return ""

    def _main_font(self, base_font):
        # Cache bold variant per point-size family key on the instance so
        # consecutive rows sharing the same option.font reuse one QFont.
        key = (base_font.family(), base_font.pointSize(), True)
        cache = getattr(self, "_font_cache", None)
        if cache is None:
            cache = {}
            self._font_cache = cache
        font = cache.get(key)
        if font is None:
            font = QFont(base_font)
            font.setBold(True)
            cache[key] = font
        return font

    def _meta_font(self, base_font):
        pt = max(8, base_font.pointSize() - 1)
        key = (base_font.family(), pt, False)
        cache = getattr(self, "_font_cache", None)
        if cache is None:
            cache = {}
            self._font_cache = cache
        font = cache.get(key)
        if font is None:
            font = QFont(base_font)
            font.setPointSize(pt)
            cache[key] = font
        return font

    def _draw_highlighted_text(
        self, painter, x, baseline, text, query, normal_color, highlight_color,
    ):
        highlights = _highlight_char_indexes(text, query)
        if not highlights:
            painter.setPen(normal_color)
            painter.drawText(x, baseline, text)
            return

        metrics = painter.fontMetrics()
        cursor = x
        for i, ch in enumerate(text):
            painter.setPen(highlight_color if i in highlights else normal_color)
            painter.drawText(cursor, baseline, ch)
            cursor += metrics.horizontalAdvance(ch)

    def paint(self, painter, option, index):
        opt = option
        text = index.data(Qt.DisplayRole) or ""
        main, meta = _split_combo_label(text)
        style = opt.widget.style() if opt.widget is not None else None
        if style is not None:
            style.drawPrimitive(QStyle.PE_PanelItemViewItem, opt, painter, opt.widget)

        selected = bool(opt.state & QStyle.State_Selected)
        main_color = (
            opt.palette.highlightedText().color() if selected else self._MAIN_COLOR
        )
        meta_color = self._META_SELECTED if selected else self._META_COLOR
        highlight_color = (
            self._HIGHLIGHT_SELECTED if selected else self._HIGHLIGHT_COLOR
        )
        query = self._query_text()
        rect = opt.rect.adjusted(8, 4, -8, -4)

        painter.save()
        painter.setFont(self._main_font(opt.font))
        painter.setPen(main_color)
        main_metrics = painter.fontMetrics()
        main_text = main_metrics.elidedText(main, Qt.ElideMiddle, rect.width())
        self._draw_highlighted_text(
            painter, rect.x(), rect.y() + 16,
            main_text, query, main_color, highlight_color,
        )

        painter.setFont(self._meta_font(opt.font))
        painter.setPen(meta_color)
        meta_metrics = painter.fontMetrics()
        meta_text = meta_metrics.elidedText(meta or text, Qt.ElideMiddle, rect.width())
        self._draw_highlighted_text(
            painter, rect.x(), rect.y() + 35,
            meta_text, query, meta_color, highlight_color,
        )
        painter.restore()


class _ChannelNameEdit(QLineEdit):
    """Elide the idle field at paint time only. Editing always uses the full name."""

    def paintEvent(self, event):
        text = self.text()
        if self.hasFocus() or not text:
            return super().paintEvent(event)
        # The combo owns the surrounding frame. Match QLineEdit's text inset.
        rect = self.contentsRect().marginsRemoved(self.textMargins()).adjusted(2, 0, -2, 0)
        label = self.fontMetrics().elidedText(text, Qt.ElideMiddle, rect.width())
        if label == text:
            return super().paintEvent(event)
        painter = QPainter(self)
        try:
            painter.setPen(self.palette().color(QPalette.Text))
            painter.drawText(rect, self.alignment() | Qt.TextSingleLine, label)
        finally:
            painter.end()


class SearchableComboBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLineEdit(_ChannelNameEdit(self))
        self.lineEdit().setPlaceholderText("输入关键词搜索通道")
        self.setToolTip("可输入关键词搜索通道，也可点击右侧箭头选择。")
        self.setInsertPolicy(QComboBox.NoInsert)
        self.setMaxVisibleItems(10)
        delegate = _TwoLineChannelDelegate(self)
        self.setItemDelegate(delegate)
        self.view().setItemDelegate(delegate)
        self._completer_delegate = _TwoLineChannelDelegate(self)
        self._proxy_model = _FuzzyProxyModel(self)
        completer = _FuzzyCompleter(self._proxy_model, self)
        completer.setFilterMode(Qt.MatchContains)
        completer.setCaseSensitivity(Qt.CaseInsensitive)
        completer.setCompletionMode(QCompleter.PopupCompletion)
        completer.popup().setItemDelegate(self._completer_delegate)
        completer.popup().setUniformItemSizes(False)
        self.setCompleter(completer)
        if self.lineEdit() is not None:
            self.lineEdit().textChanged.connect(self._proxy_model.setFilterText)
        self._candidate_batch_depth = 0
        self._candidate_batch_dirty = False
        self._rebind_completer_model()
        self._sync_popup_geometry()

    def _rebind_completer_model(self):
        # QComboBox keeps its internal item model while add/clear mutates it.
        # Re-setting that exact same source while it is emitting its change
        # signals can leave QSortFilterProxyModel with a stale pending-change
        # record (visible as "inconsistent changes reported by source model"
        # during inspector combo refreshes).  Only a genuine model replacement
        # needs a proxy rebind; ordinary item mutations are propagated by Qt.
        source_model = self.model()
        if self._proxy_model.sourceModel() is not source_model:
            self._proxy_model.setSourceModel(source_model)
        c = self.completer()
        if c is not None and c.model() is not self._proxy_model:
            c.setModel(self._proxy_model)
        if c is not None:
            c.popup().setItemDelegate(self._completer_delegate)
        self._sync_popup_geometry()

    def _sync_popup_geometry(self):
        height = _TwoLineChannelDelegate.ROW_HEIGHT * self.maxVisibleItems() + 8
        prepare_combo_popup(self)
        views = [self.view()]
        c = self.completer()
        if c is not None:
            views.append(c.popup())
        for view in views:
            if view is None:
                continue
            view.setMaximumHeight(height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_popup_geometry()

    def showPopup(self):
        self._sync_popup_geometry()
        prepare_combo_popup(self)
        super().showPopup()

    def _set_item_tooltip(self, index):
        text = self.itemText(index)
        if text:
            self.setItemData(index, text, Qt.ToolTipRole)

    @contextmanager
    def candidate_batch(self):
        """Coalesce completer/popup settlement for candidate replacement.

        Qt item-model signals are deliberately left alone: callers still get
        the normal rows-inserted/removed/reset notifications.  Only the
        expensive proxy/delegate/geometry synchronization is deferred, and
        only until the outermost batch exits.
        """
        self._candidate_batch_depth += 1
        try:
            yield self
        finally:
            self._candidate_batch_depth -= 1
            if self._candidate_batch_depth == 0 and self._candidate_batch_dirty:
                self._candidate_batch_dirty = False
                self._rebind_completer_model()

    def _finish_item_mutation(self):
        if self._candidate_batch_depth:
            self._candidate_batch_dirty = True
        else:
            self._rebind_completer_model()

    @staticmethod
    def _candidate_item_metadata(text, data):
        rendered = str(text)
        # Match the roles Qt actually retains in QComboBox's item model.
        # Passing None to addItem() creates an invalid QVariant, so UserRole
        # is absent from itemData(); an empty tooltip is similarly not stored.
        metadata = {int(Qt.DisplayRole): rendered}
        if rendered:
            metadata[int(Qt.ToolTipRole)] = rendered
        if data is not None and not (
            isinstance(data, QVariant) and not data.isValid()
        ):
            metadata[int(Qt.UserRole)] = data
        return metadata

    def candidate_rows_match(self, candidates):
        """Return whether ``candidates`` exactly describes the live model.

        A candidate's identity, display label, tooltip and every rendered
        role are part of the comparison.  A stale auxiliary role therefore
        forces a real rebuild instead of being silently carried into a new
        View's picker.
        """
        rows = tuple((str(text), data) for text, data in candidates)
        if self.count() != len(rows):
            return False
        model = self.model()
        for row, (text, data) in enumerate(rows):
            index = model.index(row, self.modelColumn())
            if model.itemData(index) != self._candidate_item_metadata(text, data):
                return False
        return True

    def replace_candidate_rows(self, candidates):
        """Replace candidates only when the complete rendered rows differ.

        Ordinary ``addItem``/``clear`` semantics are unchanged.  This narrow
        helper is for refresh owners that have already decided they are
        projecting the complete candidate universe.
        """
        rows = tuple((str(text), data) for text, data in candidates)
        if self.candidate_rows_match(rows):
            return False
        with self.candidate_batch():
            self.clear()
            for text, data in rows:
                self.addItem(text, data)
        return True

    # Methods that mutate the item set: re-bind after each.
    def addItem(self, *args, **kwargs):
        super().addItem(*args, **kwargs)
        self._set_item_tooltip(self.count() - 1)
        self._finish_item_mutation()

    def addItems(self, items):
        super().addItems(items)
        start = self.count() - len(items)
        for i in range(max(0, start), self.count()):
            self._set_item_tooltip(i)
        self._finish_item_mutation()

    def insertItem(self, *args, **kwargs):
        super().insertItem(*args, **kwargs)
        if args:
            try:
                self._set_item_tooltip(int(args[0]))
            except (TypeError, ValueError):
                pass
        self._finish_item_mutation()

    def insertItems(self, *args, **kwargs):
        super().insertItems(*args, **kwargs)
        if len(args) >= 2:
            try:
                start = int(args[0])
                for i in range(start, start + len(args[1])):
                    self._set_item_tooltip(i)
            except (TypeError, ValueError):
                pass
        self._finish_item_mutation()

    def clear(self):
        # Qt's internal QComboBox model clears through a reset-like sequence
        # that its attached completer proxy does not consistently observe on
        # Cocoa.  Detach for that one mutation, then reconnect to the same
        # live model after it has settled.  Without this, every inspector
        # candidate refresh emits "inconsistent changes reported by source
        # model" and can leave the completion popup out of sync.
        if self._proxy_model.sourceModel() is self.model():
            self._proxy_model.setSourceModel(None)
        try:
            super().clear()
        finally:
            # Preserve the detach -> model mutation -> rebind sequence even
            # when Qt reports a model failure.  The failure still propagates.
            self._finish_item_mutation()

    def setCurrentText(self, text):
        """Drop-in compatible: when ``text`` matches an existing item, also
        update ``currentIndex`` (default ``QComboBox.setCurrentText`` only sets
        the line-edit text on editable combos, leaving the index stale)."""
        idx = self.findText(text)
        if idx >= 0:
            self.setCurrentIndex(idx)
        else:
            super().setCurrentText(text)
