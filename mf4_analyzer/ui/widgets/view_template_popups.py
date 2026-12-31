"""Search and compare templates without holding a reference to the session."""
from functools import partial

from PyQt5.QtCore import QEvent, QPoint, QRect, QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QIcon, QPainter, QStandardItem, QStandardItemModel
from PyQt5.QtWidgets import (
    QListView, QStyle, QStyledItemDelegate, QToolButton,
    QApplication, QCheckBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QWidget,
    QPushButton, QSizePolicy, QVBoxLayout,
)

from ...ui_kit.control_style import set_control_role
from ...ui_kit.icons import Icons
from ...ui_kit.themed_icon import themed_icon
from ...ui_kit.themes.active import SURFACE_COLORS
from .view_template_thumb import TemplateLegend, TemplateThumb, comparison_colors, paint_preview
from ...ui_kit.dialog_geometry import SCREEN_MARGIN, move_in_screen
from ...ui_kit.popup_shell import apply_popup_shell
from ...ui_kit.popup_trigger import bind_popup_trigger
from ...ui_kit.widgets import SearchField
from ...ui_kit.widgets.searchable_combo import SearchableComboBox
from .. import view_template as model
from ..hints import VIEW_TEMPLATE_AUTO_HINT, VIEW_TEMPLATE_EMPTY_HINT
from .elided_label import ElidedLabel


class ReplacementCombo(SearchableComboBox):
    """Offer exact candidate names only. Typing or navigating never commits."""

    chosen = pyqtSignal(str)

    def __init__(self, template, missing, files, fids, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.setProperty("popupMinWidth", 320)
        rows = model.alias_candidates(template, missing, files, fids)
        with self.candidate_batch():
            for name, unit in rows:
                suffix = f" [{unit}]" if unit else ""
                if missing.unit != unit:
                    suffix = f"  ·  {missing.unit or '无单位'} → {unit or '无单位'}"
                self.addItem(name + suffix, name)
        self.setCurrentIndex(-1)
        self.lineEdit().setPlaceholderText("搜索并选择替代通道" if rows else "无可用替代通道")
        self.setEnabled(bool(rows))
        self.activated.connect(self._chosen)

    def _chosen(self, index):
        if index >= 0 and self.currentText() == self.itemText(index):
            self.chosen.emit(self.itemData(index))


class _Popup(QFrame):
    # The rail sits at the bottom of the window. Manager editors open downwards.
    below = False

    def __init__(self, parent):
        super().__init__(parent, Qt.Popup)
        apply_popup_shell(self)
        self.setAttribute(Qt.WA_DeleteOnClose)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        surface = QFrame(self)
        surface.setObjectName("viewTemplatePopup")
        outer.addWidget(surface)
        self.body = QVBoxLayout(surface)
        self.body.setContentsMargins(12, 12, 12, 12)
        self.body.setSpacing(8)

    def _button(self, label, signal):
        button = QPushButton(label, self)
        button.clicked.connect(partial(self._dispatch, signal))
        return button

    def _dispatch(self, signal, checked=False):
        self.close()
        signal.emit()

    def popup(self, anchor):
        if hasattr(anchor, "isDown"):
            bind_popup_trigger(self, anchor)
        point = anchor.mapToGlobal(anchor.rect().topLeft())
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        margin = SCREEN_MARGIN
        area = screen.availableGeometry().adjusted(margin, margin, -margin, -margin)
        self.ensurePolished()
        width = min(self.panel_width, area.width())
        height = min(self._height(width), area.height())
        self.setFixedSize(width, height)
        x = max(area.left(), min(point.x(), area.right() + 1 - width))
        above, under = point.y() - height - 4, point.y() + anchor.height() + 4
        lowest = area.bottom() + 1 - height
        if self.below:
            y = under if under <= lowest or above < area.top() else above
        else:
            y = above if above >= area.top() else under
        y = min(y, lowest)
        pos = QPoint(x, max(area.top(), y))
        move_in_screen(self, pos)
        self.show()
        move_in_screen(self, pos)
        self._focus.setFocus(Qt.PopupFocusReason)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)


class _TemplateDelegate(QStyledItemDelegate):
    def __init__(self, rows, previews):
        super().__init__(rows)
        self._previews = previews
        self._loaded = {}

    def sizeHint(self, option, index):
        return QSize(0, max(70, option.fontMetrics.height() * 3 + 14))

    def updateEditorGeometry(self, editor, option, index):
        # Keep the checkbox hit area on the title line. The rest applies the row.
        size = editor.sizeHint()
        center = option.rect.center().y() - option.fontMetrics.height()
        editor.setGeometry(option.rect.right() - size.width() - 7,
                           center - size.height() // 2, size.width(), size.height())

    def paint(self, painter, option, index):
        template = index.data(Qt.UserRole)
        rect = option.rect.adjusted(1, 1, -1, -1)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.Antialiasing)
        colors = SURFACE_COLORS
        if template is None:
            painter.setPen(QColor(colors["SURFACE_CAPTION_TEXT"]))
            painter.drawText(rect.adjusted(8, 0, -8, 0), Qt.AlignCenter | Qt.TextWordWrap, index.data())
            painter.restore()
            return
        current, badge, channels, summary = index.data(Qt.UserRole + 1)
        if current or option.state & (QStyle.State_Selected | QStyle.State_MouseOver):
            painter.setPen(QColor(colors["SURFACE_ACTIVE_EDGE"]) if current else Qt.NoPen)
            painter.setBrush(QColor(colors["SURFACE_SELECTED_BG" if current else "SURFACE_HOVER_TINT"]))
            painter.drawRoundedRect(rect, 8, 8)
        if not index.flags() & Qt.ItemIsEnabled:
            painter.setOpacity(.56)
        if self._previews and template.id not in self._loaded:
            self._loaded[template.id] = self._previews(template.id)
        thumb = QRect(rect.x() + 7, rect.center().y() - 26, 92, 54)
        paint_preview(painter, thumb, template, self._loaded.get(template.id))
        font = QFont(option.font)
        font.setBold(True)
        painter.setFont(font)
        height = option.fontMetrics.height()
        line = QRect(thumb.right() + 12, rect.y() + (rect.height() - 3 * height) // 2,
                     rect.width() - 118, height)
        first = QRect(line)
        first.adjust(0, 0, -self.parent().indexWidget(index).sizeHint().width() - 8, 0)
        if badge:
            painter.setPen(QColor(colors["SURFACE_WARNING_TEXT"]))
            painter.drawText(first, Qt.AlignRight | Qt.AlignVCenter, badge)
            first.adjust(0, 0, -painter.fontMetrics().horizontalAdvance(badge) - 8, 0)
        painter.setPen(QColor(colors["SURFACE_BODY_TEXT"]))
        painter.drawText(first, Qt.AlignVCenter, painter.fontMetrics().elidedText(
            template.name, Qt.ElideRight, first.width()))
        font.setBold(False)
        font.setPixelSize(12)
        painter.setFont(font)
        fm = painter.fontMetrics()
        painter.setPen(QColor(colors["SURFACE_CAPTION_TEXT"]))
        if fm.horizontalAdvance(channels) > line.width():
            suffix = f" 共 {len(template.channels)} 个"
            channels = fm.elidedText(channels, Qt.ElideRight, line.width() - fm.horizontalAdvance(suffix)) + suffix
        painter.drawText(line.translated(0, height), Qt.AlignVCenter, channels)
        painter.drawText(line.translated(0, height * 2), Qt.AlignVCenter,
                         fm.elidedText(summary, Qt.ElideRight, line.width()))
        painter.restore()


def _menu_icon(source, size):
    glyph = source.pixmap(size)
    icon = QIcon(glyph)
    with QPainter(glyph) as painter:
        painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
        painter.fillRect(glyph.rect(), QColor(SURFACE_COLORS["SURFACE_DISABLED_TEXT"]))
    icon.addPixmap(glyph, QIcon.Disabled)
    return icon


class ViewTemplateMenu(_Popup):
    apply_requested = pyqtSignal(str)
    auto_requested = pyqtSignal(object)
    multi_requested = pyqtSignal()
    manage_requested = pyqtSignal()
    panel_width = 320

    def __init__(self, templates, default_id, state, files, parent=None, *, previews=None):
        super().__init__(parent)
        self.body.setContentsMargins(6, 6, 6, 6)
        self.rows = QListView(self)
        self.rows.setObjectName("viewTemplateRows")
        self.rows.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.rows.setMouseTracking(True)
        self.rows.setFrameShape(QFrame.NoFrame)
        self.rows.setUniformItemSizes(True)
        self.rows.setEditTriggers(QListView.NoEditTriggers)
        self.rows.setModel(QStandardItemModel(self.rows))
        self.rows.setItemDelegate(_TemplateDelegate(self.rows, previews))
        self.search = SearchField("搜索 View 模板", self)
        self.search.setVisible(len(templates) > 5)
        self._focus = self.search if len(templates) > 5 else self.rows
        self._composing = False
        self.search.installEventFilter(self)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(self._apply)
        self.body.addWidget(self.search)
        self.body.addWidget(self.rows, 1)
        self.rows.clicked.connect(self._apply)
        self.rows.installEventFilter(self)
        self._templates = []
        self._default_id = default_id
        current = (state.template_link or {}).get("id")
        has_files = any(fid in files for fid in state.attached_file_ids)
        for template in templates:
            projection = None
            if has_files and template.id == current:
                # Same scope as the status beside this menu.
                projection = model.view_projection(template, state, files)
            elif has_files:
                projection = model.project_template(template, state.attached_file_ids, files)
            enabled = bool(projection and projection.matched)
            badge = ""
            summary = model.settings_summary(template)
            if not enabled:
                summary = "没有匹配通道" if has_files else "先打开文件"
            elif projection.missing:
                badge = f"缺 {len(projection.missing)} 个"
            names = "、".join(row.name for row in template.channels)
            self._templates.append((template, enabled, (template.id == current, badge, names, summary)))
        self._filter("")
        divider = QFrame(self)
        divider.setObjectName("viewTemplateSeparator")
        divider.setFixedHeight(1)
        self.body.addWidget(divider)
        actions = QHBoxLayout()
        actions.setSpacing(2)
        self.body.addLayout(actions)
        self.multi_button = self._action(actions, "套用到多个文件…", Icons.batch(), self.multi_requested)
        self.multi_button.setEnabled(bool(files and templates))
        self._action(actions, "管理模板…", Icons.edit_channels(), self.manage_requested)

    def _action(self, layout, text, icon, signal):
        if layout.count():
            divider = QFrame(self)
            divider.setObjectName("viewTemplateSeparator")
            divider.setFixedSize(1, 32)
            layout.addWidget(divider)
        button = QToolButton(self)
        button.setObjectName("viewTemplateAction")
        button.setText(text)
        button.setIconSize(QSize(20, 20))
        button.setIcon(themed_icon(partial(_menu_icon, icon, button.iconSize())))
        button.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
        button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        button.clicked.connect(partial(self._dispatch, signal))
        layout.addWidget(button, 1)
        return button

    def _height(self, width):
        count = min(6, self.rows.model().rowCount())
        return self.sizeHint().height() - self.rows.sizeHint().height() + count * self.rows.sizeHintForRow(0)

    def _filter(self, text):
        items = self.rows.model()
        items.clear()
        for template, enabled, data in self._templates:
            if text.strip().casefold() not in template.name.casefold():
                continue
            _, badge, names, summary = data
            auto = QCheckBox("自动", self.rows.viewport())
            auto.setChecked(template.id == self._default_id)
            auto.setAccessibleName(f"自动套用{template.name}")
            auto.setToolTip(VIEW_TEMPLATE_AUTO_HINT)
            auto.clicked.connect(partial(self._set_auto, template.id))
            status = "自动 " if auto.isChecked() else ""
            item = QStandardItem(f"{template.name} {status}{badge}\n{names}\n{summary}")
            item.setToolTip(item.text())
            item.setEnabled(enabled)
            item.setData(template, Qt.UserRole)
            item.setData(data, Qt.UserRole + 1)
            items.appendRow(item)
            self.rows.setIndexWidget(item.index(), auto)
        if not items.rowCount():
            empty = QStandardItem("没有匹配的模板" if self._templates else VIEW_TEMPLATE_EMPTY_HINT)
            empty.setEnabled(False)
            items.appendRow(empty)
        self._navigate(-1, 1)

    def _set_auto(self, template_id, checked):
        self.close()
        self.auto_requested.emit(template_id if checked else None)

    def _navigate(self, index, step):
        items = self.rows.model()
        for row in range(index + step, items.rowCount() if step > 0 else -1, step):
            if items.item(row).isEnabled():
                self.rows.setCurrentIndex(items.index(row, 0))
                break

    def _apply(self, index=None):
        if self._composing or not self.isVisible():
            return
        index = index if index is not None else self.rows.currentIndex()
        if index.isValid() and index.flags() & Qt.ItemIsEnabled:
            template = index.data(Qt.UserRole)
            self.close()
            self.apply_requested.emit(template.id)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.InputMethod:
            self._composing = bool(event.preeditString())
        if event.type() == QEvent.KeyPress:
            key = event.key()
            if self._composing:
                return key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape)
            if key == Qt.Key_Escape:
                self.close()
                return True
            if key in (Qt.Key_Up, Qt.Key_Down):
                self._navigate(self.rows.currentIndex().row(), 1 if key == Qt.Key_Down else -1)
                return True
            if obj is self.rows and key in (Qt.Key_Return, Qt.Key_Enter):
                self._apply()
                return True
        return super().eventFilter(obj, event)


class MissingRow(QFrame):
    """A replacement belongs to one physical file and one missing field."""

    def __init__(self, template, missing, files, fids, filename, parent):
        super().__init__(parent)
        self.setObjectName("viewTemplateMissing")
        line = QHBoxLayout(self)
        line.setContentsMargins(9, 6, 9, 6)
        labels = QVBoxLayout()
        labels.setSpacing(2)
        name = ("横坐标 · " if missing.is_x else "") + missing.name
        if missing.unit:
            name += f" [{missing.unit}]"
        labels.addWidget(ElidedLabel(name, self, tooltip=name))
        source = ElidedLabel(f"{filename} 里没有", self, tooltip=filename)
        source.setObjectName("viewTemplateSource")
        labels.addWidget(source)
        line.addLayout(labels, 1)
        self.combo = ReplacementCombo(template, missing, files, fids, self)
        self.combo.setAccessibleName(f"{filename} · 替代 {name}")
        self.combo.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.combo.setFixedWidth(190)
        line.addWidget(self.combo)


def _field(text, parent, *, role="", strike=False, tooltip=""):
    label = ElidedLabel(text, parent, tooltip=tooltip or text)
    if role:
        label.setObjectName(role)
    if strike:
        font = label.font()
        font.setStrikeOut(True)
        label.setFont(font)
    return label


class _ValueChange(QWidget):
    """Move the new value to a second line when both won't fit together."""

    def __init__(self, old, new, parent):
        super().__init__(parent)
        policy = QSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.before = _field(old, self, role="viewTemplateOld", strike=True)
        self.after = _field(new, self, role="viewTemplateNew")
        self.arrow = QLabel("→", self)
        self.before.setVisible(bool(old))
        self.arrow.setVisible(bool(old))

    def _place(self, width, *, move=False):
        # Measure full text, since ElidedLabel's current text may have been
        # shortened while the scroll viewport was still being laid out.
        old, new = self.before, self.after
        height = max(old.fontMetrics().height(), new.fontMetrics().height())
        y = x = 0
        if old.full_text():
            first = min(width, old.fontMetrics().horizontalAdvance(old.full_text()) + 2)
            arrow = self.arrow.sizeHint().width()
            x = first + 4
            if x + arrow + 4 + new.fontMetrics().horizontalAdvance(new.full_text()) + 2 > width:
                x, y = 0, height + 4
            if move:
                old.setGeometry(0, 0, first, height)
                self.arrow.setGeometry(x, y, arrow, height)
            x += arrow + 4
        if move:
            new.setGeometry(x, y, max(0, width - x), height)
        return y + height

    def heightForWidth(self, width):  # noqa: N802
        return self._place(width)

    def sizeHint(self):  # noqa: N802
        return QSize(0, self.heightForWidth(self.width()))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self._place(self.width(), move=True)


def _difference(layout, diff, parent):
    line = QHBoxLayout()
    title = QLabel(diff.label, parent)
    title.setObjectName("viewTemplateField")
    title.setFixedWidth(max(56, title.fontMetrics().horizontalAdvance("纵轴范围")))
    line.addWidget(title, 0, Qt.AlignTop)
    values = QVBoxLayout()
    values.setSpacing(4)
    line.addLayout(values, 1)
    if diff.removed or diff.added:
        for sign, names in (("−", diff.removed), ("+", diff.added)):
            if not names:
                continue
            for i, name in enumerate(names[:3]):
                suffix = f" 等 {len(names)} 个" if i == 2 and len(names) > 3 else ""
                field = _field(f"{sign} {name}{suffix}", parent, tooltip="、".join(names),
                               role="viewTemplateRemoved" if sign == "−" else "viewTemplateAdded")
                values.addWidget(field)
    elif diff.label == "通道" or (diff.label == "排布" and "共轴" in diff.summary):
        field = _field(diff.summary, parent, tooltip=f"{diff.summary}\n{diff.expected} → {diff.actual}")
        values.addWidget(field)
    elif diff.changes:
        changes = diff.changes[:3] if diff.field == "y" else diff.changes
        for name, before, after in changes:
            if diff.field == "y":
                values.addWidget(_field(name, parent))
                values.addWidget(_ValueChange(before, after, parent))
            else:
                item = QHBoxLayout()
                if name != diff.label:
                    item.addWidget(QLabel(name, parent))
                item.addWidget(_ValueChange(before, after, parent), 1)
                values.addLayout(item)
        if len(changes) < len(diff.changes):
            values.addWidget(_field(f"等 {len(diff.changes)} 个", parent, tooltip=diff.summary))
    else:
        values.addWidget(_ValueChange(diff.expected, diff.actual, parent))
    layout.addLayout(line)


class ViewTemplateStatusPopup(_Popup):
    panel_width = 424
    restore_requested = pyqtSignal()
    save_requested = pyqtSignal()
    update_requested = pyqtSignal()
    replace_requested = pyqtSignal(object, str)

    def __init__(self, template, status, state, files, parent=None, *,
                 preview=None, current=None, now=None, colors=None):
        super().__init__(parent)
        self.body.setContentsMargins(10, 12, 10, 12)
        self.body.addWidget(_field(template.name, self, role="viewTemplateHeading"))
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body.addWidget(self.scroll, 1)
        content = QWidget()
        self.scroll.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        missing = [row.name for row in status.missing if not row.is_x]
        names, colors, actual_names = comparison_colors(
            template, None if status.missing else current, colors, preview,
        )
        plots = QHBoxLayout()
        plots.setSpacing(8)
        layout.addLayout(plots)
        for is_current, draft, data in ((False, template, preview), (True, current, now)):
            column = QVBoxLayout()
            if not status.missing:
                column.addWidget(QLabel("现在" if is_current else "模板", content))
            thumb = TemplateThumb(content, current=is_current)
            thumb.setFixedHeight(150 if status.missing else 128)
            thumb.set_preview(draft, data, colors, missing=missing)
            column.addWidget(thumb)
            plots.addLayout(column, 1)
            if status.missing:
                break
        legend = TemplateLegend(content)
        legend.set_channels(names, colors, missing=missing, actual_names=actual_names)
        layout.addWidget(legend)
        self.replacements = []
        if any(row.is_x for row in status.missing):
            has_x = model.view_projection(template, state, files).x
            note = ("" if has_x else "横坐标没有换。") + "替代横坐标会影响整个 View"
            layout.addWidget(QLabel(note, content))
        groups = model.physical_groups(state.attached_file_ids, files)
        for item in sorted(status.missing, key=lambda row: not row.is_x):
            fid = groups[item.group][0]
            row = MissingRow(template, item, files, state.attached_file_ids,
                             getattr(files[fid], "filename", fid), content)
            row.combo.chosen.connect(partial(self._replace, item))
            self.replacements.append(row.combo)
            layout.addWidget(row)
        for diff in status.differences:
            _difference(layout, diff, content)
        layout.addStretch()
        actions = QHBoxLayout()
        save = self._button("另存…", self.save_requested)
        save.setEnabled(bool(state.checked))
        actions.addWidget(save)
        actions.addStretch()
        self.update_template = self._button("更新模板", self.update_requested)
        self.update_template.setEnabled(bool(status.differences))
        actions.addWidget(self.update_template)
        self.restore = self._button("恢复成模板", self.restore_requested)
        set_control_role(self.restore, "primary", size="base")
        self.restore.setEnabled(bool(status.differences))
        actions.addWidget(self.restore)
        self.body.addLayout(actions)
        self._focus = self.replacements[0] if self.replacements else self.restore

    def _height(self, width):
        layout = self.scroll.widget().layout()
        margins = self.body.parentWidget().contentsMargins() + self.body.contentsMargins()
        available = width - margins.left() - margins.right()
        preferred = layout.heightForWidth(available) if layout.hasHeightForWidth() else layout.sizeHint().height()
        if len(self.replacements) > 4:
            preferred -= sum(combo.parentWidget().sizeHint().height() + layout.spacing()
                             for combo in self.replacements[4:])
        return self.sizeHint().height() - self.scroll.sizeHint().height() + min(540, preferred + 4)

    def _replace(self, row, name):
        self.close()
        self.replace_requested.emit(row, name)
