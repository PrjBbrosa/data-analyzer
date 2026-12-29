"""The overlay probe must see a late mover and must not invent one."""
from PyQt5.QtCore import QTimer
from PyQt5.QtWidgets import QApplication, QWidget
import pytest

from scripts import probe_overlay_sync as probe


class _Chart(QWidget):
    """A label that follows the right edge, in the same frame or one turn late."""

    def __init__(self, late):
        super().__init__()
        self.label = QWidget(self)
        self.label.setObjectName("label")
        self.label.resize(20, 10)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self.place)
        self._late = late

    def place(self):
        self.label.move(self.width() - 30, 5)

    def resizeEvent(self, event):  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if self._late:
            self._timer.start()
        else:
            self.place()


def _late_labels(qtbot, late):
    chart = _Chart(late)
    qtbot.addWidget(chart)
    chart.resize(300, 100)
    chart.show()
    qtbot.waitExposed(chart)
    qtbot.wait(30)
    tracer = probe.PaintTracer(chart)
    moves = probe.LateMoves()
    painted = 0
    app = QApplication.instance()
    app.installEventFilter(tracer)
    try:
        for step in range(3):
            tracer.enabled = True
            chart.resize(chart.width() - 13, 100)
            chart.repaint()  # the frame that a resize shows before timers run
            qtbot.wait(20)
            tracer.enabled = False
            painted += any("#label" in name for _id, name in tracer.widgets._rects)
            moves.add(step, tracer.widgets.drain())
    finally:
        app.removeEventFilter(tracer)
    assert painted == 3
    return {k: v for k, v in moves.report().items() if "#label" in k}


def test_label_moved_by_a_zero_timer_is_reported(qtbot):
    (row,) = _late_labels(qtbot, late=True).values()
    assert row["steps"] == [0, 1, 2]
    assert row["count"] == 3
    assert row["max_px"] == 13


def test_label_moved_in_the_same_frame_is_not_reported(qtbot):
    assert _late_labels(qtbot, late=False) == {}


def test_objects_sharing_a_name_are_not_joined():
    ledger = probe.PaintLedger()
    ledger.paint(1, "label", (10, 0, 5, 5))
    ledger.paint(2, "label", (90, 0, 5, 5))
    ledger.paint(1, "label", (10, 0, 5, 5))
    assert ledger.drain() == []
    # A step starts empty, so moving between steps is ordinary motion.
    ledger.paint(1, "label", (23, 0, 5, 5))
    assert ledger.drain() == []


def test_there_and_back_counts_as_two_moves():
    assert probe.jumps([(0, 0), (12, 0), (12, 0), (0, 0)]) == [12, 12]
    assert probe.jumps([(0, 0), (.4, 0)]) == []


@pytest.mark.parametrize("offset, error", [(-2, 0), (-27, 0), (7, 9), (-11, -9)])
def test_row_error_accepts_stacked_rows_only(offset, error):
    assert probe.row_error(offset, base=-2, pitch=25) == error


def _row(*samples, pins=True):
    tally = probe.SyncTally()
    for dx, dy in samples:
        tally.add("P1·A", dx, dy)
    return dict(layout="single", page="fft", direction="width", pins_expected=pins,
                frames=tally.report(), label_paints=tally.report(),
                settle_frames=probe.SyncTally().report())


def test_assess_applies_the_tolerance_to_x_and_none_to_y():
    assert probe.assess([_row((1.0, 0), (-.9, 0))]) == ([], [])
    assert len(probe.assess([_row((-1.2, 0))])[0]) == 2
    assert probe.assess([_row((-1.2, 0))], tolerance_x=1.5) == ([], [])
    assert len(probe.assess([_row((0, 1))])[0]) == 2


def test_assess_rejects_a_run_without_labels():
    errors, invalid = probe.assess([_row(), _row(pins=False)])
    assert errors == []
    assert len(invalid) == 1


def test_tally_counts_visible_errors():
    report = _row((-11.5, 0), (1.5, 0), (0, -9))["frames"]
    assert (report["samples"], report["x_over"], report["x_max"]) == (3, 1, 11.5)
    assert (report["y_off"], report["y_max"]) == (1, 9)


def test_cursor_timing_rejects_non_live_or_other_pages(tmp_path):
    for args in (["--pages", "time"], ["--live", "--pages", "fft"],
                 ["--live", "--pages", "time", "--layout", "split"]):
        with pytest.raises(SystemExit) as error:
            probe.main(["--out", str(tmp_path / "result.json"), "--cursor-timing", *args])
        assert error.value.code == 2


def test_cursor_timing_requires_both_repaints(qtbot):
    from scripts.probe_cursor_timing import FrameClock

    a, b = QWidget(), QWidget()
    for target in (a, b):
        qtbot.addWidget(target)
        target.show()
    QApplication.processEvents()
    with FrameClock(a, b) as clock:
        assert clock.measure(lambda: (a.update(), b.update())) > 0
        with pytest.raises(TimeoutError):
            clock.measure(a.update, timeout=.01)


def test_cursor_timing_excludes_warmup_and_uses_median_round_p95():
    from scripts.probe_cursor_timing import measure_rounds

    values = iter([100, 3, 7, 2])
    result = measure_rounds(lambda: [next(values)] * 20)
    assert result["p95_ms"] == [3, 7, 2]
    assert result["median_p95_ms"] == 3
    assert len(result["samples_ms"]) == 3
