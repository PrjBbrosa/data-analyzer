"""Startup splash: waterfall spectrum line art in the selected theme's colors.

Display-only widget. No MainWindow / ui_kit / pyqtgraph / widgets imports.
Controller / child-process wiring lives in ``startup_splash_child``.
Colors and positions come from ``startup_visual_contract``.
"""
from __future__ import annotations

import platform
import random
import subprocess
from datetime import date
from typing import Callable, Optional, Sequence, Tuple

from PyQt5.QtCore import (
    QElapsedTimer,
    QPointF,
    QRectF,
    Qt,
    QTimer,
)
from PyQt5.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PyQt5.QtWidgets import QWidget

from mf4_analyzer.app_meta import (
    APP_CREDIT,
    APP_ICON_SIZES,
    APP_NAME,
    APP_VERSION,
    app_icon_path,
)
from mf4_analyzer.startup_visual_contract import (
    CARD_HEIGHT,
    CARD_WIDTH,
    CONTENT_PAD_X,
    CORNER_RADIUS,
    CREDIT_LEFT as _CREDIT_LEFT,
    DISPLAY_SCALE_COMPACT,
    DISPLAY_SCALE_LARGE,
    FONT_SIZES_PX,
    FRAME_INTERVAL_MS as _FPS_INTERVAL_MS,
    ICON_LOGICAL_PX,
    LAYOUT_Y,
    RAIL_FRACTION as _RAIL_FRACTION,
    RAIL_PERIOD_MS as _RAIL_PERIOD_MS,
    RAIL_REST as _RAIL_REST,
    RIGHT_LABEL as _RIGHT_LABEL,
    SHADOW_PAD,
    SPECTRUM_LAYERS as _SPECTRUM_LAYERS,
    SPECTRUM_REF_H,
    STAGE_LOADING_COMPONENTS,
    STAGE_PREPARING,
    STAGE_PREPARING_WORKSPACE,
    THEME_COLORS,
    TIP_BATCH_SIZE,
    choose_opening_index,
    display_scale_for_work_area,
    rail_segment_offset,
    spectrum_reference_bounds,
    status_label,
    tip_batch,
    tip_batch_for_date,
    tip_by_id,
    tip_index_for_elapsed,
)
from mf4_analyzer.qt_panel_style import (
    FONT_ROLE_BODY,
    FONT_ROLE_CAPTION,
    FONT_ROLE_CREDIT,
    FONT_ROLE_EMPHASIS,
    FONT_ROLE_TITLE,
    FONT_ROLE_WORDMARK,
    panel_font,
    panel_font_metrics,
)
from mf4_analyzer.theme_choice import startup_theme_name

# Stage copy, geometry, tips, and spectrum points live in
# startup_visual_contract. Names below stay as the splash's public aliases.

_VALID_STAGES = frozenset(
    {STAGE_PREPARING, STAGE_LOADING_COMPONENTS, STAGE_PREPARING_WORKSPACE}
)


def detect_system_reduced_motion() -> bool:
    """Best-effort read of the OS reduce-motion preference."""
    system = platform.system()
    if system == "Darwin":
        try:
            out = subprocess.check_output(
                ["defaults", "read", "com.apple.universalaccess", "reduceMotion"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            )
            return out.strip().lower() in {"1", "true", "yes"}
        except (OSError, subprocess.SubprocessError):
            return False
    if system == "Windows":
        try:
            import ctypes

            # SPI_GETCLIENTAREAANIMATION — when False, treat as reduced motion.
            value = ctypes.c_int(1)
            ok = ctypes.windll.user32.SystemParametersInfoW(  # type: ignore[attr-defined]
                0x1042, 0, ctypes.byref(value), 0
            )
            if ok:
                return not bool(value.value)
        except (AttributeError, OSError, ValueError):
            return False
    return False


def _load_brand_pixmap(logical_size: int, dpr: float, theme: str) -> QPixmap:
    """Scale the theme's icon down from the next larger PNG for the current DPR."""
    target_px = max(1, int(round(logical_size * max(dpr, 1.0))))
    best = next((s for s in APP_ICON_SIZES if s >= target_px), APP_ICON_SIZES[-1])
    image = QImage(str(app_icon_path(theme, best)))
    if image.isNull():
        return QPixmap()
    scaled = image.scaled(
        target_px,
        target_px,
        Qt.KeepAspectRatio,
        Qt.SmoothTransformation,
    )
    pix = QPixmap.fromImage(scaled)
    pix.setDevicePixelRatio(max(dpr, 1.0))
    return pix


class StartupSplash(QWidget):
    """Frameless splash: brand, spectrum, status, tips, credit."""

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        *,
        initial_tip_id: Optional[str] = None,
        elapsed_ms: Optional[Callable[[], float]] = None,
        today: Optional[date] = None,
        theme: Optional[str] = None,
    ) -> None:
        theme = theme or startup_theme_name()
        colors = THEME_COLORS[theme]
        if initial_tip_id is not None:
            batch, opening_index = divmod(tip_by_id(initial_tip_id).index, TIP_BATCH_SIZE)
        else:
            batch = tip_batch_for_date(today or date.today())
            opening_index = choose_opening_index(random.randrange)
        super().__init__(parent)
        self._theme = theme
        self.setObjectName("startupSplash")
        self.setWindowFlags(
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.NoDropShadowWindowHint
            | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setFocusPolicy(Qt.NoFocus)

        self._colors = {name: QColor(value) for name, value in colors.items()}
        self._stage = STAGE_PREPARING
        self._slow = False
        self._reduced_motion = detect_system_reduced_motion()
        self._closed = False
        # Fixed for this window. Passing midnight does not swap the batch.
        self._tips = tip_batch(batch)
        self._opening_index = opening_index
        self._tip_index = opening_index
        self._elapsed_ms = elapsed_ms
        self._rail_phase = 0.0
        self._scale = DISPLAY_SCALE_COMPACT
        self._launch_screen_rect: Optional[Tuple[int, int, int, int]] = None
        self._painted_status = ""
        self._path_build_count = 0
        self._cached_paths: list[QPainterPath] = []
        self._cached_path_key: Optional[Tuple[float, float, float, float, float]] = None
        self._brand_pix = QPixmap()
        self._brand_key: Optional[Tuple[int, float]] = None

        self._clock = QElapsedTimer()
        self._clock.start()
        self._last_tick_ms = 0.0

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(_FPS_INTERVAL_MS)
        self._timer.timeout.connect(self._on_tick)

        self._apply_preferred_size()
        self._ensure_brand_pixmap()
        self._rebuild_paths_if_needed()

    # --- Public API ---------------------------------------------------------

    def set_stage(self, stage: str) -> None:
        if stage not in _VALID_STAGES:
            raise ValueError(f"unknown splash stage: {stage!r}")
        if self._closed:
            return
        self._stage = stage
        self.update()

    def set_slow(self, slow: bool) -> None:
        if self._closed:
            return
        self._slow = bool(slow)
        self.update()

    def set_reduced_motion(self, enabled: bool) -> None:
        if self._closed:
            return
        self._reduced_motion = bool(enabled)
        if self._reduced_motion:
            self._rail_phase = 0.0
        self.update()

    def close_splash(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._timer.isActive():
            self._timer.stop()
        try:
            self._timer.timeout.disconnect()
        except TypeError:
            pass
        self.hide()
        self.close()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().showEvent(event)
        if self._closed:
            return
        # Readable on first show — no fade-in wait.
        self._apply_preferred_size()
        self._center_on_screen()
        if not self._timer.isActive() and not self._reduced_motion:
            self._last_tick_ms = self._now_ms()
            self._timer.start()
        elif self._reduced_motion and self._timer.isActive():
            self._timer.stop()
        # Tip rotation still needs a slow timer even in reduced motion.
        if self._reduced_motion and not self._timer.isActive():
            self._last_tick_ms = self._now_ms()
            self._timer.start()

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.close_splash()
        super().closeEvent(event)

    # --- Test / inspection helpers (not part of the frozen product API) -----

    @property
    def path_build_count(self) -> int:
        return self._path_build_count

    @property
    def tip_index(self) -> int:
        return self._tip_index

    @property
    def is_splash_closed(self) -> bool:
        return self._closed

    def _now_ms(self) -> float:
        if self._elapsed_ms is not None:
            return float(self._elapsed_ms())
        return float(self._clock.elapsed())

    def status_text(self) -> str:
        return status_label(self._stage, self._now_ms(), slow=self._slow)

    def card_rect_logical(self) -> QRectF:
        return self._card_rect()

    def spectrum_draw_rect(self) -> QRectF:
        return self._spectrum_rect()

    def spectrum_paths_widget(self) -> Sequence[QPainterPath]:
        self._rebuild_paths_if_needed()
        return tuple(self._cached_paths)

    def spectrum_stroke_widths_widget(self) -> Tuple[float, ...]:
        return tuple(self._s(layer.stroke_width) for layer in _SPECTRUM_LAYERS)

    def peak_sample_point(self) -> QPointF:
        """Widget-space sample of the highest peak (minimum Y) across layers."""
        paths = self.spectrum_paths_widget()
        best: Optional[QPointF] = None
        best_y = float("inf")
        for path in paths:
            for i in range(path.elementCount()):
                el = path.elementAt(i)
                if el.y < best_y:
                    best_y = el.y
                    best = QPointF(el.x, el.y)
        assert best is not None
        return best

    # --- Geometry -----------------------------------------------------------

    def _target_screen(self):
        if QGuiApplication.instance() is None:
            return None
        screen = None
        if hasattr(QGuiApplication, "screenAt"):
            screen = QGuiApplication.screenAt(QCursor.pos())
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        return screen

    def _apply_preferred_size(self) -> None:
        screen = self._target_screen()
        if screen is None:
            self._scale = DISPLAY_SCALE_COMPACT
        else:
            avail = screen.availableGeometry()
            self._scale = display_scale_for_work_area(avail.width(), avail.height())
        w = int(round((CARD_WIDTH + 2 * SHADOW_PAD) * self._scale))
        h = int(round((CARD_HEIGHT + 2 * SHADOW_PAD) * self._scale))
        self.setFixedSize(max(1, w), max(1, h))

    def launch_screen_rect(self) -> Optional[Tuple[int, int, int, int]]:
        """Work area the splash was centered on, in virtual-desktop coordinates."""

        return self._launch_screen_rect

    def _center_on_screen(self) -> None:
        screen = self._target_screen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self._launch_screen_rect = (
            int(avail.x()),
            int(avail.y()),
            int(avail.width()),
            int(avail.height()),
        )
        frame = self.frameGeometry()
        frame.moveCenter(avail.center())
        self.move(frame.topLeft())

    def _s(self, value: float) -> float:
        return value * self._scale

    def _card_rect(self) -> QRectF:
        return QRectF(
            self._s(SHADOW_PAD),
            self._s(SHADOW_PAD),
            self._s(CARD_WIDTH),
            self._s(CARD_HEIGHT),
        )

    def _content_left(self) -> float:
        return self._card_rect().left() + self._s(CONTENT_PAD_X)

    def _content_right(self) -> float:
        return self._card_rect().right() - self._s(CONTENT_PAD_X)

    def _content_width(self) -> float:
        return self._content_right() - self._content_left()

    def _y(self, name: str) -> float:
        return self._card_rect().top() + self._s(LAYOUT_Y[name])

    def _spectrum_rect(self) -> QRectF:
        card = self._card_rect()
        return QRectF(
            card.left(), self._y("spectrum_top"), card.width(), self._s(SPECTRUM_REF_H)
        )

    def _rail_rect(self) -> QRectF:
        return QRectF(
            self._content_left(),
            self._y("rail_top"),
            self._content_width(),
            max(1.0, self._s(LAYOUT_Y["rail_height"])),
        )

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._ensure_brand_pixmap()
        self._rebuild_paths_if_needed(force=True)

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        from PyQt5.QtCore import QEvent

        watched = {QEvent.FontChange, QEvent.StyleChange}
        screen_change = getattr(QEvent, "ScreenChangeInternal", None)
        if screen_change is not None:
            watched.add(screen_change)
        if event.type() in watched:
            self._ensure_brand_pixmap(force=True)
            self._rebuild_paths_if_needed(force=True)

    # --- Animation tick -----------------------------------------------------

    def _on_tick(self) -> None:
        if self._closed:
            return
        now = self._now_ms()
        delta = max(0.0, now - self._last_tick_ms)
        self._last_tick_ms = now

        if not self._reduced_motion:
            self._rail_phase = (self._rail_phase + delta / _RAIL_PERIOD_MS) % 1.0

        # floor(elapsed / interval) from the opening tip. A paused UI jumps to
        # the current tip instead of replaying the missed ones.
        tip_index = tip_index_for_elapsed(self._opening_index, now)
        status = self.status_text()
        if tip_index != self._tip_index or status != self._painted_status:
            self._tip_index = tip_index
            self.update()
        else:
            # Only the rail moves between tips; leave the spectrum alone.
            self.update(self._rail_rect().toAlignedRect())

    # --- Path cache ---------------------------------------------------------

    def _path_cache_key(self) -> Tuple[float, float, float, float, float]:
        rect = self._spectrum_rect()
        dpr = float(self.devicePixelRatioF())
        return (rect.x(), rect.y(), rect.width(), rect.height(), dpr)

    def _rebuild_paths_if_needed(self, force: bool = False) -> None:
        key = self._path_cache_key()
        if not force and key == self._cached_path_key and self._cached_paths:
            return
        origin = self._spectrum_rect().topLeft()
        scale = self._scale
        paths: list[QPainterPath] = []
        for layer in _SPECTRUM_LAYERS:
            path = QPainterPath()
            first = True
            for x, y in layer.points:
                pt = QPointF(origin.x() + x * scale, origin.y() + y * scale)
                if first:
                    path.moveTo(pt)
                    first = False
                else:
                    path.lineTo(pt)
            paths.append(path)
        self._cached_paths = paths
        self._cached_path_key = key
        self._path_build_count += 1

    def _ensure_brand_pixmap(self, force: bool = False) -> None:
        dpr = float(self.devicePixelRatioF())
        logical = int(round(self._s(ICON_LOGICAL_PX)))
        key = (logical, round(dpr, 3))
        if not force and key == self._brand_key and not self._brand_pix.isNull():
            return
        self._brand_pix = _load_brand_pixmap(logical, dpr, self._theme)
        self._brand_key = key

    # --- Painting -----------------------------------------------------------

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._closed:
            return
        self._rebuild_paths_if_needed()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        self._paint_card(painter)
        if self._rail_rect().toAlignedRect().contains(event.rect()):
            self._paint_rail(painter)
        else:
            self._paint_header(painter)
            self._paint_spectrum(painter)
            self._paint_status(painter)
            self._paint_rail(painter)
            self._paint_tips(painter)
            self._paint_credit(painter)
        painter.end()

    def _text(
        self,
        painter: QPainter,
        role: str,
        size: str,
        color: str,
        baseline: float,
        text: str,
        *,
        right: bool = False,
    ) -> float:
        """Draw one line at the left or right content edge; return its width."""
        px = self._font_px(size)
        width = panel_font_metrics(role, pixel_size=px).horizontalAdvance(text)
        x = self._content_right() - width if right else self._content_left()
        painter.setFont(panel_font(role, pixel_size=px))
        painter.setPen(self._colors[color])
        painter.drawText(QPointF(x, baseline), text)
        return float(width)

    def _font_px(self, size: str) -> int:
        return max(8, int(round(self._s(FONT_SIZES_PX[size]))))

    def _paint_card(self, painter: QPainter) -> None:
        # Fill and edge stay inside one rounded path, so the window corners
        # keep their transparent pixels.
        width = max(1.0, self._s(1.0))
        inset = width * 0.5
        radius = self._s(CORNER_RADIUS)
        painter.setPen(QPen(self._colors["edge"], width))
        painter.setBrush(self._colors["card"])
        painter.drawRoundedRect(
            self._card_rect().adjusted(inset, inset, -inset, -inset), radius, radius
        )

    def _paint_header(self, painter: QPainter) -> None:
        left = self._content_left()
        top = self._y("icon_top")
        icon_size = self._s(ICON_LOGICAL_PX)
        if not self._brand_pix.isNull():
            painter.drawPixmap(QPointF(left, top), self._brand_pix)

        word_px = self._font_px("wordmark")
        painter.setFont(panel_font(FONT_ROLE_WORDMARK, pixel_size=word_px))
        painter.setPen(self._colors["ink"])
        metrics = panel_font_metrics(FONT_ROLE_WORDMARK, pixel_size=word_px)
        word_y = top + (icon_size + metrics.ascent() - metrics.descent()) * 0.5
        painter.drawText(QPointF(left + icon_size + self._s(12.0), word_y), APP_NAME)

        self._text(
            painter, FONT_ROLE_CAPTION, "version", "quiet",
            self._y("version"), APP_VERSION, right=True,
        )

    def _paint_spectrum(self, painter: QPainter) -> None:
        # Back row first. The card-colored fill makes each row hide the rows
        # behind it.
        last = len(_SPECTRUM_LAYERS) - 1
        for row in range(last, -1, -1):
            layer, path = _SPECTRUM_LAYERS[row], self._cached_paths[row]
            painter.fillPath(path, self._colors["card"])
            color = QColor(self._colors["accent" if row == last else "ridge"])
            color.setAlphaF(layer.opacity)
            painter.strokePath(
                path,
                QPen(color, self._s(layer.stroke_width), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin),
            )

    def _paint_status(self, painter: QPainter) -> None:
        self._painted_status = self.status_text()
        baseline = self._y("status")
        self._text(
            painter, FONT_ROLE_EMPHASIS, "status", "ink", baseline, self._painted_status
        )
        self._text(
            painter, FONT_ROLE_CAPTION, "right_label", "quiet",
            baseline, _RIGHT_LABEL, right=True,
        )

    def _paint_rail(self, painter: QPainter) -> None:
        rail = self._rail_rect()
        painter.fillRect(rail, self._colors["line"])
        segment = rail.width() * _RAIL_FRACTION
        if self._reduced_motion:
            offset = (rail.width() - segment) * _RAIL_REST
        else:
            offset = rail_segment_offset(self._rail_phase, rail.width())
        moving = QRectF(rail.left() + offset, rail.top(), segment, rail.height())
        painter.fillRect(moving.intersected(rail), self._colors["accent"])

    def _paint_tips(self, painter: QPainter) -> None:
        tip = self._tips[self._tip_index]
        baseline = self._y("tip_title")
        count_width = self._text(
            painter, FONT_ROLE_CAPTION, "tip_count", "quiet", baseline,
            f"{self._tip_index + 1} / {len(self._tips)}", right=True,
        )
        # Elided so a long title never reaches the counter.
        title_metrics = panel_font_metrics(
            FONT_ROLE_TITLE, pixel_size=self._font_px("tip_title")
        )
        room = int(self._content_width() - count_width - self._s(16.0))
        self._text(
            painter, FONT_ROLE_TITLE, "tip_title", "ink", baseline,
            title_metrics.elidedText(tip.title, Qt.ElideRight, room),
        )

        painter.setFont(panel_font(FONT_ROLE_BODY, pixel_size=self._font_px("tip_body")))
        painter.setPen(self._colors["muted"])
        top = self._y("tip_body_top")
        painter.drawText(
            QRectF(
                self._content_left(), top,
                self._content_width(), self._y("tip_body_bottom") - top,
            ),
            int(Qt.TextWordWrap | Qt.AlignLeft | Qt.AlignTop),
            tip.body,
        )

    def _paint_credit(self, painter: QPainter) -> None:
        baseline = self._y("credit")
        self._text(painter, FONT_ROLE_CREDIT, "credit", "quiet", baseline, _CREDIT_LEFT)
        self._text(
            painter, FONT_ROLE_CREDIT, "credit", "quiet", baseline, APP_CREDIT, right=True
        )


__all__ = [
    "APP_CREDIT",
    "APP_NAME",
    "APP_VERSION",
    "CARD_HEIGHT",
    "CARD_WIDTH",
    "DISPLAY_SCALE_COMPACT",
    "DISPLAY_SCALE_LARGE",
    "STAGE_LOADING_COMPONENTS",
    "STAGE_PREPARING",
    "STAGE_PREPARING_WORKSPACE",
    "StartupSplash",
    "detect_system_reduced_motion",
    "display_scale_for_work_area",
    "spectrum_reference_bounds",
]
