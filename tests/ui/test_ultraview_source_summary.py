"""The View library, on-board card and PNG use one live signal summary."""
from PyQt5.QtGui import QImage

from mf4_analyzer.ui.analysis_view_state import PaneState
from mf4_analyzer.ui.main_window import MainWindow, ultraview_coordinator
from mf4_analyzer.ui.ultraview_state import UltraViewRef, add_ref


def test_analysis_signals_match_across_library_cards_and_export(qtbot, monkeypatch):
    window = MainWindow()
    qtbot.addWidget(window)
    uv = window._ultraview
    page = uv.page()
    expected = {}
    for section, panes, summary in (
        ("fft", [PaneState(sources=[("a", "Torque"), ("b", "Torque")]),
                 PaneState(sources=[("a", "Accel"), ("b", "Speed")])], "Torque, Torque, Accel +1"),
        ("fft_time", [PaneState(sources=[("a", "Ax")]), PaneState(sources=[("a", "Ay")])], "Ax, Ay"),
        ("order", [PaneState(sources=[("b", "Vib")], rpm_source=("a", "Speed"))], "Vib, Speed"),
        ("frf", [PaneState(input_source=("a", "Force"),
                           output_sources=(("b", "Ax"), ("b", "Ay")))], "Force, Ax, Ay"),
    ):
        state = window.analysis_managers[section].get(0)
        state.panes = panes
        ref = UltraViewRef(section, state.view_id)
        add_ref(uv.board, ref)
        expected[ref] = summary

    rendered = {}

    def capture(board, records, statuses, *, scale):
        rendered.update({ref: model.signal_summary for ref, model in records.items()})
        return QImage()

    monkeypatch.setattr(ultraview_coordinator, "compose_board", capture)
    for manual in (False, True):
        order = window.analysis_managers["order"].get(0)
        if manual:
            order.params["rpm_mode"] = "manual"
            expected[UltraViewRef("order", order.view_id)] = "Vib"
        uv.refresh_page()
        rows = {(w.row().section, w.row().view_id): w.row().source_summary
                for w in page.library_panel().row_widgets()}
        for ref, summary in expected.items():
            assert rows[ref.section, ref.view_id] == summary
            assert page.card_widget(ref.section, ref.view_id).model().signal_summary == summary
        uv._compose_board(1)
        assert rendered == expected
