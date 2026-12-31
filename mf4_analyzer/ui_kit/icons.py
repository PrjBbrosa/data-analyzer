"""Precision Light QIcon factories drawn programmatically via QPainter.

No external image assets. Icons render at 2x DPR for sharpness and keep
the PyQt app independent from web/icon-font packages.
"""
from __future__ import annotations

from contextlib import contextmanager
from functools import lru_cache, partial, wraps
import inspect
import logging
from pathlib import Path

from PyQt5.QtCore import Qt, QRectF, QPointF
from PyQt5.QtGui import (
    QIcon,
    QPixmap,
    QPainter,
    QColor,
    QPen,
    QBrush,
    QFont,
    QPainterPath,
    QImageReader,
)
from PyQt5.QtWidgets import QApplication

from mf4_analyzer.diagnostics import throttled
from mf4_analyzer.theme_choice import active_theme_name

from .themes.active import CONTROL_COLORS, CONTROL_ICON_COLORS, CONTROL_ROLE_COLORS
from .themes.active import WORKSPACE_COLORS
from .theme_paint import theme_qcolor
from .themed_icon import themed_icon
from .ultraview_icon_paths import icon_paths
from .ultraview_style import ULTRAVIEW_PALETTE


_LOGGER = logging.getLogger("mf4_analyzer.diagnostics")


def icon_device_pixel_ratio() -> float:
    """Device pixel ratio to render programmatically-drawn icons at.

    Returns the running QApplication's ratio (2.0 on a Retina screen), or 1.0
    when there is no application yet / on a standard-DPI screen. A pixmap built
    at ``round(size * ratio)`` physical pixels and tagged via
    ``setDevicePixelRatio(ratio)`` paints crisp on HiDPI, instead of letting Qt
    upscale a 1x bitmap at paint time (which smears the antialiased edge into
    the jagged dots seen on Retina).
    """
    app = QApplication.instance()
    ratio = app.devicePixelRatio() if app is not None else 1.0
    return ratio if ratio and ratio >= 1.0 else 1.0


def _accent_icon_color():
    return QColor(WORKSPACE_COLORS["WORKSPACE_ICON_ACCENT"])

def _neutral_icon_color():
    return QColor(WORKSPACE_COLORS["WORKSPACE_ICON_NEUTRAL"])

def _muted_icon_color():
    return QColor(WORKSPACE_COLORS["WORKSPACE_ICON_MUTED"])

def _fault_icon_color():
    return QColor(WORKSPACE_COLORS["WORKSPACE_ICON_FAULT"])

def _chevron_color():
    return QColor(WORKSPACE_COLORS["WORKSPACE_ICON_CHEVRON"])

def _laser_dot_color():
    return QColor(WORKSPACE_COLORS["WORKSPACE_ICON_LASER_DOT"])

LASER_DOT_CORE_DIAMETER = 8.0
LASER_DOT_HALO_DIAMETER = 20.0
LASER_DOT_OPTION = "B"


def paint_laser_glow(
    painter,
    center,
    *,
    core_diameter=LASER_DOT_CORE_DIAMETER,
    halo_diameter=LASER_DOT_HALO_DIAMETER,
    color=None,
):
    """Draw option-B glowing disc. Core/halo stay in the same 8/20 ratio."""
    fill = QColor(color or _laser_dot_color())
    core_r = max(0.5, float(core_diameter) / 2.0)
    halo_r = max(core_r, float(halo_diameter) / 2.0)
    painter.save()
    painter.setPen(Qt.NoPen)
    outer = QColor(fill)
    outer.setAlpha(55)
    painter.setBrush(outer)
    painter.drawEllipse(center, halo_r, halo_r)
    mid = QColor(fill)
    mid.setAlpha(115)
    mid_r = (halo_r + core_r) * 0.5
    painter.setBrush(mid)
    painter.drawEllipse(center, mid_r, mid_r)
    painter.setBrush(fill)
    painter.drawEllipse(center, core_r, core_r)
    highlight = theme_qcolor(WORKSPACE_COLORS["WORKSPACE_ICON_LASER_HIGHLIGHT"], 210)
    painter.setBrush(highlight)
    painter.drawEllipse(
        QPointF(center.x() - core_r * 0.28, center.y() - core_r * 0.28),
        core_r * 0.32,
        core_r * 0.32,
    )
    painter.restore()


def _canvas(size=20):
    pix = QPixmap(size * 2, size * 2)
    pix.setDevicePixelRatio(2.0)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    return pix, p


@contextmanager
def _painting(size=20):
    pix, p = _canvas(size)
    try:
        yield pix, p
    finally:
        p.end()


def _pen(color, w=1.5):
    pen = QPen(color, w)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _line_icon(draw, color=None, size=20):
    if color is None:
        color = QColor(WORKSPACE_COLORS["WORKSPACE_ICON_NEUTRAL"])
    with _painting(size) as (pix, p):
        p.setPen(_pen(color, 1.7))
        p.setBrush(Qt.NoBrush)
        draw(p)
    return QIcon(pix)


def _ultraview_factory(name):
    @classmethod
    def build(cls, color=None):
        # Read colors here so the ordinary Icons theme wrapper can refresh
        # an existing QIcon without changing any call sites.
        palette = ULTRAVIEW_PALETTE
        if name == "author_laser":
            normal = _laser_dot_color()
        elif color is not None:
            normal = QColor(color)
        elif name in ("time", "fft", "fft_time", "order", "frf"):
            normal = QColor(palette[name])
        elif name == "alert":
            normal = QColor(palette["warning"])
        else:
            normal = QColor(palette["muted"])
        hover = QColor(palette["ink"]) if normal == QColor(palette["muted"]) else normal
        selected = normal if name == "author_laser" else QColor(palette["selected"])
        return QIcon(_ultraview_icon(
            name, icon_device_pixel_ratio(), normal.rgba(), hover.rgba(),
            selected.rgba(), QColor(palette["quiet"]).rgba(),
        ))

    return build


@lru_cache(maxsize=128)
def _ultraview_icon(name, dpr, normal, hover, selected, disabled):
    # Add exact physical sizes for this display, alongside the original 2x
    # sources used on higher-DPR screens. The 16px target has its own weight.
    sizes = {int(size * ratio + .5): (size, ratio) for ratio in (2.0, dpr)
             for size in (16, 18, 20, 24, 28)}
    icon = QIcon()
    for mode, rgba in ((QIcon.Normal, normal), (QIcon.Active, hover),
                       (QIcon.Selected, selected), (QIcon.Disabled, disabled)):
        color = QColor.fromRgba(rgba)
        for physical, (size, ratio) in sizes.items():
            pix = QPixmap(physical, physical)
            pix.fill(Qt.transparent)
            painter = QPainter(pix)
            try:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.scale(physical / 20., physical / 20.)
                if name == "author_laser":
                    paint_laser_glow(
                        painter, QPointF(10, 10), halo_diameter=16,
                        core_diameter=16 * LASER_DOT_CORE_DIAMETER / LASER_DOT_HALO_DIAMETER,
                        color=color,
                    )
                else:
                    path, fill = icon_paths(name)
                    painter.strokePath(path, _pen(color, 1.7 if size == 16 else 1.5))
                    painter.fillPath(fill, color)
            finally:
                painter.end()
            pix.setDevicePixelRatio(ratio)
            icon.addPixmap(pix, mode, QIcon.Off)
    return icon


def _padlock(p, color):
    """Draw a small padlock at ~(4..16, 6..16). Shared body for lock_x/lock_y."""
    p.setPen(_pen(color, 1.4))
    p.setBrush(Qt.NoBrush)
    # shackle (top U)
    p.drawArc(QRectF(6, 3, 8, 8), 0 * 16, 180 * 16)
    # body (rounded rect)
    p.setBrush(QBrush(color))
    p.setPen(Qt.NoPen)
    p.drawRoundedRect(QRectF(4, 8, 12, 9), 1.5, 1.5)


def _axis_letter(p, letter, color=None):
    """Overlay a single letter on the lock body."""
    if color is None:
        color = QColor(WORKSPACE_COLORS["WORKSPACE_ICON_AXIS_LETTER"])
    f = QFont()
    f.setPointSizeF(6.5)
    f.setBold(True)
    p.setFont(f)
    p.setPen(QPen(color))
    p.drawText(QRectF(4, 8, 12, 9), Qt.AlignCenter, letter)


def _line_edit_action_icon(draw, *, logical=16, color=None, filled=False):
    """Crisp square icon sized for QLineEdit leading/trailing actions.

    Hard-coding the shared ``_canvas(20)`` path left empty margin that made
    glyphs look coarse and sit optically low inside the 32px search track.
    This helper paints into a tight ``logical`` box at >=2× DPR so Windows
    100–150% scaling stays sharp.
    """
    if color is None:
        color = QColor(WORKSPACE_COLORS["WORKSPACE_ICON_MUTED"])
    ratio = max(float(icon_device_pixel_ratio()), 2.0)
    physical = max(1, int(round(logical * ratio)))
    pix = QPixmap(physical, physical)
    pix.setDevicePixelRatio(ratio)
    pix.fill(Qt.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    try:
        if filled:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(color))
        else:
            painter.setPen(_pen(color, 1.55))
            painter.setBrush(Qt.NoBrush)
        draw(painter, float(logical))
    finally:
        painter.end()
    return QIcon(pix)


class Icons:
    @classmethod
    def theme_sun(cls):
        def draw(painter):
            painter.drawEllipse(QRectF(6.5, 6.5, 7, 7))
            for angle in range(0, 360, 45):
                painter.save()
                painter.translate(10, 10)
                painter.rotate(angle)
                painter.drawLine(QPointF(0, -6), QPointF(0, -8))
                painter.restore()

        return _line_icon(draw)

    @classmethod
    def theme_moon(cls):
        def draw(painter):
            moon = QPainterPath(QPointF(13.7, 2.9))
            moon.cubicTo(5.7, 1.6, 1.9, 8.7, 5.0, 14.1)
            moon.cubicTo(8.2, 19.3, 15.9, 17.9, 17.1, 11.8)
            moon.cubicTo(11.1, 14, 8.6, 6.4, 13.7, 2.9)
            painter.drawPath(moon)

        return _line_icon(draw)

    @classmethod
    def lock_x(cls):
        with _painting() as (pix, p):
            _padlock(p, _accent_icon_color())
            _axis_letter(p, 'X')
        return QIcon(pix)

    @classmethod
    def lock_y(cls):
        with _painting() as (pix, p):
            _padlock(p, _accent_icon_color())
            _axis_letter(p, 'Y')
        return QIcon(pix)

    @classmethod
    def search(cls, color=None):
        """Leading magnifier for shared SearchField — stroke AA, not font glyph."""
        stroke = color or _muted_icon_color()

        def draw(p, size):
            # Optically center the lens; handle stays inside the square.
            lens = size * 0.58
            inset = (size - lens) * 0.38
            p.drawEllipse(QRectF(inset, inset, lens, lens))
            p.drawLine(
                QPointF(inset + lens * 0.72, inset + lens * 0.72),
                QPointF(size - size * 0.14, size - size * 0.14),
            )

        return _line_edit_action_icon(draw, color=stroke)

    @classmethod
    def clear_field(cls, color=None):
        """Trailing clear affordance: soft disc + crisp X (replaces Qt stock)."""
        fill = color or _muted_icon_color()

        def draw(p, size):
            margin = size * 0.12
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(fill))
            p.drawEllipse(QRectF(margin, margin, size - 2 * margin, size - 2 * margin))
            p.setPen(_pen(QColor(WORKSPACE_COLORS["WORKSPACE_ICON_CLEAR_FIELD_GLYPH"]), 1.45))
            p.setBrush(Qt.NoBrush)
            pad = size * 0.34
            p.drawLine(QPointF(pad, pad), QPointF(size - pad, size - pad))
            p.drawLine(QPointF(size - pad, pad), QPointF(pad, size - pad))

        return _line_edit_action_icon(draw, color=fill, filled=True)

    @classmethod
    def add_file(cls, color=None):
        def draw(p):
            p.drawRoundedRect(QRectF(4, 3, 10, 14), 2, 2)
            p.drawLine(QPointF(7, 7), QPointF(11, 7))
            p.drawLine(QPointF(7, 10), QPointF(11, 10))
            p.drawLine(QPointF(15, 10), QPointF(19, 10))
            p.drawLine(QPointF(17, 8), QPointF(17, 12))
        return _line_icon(draw, color or _accent_icon_color())

    @classmethod
    def file(cls):
        def draw(p):
            p.drawRoundedRect(QRectF(5, 3, 11, 14), 2, 2)
            p.drawLine(QPointF(8, 7), QPointF(13, 7))
            p.drawLine(QPointF(8, 10), QPointF(13, 10))
            p.drawLine(QPointF(8, 13), QPointF(11, 13))
        return _line_icon(draw, _muted_icon_color())

    @classmethod
    def edit_channels(cls):
        def draw(p):
            p.drawLine(QPointF(4, 6), QPointF(11, 6))
            p.drawLine(QPointF(15, 6), QPointF(18, 6))
            p.drawEllipse(QRectF(11, 4, 4, 4))
            p.drawLine(QPointF(4, 14), QPointF(7, 14))
            p.drawLine(QPointF(11, 14), QPointF(18, 14))
            p.drawEllipse(QRectF(7, 12, 4, 4))
        return _line_icon(draw, _neutral_icon_color())

    @classmethod
    def eye_open(cls):
        """Visible-channel glyph for the TimeDomain channel tree."""
        ink = QColor(CONTROL_ICON_COLORS["ICON_EYE_OPEN"])
        with _painting() as (pix, p):
            p.setPen(_pen(ink, 1.45))
            p.setBrush(Qt.NoBrush)
            eye = QPainterPath()
            eye.moveTo(3, 10)
            eye.cubicTo(6, 5, 14, 5, 17, 10)
            eye.cubicTo(14, 15, 6, 15, 3, 10)
            eye.closeSubpath()
            p.drawPath(eye)
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(ink))
            p.drawEllipse(QRectF(8, 8, 4, 4))
        return QIcon(pix)

    @classmethod
    def eye_closed(cls):
        """Hidden-channel glyph: quiet eye contour with an explicit slash."""
        with _painting() as (pix, p):
            p.setPen(_pen(_muted_icon_color(), 1.45))
            p.setBrush(Qt.NoBrush)
            p.drawArc(QRectF(4, 5, 12, 10), 200 * 16, 140 * 16)
            p.drawLine(QPointF(4, 4), QPointF(16, 16))
        return QIcon(pix)

    @classmethod
    def export(cls, color=None):
        def draw(p):
            p.drawLine(QPointF(10, 3), QPointF(10, 12))
            p.drawLine(QPointF(6, 8), QPointF(10, 12))
            p.drawLine(QPointF(14, 8), QPointF(10, 12))
            p.drawRoundedRect(QRectF(4, 14, 12, 4), 1.5, 1.5)
        return _line_icon(draw, color or _neutral_icon_color())

    @classmethod
    def expand_focus(cls, color=None):
        """Four corner brackets for UltraView temporary-focus / expand."""
        stroke = color or _accent_icon_color()

        def draw(p, size):
            p.setPen(_pen(stroke, 2.05))
            pad = size * 0.16
            arm = size * 0.32
            corners = (
                (pad, pad, pad + arm, pad, pad, pad + arm),
                (size - pad, pad, size - pad - arm, pad, size - pad, pad + arm),
                (pad, size - pad, pad + arm, size - pad, pad, size - pad - arm),
                (
                    size - pad,
                    size - pad,
                    size - pad - arm,
                    size - pad,
                    size - pad,
                    size - pad - arm,
                ),
            )
            for x, y, x_h, y_h, x_v, y_v in corners:
                p.drawLine(QPointF(x, y), QPointF(x_h, y_h))
                p.drawLine(QPointF(x, y), QPointF(x_v, y_v))

        return _line_edit_action_icon(draw, logical=16, color=stroke)

    @classmethod
    def batch(cls):
        """Task-queue glyph for batch processing."""
        with _painting() as (pix, p):
            p.setPen(_pen(_neutral_icon_color(), 1.45))
            p.setBrush(Qt.NoBrush)
            for y in (5, 10, 15):
                p.drawRoundedRect(QRectF(3, y - 1.6, 3.2, 3.2), 0.9, 0.9)
                p.drawLine(QPointF(8, y), QPointF(13.5, y))

            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(_neutral_icon_color()))
            play = QPainterPath()
            play.moveTo(15, 6.2)
            play.lineTo(18, 10)
            play.lineTo(15, 13.8)
            play.closeSubpath()
            p.drawPath(play)
        return QIcon(pix)

    @classmethod
    def mode_time(cls):
        def draw(p):
            path = QPainterPath()
            path.moveTo(3, 10)
            path.cubicTo(5, 3, 8, 17, 10, 10)
            path.cubicTo(12, 3, 15, 17, 17, 10)
            p.drawPath(path)
        return _line_icon(draw, _accent_icon_color())

    @classmethod
    def align_two_points(cls):
        """A shared instant with one arrow closing in from either side."""
        def draw(p):
            p.drawLine(QPointF(10, 2.5), QPointF(10, 17.5))
            for tip, tail in ((6.6, 1.8), (13.4, 18.2)):
                back = -2.6 if tip < 10 else 2.6
                y = 7. if tip < 10 else 13.
                p.drawLine(QPointF(tail, y), QPointF(tip, y))
                p.drawLine(QPointF(tip + back, y - 2.6), QPointF(tip, y))
                p.drawLine(QPointF(tip + back, y + 2.6), QPointF(tip, y))
        return _line_icon(draw, _neutral_icon_color())

    @classmethod
    def mode_fft(cls):
        def draw(p):
            p.drawLine(QPointF(4, 17), QPointF(16, 17))
            p.drawLine(QPointF(5, 17), QPointF(5, 8))
            p.drawLine(QPointF(9, 17), QPointF(9, 4))
            p.drawLine(QPointF(13, 17), QPointF(13, 11))
            p.drawLine(QPointF(17, 17), QPointF(17, 6))
        return _line_icon(draw, _accent_icon_color())

    @classmethod
    def mode_frf(cls):
        """Input -> transfer block -> output, legible at toolbar size."""
        with _painting() as (pix, p):
            p.setPen(_pen(_accent_icon_color(), 1.35))
            p.setBrush(Qt.NoBrush)
            p.drawLine(QPointF(2.5, 10), QPointF(6.0, 10))
            p.drawRoundedRect(QRectF(6.0, 5.5, 7.5, 9.0), 1.4, 1.4)
            font = QFont()
            font.setPointSizeF(6.0)
            font.setBold(True)
            p.setFont(font)
            p.drawText(QRectF(6.0, 5.5, 7.5, 9.0), Qt.AlignCenter, "H")
            p.drawLine(QPointF(13.5, 10), QPointF(17.5, 10))
            p.drawLine(QPointF(15.4, 7.9), QPointF(17.5, 10))
            p.drawLine(QPointF(15.4, 12.1), QPointF(17.5, 10))
        return QIcon(pix)

    @classmethod
    def mode_order(cls):
        def draw(p):
            for x in (4, 10, 16):
                for y in (4, 10, 16):
                    p.drawRect(QRectF(x, y, 3, 3))
        return _line_icon(draw, _accent_icon_color())

    @classmethod
    def mode_fft_time(cls):
        """Time-frequency glyph: stacked horizontal bands (frequency rows
        across time) — distinguishes from mode_fft (vertical bars) and
        mode_order (3x3 grid)."""
        def draw(p):
            # bottom axes (time x · freq y)
            p.drawLine(QPointF(3, 17), QPointF(17, 17))
            p.drawLine(QPointF(3, 3), QPointF(3, 17))
            # three horizontal bands at increasing intensity (drawn as dashes)
            p.drawLine(QPointF(5, 14), QPointF(16, 14))
            p.drawLine(QPointF(5, 10), QPointF(13, 10))
            p.drawLine(QPointF(5, 6), QPointF(15, 6))
        return _line_icon(draw, _accent_icon_color())

    @classmethod
    def mode_ultraview(cls):
        """Board of preview cards: 2×3 tiles, distinct from mode_order's 3×3."""
        def draw(p):
            for x in (3, 11):
                for y in (3, 9, 15):
                    p.drawRoundedRect(QRectF(x, y, 6, 4), 0.8, 0.8)
        return _line_icon(draw, _accent_icon_color())

    # Keep the public Icons factories and the standard theme-switch wrapper.
    ultraview_library = _ultraview_factory("library")
    ultraview_pin = _ultraview_factory("pin")
    ultraview_layout = _ultraview_factory("layout")
    ultraview_free_grid = _ultraview_factory("free_grid")
    ultraview_filter = _ultraview_factory("filter")
    ultraview_unplaced = _ultraview_factory("unplaced")
    ultraview_author_sticky = _ultraview_factory("author_sticky")
    ultraview_author_text = _ultraview_factory("author_text")
    ultraview_author_shapes = _ultraview_factory("author_shapes")
    ultraview_author_draw = _ultraview_factory("draw_pen")
    ultraview_draw_pen = _ultraview_factory("draw_pen")
    ultraview_draw_highlighter = _ultraview_factory("draw_highlighter")
    ultraview_draw_eraser = _ultraview_factory("draw_eraser")
    ultraview_author_select = _ultraview_factory("author_select")
    ultraview_author_laser = _ultraview_factory("author_laser")
    ultraview_author_connector = _ultraview_factory("author_connector")
    ultraview_display = _ultraview_factory("display")
    ultraview_overview = _ultraview_factory("overview")
    ultraview_fit = _ultraview_factory("fit")
    ultraview_fit_to_image = _ultraview_factory("fit_to_image")
    ultraview_reset_zoom = _ultraview_factory("reset_zoom")
    ultraview_zoom_out = _ultraview_factory("zoom_out")
    ultraview_zoom_in = _ultraview_factory("zoom_in")
    ultraview_help = _ultraview_factory("help")
    ultraview_add = _ultraview_factory("zoom_in")
    ultraview_open_source = _ultraview_factory("open_source")
    ultraview_remove_from_board = _ultraview_factory("remove_from_board")
    ultraview_sync = _ultraview_factory("sync")
    ultraview_move_to_tray = _ultraview_factory("unplaced")
    ultraview_time = _ultraview_factory("time")
    ultraview_fft = _ultraview_factory("fft")
    ultraview_fft_time = _ultraview_factory("fft_time")
    ultraview_order = _ultraview_factory("order")
    ultraview_frf = _ultraview_factory("frf")
    ultraview_focus = _ultraview_factory("focus")
    ultraview_more = _ultraview_factory("more")
    ultraview_trash = _ultraview_factory("trash")
    ultraview_copy = _ultraview_factory("copy")
    ultraview_stack = _ultraview_factory("stack")
    ultraview_export = _ultraview_factory("export")
    ultraview_lock = _ultraview_factory("lock")
    ultraview_unlock = _ultraview_factory("unlock")
    ultraview_alert = _ultraview_factory("alert")
    ultraview_align_left = _ultraview_factory("align_left")
    ultraview_align_center = _ultraview_factory("align_center")
    ultraview_align_right = _ultraview_factory("align_right")
    ultraview_align_top = _ultraview_factory("align_top")
    ultraview_align_middle = _ultraview_factory("align_middle")
    ultraview_align_bottom = _ultraview_factory("align_bottom")
    ultraview_list_style = _ultraview_factory("list_style")
    ultraview_link = _ultraview_factory("link")
    ultraview_label = _ultraview_factory("label")
    ultraview_route = _ultraview_factory("route")
    ultraview_start_head = _ultraview_factory("start_head")
    ultraview_end_head = _ultraview_factory("end_head")
    ultraview_corner = _ultraview_factory("corner")
    ultraview_distribute_h = _ultraview_factory("distribute_h")
    ultraview_distribute_v = _ultraview_factory("distribute_v")
    ultraview_bold = _ultraview_factory("bold")
    ultraview_italic = _ultraview_factory("italic")
    ultraview_underline = _ultraview_factory("underline")
    ultraview_chevron_down = _ultraview_factory("chevron_down")
    ultraview_chevron_right = _ultraview_factory("chevron_right")

    @classmethod
    def info(cls):
        """Plain circled i for an on-demand detail toggle."""
        def draw(p):
            p.drawEllipse(QRectF(3.5, 3.5, 13, 13))
            p.drawLine(QPointF(10, 9.4), QPointF(10, 13.2))
            p.drawPoint(QPointF(10, 6.7))

        return _line_icon(draw)

    @classmethod
    def cursor_reset(cls):
        def draw(p):
            p.drawLine(QPointF(10, 3), QPointF(10, 7))
            p.drawLine(QPointF(10, 13), QPointF(10, 17))
            p.drawLine(QPointF(3, 10), QPointF(7, 10))
            p.drawLine(QPointF(13, 10), QPointF(17, 10))
            p.drawEllipse(QRectF(6, 6, 8, 8))
        return _line_icon(draw, _neutral_icon_color())

    @classmethod
    def axis_lock(cls):
        with _painting() as (pix, p):
            _padlock(p, _neutral_icon_color())
        return QIcon(pix)

    @classmethod
    def copy_image(cls):
        """Two stacked rounded rectangles + small mountain glyph — 'copy chart
        as image' action."""
        with _painting() as (pix, p):
            # back card
            p.setPen(_pen(_muted_icon_color(), 1.3))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(2.5, 2.5, 11, 11), 1.6, 1.6)
            # front card filled white
            p.setPen(_pen(_accent_icon_color(), 1.4))
            p.setBrush(QBrush(QColor(WORKSPACE_COLORS["WORKSPACE_ICON_COPY_IMAGE_BG"])))
            p.drawRoundedRect(QRectF(6.5, 6.5, 11, 11), 1.6, 1.6)
            # tiny mountain inside front card
            p.setPen(_pen(_accent_icon_color(), 1.3))
            path = QPainterPath()
            path.moveTo(8, 15.5)
            path.lineTo(10.5, 12)
            path.lineTo(12, 13.5)
            path.lineTo(14, 11)
            path.lineTo(16, 15.5)
            p.drawPath(path)
            # sun dot
            p.setBrush(QBrush(_accent_icon_color()))
            p.setPen(Qt.NoPen)
            p.drawEllipse(QPointF(14.5, 9), 0.9, 0.9)
        return QIcon(pix)

    @classmethod
    def menu(cls, color=None):
        def draw(p):
            for y in (6, 10, 14):
                p.drawPoint(QPointF(10, y))
        icon = _line_icon(draw, color or _neutral_icon_color())
        return icon

    @classmethod
    def close_file(cls, *, active=False):
        # Tree delegates and keyboard focus can request the active glyph
        # explicitly even when the style paints in QIcon.Normal mode.
        normal = "ICON_CLOSE_ACTIVE" if active else "ICON_CLOSE_QUIET"
        icon = QIcon()
        for mode, key in ((QIcon.Normal, normal), (QIcon.Active, "ICON_CLOSE_ACTIVE")):
            with _painting() as (pix, p):
                p.setPen(_pen(QColor(CONTROL_ICON_COLORS[key]), 1.7))
                p.drawLine(QPointF(6, 6), QPointF(14, 14))
                p.drawLine(QPointF(14, 6), QPointF(6, 14))
            icon.addPixmap(pix, mode)
        return icon

    @classmethod
    def close_all(cls):
        with _painting() as (pix, p):
            p.setPen(Qt.NoPen)
            # two stacked red squares
            p.setBrush(QBrush(theme_qcolor(WORKSPACE_COLORS["WORKSPACE_ICON_CLOSE_ALL_FILL"], 110)))
            p.drawRoundedRect(QRectF(1, 5, 13, 13), 3, 3)
            p.setBrush(QBrush(_fault_icon_color()))
            p.drawRoundedRect(QRectF(6, 2, 13, 13), 3, 3)
            p.setPen(_pen(QColor(WORKSPACE_COLORS["WORKSPACE_ICON_CLOSE_ALL_GLYPH"]), 1.6))
            p.drawLine(QPointF(10, 6), QPointF(15, 11))
            p.drawLine(QPointF(15, 6), QPointF(10, 11))
        return QIcon(pix)

    @classmethod
    def subplot_rows(cls):
        """Two stacked waveforms in a 20 logical pixel viewport."""
        with _painting() as (pix, p):
            for y in (2.6, 10.9):
                p.setPen(_pen(_accent_icon_color(), 1.35))
                p.drawRoundedRect(QRectF(2.7, y, 14.6, 6.5), 1.7, 1.7)
                path = QPainterPath(QPointF(5.1, y + 4.1))
                path.cubicTo(6.2, y + 1.3, 7.3, y + 1.3, 8.4, y + 3.2)
                path.cubicTo(9.5, y + 5.1, 10.6, y + 5.1, 11.7, y + 3.2)
                path.cubicTo(12.8, y + 1.3, 13.8, y + 1.7, 14.9, y + 3.7)
                p.setPen(_pen(_accent_icon_color(), 1.2))
                p.drawPath(path)
        return QIcon(pix)

    @classmethod
    def plot(cls):
        with _painting() as (pix, p):
            p.setPen(_pen(_accent_icon_color(), 1.6))
            path = QPainterPath()
            path.moveTo(3, 15)
            path.lineTo(7, 9)
            path.lineTo(11, 12)
            path.lineTo(17, 4)
            p.drawPath(path)
            # axis baseline
            p.setPen(_pen(_neutral_icon_color(), 1.0))
            p.drawLine(QPointF(3, 17), QPointF(17, 17))
            p.drawLine(QPointF(3, 17), QPointF(3, 4))
        return QIcon(pix)

    @classmethod
    def annotate(cls, color=None):
        """Label + leader-line annotation icon.

        Geometry in 0..20 viewport:
          data-point circle at (3, 15) r=1.8
          leader line from (4.5, 13.5) to (10, 7.5)
          label rect (10, 3) × 8×8
          two text-lines inside the label rect
        """
        c = color or _neutral_icon_color()
        def draw(p):
            p.setPen(_pen(c, 1.45))
            p.setBrush(Qt.NoBrush)
            # data-point circle
            p.drawEllipse(QPointF(3, 15), 1.8, 1.8)
            # leader line
            p.drawLine(QPointF(4.5, 13.5), QPointF(10, 7.5))
            # label rectangle
            p.drawRoundedRect(QRectF(10, 3, 8, 8), 1.2, 1.2)
            # two short text lines inside
            p.drawLine(QPointF(12, 6), QPointF(16, 6))
            p.drawLine(QPointF(12, 8.5), QPointF(15, 8.5))
        return _line_icon(draw, c)

    @classmethod
    def cloud_download(cls):
        """Cloud outline + down arrow — 'get the latest version'."""
        def draw(p):
            cloud = QPainterPath()
            cloud.moveTo(6.0, 13.0)
            cloud.cubicTo(2.6, 13.0, 2.6, 8.6, 6.3, 8.4)
            cloud.cubicTo(6.7, 4.7, 12.4, 4.4, 13.2, 8.1)
            cloud.cubicTo(16.6, 7.9, 16.9, 12.7, 13.8, 13.0)
            cloud.lineTo(6.0, 13.0)
            p.drawPath(cloud)
            p.drawLine(QPointF(10.0, 9.5), QPointF(10.0, 16.8))
            p.drawLine(QPointF(7.4, 14.0), QPointF(10.0, 16.8))
            p.drawLine(QPointF(12.6, 14.0), QPointF(10.0, 16.8))
        return _line_icon(draw, _neutral_icon_color())

    @classmethod
    def panel_left(cls):
        """Sidebar-left icon: outer rect + left panel divider + left fill."""
        with _painting() as (pix, p):
            pen = _pen(QColor(WORKSPACE_COLORS["WORKSPACE_ICON_PANEL_GLYPH"]), 1.4)
            p.setPen(pen)
            # outer rect
            p.drawRoundedRect(QRectF(2, 2, 16, 16), 2, 2)
            # vertical divider at x=7
            p.drawLine(QPointF(7, 2), QPointF(7, 18))
            # left panel fill
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(theme_qcolor(WORKSPACE_COLORS["WORKSPACE_ICON_PANEL_FILL"], 60)))
            p.drawRect(QRectF(2, 2, 5, 16))
        return QIcon(pix)

    @classmethod
    def panel_right(cls):
        """Sidebar-right icon: outer rect + right panel divider + right fill."""
        with _painting() as (pix, p):
            pen = _pen(QColor(WORKSPACE_COLORS["WORKSPACE_ICON_PANEL_GLYPH"]), 1.4)
            p.setPen(pen)
            p.drawRoundedRect(QRectF(2, 2, 16, 16), 2, 2)
            p.drawLine(QPointF(13, 2), QPointF(13, 18))
            p.setPen(Qt.NoPen)
            p.setBrush(QBrush(theme_qcolor(WORKSPACE_COLORS["WORKSPACE_ICON_PANEL_FILL"], 60)))
            p.drawRect(QRectF(13, 2, 5, 16))
        return QIcon(pix)

    @classmethod
    def chevron_down(cls, color=None):
        """Two-stroke V opening downwards — 'expand this popup'.

        Drawn rather than typed: the ``"⌄"`` glyph rasterizes unevenly across
        the fallback fonts Qt picks for it. The stroke width matches the other
        line icons so the chevron sits at the same visual weight as the rest of
        the icon set. Callers control the rendered size via ``setIconSize``;
        the default ``#7b8798`` is the resting arrow color of the batch signal
        picker, with ``#354254`` passed in on hover.
        """
        def draw(p):
            p.drawLine(QPointF(5, 8), QPointF(10, 13))
            p.drawLine(QPointF(10, 13), QPointF(15, 8))
        return _line_icon(draw, color or _chevron_color())

    @classmethod
    def chevron_right(cls, color=None):
        """:meth:`chevron_down` rotated -90° — 'this section is collapsed'.

        Same stroke and same bounding box as its sibling so a disclosure
        control can swap between the two without the glyph shifting weight.
        """
        def draw(p):
            p.drawLine(QPointF(8, 5), QPointF(13, 10))
            p.drawLine(QPointF(13, 10), QPointF(8, 15))
        return _line_icon(draw, color or _chevron_color())

    @classmethod
    def chevron_up(cls, color=None):
        """Mirror of :meth:`chevron_down` — 'collapse this popup'."""

        def draw(p):
            p.drawLine(QPointF(5, 12), QPointF(10, 7))
            p.drawLine(QPointF(10, 7), QPointF(15, 12))
        return _line_icon(draw, color or _chevron_color())

    @classmethod
    def save_disk(cls):
        """Floppy-disk 'save' glyph (distinct from the export tray-arrow)."""
        def draw(p):
            body = QPainterPath()
            body.moveTo(4, 4)
            body.lineTo(13.5, 4)
            body.lineTo(16, 6.5)
            body.lineTo(16, 16)
            body.lineTo(4, 16)
            body.closeSubpath()
            p.drawPath(body)
            # top shutter slot
            p.drawRect(QRectF(7.5, 4, 4, 3))
            # bottom label panel
            p.drawRect(QRectF(6.5, 10.5, 7, 5.5))
        return _line_icon(draw, _neutral_icon_color())


def _follow_theme_unless_colored(method):
    """Build an uncolored ``Icons`` glyph lazily so it follows theme switches.

    Pass state options through to the factory on each rebuild. Without an
    explicit color the glyph reads its default from the running theme, so the result
    is a themed icon re-rendered after a switch. A caller-supplied color was
    already read by the caller; those call sites wrap themselves in
    ``themed_icon`` (``tests/ui_kit/test_themed_icon_sites.py``).
    """
    takes_options = len(inspect.signature(method).parameters) > 1

    @wraps(method)
    def build(cls, *args, **kwargs):
        if args or kwargs.get("color") is not None:
            return method(cls, *args, **kwargs)
        return themed_icon(partial(method, cls, **kwargs))

    return build if takes_options else wraps(method)(lambda cls: themed_icon(partial(method, cls)))


for _name, _member in list(vars(Icons).items()):
    if isinstance(_member, classmethod):
        setattr(Icons, _name, classmethod(_follow_theme_unless_colored(_member.__func__)))
del _name, _member


# =============================================================================
# QSS subcontrol-arrow icon cache (scheme B: qtawesome -> PNG -> QSS image:url)
# =============================================================================
#
# QSpinBox / QDoubleSpinBox / QComboBox subcontrols (::up-button /
# ::down-button / ::drop-down) render no platform-default glyph once any
# QSS rule customizes them. We supply our own arrows by rendering
# mdi6.menu-up / mdi6.menu-down via qtawesome to per-state PNG files,
# then referencing them from style.qss via ``image: url("...")``.
#
# The cache lives in ~/.mf4-analyzer-cache/icons/ so it persists across
# runs. Filenames embed an icon-name + color + pixel-size + qtawesome-
# version hash so a qtawesome upgrade or palette change forces
# regeneration without manual cleanup.
#
# Color palette (matches Precision Light):
#   rest      #475569   (slate-600 — visible at rest, low contrast)
#   hover     #1769e0   (interaction blue — primary accent)
#   press     #1349a8   (interaction blue darkened)
#   disabled  #cbd5e1   (slate-300 — greyed out)
#
# The QSS template in style.qss uses placeholders like
# ``{{ICON_SPIN_UP_REST}}`` that ``ensure_icon_cache`` substitutes at
# stylesheet-load time (see mf4_analyzer/ui_kit/stylesheet.py).

# Each entry: (placeholder_key, qtawesome_icon_name, color_hex)
def _arrow_roles():
    return (
        # Spin box up arrow
        ("ICON_SPIN_UP_REST",     "mdi6.menu-up",   CONTROL_ICON_COLORS, "CONTROL_ARROW_REST"),
        ("ICON_SPIN_UP_HOVER",    "mdi6.menu-up",   CONTROL_COLORS, "CONTROL_ACCENT"),
        ("ICON_SPIN_UP_PRESS",    "mdi6.menu-up",   CONTROL_ICON_COLORS, "CONTROL_ARROW_PRESSED"),
        ("ICON_SPIN_UP_DISABLED", "mdi6.menu-up",   CONTROL_ICON_COLORS, "CONTROL_ARROW_DISABLED"),
        # Spin box down arrow
        ("ICON_SPIN_DOWN_REST",     "mdi6.menu-down", CONTROL_ICON_COLORS, "CONTROL_ARROW_REST"),
        ("ICON_SPIN_DOWN_HOVER",    "mdi6.menu-down", CONTROL_COLORS, "CONTROL_ACCENT"),
        ("ICON_SPIN_DOWN_PRESS",    "mdi6.menu-down", CONTROL_ICON_COLORS, "CONTROL_ARROW_PRESSED"),
        ("ICON_SPIN_DOWN_DISABLED", "mdi6.menu-down", CONTROL_ICON_COLORS, "CONTROL_ARROW_DISABLED"),
        # Combo drop-down arrow (separate filenames so QSS can wire them
        # independently if we ever want a different combo glyph; today they
        # share mdi6.menu-down so the cached PNGs are byte-identical to spin
        # down's PNGs but live under their own filename hash).
        ("ICON_COMBO_DOWN_REST",     "mdi6.menu-down", CONTROL_ICON_COLORS, "CONTROL_ARROW_REST"),
        ("ICON_COMBO_DOWN_HOVER",    "mdi6.menu-down", CONTROL_COLORS, "CONTROL_ACCENT"),
        ("ICON_COMBO_DOWN_PRESS",    "mdi6.menu-down", CONTROL_ICON_COLORS, "CONTROL_ARROW_PRESSED"),
        ("ICON_COMBO_DOWN_DISABLED", "mdi6.menu-down", CONTROL_ICON_COLORS, "CONTROL_ARROW_DISABLED"),
        # Checkbox indicator glyphs
        ("ICON_CHECKBOX_CHECKED",          "mdi6.check", CONTROL_ROLE_COLORS, "CONTROL_CHECK_MARK"),
        ("ICON_CHECKBOX_CHECKED_DISABLED", "mdi6.check", CONTROL_ICON_COLORS, "CONTROL_CHECK_DISABLED_INK"),
    )


def _arrow_specs():
    return tuple((token, icon, colors[role]) for token, icon, colors, role in _arrow_roles())


QSS_ICON_KEYS = frozenset(key for key, _icon, _colors, _role in _arrow_roles())

# Logical (CSS pixel) icon size. The actual rendered PNG is scaled up by
# devicePixelRatio so the QSS ``image:`` rule still resolves to a crisp
# 12-logical-px glyph on HiDPI screens.
_LOGICAL_ARROW_PX = 12
_PACKAGED_FALLBACK_RENDER_PX = 24
_PACKAGED_FALLBACK_DIR = Path(__file__).resolve().parent / "resources" / "qss_icons"


def packaged_fallback_dir(theme_id: str | None = None) -> Path:
    """Read-only fallback folder for ``theme_id`` (default: the active theme).

    Precision Light keeps the original ``qss_icons`` folder; every other theme
    has its own subfolder, because the glyph colors come from that theme's
    ``_arrow_specs`` values (graphite spec §3.6).
    """
    if theme_id is None:
        theme_id = active_theme_name()
    if theme_id == "precision_light":
        return _PACKAGED_FALLBACK_DIR
    return _PACKAGED_FALLBACK_DIR / theme_id


class IconFallbackResourceError(RuntimeError):
    """A mandatory, bundled QSS icon resource is absent or unreadable.

    This is deliberately not a cache failure. A frozen build without these
    static fallbacks is incomplete, so callers must allow it to surface rather
    than starting with invisible QSS subcontrols.
    """


class _IconCacheFilesystemError(RuntimeError):
    """Known filesystem failure while reading or writing the optional cache."""


def _qss_path(path: Path) -> str:
    """Return the forward-slash path Qt's Windows QSS parser requires."""
    return str(path).replace("\\", "/")


def _fallback_filename(placeholder: str) -> str:
    """Stable static-resource filename derived from an ``_arrow_specs`` key."""
    return f"{placeholder.lower()}.png"


def _png_status(path: Path) -> str:
    """Classify one PNG without treating a nonempty file as automatically valid."""
    try:
        if not path.is_file():
            return "missing"
        if path.stat().st_size <= 0:
            return "empty"
    except OSError as exc:
        raise _IconCacheFilesystemError(str(path)) from exc

    reader = QImageReader(str(path), b"png")
    if not reader.canRead():
        return "undecodable"
    image = reader.read()
    if image.isNull() or image.width() <= 0 or image.height() <= 0:
        return "undecodable"
    return "valid"


def packaged_icon_fallback_paths() -> dict[str, str]:
    """Return validated, read-only fallbacks for every generated QSS glyph.

    The files are a release resource rather than a best-effort cache. They are
    generated by :func:`generate_packaged_icon_fallbacks` from
    ``_arrow_specs`` and collected in both Windows flavors. A missing or
    corrupt file therefore raises a visible release-resource error so a smoke
    test cannot pass with unresolved/invisible QSS images.
    """
    paths: dict[str, str] = {}
    failures: list[str] = []
    seen: set[str] = set()
    for placeholder, _icon_name, _color in _arrow_specs():
        if placeholder in seen:
            raise RuntimeError(f"duplicate QSS icon placeholder: {placeholder}")
        seen.add(placeholder)
        path = packaged_fallback_dir() / _fallback_filename(placeholder)
        try:
            status = _png_status(path)
        except _IconCacheFilesystemError as exc:
            failures.append(f"{placeholder} ({exc.__cause__!r})")
            continue
        if status != "valid":
            failures.append(f"{placeholder} ({status}: {path})")
            continue
        paths[placeholder] = _qss_path(path)
    if failures:
        detail = "; ".join(failures)
        raise IconFallbackResourceError(
            "release-resource failure: packaged QSS icon fallback is missing "
            f"or invalid: {detail}",
        )
    return paths


def _cache_icon_path(
    out_dir: Path,
    icon_name: str,
    color: str,
    size_px: int,
    qta_version: str,
) -> Path:
    color_slug = color.lstrip("#").lower()
    return out_dir / (
        f"{icon_name.replace('.', '_')}_{color_slug}_{size_px}_qta{qta_version}.png"
    )


def _cache_fallback_diagnostic(
    placeholder: str,
    stage: str,
    detail: object,
) -> None:
    """Record known cache degradation without allowing a retry log storm."""
    throttled(
        _LOGGER,
        f"qss_icon_cache_{stage}",
        logging.WARNING,
        "QSS icon cache fallback (%s) for %s; using packaged resource: %r",
        stage,
        placeholder,
        detail,
    )


def _icon_cache_dir():
    """Return (and create if missing) the per-user icon cache directory."""
    out = Path.home() / ".mf4-analyzer-cache" / "icons" / active_theme_name()
    out.mkdir(parents=True, exist_ok=True)
    return out


def generate_packaged_icon_fallbacks(output_dir: Path | None = None) -> dict[str, Path]:
    """Generate static fallback PNGs directly from ``_arrow_specs``.

    This maintenance-only helper is intentionally never called during app
    startup: production treats these as read-only release resources. Run it
    with the project Qt/qtawesome environment when updating a glyph definition,
    then commit the emitted ``mf4_analyzer/ui_kit/resources/qss_icons`` files.
    """
    app = QApplication.instance()
    if app is None:
        raise RuntimeError(
            "generate_packaged_icon_fallbacks() requires an existing QApplication",
        )
    import qtawesome as qta

    target_dir = Path(output_dir) if output_dir is not None else packaged_fallback_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    generated: dict[str, Path] = {}
    for placeholder, icon_name, color in _arrow_specs():
        pixmap = qta.icon(icon_name, color=color).pixmap(
            _PACKAGED_FALLBACK_RENDER_PX,
            _PACKAGED_FALLBACK_RENDER_PX,
        )
        if pixmap.isNull():
            raise IconFallbackResourceError(
                f"could not generate packaged QSS fallback for {placeholder}: null pixmap",
            )
        path = target_dir / _fallback_filename(placeholder)
        if not pixmap.save(str(path), "PNG"):
            raise IconFallbackResourceError(
                f"could not save packaged QSS fallback for {placeholder}: {path}",
            )
        if _png_status(path) != "valid":
            raise IconFallbackResourceError(
                f"generated packaged QSS fallback is not decodable: {path}",
            )
        generated[placeholder] = path
    return generated


def ensure_icon_cache():
    """Generate per-state subcontrol arrow PNGs and return placeholder map.

    Returns a dict mapping QSS placeholder keys (e.g. ``"ICON_SPIN_UP_REST"``)
    to absolute filesystem paths of the corresponding cached PNG files. The
    paths are forward-slash normalized; QSS ``image: url("...")`` on Windows
    rejects backslashes silently, so callers feeding these into a stylesheet
    can use the path verbatim.

    Behavior:

    * Cache directory is ``~/.mf4-analyzer-cache/icons/<theme>/``. PNG filenames
      embed (icon_name, color_hex, pixel_size, qtawesome.__version__) so a
      qtawesome upgrade or palette change automatically re-generates without
      manual invalidation.
    * Existing decodable PNGs are reused without rewriting (skip path).
    * Renders at ``devicePixelRatio * _LOGICAL_ARROW_PX`` and calls
      ``setDevicePixelRatio`` on the saved pixmap so HiDPI screens get crisp
      output without QSS having to know about scale factors.
    * Known cache/read/write failures plus qtawesome font-registration and
      font-resource IO failures choose one validated, read-only packaged
      fallback per icon and emit a rate-limited diagnostic. Missing/corrupt
      packaged fallbacks are release-resource failures and deliberately
      propagate.

    **Ordering constraint**: must be called AFTER ``QApplication`` has been
    constructed. qtawesome lazy-loads its icon font and emits
    ``UserWarning: You need to have a running QApplication`` if invoked
    pre-app; the rendered pixmap also depends on the screen's
    devicePixelRatio which is only known once QApplication exists.
    """
    import time

    app = QApplication.instance()
    if app is None:
        # Fail loud — wiring this before QApplication is a programmer error.
        raise RuntimeError(
            "ensure_icon_cache() requires an existing QApplication; call "
            "after QApplication(sys.argv).",
        )

    # Validate the release resource first. Cache failures can be downgraded,
    # but a missing frozen/package fallback must fail loud instead of leaving
    # QSS's ``image: url(...)`` glyphs unresolved.
    fallback_paths = packaged_icon_fallback_paths()

    # Lazy-import qtawesome so module-level imports of icons.py do not pay
    # the qtawesome font-load cost when only the QPainter Icons class is
    # used (the existing usage path). Its absence is an explicit optional
    # renderer/resource failure, not a reason to remove the QSS glyphs.
    try:
        import qtawesome as qta
    except ImportError as exc:
        for placeholder, _icon_name, _color in _arrow_specs():
            _cache_fallback_diagnostic(placeholder, "qtawesome_import", exc)
        return fallback_paths

    try:
        qta_version = qta.__version__
    except AttributeError:
        # Defensive: fall back to a stable string so cache filenames are
        # still deterministic even if qtawesome stops exposing __version__.
        qta_version = "unknown"

    ratio = app.devicePixelRatio() or 1.0
    if ratio < 1.0:
        ratio = 1.0
    size_px = int(round(_LOGICAL_ARROW_PX * ratio))

    try:
        out_dir = _icon_cache_dir()
    except OSError as exc:
        for placeholder, _icon_name, _color in _arrow_specs():
            _cache_fallback_diagnostic(placeholder, "cache_directory", exc)
        return fallback_paths
    paths = {}
    generated = 0
    t0 = time.perf_counter()
    # A failed lazy qtawesome font load leaves its singleton uninitialized, so
    # retrying the same load for every QSS glyph adds work without improving
    # recovery. Preserve the precise, known failure and still resolve every
    # placeholder independently to its validated bundled resource.
    renderer_failure: Exception | None = None
    renderer_failure_stage: str | None = None

    for placeholder, icon_name, color in _arrow_specs():
        out_path = _cache_icon_path(out_dir, icon_name, color, size_px, qta_version)
        try:
            status = _png_status(out_path)
        except _IconCacheFilesystemError as exc:
            _cache_fallback_diagnostic(placeholder, "cache_read_io", exc.__cause__)
            paths[placeholder] = fallback_paths[placeholder]
            continue

        if status == "valid":
            # The healthy-cache path deliberately leaves bytes and timestamps
            # untouched so current visuals and cache-hit behavior are stable.
            paths[placeholder] = _qss_path(out_path)
            continue
        if status != "missing":
            _cache_fallback_diagnostic(placeholder, "cache_decode", status)

        # Let configuration/programming errors from qtawesome propagate. Only
        # its documented font failure and an OS error while reading its font
        # resource are expected runtime degradation paths here.
        if renderer_failure is not None:
            _cache_fallback_diagnostic(
                placeholder,
                renderer_failure_stage or "renderer_resource",
                renderer_failure,
            )
            paths[placeholder] = fallback_paths[placeholder]
            continue
        try:
            pix = qta.icon(icon_name, color=color).pixmap(size_px, size_px)
        except qta.FontError as exc:
            renderer_failure = exc
            renderer_failure_stage = "renderer_font"
            _cache_fallback_diagnostic(placeholder, renderer_failure_stage, exc)
            paths[placeholder] = fallback_paths[placeholder]
            continue
        except OSError as exc:
            renderer_failure = exc
            renderer_failure_stage = "renderer_resource_io"
            _cache_fallback_diagnostic(placeholder, renderer_failure_stage, exc)
            paths[placeholder] = fallback_paths[placeholder]
            continue
        if pix.isNull():
            _cache_fallback_diagnostic(placeholder, "renderer_null_pixmap", icon_name)
            paths[placeholder] = fallback_paths[placeholder]
            continue
        pix.setDevicePixelRatio(ratio)
        try:
            saved = pix.save(str(out_path), "PNG")
        except OSError as exc:
            _cache_fallback_diagnostic(placeholder, "cache_write_io", exc)
            paths[placeholder] = fallback_paths[placeholder]
            continue
        if not saved:
            _cache_fallback_diagnostic(placeholder, "cache_save_false", out_path)
            paths[placeholder] = fallback_paths[placeholder]
            continue
        try:
            saved_status = _png_status(out_path)
        except _IconCacheFilesystemError as exc:
            _cache_fallback_diagnostic(placeholder, "cache_write_io", exc.__cause__)
            paths[placeholder] = fallback_paths[placeholder]
            continue
        if saved_status != "valid":
            _cache_fallback_diagnostic(placeholder, "cache_decode", saved_status)
            paths[placeholder] = fallback_paths[placeholder]
            continue

        generated += 1
        paths[placeholder] = _qss_path(out_path)

    if generated:
        elapsed = time.perf_counter() - t0
        # Use stderr-style print rather than logging so it shows up in the
        # console even before any logging.basicConfig has run.
        print(
            f"[mf4_analyzer.ui_kit.icons] generated {generated}/"
            f"{len(QSS_ICON_KEYS)} subcontrol-arrow PNGs in {elapsed:.2f}s "
            f"(cache: {out_dir})",
        )

    return paths


def render_qss_template(template_text, icon_paths):
    """Substitute ``{{KEY}}`` placeholders in a QSS string with icon paths.

    Parameters
    ----------
    template_text : str
        Raw QSS source that may contain ``{{ICON_*}}`` placeholders.
    icon_paths : dict[str, str]
        Mapping from placeholder key (without braces) to absolute icon
        path. Use the return value of :func:`ensure_icon_cache`.

    Returns
    -------
    str
        Stylesheet with all known placeholders replaced. Unknown
        placeholders are left untouched (Qt will silently drop ``image:``
        rules pointing to nonexistent files; this is preferable to a hard
        failure when adding new placeholders incrementally).
    """
    out = template_text
    for key, path in icon_paths.items():
        out = out.replace("{{" + key + "}}", path)
    return out
