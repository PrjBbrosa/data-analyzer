"""The current signal's Fs must not be applied to other files in a batch."""
import pytest

from mf4_analyzer.ui.drawers.batch.sheet import BatchSheet
from tests.ui.test_source_rate_lifecycle import _loaded, _select


def _sheet(qtbot, tmp_path, section):
    win = _loaded(qtbot, tmp_path, section)
    _a, b, _c = win.files
    ctx = win._analysis_ctx(section)
    if section == "order":
        _select(ctx.combo_rpm, (b, "rpm"))
    _select(ctx.combo_sig, (b, "speed"))
    sheet = BatchSheet(win, win.files, current_preset=win._build_current_batch_preset())
    qtbot.addWidget(sheet)
    sheet.apply_preset(win._build_current_batch_preset())
    return win, sheet


def _scope(win, sheet, section, fids):
    sheet.apply_sources(tuple(fids), tuple(str(win.files[f].filepath) for f in fids))
    sheet.apply_signals(("speed",))
    if section == "order":
        sheet.apply_rpm_channel("rpm")


@pytest.mark.parametrize("section", ["fft", "fft_time", "order"])
def test_added_file_runs_at_its_own_rate(qtbot, tmp_path, section):
    win, sheet = _sheet(qtbot, tmp_path, section)
    a, b, _c = win.files
    rates = [win.files[fid].fs for fid in (b, a)]
    assert rates[0] == pytest.approx(2 * rates[1])
    _scope(win, sheet, section, (b, a))
    out = tmp_path / "out"
    out.mkdir()
    result = sheet._make_runner().run(sheet.get_preset(), str(out))
    assert [item.status for item in result.items] == ["done", "done"]
    assert [item.effective_params["fs"] for item in result.items] == pytest.approx(rates)


def test_replacing_the_captured_file_drops_its_rate(qtbot, tmp_path):
    win, sheet = _sheet(qtbot, tmp_path, "fft")
    a, _b, _c = win.files
    _scope(win, sheet, "fft", (a,))
    assert "fs" not in sheet.get_preset().params


def test_captured_file_keeps_a_manual_rate(qtbot, tmp_path):
    win, sheet = _sheet(qtbot, tmp_path, "fft")
    win.inspector.fft_ctx.spin_fs.setValue(150.0)
    sheet.apply_preset(win._build_current_batch_preset())
    assert sheet.get_preset().params["fs"] == pytest.approx(150.0)
    # An exported recipe is meant for other files.
    assert "fs" not in sheet._build_preset_for_export().params
