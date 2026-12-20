"""Mounted comparison eligibility without constructing a MainWindow."""
from types import SimpleNamespace

from PyQt5 import sip
from PyQt5.QtCore import QObject

from mf4_analyzer.ui.main_window.analysis_comparison import (
    AnalysisComparisonDisplay, AnalysisViewTarget,
)


def test_mounted_comparison_requires_the_ordered_pair_and_every_live_canvas():
    display = AnalysisComparisonDisplay()
    host = SimpleNamespace(view_id="a", panes=[None])
    peer = SimpleNamespace(view_id="b", panes=[None, None])
    left = [SimpleNamespace(canvas=QObject())]
    right = [SimpleNamespace(canvas=QObject()) for _ in peer.panes]
    display.begin("fft", host.view_id, peer.view_id)
    for view, cards in ((host, left), (peer, right)):
        for index, card in enumerate(cards):
            display.bind_canvas(card.canvas, AnalysisViewTarget("fft", view.view_id, index))

    assert display.matches_mounted("fft", host, peer, left, right)
    assert not display.matches_mounted("fft", peer, host, right, left)
    assert not display.matches_mounted("fft", host, peer, [], right)
    assert not display.matches_mounted("fft", host, peer, left, right[:1])
    assert not display.matches_mounted("fft", host, peer, left, right[::-1])

    # A replacement in the same slot must invalidate the old layout.
    replacement = SimpleNamespace(canvas=QObject())
    display.bind_canvas(replacement.canvas, AnalysisViewTarget("fft", "a", 0))
    assert not display.matches_mounted("fft", host, peer, left, right)
    assert display.matches_mounted("fft", host, peer, [replacement], right)
    sip.delete(right[1].canvas)
    assert not display.matches_mounted("fft", host, peer, [replacement], right)
    assert display.canvas_for("fft", "b", 1) is None
