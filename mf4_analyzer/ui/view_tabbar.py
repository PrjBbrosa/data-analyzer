"""Excel-style time-domain View tab bar.

The widget renders the ViewManager state and emits user intent only. It does
not mutate the manager directly, leaving capture/apply and manager operations to
the integration layer.
"""
from __future__ import annotations

from PyQt5 import sip
from PyQt5.QtCore import (
    QDateTime,
    QEvent,
    QPointF,
    QRect,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt5.QtGui import (
    QColor,
    QFontMetrics,
    QGuiApplication,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionTab,
    QTabBar,
    QToolTip,
    QWidget,
)

from . import hints
from ..ui_kit.icons import Icons, icon_device_pixel_ratio
from ..ui_kit.menus import apply_rounded_menu_chrome
from ..ui_kit.motion import MotionPolicy, POLICY_OFF, ValueDriver, duration_ms, resolve_policy
from .view_state import DEFAULT_VIEW_COLOR, MAX_VIEWS
from .data_color import display_data_color
from .widgets.view_overflow_popup import ViewOverflowPopup, ViewOverflowRow
from ..ui_kit.themes.active import SURFACE_COLORS, WORKSPACE_COLORS
from ..ui_kit.page_accent import page_ink, set_page_accent
from ..ui_kit.theme_paint import theme_qcolor

BATCH_RECOMPUTE_TEXT = "批量重算 View…"
_KEEP_ONE_VIEW_TIP = "至少保留一个 View"
def _close_ink():
    return QColor(WORKSPACE_COLORS["WORKSPACE_VIEW_TAB_CLOSE_INK"])

def _close_soft():
    return QColor(WORKSPACE_COLORS["WORKSPACE_VIEW_TAB_CLOSE_HOVER_BG"])

def _close_border():
    return QColor(WORKSPACE_COLORS["WORKSPACE_VIEW_TAB_CLOSE_EDGE"])

def _close_pressed():
    return QColor(WORKSPACE_COLORS["WORKSPACE_VIEW_TAB_CLOSE_PRESSED_BG"])

_CLOSE_VISUAL_SIZE = 18
_CLOSE_HIT_SIZE = 20
_MARKER_HEIGHT = 2
_MARKER_INSET = 3


# Shared bottom-rail band (TimeDomain dock + analysis compare row). The
# 26px tab strip is vertically centered inside this; the left navigator's
# 28px config controls plus a 2px host inset match the same 30px band.
RAIL_HEIGHT = 30
_VIEW_ACTION_SIZE = QSize(28, 28)

# Quiet section identity for the shared ViewTabBar. Keys match ChartStack /
# AnalysisSectionPage mode ids; display lives here so callers never assemble
# labels or invent colors. View tab_color stays a View identity cue only.
_SECTION_ANCHORS = {
    "time": ("时域", Icons.mode_time),
    "fft": ("频谱", Icons.mode_fft),
    "fft_time": ("时频", Icons.mode_fft_time),
    "frf": ("频响", Icons.mode_frf),
    "order": ("阶次", Icons.mode_order),
}


def tab_icon_slot_rect(tabbar: QTabBar, index: int) -> QRect:
    """Return the stable icon-cell anchor for ``index``.

    PyQt5 does not wrap ``SE_TabBarTabIcon``. The slot is the ``iconSize``
    band reserved immediately left of ``SE_TabBarTabText`` (falling back to
    ``PM_TabBarTabHSpace``). It is an anchor only: the close visual and its hit
    target are both derived from :func:`tab_close_hit_rect` so platform icon
    painting can never drift away from pointer routing.
    """
    if index < 0 or index >= tabbar.count():
        return QRect()
    opt = QStyleOptionTab()
    tabbar.initStyleOption(opt, index)
    tab_rect = tabbar.tabRect(index)
    if not tab_rect.isValid():
        return QRect()
    icon_size = QSize(opt.iconSize) if opt.iconSize.isValid() else QSize(tabbar.iconSize())
    if icon_size.width() <= 0 or icon_size.height() <= 0:
        icon_size = QSize(
            tabbar.style().pixelMetric(QStyle.PM_TabBarIconSize, opt, tabbar),
            tabbar.style().pixelMetric(QStyle.PM_TabBarIconSize, opt, tabbar),
        )
    style = tabbar.style()
    text_rect = style.subElementRect(QStyle.SE_TabBarTabText, opt, tabbar)
    if text_rect.isValid() and text_rect.left() >= tab_rect.left() + icon_size.width():
        x = text_rect.left() - icon_size.width()
    else:
        hspace = style.pixelMetric(QStyle.PM_TabBarTabHSpace, opt, tabbar)
        x = tab_rect.left() + max(0, hspace // 2)
    y = tab_rect.center().y() - icon_size.height() // 2
    return QRect(x, y, icon_size.width(), icon_size.height()).intersected(tab_rect)


def _centered_square(center, side: int) -> QRect:
    rect = QRect(0, 0, int(side), int(side))
    rect.moveCenter(center)
    return rect


def _centered_rect(center, width: int, height: int) -> QRect:
    rect = QRect(0, 0, int(width), int(height))
    rect.moveCenter(center)
    return rect


def tab_close_hit_rect(tabbar: QTabBar, index: int) -> QRect:
    """Return the single 20×20 pointer target used by every close event."""
    anchor = tab_icon_slot_rect(tabbar, index)
    if not anchor.isValid():
        return QRect()
    return _centered_square(anchor.center(), _CLOSE_HIT_SIZE).intersected(
        tabbar.tabRect(index)
    )


def tab_close_visual_rect(tabbar: QTabBar, index: int) -> QRect:
    """Return the 18×18 rounded-square paint rect centered in the hit target."""
    hit = tab_close_hit_rect(tabbar, index)
    if not hit.isValid():
        return QRect()
    return _centered_square(hit.center(), _CLOSE_VISUAL_SIZE)


def tab_swatch_visual_rect(tabbar: QTabBar, index: int) -> QRect:
    """Return the normal 10×6 swatch rect using the close target's center."""
    hit = tab_close_hit_rect(tabbar, index)
    if not hit.isValid():
        return QRect()
    return _centered_rect(hit.center(), 10, 6)


def tab_marker_rect(tab_rect: QRect) -> QRectF:
    """Return the 2px in-tab bottom marker, or empty when the tab has no room."""
    if not tab_rect.isValid() or tab_rect.width() <= 2 * _MARKER_INSET:
        return QRectF()
    rect = QRectF(
        tab_rect.left() + _MARKER_INSET,
        tab_rect.bottom() - _MARKER_HEIGHT + 1,
        tab_rect.width() - 2 * _MARKER_INSET,
        _MARKER_HEIGHT,
    )
    return rect.intersected(QRectF(tab_rect))


class _ViewTabs(QTabBar):
    """Own close intent without turning an inactive-View switch into delete."""

    close_slot_clicked = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_Hover, True)
        self._hover_index = -1
        self._pointer_slot_view_id = None
        self._pointer_slot_locked = False
        self._armed_view_id = None
        self._last_close_msecs = 0

    def tabSizeHint(self, index: int) -> QSize:
        # Qt 5 paints ::tab:selected in bold but sizes the text in the bar font.
        hint = super().tabSizeHint(index)
        text = self.tabText(index)
        bold = self.font()
        bold.setBold(True)
        extra = QFontMetrics(bold).horizontalAdvance(text) - self.fontMetrics().horizontalAdvance(text)
        hint.setWidth(hint.width() + max(0, extra))
        return hint

    def minimumSizeHint(self) -> QSize:
        """Let the owner compact/retire tabs instead of widening the window.

        With native scroll buttons disabled, Qt otherwise reports the sum of
        every tab as its minimum width.  That blocks a narrow host before
        :class:`ViewTabBar` can apply its measured compact/overflow policy.
        """
        hint = super().minimumSizeHint()
        return QSize(0, hint.height())

    def clear_interaction_state(self) -> None:
        old_hover = self._hover_index
        self._hover_index = -1
        self._pointer_slot_view_id = None
        self._pointer_slot_locked = False
        self._armed_view_id = None
        if old_hover >= 0:
            self._update_close_region(old_hover)

    def lock_pointer_slot(self) -> None:
        """Fail closed across a tab rebuild without fabricating a re-entry."""
        old_hover = self._hover_index
        self._hover_index = -1
        self._pointer_slot_locked = self._pointer_slot_view_id is not None
        self._armed_view_id = None
        if old_hover >= 0:
            self._update_close_region(old_hover)

    def hover_index(self) -> int:
        return self._hover_index

    def armed_view_id(self):
        return self._armed_view_id

    def current_index_changed(self, _index: int) -> None:
        """Fail closed until the pointer leaves and re-enters the swatch slot."""
        old_hover = self._hover_index
        self._hover_index = -1
        self._armed_view_id = None
        if old_hover >= 0:
            self._update_close_region(old_hover)

    def event(self, event):
        etype = event.type()
        if etype in (QEvent.HoverMove, QEvent.HoverEnter):
            self._update_hover(event.pos())
        elif etype == QEvent.HoverLeave:
            self._update_hover(None)
        elif etype == QEvent.ToolTip:
            if self._handle_close_tooltip(event):
                return True
        elif etype == QEvent.MouseButtonDblClick:
            if self._consume_close_double_click(event):
                return True
        return super().event(event)

    def leaveEvent(self, event):
        self._update_hover(None)
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.clear_interaction_state()
        super().hideEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Adding a View changes the strip width on a later layout pass even
        # when the outer rail does not resize. Discard pre-layout coordinates.
        bar = self._bar()
        if bar is not None:
            bar._relocate_marker(interpolate=False)

    def paintEvent(self, event):
        super().paintEvent(event)
        bar = self._bar()
        if bar is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        marker = bar._marker_display_rect()
        if marker.isValid() and event.rect().intersects(marker.toAlignedRect()):
            painter.fillRect(marker, bar._marker_color())
        for idx in range(min(self.count(), len(bar._manager.views))):
            if not self.isTabVisible(idx):
                continue
            tab_rect = self.tabRect(idx)
            if not tab_rect.isValid() or not event.rect().intersects(tab_rect):
                continue
            if self._close_slot_actionable(idx):
                rect = tab_close_visual_rect(self, idx)
                pressed = self._armed_view_id == bar._view_id_at(idx)
                _paint_tab_close_button(painter, QRectF(rect), pressed=pressed)
                continue
            _paint_tab_swatch(
                painter,
                QRectF(tab_swatch_visual_rect(self, idx)),
                self.tabData(idx),
                bar._partner_color_for(idx),
            )
        painter.end()

    def mousePressEvent(self, event):
        idx, in_slot = self._hit_close_slot(event.pos())
        if in_slot and self._is_recent_close():
            event.accept()
            return
        if event.button() == Qt.LeftButton:
            if in_slot:
                bar = self._bar()
                if self._close_slot_actionable(idx):
                    view_id = bar._view_id_at(idx)
                    if view_id:
                        self._armed_view_id = view_id
                        self._hover_index = idx
                        self._update_close_region(idx)
                    event.accept()
                    return
                if bar is not None:
                    # The first press on an inactive View remains an ordinary
                    # tab switch. Retain the pointer's slot identity so the
                    # currentChanged repaint cannot create a destructive
                    # target underneath the still-pressed pointer.
                    self._pointer_slot_view_id = bar._view_id_at(idx)
                    old_hover = self._hover_index
                    self._hover_index = -1
                    if old_hover >= 0:
                        self._update_close_region(old_hover)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        self._update_hover(event.pos())
        if self._armed_view_id is not None:
            idx, in_slot = self._hit_close_slot(event.pos())
            bar = self._bar()
            if not in_slot or (
                bar is not None and bar._view_id_at(idx) != self._armed_view_id
            ):
                armed_idx = self._index_for_view_id(self._armed_view_id)
                self._armed_view_id = None
                self._update_close_region(armed_idx)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self._armed_view_id is not None:
            idx, in_slot = self._hit_close_slot(event.pos())
            view_id = self._armed_view_id
            self._armed_view_id = None
            bar = self._bar()
            self._update_close_region(idx)
            if (
                in_slot
                and bar is not None
                and bar._view_id_at(idx) == view_id
                and self._close_slot_actionable(idx)
            ):
                self._last_close_msecs = QDateTime.currentMSecsSinceEpoch()
                self.close_slot_clicked.emit(idx)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def _consume_close_double_click(self, event) -> bool:
        idx, in_slot = self._hit_close_slot(event.pos())
        if not in_slot:
            return False
        if self._is_recent_close():
            return True
        bar = self._bar()
        if (
            self._close_slot_actionable(idx)
            and event.button() == Qt.LeftButton
        ):
            view_id = bar._view_id_at(idx)
            if view_id:
                self._last_close_msecs = QDateTime.currentMSecsSinceEpoch()
                self.close_slot_clicked.emit(idx)
        return True

    def _bar(self):
        parent = self.parentWidget()
        return parent if isinstance(parent, ViewTabBar) else None

    def _hit_close_slot(self, pos) -> tuple[int, bool]:
        idx = self.tabAt(pos)
        if idx < 0:
            return -1, False
        slot = tab_close_hit_rect(self, idx)
        return idx, slot.contains(pos)

    def _close_slot_actionable(self, idx: int) -> bool:
        bar = self._bar()
        if bar is None or not bar._views_closable():
            return False
        return (
            idx >= 0
            and idx == self.currentIndex()
            and idx == self._hover_index
            and self._pointer_slot_view_id == bar._view_id_at(idx)
        )

    def _index_for_view_id(self, view_id) -> int:
        if not view_id:
            return -1
        bar = self._bar()
        if bar is None:
            return -1
        for idx in range(self.count()):
            if bar._view_id_at(idx) == view_id:
                return idx
        return -1

    def _update_close_region(self, idx: int) -> None:
        if idx < 0 or idx >= self.count():
            return
        self.update(tab_close_hit_rect(self, idx).adjusted(-1, -1, 1, 1))

    def _update_hover(self, pos) -> None:
        bar = self._bar()
        if self._pointer_slot_locked:
            current_idx = self.currentIndex()
            current_rect = self.tabRect(current_idx)
            if (
                pos is not None
                and current_idx >= 0
                and current_rect.isValid()
                and current_rect.contains(pos)
            ):
                return
            # Moving within the close target (even by one pixel) is not a
            # re-entry. Only leaving the widget or the current tab unlocks a
            # slot retained through refresh().
            self._pointer_slot_locked = False
            self._pointer_slot_view_id = None
        slot_index = -1
        slot_view_id = None
        if pos is not None and bar is not None:
            idx, in_slot = self._hit_close_slot(pos)
            if in_slot:
                slot_index = idx
                slot_view_id = bar._view_id_at(idx)
        entered_slot = bool(
            slot_view_id and slot_view_id != self._pointer_slot_view_id
        )
        if not slot_view_id:
            new_index = -1
        elif entered_slot:
            new_index = (
                slot_index
                if slot_index == self.currentIndex() and bar._views_closable()
                else -1
            )
        else:
            new_index = self._hover_index
            if (
                new_index != slot_index
                or slot_index != self.currentIndex()
                or not bar._views_closable()
            ):
                new_index = -1
        self._pointer_slot_view_id = slot_view_id
        if new_index == self._hover_index:
            return
        old = self._hover_index
        self._hover_index = new_index
        if old >= 0:
            self._update_close_region(old)
        if new_index >= 0:
            self._update_close_region(new_index)

    def _handle_close_tooltip(self, event) -> bool:
        idx, in_slot = self._hit_close_slot(event.pos())
        if not in_slot:
            return False
        bar = self._bar()
        if bar is None:
            return False
        if bar._views_closable() and not self._close_slot_actionable(idx):
            return False
        name = bar._view_name(idx)
        text = (
            f"关闭 View「{name}」"
            if bar._views_closable()
            else _KEEP_ONE_VIEW_TIP
        )
        QToolTip.showText(event.globalPos(), text, self, tab_close_hit_rect(self, idx))
        return True

    def _is_recent_close(self) -> bool:
        if not self._last_close_msecs:
            return False
        interval = QApplication.doubleClickInterval()
        return (
            QDateTime.currentMSecsSinceEpoch() - self._last_close_msecs
        ) <= interval


class ViewTabBar(QWidget):
    switch_requested = pyqtSignal(int)
    new_requested = pyqtSignal()
    delete_requested = pyqtSignal(int)
    overflow_delete_requested = pyqtSignal(int)
    close_others_requested = pyqtSignal(str)
    close_all_requested = pyqtSignal()
    rename_requested = pyqtSignal(int, str)
    duplicate_requested = pyqtSignal(int)
    batch_recompute_requested = pyqtSignal(str)
    color_requested = pyqtSignal(int)
    reorder_requested = pyqtSignal(int, int)
    split_requested = pyqtSignal(int)
    clear_split_requested = pyqtSignal(int)
    add_to_ultraview_requested = pyqtSignal(str, str)
    # Cross-view compare is a different action from the in-view pane split.
    # Args: host view id, peer view id, host pane, peer pane.
    cross_view_compare_requested = pyqtSignal(str, str, int, int)
    # Args: the view id the menu was opened on, and that view's pane.
    end_view_comparison_requested = pyqtSignal(str, int)

    def __init__(
        self,
        manager,
        parent=None,
        *,
        section=None,
        split_action_labels=None,
        split_action_mode='view_pair',
        active_split_provider=None,
        comparison_open_provider=None,
        comparison_partner_provider=None,
        focused_pane_provider=None,
    ):
        super().__init__(parent)
        self.setObjectName("viewTabBar")
        self.setFocusPolicy(Qt.StrongFocus)
        self._manager = manager
        self._section_key = None
        self._section_anchor = None
        self._split_action_labels = {
            'split': "与此 View 并排",
            'replace': "与此 View 并排（替换当前合并）",
            'clear': "取消合并",
        }
        if split_action_labels:
            self._split_action_labels.update(split_action_labels)
        self._split_action_mode = str(split_action_mode)
        self._active_split_provider = active_split_provider
        self._comparison_open_provider = comparison_open_provider
        self._comparison_partner_provider = comparison_partner_provider
        self._focused_pane_provider = focused_pane_provider
        self._suppress = False
        self._rename_editor = None
        self._rename_index = -1
        self._secondary_focused = False
        self._suppress_switch_after_reorder = False
        # True only while a drag-reorder's tabMoved is being handled, so the
        # views_changed → refresh() it triggers skips the destructive rebuild
        # (which crashes mid-drag). See _on_tab_moved / refresh.
        self._reordering = False
        # Fit state, recomputed by _sync_tabbar_width from MEASURED widths.
        # _density_compact: labels are the ordinal only, full name in tooltip.
        # _overflow_indices: View indices whose tabs are retired into overflow;
        # the permanent management entry still lists every View. Tabs continue
        # to exist and are only setTabVisible(False) — see _retire_tail_tabs.
        self._density_compact = False
        self._last_fit = None
        self._overflow_indices: list[int] = []
        # Set by _on_tab_moved, consumed on the drag's mouse release: a drag
        # scrambles the compact ordinals and refresh() is banned mid-drag.
        self._pending_reorder_resync = False
        # One QSettings write per session for each View discovery hint.
        self._compact_tabs_discovered = False
        self._quick_close_discovered = False
        self._overflow_popup = None
        self._overflow_popup_closed_msecs = 0
        self._tab_spacer_icon = _tab_spacer_icon()
        self._motion_policy = POLICY_OFF
        self._focus_window_connected = False
        self._user_marker_view_id = None
        self._marker_rect = QRectF()
        self._marker_view_id = ""
        self._marker_layout_key = None
        self._marker_driver = ValueDriver(self, on_value=self._on_marker_value)
        self.setFixedHeight(RAIL_HEIGHT)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        layout = QHBoxLayout(self)
        right_margin = 4 if self._split_action_mode == 'active_pane' else 8
        # 2px top/bottom centers the 26px tab strip in the 30px rail.
        layout.setContentsMargins(8, 2, right_margin, 2)
        layout.setSpacing(2)

        if section is not None:
            self._section_anchor = self._make_section_anchor(section)
            layout.addWidget(self._section_anchor, 0, Qt.AlignVCenter)

        self._tabs = _ViewTabs(self)
        self._tabs.setObjectName("viewTabs")
        self._tabs.setMovable(True)
        self._tabs.setExpanding(False)
        # Compact labels and the managed ``»N`` popup are this bar's only
        # overflow policy.  Native QTabBar arrows form a second, anonymous
        # route; on Cocoa they can render as two blank tab-like shells.
        self._tabs.setUsesScrollButtons(False)
        self._tabs.setDrawBase(False)
        self._tabs.setShape(QTabBar.RoundedSouth)
        self._tabs.setFixedHeight(26)
        self._tabs.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self._tabs.setContextMenuPolicy(Qt.CustomContextMenu)
        # Seeded so the QSS density rule has an explicit state from the start
        # (_set_density flips it); the roomy box lives in the unqualified
        # ::tab rule, so "roomy" simply matches nothing extra.
        self._tabs.setProperty("density", "roomy")
        self._tabs.currentChanged.connect(self._tabs.current_index_changed)
        self._tabs.currentChanged.connect(self._on_current_changed)
        self._tabs.tabBarDoubleClicked.connect(self._on_double_clicked)
        self._tabs.tabMoved.connect(self._on_tab_moved)
        self._tabs.customContextMenuRequested.connect(self._on_context_menu)
        self._tabs.close_slot_clicked.connect(self._on_close_slot_clicked)
        # Watched for the mouse release that ends a drag-reorder; see eventFilter.
        self._tabs.installEventFilter(self)
        layout.addWidget(self._tabs, 0, Qt.AlignVCenter)

        if self._section_anchor is not None:
            # Same typeface metrics as View tabs so "时域"/"频谱" share the
            # Latin "View N" optical line (QLabel defaults can differ).
            label = self._section_anchor.findChild(QLabel, "viewSectionAnchorLabel")
            if label is not None:
                label.setFont(self._tabs.font())

        # Permanent View-management entry.  Keep the historical private name
        # and objectName as compatibility seams for QSS and host tests.  It
        # deliberately shares the compact fixed geometry of the neighbouring
        # + button; the supported »N labels fit without changing that reserve.
        self._overflow = QPushButton("⋯", self)
        self._overflow.setObjectName("viewTabOverflow")
        self._overflow.setCursor(Qt.PointingHandCursor)
        self._overflow.setAccessibleName("管理全部 View")
        self._overflow.setVisible(True)
        overflow_font = self._overflow.font()
        overflow_font.setPixelSize(11)
        self._overflow.setFont(overflow_font)
        self._overflow.clicked.connect(self._on_overflow_clicked)
        self._overflow.installEventFilter(self)
        self._overflow.setFixedSize(_VIEW_ACTION_SIZE)

        self._plus = QPushButton("+", self)
        self._plus.setObjectName("viewTabPlus")
        self._plus.setToolTip("新建 View")
        self._plus.setFixedSize(_VIEW_ACTION_SIZE)
        if self._section_key is not None:
            set_page_accent(self._plus, self._section_key, "link")
        self._plus.clicked.connect(self._on_plus_clicked)
        layout.addWidget(self._plus, 0, Qt.AlignVCenter)
        layout.addWidget(self._overflow, 0, Qt.AlignVCenter)
        layout.addStretch(1)

        self._split_chip = QLabel(self)
        self._split_chip.setObjectName("viewSplitChip")
        self._split_clear = QPushButton("✕ 取消合并", self)
        self._split_clear.setObjectName("viewSplitClear")
        self._split_clear.setProperty("variant", "softDanger")
        self._split_clear.setToolTip("解除当前合并，两个 View 各自独立")
        self._split_clear.setCursor(Qt.PointingHandCursor)
        self._split_clear.clicked.connect(self._on_split_clear_clicked)
        layout.addWidget(self._split_chip, 0)
        layout.addWidget(self._split_clear, 0)

        manager.views_changed.connect(self.refresh)
        manager.active_changed.connect(self._sync_active)
        manager.split_changed.connect(self._on_manager_split_changed)
        self.refresh()
        self._connect_focus_window_deactivate()

    def _paint_section_icon(self) -> None:
        # A label pixmap is a snapshot, so a theme change repaints it here.
        self._section_icon_host.setPixmap(self._section_icon_factory().pixmap(12, 12))

    def refresh_theme(self) -> None:
        if getattr(self, "_section_icon_host", None) is not None:
            self._paint_section_icon()

    def _make_section_anchor(self, section: str) -> QWidget:
        key = str(section)
        try:
            label_text, icon_factory = _SECTION_ANCHORS[key]
        except KeyError as exc:
            known = ", ".join(sorted(_SECTION_ANCHORS))
            raise ValueError(
                f"unknown ViewTabBar section {section!r}; expected one of: {known}"
            ) from exc
        self._section_key = key

        # Height matches QTabBar (26). Content margins carve the same ~20px
        # band the View tabs use (QSS ::tab height 20 + top-biased margin), so
        # the icon/label midline lands on the View text midline — not the
        # geometric center of the full 30px outer rail.
        anchor = QWidget(self)
        anchor.setObjectName("viewSectionAnchor")
        anchor.setFocusPolicy(Qt.NoFocus)
        anchor.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        anchor.setAttribute(Qt.WA_StyledBackground, True)
        anchor.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        anchor.setFixedHeight(26)
        anchor.setAccessibleName(f"当前区域：{label_text}")

        row = QHBoxLayout(anchor)
        # Top 4 / bottom 2: content mid ≈ bar y+14, matching polished tabRect.
        # Right 10 is the gap before the first View tab.
        row.setContentsMargins(2, 4, 10, 2)
        row.setSpacing(6)

        icon_host = QLabel(anchor)
        icon_host.setObjectName("viewSectionAnchorIcon")
        icon_host.setFocusPolicy(Qt.NoFocus)
        icon_host.setFixedSize(18, 18)
        icon_host.setAlignment(Qt.AlignCenter)
        self._section_icon_host = icon_host
        self._section_icon_factory = icon_factory
        self._paint_section_icon()
        row.addWidget(icon_host, 0, Qt.AlignVCenter)

        label = QLabel(label_text, anchor)
        label.setObjectName("viewSectionAnchorLabel")
        label.setFocusPolicy(Qt.NoFocus)
        # Same box as the icon badge so CJK cap-height shares its midline;
        # QSS padding-top nudges the glyph down (descent space is empty).
        label.setFixedHeight(18)
        label.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        row.addWidget(label, 0, Qt.AlignVCenter)

        # Dedicated 1px rule — more reliable than border-right on a transparent
        # host (TimeDomain previously ate borders via WA_TranslucentBackground).
        rule = QFrame(anchor)
        rule.setObjectName("viewSectionAnchorRule")
        rule.setFocusPolicy(Qt.NoFocus)
        rule.setFixedSize(1, 14)
        rule.setAttribute(Qt.WA_StyledBackground, True)
        rule.setAutoFillBackground(True)
        row.addWidget(rule, 0, Qt.AlignVCenter)
        return anchor

    def _on_manager_split_changed(self, _idx) -> None:
        self.refresh_comparison_presentation()

    def refresh_comparison_presentation(self) -> None:
        """Project the owner's current comparison without rebuilding tabs.

        Analysis relationships live outside ViewManager. Their owner calls
        this when a pair opens, closes, or is restored; the provider resolves
        stable View identities to current indices at paint time.
        """
        # Merge created/cancelled: update the status chip AND re-tint tab dots
        # (host gains a half partner-color swatch; cancel restores solid).
        self._update_split_chip()
        self._refresh_tab_swatches()
        # The cancel-merge button just appeared/vanished, which moves the tab
        # strip's measured budget by its whole width.
        self._sync_tabbar_width()
        self._sync_overflow_popup()
        self._relocate_marker(interpolate=False)

    def _partner_color_for(self, idx: int):
        """Return the partner View's tab color when ``idx`` is a merge host,
        else None. Only hosts get a split dot; source Views stay solid."""
        partner_for = self._comparison_partner_provider
        if partner_for is None:
            partner_for = getattr(self._manager, "partner_for", None)
        if not callable(partner_for):
            return None
        partner = partner_for(idx)
        if partner is None or partner == idx:
            return None
        if not 0 <= partner < len(self._manager.views):
            return None
        return self._manager.get(partner).tab_color

    def _refresh_tab_swatches(self) -> None:
        if self._reordering:
            return
        count = min(self._tabs.count(), len(self._manager.views))
        for idx in range(count):
            self._refresh_tab_icon(idx)

    def _refresh_tab_icon(self, idx: int) -> None:
        if idx < 0 or idx >= self._tabs.count() or idx >= len(self._manager.views):
            return
        self._tabs.setTabIcon(idx, self._icon_for_tab(idx))
        self._tabs.update(self._tabs.tabRect(idx))

    def _icon_for_tab(self, idx: int) -> QIcon:
        del idx
        return self._tab_spacer_icon

    def _views_closable(self) -> bool:
        return len(self._manager.views) > 1

    def _view_id_at(self, idx: int) -> str:
        if 0 <= idx < len(self._manager.views):
            return str(self._manager.views[idx].view_id)
        return ""

    def _index_for_view_id(self, view_id: str) -> int:
        target = str(view_id or "")
        if not target:
            return -1
        for idx, view in enumerate(self._manager.views):
            if str(view.view_id) == target:
                return idx
        return -1

    def count(self) -> int:
        return self._tabs.count()

    def tabBar(self) -> QTabBar:
        return self._tabs

    def motion_policy(self) -> MotionPolicy:
        return self._motion_policy

    def set_motion_policy(self, policy: MotionPolicy | None) -> None:
        self._motion_policy = resolve_policy(policy)
        self._relocate_marker(interpolate=False)

    def _marker_color(self) -> QColor:
        if self._section_key is None:
            return QColor(SURFACE_COLORS["VIEW_TAB_SELECTED_LINE"])
        return QColor(page_ink(self._section_key))

    def _arm_user_marker_target(self, view_id: str) -> None:
        ident = str(view_id or "")
        self._user_marker_view_id = ident or None

    def _clear_user_marker_target(self) -> None:
        self._user_marker_view_id = None

    def _consume_user_marker_target(self, confirmed_view_id: str) -> bool:
        target = self._user_marker_view_id
        self._user_marker_view_id = None
        confirmed = str(confirmed_view_id or "")
        return bool(target) and bool(confirmed) and target == confirmed

    def _emit_user_switch(self, view_id: str, idx: int) -> None:
        self._arm_user_marker_target(view_id)
        try:
            self.switch_requested.emit(idx)
        finally:
            self._clear_user_marker_target()

    def _confirmed_active_view_id(self) -> str:
        return self._view_id_at(int(self._manager.active))

    def _tab_layout_key(self):
        tabs = self._tabs
        visible = []
        for idx in range(min(tabs.count(), len(self._manager.views))):
            visible.append((self._view_id_at(idx), bool(tabs.isTabVisible(idx))))
        return (
            tuple(visible),
            bool(self._density_compact),
            tuple(self._overflow_indices),
            tabs.font().toString(),
            round(float(self.devicePixelRatioF()), 3),
            int(self.width()),
            int(self.height()),
        )

    def _marker_rect_for_view_id(self, view_id: str) -> QRectF:
        idx = self._index_for_view_id(view_id)
        if idx < 0 or not self._tabs.isTabVisible(idx):
            return QRectF()
        return tab_marker_rect(self._tabs.tabRect(idx))

    def _marker_display_rect(self) -> QRectF:
        rect = QRectF(self._marker_rect)
        if not rect.isValid() or rect.width() <= 0 or rect.height() <= 0:
            return QRectF()
        # QSS can give the selected tab 27px in a 26px strip. Keep both
        # pixels of the line visible without changing the hit rectangle.
        if rect.bottom() > self._tabs.height():
            rect.moveBottom(self._tabs.height())
        return rect.intersected(QRectF(self._tabs.rect()))

    def _on_marker_value(self, value) -> None:
        rect = QRectF() if value is None else QRectF(value)
        old = self._marker_rect.toAlignedRect()
        self._marker_rect = rect
        region = old.united(rect.toAlignedRect()).adjusted(-2, -2, 2, 2)
        self._tabs.update(region)

    def _relocate_marker(self, *, interpolate: bool) -> None:
        view_id = self._confirmed_active_view_id()
        layout_key = self._tab_layout_key()
        previous_id = self._marker_view_id
        previous_key = self._marker_layout_key
        current = self._marker_driver.current()
        current_rect = QRectF(current) if current is not None else QRectF()
        self._marker_view_id = view_id
        self._marker_layout_key = layout_key
        target = self._marker_rect_for_view_id(view_id)
        if (
            interpolate
            and self._motion_policy.interpolates()
            and previous_key == layout_key
            and previous_id
            and previous_id != view_id
            and current_rect.isValid()
            and target.isValid()
        ):
            self._marker_driver.go(
                target,
                duration_ms=duration_ms("view_marker", self._motion_policy),
            )
            return
        self._marker_driver.snap(target)

    def split_action_labels(self) -> dict:
        return dict(self._split_action_labels)

    def split_action_mode(self) -> str:
        return self._split_action_mode

    def refresh_split_controls(self) -> None:
        self._update_split_chip()
        self._sync_tabbar_width()
        self._relocate_marker(interpolate=False)

    def refresh_fit(self) -> None:
        """Public entry for hosts that changed sibling width (UltraView Dock)."""
        self._sync_tabbar_width()
        if (self._tab_layout_key() == self._marker_layout_key
                and self._confirmed_active_view_id() == self._marker_view_id):
            # Deferred host fitting also runs after an ordinary tab click.
            # If geometry did not change, keep the confirmed-switch animation.
            return
        self._relocate_marker(interpolate=False)

    def minimum_active_tab_width(self) -> int:
        """Measured rail reserve that keeps the active tab fully hittable."""
        budget = self._tabs_budget(include_overflow=True)
        if budget is None or self._tabs.count() == 0:
            return self.minimumSizeHint().width()
        active_hint = self._tabs.tabSizeHint(self._manager.active).width()
        return self.width() - budget + active_hint

    def refresh(self) -> None:
        if self._reordering:
            # A live drag-reorder is on the stack. Qt has ALREADY moved the
            # dragged tab — with its icon/text/tabData — to its new slot, and
            # ViewManager.reorder updated the views list to match, so the bar
            # is already correct. Rebuilding it here (removeTab/addTab +
            # setFixedWidth) from inside the QTabBar's own tabMoved emission is
            # a use-after-free on the tab still held by the live drag → hard
            # crash (闪退). Skip the rebuild; nothing visible needs it.
            return
        self._tabs.lock_pointer_slot()
        self._suppress = True
        try:
            while self._tabs.count():
                self._tabs.removeTab(0)
            for view_idx, view in enumerate(self._manager.views):
                icon = self._icon_for_tab(view_idx)
                idx = self._tabs.addTab(icon, view.name)
                self._tabs.setTabData(idx, view.tab_color)
            self._set_current_index(self._manager.active)
        finally:
            self._suppress = False
        self._update_plus_state()
        # Before the fit, not after: _update_split_chip decides whether the
        # cancel-merge button is on the row, and _sync_tabbar_width reserves its
        # measured width out of the tab budget.
        self._update_split_chip()
        self._sync_tabbar_width()
        self._sync_overflow_popup()
        self._relocate_marker(interpolate=False)

    def _fit_key(self, budget):
        # A marker key alone misses renames and the actual post-fit labels.
        # Record only values, never Qt wrappers. A rebuilt strip must fit
        # again even when the View IDs and available width did not change.
        tabs = self._tabs
        return (
            budget, tabs.currentIndex(), self._tab_layout_key(),
            tuple(view.name for view in self._manager.views),
            tuple((tabs.tabText(i), tabs.tabToolTip(i)) for i in range(tabs.count())),
            tabs.minimumWidth(), tabs.maximumWidth(),
            self._overflow.text(), self._overflow.toolTip(), self._overflow.isHidden(),
        )

    def _sync_tabbar_width(self) -> None:
        """Fit the tab strip to the row, degrading only when MEASURED too wide.

        Three passes, each decided by comparing a real ``sizeHint()`` against a
        real budget — there is deliberately no px threshold in this file. A
        literal budget is how a degrade branch becomes a false green (see
        docs/lessons-learned/pyqt-ui/
        2026-07-10-facts-degrade-budget-from-measured-not-literal-px.md); the
        spec's own 58px/49px models are both wrong on this machine, where a
        roomy tab really measures 91px.

          1. roomy   — every tab visible, full names.
          2. compact — dot + ordinal, full name moves to the tooltip.
          3. overflow — tail tabs retired into the » menu.
        """
        if self._reordering or self._pending_reorder_resync:
            # Same use-after-free as refresh(): re-styling / re-laying out the
            # strip from inside a live tabMoved drag touches the tab the drag
            # still holds. Nothing visible needs it mid-drag.
            return
        if self._tabs.count() <= 0:
            self._last_fit = None
            self._set_overflow(())
            self._clamp_tabs_width(0)
            return
        self._tabs.ensurePolished()

        budget = self._tabs_budget(include_overflow=False)
        # LayoutRequest can itself be caused by the fit. Re-expanding a
        # compact or overflowed strip here would keep that loop alive even
        # with equal-value guards on every individual setter.
        if self._last_fit == self._fit_key(budget):
            return
        self._fit_strip(budget)
        self._last_fit = self._fit_key(budget)

    def _fit_strip(self, budget: int | None) -> None:
        # Pass 1 — roomy.
        self._show_all_tabs()
        self._set_density(compact=False)
        natural = self._natural_tabs_width()
        if budget is None or natural <= budget:
            self._set_overflow(())
            self._clamp_tabs_width(natural)
            return

        # Pass 2 — compact.
        self._set_density(compact=True)
        natural = self._natural_tabs_width()
        if natural <= budget:
            self._set_overflow(())
            self._clamp_tabs_width(natural)
            return

        # Pass 3 — compact still overflows: retire the tail into the permanent
        # management entry.  The entry was already reserved in passes 1/2, so
        # this pass uses the identical measured budget.
        budget = self._tabs_budget(include_overflow=True)
        hidden = self._retire_tail_tabs(budget)
        self._set_overflow(hidden)
        self._clamp_tabs_width(min(self._natural_tabs_width(), max(1, budget)))

    def _natural_tabs_width(self) -> int:
        # sizeHint() sums the per-tab style hints of the VISIBLE tabs (incl. the
        # QSS min-width/padding) and is independent of the current width clamp.
        # tabRect() must NOT be used here: once the bar is width-clamped,
        # tabRect reports the *compressed* layout, so re-measuring would lock
        # the squeeze in. (The bug: an early, pre-style measurement pinned 263px
        # while the styled tabs need 294px → "View 1" clipped to "1" with
        # scroll arrows.)
        return max(1, self._tabs.sizeHint().width())

    def _clamp_tabs_width(self, width: int) -> None:
        # setMaximumWidth, NOT setFixedWidth. The strip's Maximum size policy
        # makes the layout hand it min(sizeHint, maximumWidth), so pinning the
        # natural width as the *maximum* still hugs _plus against the last tab.
        # A narrow row is handled by compact labels and tail retirement above,
        # not by QTabBar's native scroll controls.
        # setMinimumWidth(0) undoes any earlier fixed width.
        width = max(0, int(width))
        if self._tabs.minimumWidth() != 0:
            self._tabs.setMinimumWidth(0)
        if self._tabs.maximumWidth() != width:
            self._tabs.setMaximumWidth(width)

    def _tabs_budget(self, *, include_overflow: bool) -> int | None:
        """Width the tab strip may occupy, measured off the live row.

        ``include_overflow`` remains as a compatibility keyword for existing
        probes; the management entry is now permanent and therefore reserved
        in every pass.

        Everything right of the strip (management, +, and split action) is
        fixed and must never compress, so the budget is this bar's own width
        minus those siblings' real hints plus the layout's margins/spacing.
        Returns None while the bar has no realised geometry — measuring an
        unshown widget yields a phantom width and would compact a strip that
        has plenty of room.
        """
        if not self.isVisible():
            return None
        layout = self.layout()
        if layout is None:
            return None
        margins = layout.contentsMargins()
        avail = self.width() - margins.left() - margins.right()
        if avail <= 0:
            return None
        spacing = max(0, layout.spacing())
        del include_overflow
        siblings = [self._overflow, self._plus]
        # Quiet section anchor is a fixed left sibling: same reserve formula as
        # + / » / split actions. It never compresses; tabs yield first.
        if self._section_anchor is not None and not self._section_anchor.isHidden():
            siblings.append(self._section_anchor)
        if not self._split_chip.isHidden():
            siblings.append(self._split_chip)
        if not self._split_clear.isHidden():
            siblings.append(self._split_clear)
        reserved = 0
        for widget in siblings:
            hint = max(
                widget.sizeHint().width(), widget.minimumSizeHint().width()
            )
            reserved += hint + spacing
        return avail - reserved

    def _measure_management_entry_reserve(self) -> int:
        """Compatibility probe for the fixed management-action reserve."""
        return _VIEW_ACTION_SIZE.width()

    def _show_all_tabs(self) -> None:
        for idx in range(self._tabs.count()):
            if not self._tabs.isTabVisible(idx):
                self._tabs.setTabVisible(idx, True)

    def _set_density(self, *, compact: bool) -> None:
        changed = bool(compact) != self._density_compact
        self._density_compact = bool(compact)
        if changed:
            self._tabs.setProperty("density", "compact" if compact else "roomy")
            style = self._tabs.style()
            style.unpolish(self._tabs)
            style.polish(self._tabs)
            # unpolish/polish updates tabSizeHint() but leaves QTabBar's CACHED
            # layout — and therefore sizeHint() — stale. Measured on Qt 5.15.2:
            # tabSizeHint went 91→77 while sizeHint stayed at the roomy 1110, so
            # the fit decision above would read the OLD width and never degrade.
            # StyleChange is what runs QTabBarPrivate::refresh(). It is safe
            # here: changeEvent only re-derives usesScrollButtons/elideMode when
            # they were not set by the user, and __init__ sets the former.
            QApplication.sendEvent(self._tabs, QEvent(QEvent.StyleChange))
        self._apply_tab_labels()

    def _apply_tab_labels(self) -> None:
        count = min(self._tabs.count(), len(self._manager.views))
        for idx in range(count):
            # The full name MUST come from the manager, never read back off the
            # widget: in compact mode the tab only ever holds the ordinal, so
            # tabText() would put "7" in the tooltip instead of the View name
            # (same trap as QLabel.text() returning the elided string — see
            # 2026-06-15-eliding-label-stable-anchor-and-text-returns-elided).
            name = self._manager.views[idx].name
            label, tip = (str(idx + 1), name) if self._density_compact else (name, "")
            if self._tabs.tabText(idx) != label:
                self._tabs.setTabText(idx, label)
            if self._tabs.tabToolTip(idx) != tip:
                self._tabs.setTabToolTip(idx, tip)

    def _retire_tail_tabs(self, budget: int) -> list[int]:
        """Hide tail tabs until the strip fits ``budget``; return their indices.

        setTabVisible, NEVER removeTab: six places in this class treat "QTabBar
        tab i" and "manager.views[i]" as one index (_on_current_changed,
        _on_tab_moved, _refresh_tab_swatches, _set_current_index,
        _begin_inline_rename, _on_context_menu). removeTab would renumber all of
        them silently — wrong View switched, wrong View renamed. setTabVisible
        keeps count(), tabData and every index intact.
        """
        current = self._tabs.currentIndex()
        hidden: list[int] = []
        for idx in range(self._tabs.count() - 1, -1, -1):
            if self._natural_tabs_width() <= budget:
                break
            if idx == current:
                # Hiding the CURRENT tab makes Qt move the selection to a
                # neighbour and emit currentChanged (measured on Qt 5.15.2),
                # which here means resizing the window would silently switch the
                # user's active View. The active tab always stays on the strip.
                continue
            self._tabs.setTabVisible(idx, False)
            hidden.append(idx)
        hidden.sort()
        return hidden

    def _set_overflow(self, hidden) -> None:
        self._overflow_indices = list(hidden)
        count = len(self._overflow_indices)
        total = len(self._manager.views)
        label = f"»{count}" if count else "⋯"
        tip = f"管理全部 {total} 个 View"
        if count:
            tip += f"；另有 {count} 个未显示"
        if self._overflow.text() != label:
            self._overflow.setText(label)
        if self._overflow.toolTip() != tip:
            self._overflow.setToolTip(tip)
        if self._overflow.isHidden():
            self._overflow.setVisible(True)

    def overflow_indices(self) -> list[int]:
        """View indices currently retired into the » menu (test/diagnostic)."""
        return list(self._overflow_indices)

    def is_compact(self) -> bool:
        """True when tabs are rendered as dot + ordinal (test/diagnostic)."""
        return self._density_compact

    def _mark_compact_tabs_discovered(self) -> None:
        """Retire the ``view.compact_tabs`` footer hint ("窄窗口 View 标签只剩
        编号，悬停可看全名"): the user has just been shown a full View name by
        the very affordance the hint points at.

        ``mark_discovered`` takes the HINT ID, not the ``retire_on`` descriptor
        (which is documentation only — ``hints.discovery_hint`` retires on
        ``hint.id not in state.discovered``). It also syncs QSettings to disk on
        every call while the tooltip path fires on every hover, so the session
        flag keeps that to one write. Default QSettings: the same discovered set
        the chart-card footer reads (same pattern as ``widgets/__init__.py``'s
        ``coaxis.merge``).
        """
        if self._compact_tabs_discovered:
            return
        self._compact_tabs_discovered = True
        hints.mark_discovered(QSettings(), "view.compact_tabs")

    def _mark_quick_close_discovered(self) -> None:
        if self._quick_close_discovered:
            return
        self._quick_close_discovered = True
        hints.mark_discovered(QSettings(), "view.quick_close")

    def _on_close_slot_clicked(self, idx: int) -> None:
        self.delete_requested.emit(idx)
        self._mark_quick_close_discovered()

    def _on_overflow_clicked(self) -> None:
        if self._overflow_popup is not None and self._overflow_popup.isVisible():
            self._close_overflow_popup()
            return
        if (
            QDateTime.currentMSecsSinceEpoch() - self._overflow_popup_closed_msecs
            < 250
        ):
            return
        if self._density_compact:
            self._mark_compact_tabs_discovered()
        popup = ViewOverflowPopup(self)
        popup.switch_requested.connect(self._on_overflow_switch)
        popup.close_requested.connect(self._on_overflow_row_close)
        popup.close_others_requested.connect(self._on_overflow_close_others)
        popup.close_all_requested.connect(self._on_overflow_close_all)
        popup.closed.connect(self._on_overflow_popup_closed)
        self._overflow_popup = popup
        self._set_overflow_expanded(True)
        popup.populate(self._overflow_rows())
        popup.show_at(self._overflow)

    def _overflow_rows(self) -> list[ViewOverflowRow]:
        current_id = self._view_id_at(self._tabs.currentIndex())
        closable = self._views_closable()
        rows = []
        for idx, view in enumerate(self._manager.views):
            partner = self._partner_color_for(idx)
            rows.append(
                ViewOverflowRow(
                    view_id=str(view.view_id),
                    name=view.name,
                    ordinal=idx + 1,
                    color=view.tab_color,
                    partner_color=partner,
                    current=str(view.view_id) == current_id,
                    closable=closable,
                )
            )
        return rows

    def _set_overflow_expanded(self, expanded: bool) -> None:
        self._overflow.setProperty("expanded", "true" if expanded else "false")
        style = self._overflow.style()
        style.unpolish(self._overflow)
        style.polish(self._overflow)
        self._overflow.update()

    def _close_overflow_popup(self) -> None:
        popup = self._overflow_popup
        if popup is None:
            self._set_overflow_expanded(False)
            return
        self._overflow_popup = None
        popup.hide()
        self._set_overflow_expanded(False)

    def _on_overflow_popup_closed(self) -> None:
        popup = self.sender()
        if popup is self._overflow_popup:
            self._overflow_popup = None
        if isinstance(popup, ViewOverflowPopup):
            popup.deleteLater()
        self._overflow_popup_closed_msecs = QDateTime.currentMSecsSinceEpoch()
        self._set_overflow_expanded(False)
        self._overflow.setFocus(Qt.PopupFocusReason)

    def _on_overflow_switch(self, view_id: str) -> None:
        self._close_overflow_popup()
        idx = self._index_for_view_id(view_id)
        if idx < 0 or idx == self._tabs.currentIndex():
            return
        self._emit_user_switch(str(view_id), idx)

    def _on_overflow_row_close(self, view_id: str) -> None:
        idx = self._index_for_view_id(view_id)
        if idx < 0 or not self._views_closable():
            return
        self.overflow_delete_requested.emit(idx)

    def _sync_overflow_popup(self) -> None:
        popup = self._overflow_popup
        if popup is None or not popup.isVisible():
            return
        popup.populate(self._overflow_rows())

    def _on_overflow_close_others(self, keep_view_id: str) -> None:
        self._close_overflow_popup()
        if not self._views_closable() or self._index_for_view_id(keep_view_id) < 0:
            return
        self.close_others_requested.emit(keep_view_id)

    def _on_overflow_close_all(self) -> None:
        self._close_overflow_popup()
        if not self._views_closable():
            return
        self.close_all_requested.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self._connect_focus_window_deactivate()
        # Re-measure once shown/polished so the initial pre-style width (taken
        # during __init__'s refresh, where the row has no geometry yet) is
        # corrected against the real styled widths.
        self._sync_tabbar_width()
        self._relocate_marker(interpolate=False)

    def hideEvent(self, event):
        # Hiding mid-drag can swallow the release. Let showEvent re-fit
        # the moved tabs without rebuilding them on the drag stack.
        self._pending_reorder_resync = False
        self._close_overflow_popup()
        self._clear_chrome_for_deactivation()
        super().hideEvent(event)

    def event(self, event):  # noqa: N802
        if event.type() == QEvent.WindowDeactivate:
            self._clear_chrome_for_deactivation()
        handled = super().event(event)
        # A late font/style update can change the child's natural widths
        # without resizing its host (especially on the time-domain dock).
        if (event.type() == QEvent.LayoutRequest and self.isVisible()
                and self._last_fit is None):
            self.refresh_fit()
        return handled

    def changeEvent(self, event):
        super().changeEvent(event)
        etype = event.type()
        if etype in (QEvent.FontChange, QEvent.ApplicationFontChange):
            self._relocate_marker(interpolate=False)

    def _clear_chrome_for_deactivation(self) -> None:
        """Drop hover chrome and snap the active-tab marker.

        ``ActivationChange`` reaches the top-level window only, and
        ``WindowDeactivate`` does not arrive through ``changeEvent``.
        """
        self._tabs.clear_interaction_state()
        self._relocate_marker(interpolate=False)

    def _connect_focus_window_deactivate(self) -> None:
        if self._focus_window_connected:
            return
        app = QGuiApplication.instance()
        if app is None:
            return
        app.focusWindowChanged.connect(self._on_focus_window_changed)
        self._focus_window_connected = True

    def _on_focus_window_changed(self, now) -> None:
        try:
            if sip.isdeleted(self):
                return
        except (RuntimeError, TypeError):
            # The app signal can fire while this wrapper is being destroyed.
            return
        try:
            if self.isWindow() or not self.isVisible():
                return
        except RuntimeError:
            return
        if self._focus_window_is_ours(now):
            return
        self._clear_chrome_for_deactivation()

    def _focus_window_is_ours(self, focus_window) -> bool:
        try:
            if sip.isdeleted(self):
                return False
            host = self.window()
            if host is None or sip.isdeleted(host):
                return False
            return focus_window is host.windowHandle()
        except (RuntimeError, TypeError):
            # sip.isdeleted / window() raise once the wrapper is gone.
            return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # The budget is a function of the row width, so every resize re-runs the
        # fit: narrowing compacts the tabs and then retires them, while the +
        # button and the split action keep their measured reserve throughout.
        self._sync_tabbar_width()
        # Qt laid this row out BEFORE delivering the event, i.e. with the
        # previous strip width. A re-fit only posts a LayoutRequest, so + and ⋯
        # would paint once at the old slot and jump a turn later. Settle the row
        # now; this is a no-op when the fit changed nothing.
        self.layout().activate()
        self._relocate_marker(interpolate=False)

    def _sync_active(self, idx: int) -> None:
        confirmed = self._confirmed_active_view_id()
        interpolate = self._consume_user_marker_target(confirmed)
        try:
            self._secondary_focused = False
            self._suppress = True
            try:
                self._set_current_index(idx)
            finally:
                self._suppress = False
            self._update_split_chip()
            # The View just made active may be retired into the » menu (e.g. it
            # was picked FROM that menu). Re-fitting pulls it back onto the
            # strip, since _retire_tail_tabs never hides the current tab, and
            # pushes some other tail tab into the menu in its place.
            self._sync_tabbar_width()
            self._relocate_marker(interpolate=interpolate)
        finally:
            self._clear_user_marker_target()

    def set_split_focus(self, secondary_focused: bool) -> None:
        self._secondary_focused = bool(secondary_focused)
        self._update_split_chip()
        self._sync_tabbar_width()
        self._relocate_marker(interpolate=False)

    def _set_current_index(self, idx: int) -> None:
        if 0 <= idx < self._tabs.count():
            self._tabs.setCurrentIndex(idx)

    def _update_plus_state(self) -> None:
        # Older managers without an instance cap use the product default.
        cap = getattr(self._manager, "max_views", MAX_VIEWS)
        can_add = len(self._manager.views) < cap
        self._plus.setEnabled(can_add)
        self._plus.setToolTip("新建 View" if can_add else "View 数量已达上限")

    def _on_split_clear_clicked(self) -> None:
        self.clear_split_requested.emit(self._manager.active)

    def _active_pane_split_visible(self) -> bool:
        if self._split_action_mode != 'active_pane':
            return False
        provider = self._active_split_provider
        if provider is None:
            return False
        try:
            return int(provider()) > 1
        except Exception:
            return False

    def _update_split_chip(self) -> None:
        if self._split_action_mode == 'active_pane':
            visible = self._active_pane_split_visible()
            self._split_chip.setVisible(False)
            self._split_chip.setText("")
            self._split_clear.setVisible(visible)
            action_text = self._active_pane_action_text('clear')
            self._split_clear.setText("✕ " + self._split_action_labels['clear'])
            self._split_clear.setToolTip(action_text)
            self._split_clear.setAccessibleName(action_text if visible else "")
            return
        partner_for = getattr(self._manager, "partner_for", None)
        partner = partner_for(self._manager.active) if callable(partner_for) else None
        visible = partner is not None
        self._split_chip.setVisible(False)
        self._split_chip.setText("")
        self._split_clear.setVisible(visible)
        if not visible:
            self._split_clear.setToolTip("解除当前合并，两个 View 各自独立")
            self._split_clear.setAccessibleName("")
            return
        active_name = self._manager.get(self._manager.active).name
        partner_name = self._manager.get(partner).name
        editing = partner_name if self._secondary_focused else active_name
        tip = f"取消 {active_name} + {partner_name} 合并；当前操作 {editing}"
        self._split_clear.setToolTip(tip)
        self._split_clear.setAccessibleName(tip)

    def _on_current_changed(self, idx: int) -> None:
        if self._suppress or idx < 0:
            return
        if self._suppress_switch_after_reorder:
            self._suppress_switch_after_reorder = False
            return
        self._emit_user_switch(self._view_id_at(idx), idx)

    def _on_plus_clicked(self) -> None:
        if not self._plus.isEnabled():
            return
        self.new_requested.emit()

    def _on_double_clicked(self, idx: int) -> None:
        if not self._is_valid_tab(idx):
            return
        self._begin_inline_rename(idx)

    def keyPressEvent(self, event):  # noqa: N802
        if self._handle_view_keyboard(event):
            event.accept()
            return
        super().keyPressEvent(event)

    def _handle_view_keyboard(self, event) -> bool:
        if self._rename_editor is not None:
            return False
        key = event.key()
        mods = int(event.modifiers())
        ctrl = bool(mods & int(Qt.ControlModifier)) or bool(
            mods & int(Qt.MetaModifier)
        )
        alt = bool(mods & int(Qt.AltModifier))
        if key == Qt.Key_F2:
            self._rename_current_view()
            return True
        if alt and key in (Qt.Key_Up, Qt.Key_Down) and not ctrl:
            self._reorder_current_view(-1 if key == Qt.Key_Up else 1)
            return True
        return False

    def _rename_current_view(self) -> None:
        idx = self._tabs.currentIndex()
        if not self._is_valid_tab(idx):
            return
        self._begin_inline_rename(idx)

    def is_inline_rename_active(self) -> bool:
        """Whether this bar currently owns a View-name edit transaction."""
        return self._rename_editor is not None

    def _reorder_current_view(self, delta: int) -> None:
        from_idx = self._tabs.currentIndex()
        to_idx = from_idx + delta
        if not self._is_valid_tab(from_idx) or not self._is_valid_tab(to_idx):
            return
        self._emit_reorder(from_idx, to_idx)

    def _begin_inline_rename(self, idx: int) -> None:
        self._finish_inline_rename(accepted=False)
        self._rename_index = idx
        editor = QLineEdit(self._tabs)
        editor.setObjectName("viewTabRenameEditor")
        # Seed from the manager, never from tabText(): in compact density the
        # tab only holds the ordinal, so tabText() would prefill the editor with
        # "7" and renaming would silently overwrite the View's real name.
        editor.setText(self._view_name(idx))
        editor.selectAll()
        # Overlay the editor on (almost) the whole tab so its QSS chrome
        # (tinted fill + soft blue border, see ui_kit/style.qss
        # QLineEdit#viewTabRenameEditor) reads as editing the tab in place,
        # not a separate white popover. A 1px inset keeps the editor's rounded
        # border just inside the tab's own border; the QSS padding (0 9px)
        # aligns the text with where the tab label sat.
        editor.setGeometry(self._tabs.tabRect(idx).adjusted(1, 1, -1, -1))
        editor.returnPressed.connect(
            lambda: self._finish_inline_rename(accepted=True)
        )
        editor.installEventFilter(self)
        self._rename_editor = editor
        editor.show()
        editor.setFocus(Qt.MouseFocusReason)

    def _finish_inline_rename(self, *, accepted: bool) -> None:
        editor = self._rename_editor
        if editor is None:
            return
        idx = self._rename_index
        text = editor.text()
        self._rename_editor = None
        self._rename_index = -1
        editor.removeEventFilter(self)
        editor.hide()
        editor.deleteLater()
        if accepted and self._is_valid_tab(idx):
            self.rename_requested.emit(idx, text)

    def eventFilter(self, watched, event):
        if watched is self._tabs and event.type() in (
            QEvent.StyleChange, QEvent.FontChange, QEvent.LanguageChange,
            QEvent.LayoutDirectionChange,
        ):
            # Includes late QSS polish and our own density changes. Only the
            # final post-polish allocation is memoized by _sync_tabbar_width.
            self._last_fit = None
        if (
            watched is self._overflow
            and event.type() == QEvent.KeyPress
            and event.key() in (Qt.Key_Return, Qt.Key_Enter)
        ):
            self._overflow.click()
            return True
        if watched is self._rename_editor:
            if event.type() == QEvent.KeyPress and event.key() == Qt.Key_Escape:
                self._finish_inline_rename(accepted=False)
                return True
            if event.type() == QEvent.FocusOut:
                self._finish_inline_rename(accepted=True)
                return False
        if (
            watched is self._tabs
            and event.type() == QEvent.KeyPress
            and self._handle_view_keyboard(event)
        ):
            return True
        if (
            watched is self._tabs
            and event.type() == QEvent.MouseButtonDblClick
            and self._tabs._consume_close_double_click(event)
        ):
            return True
        if (
            watched is self._tabs
            and event.type() == QEvent.MouseButtonRelease
            and self._pending_reorder_resync
        ):
            # This release ENDS the drag-reorder whose refresh() we had to skip
            # (see refresh / _on_tab_moved). A filter runs before the widget's
            # own handler, so the drag is not finished yet — defer one tick so
            # QTabBar::mouseReleaseEvent completes first and the rebuild lands
            # on tabs nobody is holding.
            self._pending_reorder_resync = False
            QTimer.singleShot(0, self._resync_after_reorder)
        if (
            watched is self._tabs
            and event.type() == QEvent.ToolTip
            and self._density_compact
            and self._tabs.tabAt(event.pos()) >= 0
        ):
            # Compact density is the ONLY state where a tab carries a tooltip
            # (_apply_tab_labels clears it when roomy), and that tooltip IS the
            # answer the view.compact_tabs hint promises. This is also the only
            # retire path for a row that compacts WITHOUT overflowing — there is
            # no » button to click there. Deliberately not consumed: fall
            # through so QTabBar still shows the tip.
            self._mark_compact_tabs_discovered()
        return super().eventFilter(watched, event)

    def _resync_after_reorder(self) -> None:
        if self._reordering:
            return
        self.refresh()

    def _focused_pane_index(self) -> int:
        provider = self._focused_pane_provider
        if not callable(provider):
            return 0
        try:
            return max(0, int(provider()))
        except (TypeError, ValueError, RuntimeError):
            return 0

    def _comparison_is_open(self) -> bool:
        provider = self._comparison_open_provider
        if not callable(provider):
            return False
        try:
            return bool(provider())
        except (TypeError, ValueError, RuntimeError):
            return False

    def _emit_cross_view_compare(self, host_idx: int, peer_idx: int) -> None:
        host_pane = (
            self._focused_pane_index()
            if host_idx == self._manager.active else 0
        )
        self.cross_view_compare_requested.emit(
            self._view_id_at(host_idx),
            self._view_id_at(peer_idx),
            int(host_pane),
            0,
        )

    def _split_context_partner(self, idx: int) -> int | None:
        partner_for = getattr(self._manager, "partner_for", None)
        if not callable(partner_for):
            return None
        partner = partner_for(idx)
        if partner is not None:
            return partner
        for host in range(len(self._manager.views)):
            if host != idx and partner_for(host) == idx:
                return host
        return None

    def _active_pane_action_text(self, action: str) -> str:
        # Internal panes are a host-only operation, even when the independent
        # comparison peer has focus. Always name the host rather than "current".
        return f"{self._split_action_labels[action]} — {self._view_name(self._manager.active)}"

    def _on_context_menu(self, pos) -> None:
        idx = self._tabs.tabAt(pos)
        if not self._is_valid_tab(idx):
            return

        menu = apply_rounded_menu_chrome(QMenu(self))
        rename_action = menu.addAction("重命名")
        duplicate_action = menu.addAction("复制此 View")
        color_action = menu.addAction("改标签颜色...")
        recompute_action = None
        if self._section_key in ("fft_time", "order"):
            menu.addSeparator()
            recompute_action = menu.addAction(BATCH_RECOMPUTE_TEXT)
            recompute_action.setToolTip("选择本分析区的单窗格 View，按各页设置重算")
        menu.addSeparator()
        partner_for = getattr(self._manager, "partner_for", None)
        partner = self._split_context_partner(idx)
        active_partner = (
            partner_for(self._manager.active) if callable(partner_for) else None
        )
        will_replace = (
            partner is None
            and idx != self._manager.active
            and active_partner is not None
            and active_partner != idx
        )
        split_action = None
        if self._split_action_mode != 'active_pane':
            if partner is not None:
                split_action = menu.addAction(self._split_action_labels['clear'])
            elif will_replace:
                split_action = menu.addAction(self._split_action_labels['replace'])
            else:
                split_action = menu.addAction(self._split_action_labels['split'])
                split_action.setEnabled(idx != self._manager.active)
        beside_action = None
        compare_actions = []
        end_action = None
        if (
            self._split_action_mode == 'active_pane'
            and len(self._manager.views) >= 2
        ):
            active = self._manager.active
            if idx != active:
                beside_action = menu.addAction("与此 View 并排")
            else:
                others = [
                    other for other in range(len(self._manager.views))
                    if other != active
                ]
                if others:
                    compare_menu = menu.addMenu("与其他 View 并排…")
                    for other in others:
                        action = compare_menu.addAction(self._view_name(other))
                        action.setData(self._view_id_at(other))
                        compare_actions.append(action)
            if self._comparison_is_open():
                end_action = menu.addAction("结束 View 对比")
        if self._split_action_mode == 'active_pane':
            if beside_action is not None or compare_actions or end_action is not None:
                menu.addSeparator()
            action_key = 'clear' if self._active_pane_split_visible() else 'split'
            split_action = menu.addAction(self._active_pane_action_text(action_key))
            split_action.setToolTip("同一 View，共享分析参数，来源与时间范围独立")
            menu.setToolTipsVisible(True)
            split_action.setEnabled(idx == self._manager.active)
        menu.addSeparator()
        delete_action = menu.addAction("删除")
        delete_action.setEnabled(len(self._manager.views) > 1)
        add_ultraview_action = None
        if self._section_key:
            menu.addSeparator()
            add_ultraview_action = menu.addAction("加入总览")

        chosen = menu.exec_(self._tabs.mapToGlobal(pos))
        if chosen is None or not chosen.isEnabled():
            return
        if chosen is rename_action:
            self._begin_inline_rename(idx)
        elif chosen is duplicate_action:
            self.duplicate_requested.emit(idx)
        elif chosen is recompute_action:
            self.batch_recompute_requested.emit(self._section_key)
        elif chosen is color_action:
            self.color_requested.emit(idx)
        elif chosen is split_action:
            if self._split_action_mode == 'active_pane':
                if self._active_pane_split_visible():
                    self.clear_split_requested.emit(idx)
                else:
                    self.split_requested.emit(idx)
                return
            if partner is not None:
                self.clear_split_requested.emit(idx)
            else:
                if will_replace:
                    ans = QMessageBox.question(
                        self,
                        "替换合并",
                        f"“{self._manager.get(self._manager.active).name}” 当前已与 "
                        f"“{self._manager.get(active_partner).name}” 合并；改为与 "
                        f"“{self._manager.get(idx).name}” 合并会解除原合并。继续？",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if ans != QMessageBox.Yes:
                        return
                self.split_requested.emit(idx)
        elif beside_action is not None and chosen is beside_action:
            self._emit_cross_view_compare(self._manager.active, idx)
        elif chosen in compare_actions:
            peer_idx = self._index_for_view_id(str(chosen.data() or ""))
            if peer_idx >= 0:
                self._emit_cross_view_compare(self._manager.active, peer_idx)
        elif end_action is not None and chosen is end_action:
            pane = (
                self._focused_pane_index()
                if idx == self._manager.active else 0
            )
            self.end_view_comparison_requested.emit(
                self._view_id_at(idx), int(pane),
            )
        elif chosen is delete_action:
            self.delete_requested.emit(idx)
        elif add_ultraview_action is not None and chosen is add_ultraview_action:
            state = self._manager.get(idx)
            view_id = str(getattr(state, "view_id", "") or "")
            if view_id:
                self.add_to_ultraview_requested.emit(self._section_key, view_id)

    def _on_tab_moved(self, from_idx: int, to_idx: int) -> None:
        if not self._suppress:
            self._suppress_switch_after_reorder = True
            QTimer.singleShot(0, self._clear_reorder_switch_suppression)
            # Mark the reorder so the manager's views_changed → refresh() does
            # NOT rebuild the tab bar while this drag's tabMoved is live (that
            # rebuild crashes — see refresh()). The QTabBar already moved the
            # tab; the manager just needs its list synced.
            self._reordering = True
            try:
                self._emit_reorder(from_idx, to_idx)
            finally:
                self._reordering = False
            # Qt moved the tab WITH its text, so under compact density the
            # ordinals now travel with the drag and stop matching their
            # positions (measured: dragging tab 0 to slot 4 left the strip
            # reading 2,3,4,5,1). refresh() would fix it but is a hard crash
            # from inside this live tabMoved — re-label on the release instead.
            self._pending_reorder_resync = True

    def _emit_reorder(self, from_idx: int, to_idx: int) -> None:
        if from_idx == to_idx:
            return
        self.reorder_requested.emit(from_idx, to_idx)

    def _clear_reorder_switch_suppression(self) -> None:
        self._suppress_switch_after_reorder = False

    def _is_valid_tab(self, idx: int) -> bool:
        return 0 <= idx < self._tabs.count()

    def _view_name(self, idx: int) -> str:
        """The View's real name. The single read-back-safe source: the tab label
        is the ordinal under compact density."""
        if 0 <= idx < len(self._manager.views):
            return self._manager.views[idx].name
        return self._tabs.tabText(idx)


def _tab_color_pixmap(hex_color: str, ratio=None, partner_color=None) -> QPixmap:
    """Render the View-tab color dot at ``ratio x`` physical resolution and tag
    it with that devicePixelRatio so Retina screens paint it crisp instead of
    upscaling a 1x bitmap (the source of the jagged tab dots).

    When ``partner_color`` is given the dot is split left (own color) / right
    (partner color) with a thin white gap, marking a merge HOST that contains
    the partner View. The partner (source) View keeps a solid dot."""
    color = QColor(display_data_color(hex_color))
    if not color.isValid():
        color = QColor(display_data_color(DEFAULT_VIEW_COLOR))

    if ratio is None:
        ratio = icon_device_pixel_ratio()
    side = round(12 * ratio)
    pixmap = QPixmap(side, side)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    _paint_tab_swatch(painter, QRectF(1, 3, 10, 6), color, partner_color)
    painter.end()
    return pixmap


def _tab_spacer_icon() -> QIcon:
    """Reserve QTabBar's existing icon cell without delegating its painting."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.transparent)
    return QIcon(pixmap)


def _paint_tab_swatch(
    painter: QPainter,
    rect: QRectF,
    color_value,
    partner_value=None,
) -> None:
    # Stored View colors arrive as text; a QColor is already painted.
    color = (color_value if isinstance(color_value, QColor)
             else QColor(display_data_color(color_value)))
    if not color.isValid():
        color = QColor(display_data_color(DEFAULT_VIEW_COLOR))
    partner = QColor(display_data_color(partner_value)) if partner_value else None
    if partner is not None and partner.isValid():
        clip = QPainterPath()
        clip.addRoundedRect(rect, 2, 2)
        painter.save()
        painter.setClipPath(clip)
        mid = rect.center().x()
        painter.fillRect(
            QRectF(rect.left(), rect.top(), mid - rect.left(), rect.height()), color
        )
        painter.fillRect(
            QRectF(mid, rect.top(), rect.right() - mid, rect.height()), partner
        )
        painter.fillRect(
            QRectF(mid - 0.5, rect.top(), 1.0, rect.height()), QColor(SURFACE_COLORS["SURFACE_PANEL_BG"])
        )
        painter.restore()
        painter.setPen(QPen(theme_qcolor(WORKSPACE_COLORS["WORKSPACE_VIEW_TAB_SWATCH_RING"], 60), 1))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 2, 2)
        return
    painter.setPen(QPen(color.darker(115), 1))
    painter.setBrush(color)
    painter.drawRoundedRect(rect, 2, 2)


def _paint_tab_close_button(painter: QPainter, rect: QRectF, *, pressed=False) -> None:
    """Paint the product close affordance; callers own the target geometry."""
    fill = _close_pressed() if pressed else _close_soft()
    border_rect = QRectF(rect).adjusted(0.5, 0.5, -0.5, -0.5)
    painter.setPen(QPen(_close_border(), 1))
    painter.setBrush(fill)
    painter.drawRoundedRect(border_rect, 4, 4)
    center = rect.center()
    arm = 4.0
    painter.setPen(QPen(_close_ink(), 1.5, Qt.SolidLine, Qt.RoundCap))
    painter.drawLine(
        QPointF(center.x() - arm, center.y() - arm),
        QPointF(center.x() + arm, center.y() + arm),
    )
    painter.drawLine(
        QPointF(center.x() + arm, center.y() - arm),
        QPointF(center.x() - arm, center.y() + arm),
    )


def _tab_close_pixmap(ratio=None, *, pressed=False) -> QPixmap:
    """Render the 18×18 HiDPI square used by close-button paint tests."""
    if ratio is None:
        ratio = icon_device_pixel_ratio()
    side = max(1, round(_CLOSE_VISUAL_SIZE * ratio))
    pixmap = QPixmap(side, side)
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    _paint_tab_close_button(
        painter,
        QRectF(0, 0, _CLOSE_VISUAL_SIZE, _CLOSE_VISUAL_SIZE),
        pressed=pressed,
    )
    painter.end()
    return pixmap
