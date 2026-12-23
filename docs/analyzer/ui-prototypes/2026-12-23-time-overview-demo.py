"""时域全程缩略条 demo：真实主窗口 + PyQt5 自绘控件，不改产品代码。

运行（仓库根目录）：
    PYTHONPATH=. .venv/bin/python docs/analyzer/ui-prototypes/2026-12-23-time-overview-demo.py
可加数据文件路径打开自己的数据；加 --theme graphite 看深色。
设置写在临时目录，不影响本机的 TraceLab 偏好。

联动只有一个来源：图面的横坐标范围。
    拖缩略条 → 图面 → 开始/结束        （后一段是产品已有的联动）
    缩放/平移图面 → 缩略条 + 开始/结束
    指定范围下改开始/结束 → 图面 → 缩略条（demo 新增，产品现在改了数字图面不动）

demo 只接左侧（主）图面；横坐标换成通道时缩略条停用。
"""
import argparse
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

import numpy as np

if __package__ in (None, ""):
    sys.path.append(str(Path(__file__).resolve().parents[3]))

from PyQt5 import QtCore, sip
from PyQt5.QtCore import QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget


class OverviewStrip(QWidget):
    """整段曲线 + 当前视窗框。只持有显示数据，不知道主窗口。"""

    span_requested = pyqtSignal(float, float)
    drag_started = pyqtSignal()
    drag_finished = pyqtSignal()
    full_requested = pyqtSignal()

    EDGE_PX = 5          # 边缘可抓的宽度
    MIN_WINDOW_PX = 8    # 放得很大时，框也至少画这么宽
    MIN_FRACTION = 1e-5  # 最窄能拖到整段的多少

    def __init__(self, colors, parent=None):
        super().__init__(parent)
        self._colors = colors
        self._t = self._y = None
        self._color = "#416F62"
        self._extent = self._window = self._plotted = None
        self._poly, self._poly_width = None, 0
        self._drag = None
        self.setMinimumHeight(52)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("全程缩略条")
        self.setToolTip("拖框移动，拖两边改长度，点空白处跳过去。\n滚轮缩放，双击看全部，←/→ 移动。")

    # ---- data in ----
    def set_curve(self, t, y, color, extent):
        self._t, self._y, self._color, self._extent = t, y, color, extent
        self._poly = None
        self.setEnabled(extent is not None)
        self.update()

    def set_window(self, lo, hi):
        self._window = (float(lo), float(hi))
        self.update()

    def set_plotted(self, span):
        """已绘出的范围；之外的部分变灰（指定范围绘图后，图里没有那些点）。"""
        self._plotted = span
        self.update()

    # ---- geometry ----
    def _x(self, t):
        lo, hi = self._extent
        return (t - lo) / (hi - lo) * self.width()

    def _t_at(self, x):
        lo, hi = self._extent
        return lo + x / max(1, self.width()) * (hi - lo)

    def _window_rect(self):
        a, b = (min(max(self._x(v), 0.0), self.width()) for v in self._window)
        if b - a < self.MIN_WINDOW_PX:
            mid = min(max((a + b) / 2, self.MIN_WINDOW_PX / 2),
                      self.width() - self.MIN_WINDOW_PX / 2)
            a, b = mid - self.MIN_WINDOW_PX / 2, mid + self.MIN_WINDOW_PX / 2
        return QRectF(a, 1, b - a, self.height() - 2)

    def _polygon(self):
        if self._poly is None or self._poly_width != self.width():
            from mf4_analyzer.signal.envelope import build_envelope

            self._poly_width = self.width()
            t, y = build_envelope(self._t, self._y, xlim=self._extent, pixel_width=self.width())
            ok = np.isfinite(t) & np.isfinite(y)
            t, y = t[ok], y[ok]
            self._poly = QPolygonF()
            if len(y):
                lo, hi = float(y.min()), float(y.max())
                scale = (self.height() - 12) / (hi - lo) if hi > lo else 0
                base = self.height() - 6 if scale else self.height() / 2
                self._poly = QPolygonF([
                    QPointF(self._x(a), base - (b - lo) * scale) for a, b in zip(t, y)
                ])
        return self._poly

    # ---- paint ----
    def paintEvent(self, _event):  # noqa: N802 - Qt override
        p = QPainter(self)
        frame = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        p.setPen(QPen(QColor(self._colors["edge"])))
        p.setBrush(QColor(self._colors["bg"]))
        p.drawRoundedRect(frame, 5, 5)
        if self._extent is None or self._t is None:
            p.setPen(QColor(self._colors["muted"]))
            p.drawText(self.rect(), Qt.AlignCenter, "绘图后显示整段曲线")
            return
        p.setPen(QPen(QColor(self._color), 1))
        p.drawPolyline(self._polygon())
        p.setPen(Qt.NoPen)
        veil = QColor(self._colors["bg"])
        if self._plotted is not None:
            veil.setAlpha(205)
            left, right = self._x(self._plotted[0]), self._x(self._plotted[1])
            if left > 1:
                p.fillRect(QRectF(1, 1, left - 1, self.height() - 2), veil)
            if right < self.width() - 1:
                p.fillRect(QRectF(right, 1, self.width() - 1 - right, self.height() - 2), veil)
        if self._window is None:
            return
        rect = self._window_rect().adjusted(.5, .5, -.5, -.5)
        accent = QColor(self._colors["accent"])
        wash = QColor(accent)
        wash.setAlpha(38)
        p.setPen(QPen(accent, 1.4 if self.hasFocus() else 1))
        p.setBrush(wash)
        p.drawRoundedRect(rect, 3, 3)
        if rect.width() > 26:
            p.setPen(QPen(accent, 2))
            for x in (rect.left() + 4, rect.right() - 4):
                p.drawLine(QPointF(x, rect.center().y() - 5), QPointF(x, rect.center().y() + 5))

    # ---- interaction ----
    def _limits(self):
        return self._plotted or self._extent

    def _request(self, lo, hi):
        """平移时保持长度，越界就贴边。"""
        a, b = self._limits()
        width = min(hi - lo, b - a)
        lo = min(max(lo, a), b - width)
        self.span_requested.emit(lo, lo + width)

    def _hit(self, x):
        rect = self._window_rect()
        inside = rect.left() <= x <= rect.right()
        # 框很窄时，里面全部用来移动，边缘从框外抓。
        inner = self.EDGE_PX if rect.width() > 4 * self.EDGE_PX else 0
        if rect.left() - self.EDGE_PX <= x < rect.left() + inner:
            return "lo"
        if rect.right() - inner < x <= rect.right() + self.EDGE_PX:
            return "hi"
        return "move" if inside else "jump"

    def _ready(self):
        return self._extent is not None and self._window is not None

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() != Qt.LeftButton or not self._ready():
            return
        x, kind = event.x(), self._hit(event.x())
        self.drag_started.emit()
        if kind == "jump":
            half = (self._window[1] - self._window[0]) / 2
            t = self._t_at(x)
            self._request(t - half, t + half)
            kind = "move"
        self._drag = (kind, self._t_at(x), self._window)
        self.setCursor(Qt.ClosedHandCursor if kind == "move" else Qt.SizeHorCursor)

    def mouseMoveEvent(self, event):  # noqa: N802
        if not self._ready():
            return
        if self._drag is None:
            self.setCursor({"lo": Qt.SizeHorCursor, "hi": Qt.SizeHorCursor,
                            "move": Qt.OpenHandCursor}.get(self._hit(event.x()), Qt.PointingHandCursor))
            return
        kind, start, (lo, hi) = self._drag
        delta = self._t_at(event.x()) - start
        if kind == "move":
            self._request(lo + delta, hi + delta)
            return
        a, b = self._limits()
        least = (self._extent[1] - self._extent[0]) * self.MIN_FRACTION
        if kind == "lo":
            self.span_requested.emit(min(max(lo + delta, a), hi - least), hi)
        else:
            self.span_requested.emit(lo, max(min(hi + delta, b), lo + least))

    def mouseReleaseEvent(self, event):  # noqa: N802
        if self._drag is not None and event.button() == Qt.LeftButton:
            self._drag = None
            self.setCursor(Qt.OpenHandCursor)
            self.drag_finished.emit()

    def mouseDoubleClickEvent(self, event):  # noqa: N802
        # Qt 的第二次按下只发双击事件，第一次按下已经由它的松开收尾。
        if event.button() == Qt.LeftButton and self._ready():
            self.full_requested.emit()

    def wheelEvent(self, event):  # noqa: N802
        steps = event.angleDelta().y() / 120
        if not self._ready() or not steps:
            return event.ignore()
        lo, hi = self._window
        a, b = self._limits()
        t = min(max(self._t_at(event.pos().x()), lo), hi)
        k = 0.8 ** steps
        width = max((hi - lo) * k, (b - a) * self.MIN_FRACTION)
        self._request(t - (t - lo) / (hi - lo) * width, t + (hi - t) / (hi - lo) * width)
        event.accept()

    def keyPressEvent(self, event):  # noqa: N802
        step = {Qt.Key_Left: -.1, Qt.Key_Right: .1, Qt.Key_PageUp: -1, Qt.Key_PageDown: 1}.get(event.key())
        if step is None or not self._ready():
            return super().keyPressEvent(event)
        lo, hi = self._window
        self._request(lo + step * (hi - lo), hi + step * (hi - lo))


class OverviewLink(QWidget):
    """把缩略条接到主窗口：图面范围是唯一的真值。"""

    def __init__(self, window):
        from mf4_analyzer.ui_kit.themes import active

        top = window.inspector.top
        super().__init__(top.range_card())
        self.window_, self.canvas, self.top = window, window.canvas_time, top
        surface = active.SURFACE_COLORS
        self.strip = OverviewStrip(dict(
            bg=surface["SURFACE_MUTED_FILL"], edge=surface["SURFACE_PANEL_EDGE"],
            muted=surface["SURFACE_CAPTION_TEXT"],
            accent=active.page_accent_colors("time").ink,
        ), self)
        self.name = QToolButton(self)
        self.name.setAutoRaise(True)
        self.name.setToolTip("点一下，换一条曲线来显示整段")
        self.name.setStyleSheet("QToolButton{border:none;background:transparent;padding:0;margin-left:-3px}")
        self.span = QLabel(self)
        for w in (self.name, self.span):
            font = w.font()
            font.setPixelSize(11)
            w.setFont(font)
        self.span.setStyleSheet(f"color:{surface['SURFACE_CAPTION_TEXT']};background:transparent")
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.addWidget(self.name)
        head.addStretch(1)
        head.addWidget(self.span)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 4)
        lay.setSpacing(3)
        lay.addLayout(head)
        lay.addWidget(self.strip)
        top.range_card_layout().insertWidget(1, self)  # 开始/结束 的正下方

        self._pick, self._rows, self._wanted, self._vb = 0, [], None, None
        # 一帧里来多少次鼠标移动，图面和数字都只更新一次。
        self._apply = QTimer(self, interval=0, singleShot=True, timeout=self._push)
        self._live = QTimer(self, interval=0, singleShot=True, timeout=self._follow)
        self.strip.span_requested.connect(self._want)
        # 拖动期间走画布自己的鼠标平移状态：只移坐标，松手后再细化曲线。
        self.strip.drag_started.connect(self.canvas._begin_view_interaction)
        self.strip.drag_finished.connect(self._release)
        self.strip.full_requested.connect(self._show_all)
        self.name.clicked.connect(self._next_curve)
        self.canvas.xrange_changed.connect(self._on_chart_range)
        self.canvas.chart_rebuilt.connect(self.reload)
        top.range_edited.connect(self._on_typed_range)
        self.reload()

    # ---- strip → chart ----
    def _show_all(self):
        self._wanted = None
        self.canvas.reset_view_to_data_extents()

    def _want(self, lo, hi):
        self._wanted = (lo, hi)
        self.strip.set_window(lo, hi)
        self._apply.start()

    def _push(self):
        if self._wanted is not None:
            span, self._wanted = self._wanted, None
            self.canvas._primary_xaxis_ax.set_xlim(*span)
            self._live.stop()
            self._follow()  # 数字与图面同一帧更新

    def _release(self):
        self._push()
        self.canvas._end_view_interaction()

    # ---- chart / fields → strip ----
    def _bind_axis(self):
        """xrange_changed 要等停手才发；实时跟随直接听主坐标轴。"""
        axis = self.canvas._primary_xaxis_ax
        vb = axis.view_box if axis is not None else None
        if vb is self._vb:
            return
        if self._vb is not None and not sip.isdeleted(self._vb):
            self._vb.sigXRangeChanged.disconnect(self._on_axis_moved)
        self._vb = vb
        if vb is not None:
            vb.sigXRangeChanged.connect(self._on_axis_moved)

    def _on_axis_moved(self, *_args):
        self._live.start()

    def _follow(self):
        span = self.canvas.get_visible_xlim()
        if span is not None and self._rows:
            self._on_chart_range(*span)
            self.window_._sync_time_range_inputs_from_visible_xlim(span)

    def _on_chart_range(self, lo, hi):
        if self._wanted is None:
            self.strip.set_window(lo, hi)
        self.span.setText(f"{hi - lo:.4g} s / 共 {self._total():.4g} s")

    def _on_typed_range(self, lo, hi):
        if self.window_.chart_stack.current_mode() == "time" and self._rows and hi > lo:
            self.canvas.set_xlim(lo, hi)

    # ---- data ----
    def _total(self):
        extent = self.strip._extent
        return extent[1] - extent[0] if extent else 0.0

    def _next_curve(self):
        self._pick += 1
        self.reload()

    def _collect(self):
        """勾选且可见的曲线。优先用文件里的整段，不受指定范围绘图裁剪。"""
        rows = []
        for fid, channel, color in self.window_.channel_list.get_visible_checked_channels():
            fd = self.window_.files.get(fid)
            data = getattr(fd, "data", None)
            t = getattr(fd, "time_array", None)
            if data is not None and t is not None and channel in data and len(t) == len(data) > 1:
                rows.append((channel, np.asarray(t, float), data[channel].to_numpy(dtype=float), color))
        if not rows:  # 原生多采样率等没有公共时间轴的来源：退回图里已有的点
            for _key, name, (t, y, color, _unit) in self.canvas.channel_data.composite_items():
                if len(t) > 1:
                    rows.append((name, np.asarray(t, float), np.asarray(y, float), color))
        return rows

    def reload(self):
        from mf4_analyzer.ui.data_color import display_data_color

        self._bind_axis()
        self._rows = [] if self.top.xaxis_mode() == "channel" else self._collect()
        if not self._rows:
            self.strip.set_curve(None, None, "#888888", None)
            self.name.setText("全程")
            self.span.clear()
            return
        extent = (min(r[1][0] for r in self._rows), max(r[1][-1] for r in self._rows))
        name, t, y, color = self._rows[self._pick % len(self._rows)]
        self.strip.set_curve(t, y, display_data_color(color), extent)
        self.name.setText(f"全程 · {name}")
        plotted = self.canvas.get_data_x_union()
        slack = (extent[1] - extent[0]) * 1e-3
        cut = plotted and (plotted[0] > extent[0] + slack or plotted[1] < extent[1] - slack)
        self.strip.set_plotted(plotted if cut else None)
        span = self.canvas.get_visible_xlim()
        if span is not None:
            self._on_chart_range(*span)


# ---- demo host ----

def sample_frame(seconds=120, fs=1000):
    """模拟的 EPS 台架记录：前后静止，中间几段转向，第 71 秒有一次冲击。"""
    import pandas as pd

    t = np.arange(seconds * fs) / fs
    rng = np.random.default_rng(3)
    gate = np.interp(t, [0, 12, 16, 40, 44, 52, 56, 92, 97, 120], [0, 0, 1, 1, .15, .15, .7, .7, 0, 0])
    angle = 180 * gate * np.sin(2 * np.pi * .35 * t)
    rate = np.gradient(angle, 1 / fs)
    torque = 2.6 * np.tanh(rate / 60) + angle / 90 + .06 * rng.standard_normal(t.size)
    torque += 5 * np.exp(-((t - 71) / .02) ** 2)
    return pd.DataFrame({
        "Time": t, "方向盘扭矩": torque, "方向盘转角": angle,
        "电机转速": rate * 3.4 + 4 * rng.standard_normal(t.size),
        "电机扭矩": .55 * torque + .03 * rng.standard_normal(t.size),
    })


def register_sample(window, folder):
    path = Path(folder) / "模拟数据.csv"
    frame = sample_frame()
    path.write_text("placeholder", encoding="utf-8")
    window._register_file_data(
        str(path), frame, list(frame.columns),
        {"方向盘扭矩": "Nm", "方向盘转角": "°", "电机转速": "rpm", "电机扭矩": "Nm"})
    fid = next(iter(window.files))
    window._on_source_load_finished([fid])
    window.navigator.set_checked_channels([(fid, c) for c in ("方向盘扭矩", "方向盘转角", "电机转速")])
    window.plot_time()


def build(app_args, folder, theme="precision_light"):
    """返回 (app, window, link)。theme 必须在导入界面之前选。"""
    from mf4_analyzer.theme_choice import select_theme

    select_theme(theme)
    import qtawesome  # noqa: F401 - 与正式启动一致，先注册字体
    from mf4_analyzer.qt_app_support import configure_high_dpi

    configure_high_dpi()
    from PyQt5.QtWidgets import QApplication
    from mf4_analyzer.ui_kit import load_stylesheet, setup_chinese_font
    from mf4_analyzer.ui_kit.glass_tooltip import install_glass_tooltips

    setup_chinese_font()
    app = QApplication(app_args)
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    apply_global_chart_font(app)
    app.setStyle("Fusion")
    load_stylesheet(app)
    install_glass_tooltips(app)
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    window._prompt_unsaved_project = lambda: "discard"
    window.setWindowTitle("TraceLab · 全程缩略条 demo")
    window.resize(1400, 860)
    window.show()
    return app, window, OverviewLink(window)


def isolated_settings(folder):
    class Settings(QtCore.QSettings):
        def __init__(self, *_args, **_kwargs):
            super().__init__(str(Path(folder) / "settings.ini"), self.IniFormat)

    return patch.object(QtCore, "QSettings", Settings)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="*")
    parser.add_argument("--theme", choices=("precision_light", "graphite"), default="precision_light")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tracelab-overview-") as folder, isolated_settings(folder):
        app, window, link = build(sys.argv[:1], folder, args.theme)
        if args.files:
            window._open_data_paths([str(Path(f).resolve()) for f in args.files])
        else:
            register_sample(window, folder)
        code = app.exec_()
        del link
    return code


if __name__ == "__main__":
    sys.exit(main())
