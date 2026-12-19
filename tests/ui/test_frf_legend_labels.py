"""Display abbreviations must retain enough of each FRF channel to tell it apart."""
from types import SimpleNamespace

from PyQt5.QtGui import QFontMetrics

from mf4_analyzer.ui.pg_canvas.frf_legend_labels import (
    full_input, input_caption, output_names, pair_details,
)


def _row(output, *, source="file", unit="Nm"):
    shared = "CXEX_D6_BasicPlatform_Bside_V2_3.Rte_TLC_mLimMotorTorque_xds16"
    label = f"{output}/{shared}"
    return SimpleNamespace(
        key=(source, output), label=label, chip_text=output,
        input_label=shared, input_unit=unit, tooltip=f"{label}\nΔf 0.5 Hz\n• warning",
    )


def test_real_side_and_measurement_stay_together(qapp):
    metrics = QFontMetrics(qapp.font())
    rows = (
        _row("CXEX_D6_BasicPlatform_Aside_V2_3.Rte_TLC_mLimMotorTorque_xds16"),
        _row("CXEX_D6_BasicPlatform_Bside_V2_3.iMCIRQ_PhaseCur_mdf32"),
        _row("CXEX_D6_BasicPlatform_Aside_V2_3.iMCIRQ_PhaseCur_mdf32"),
    )
    assert output_names(rows, metrics, 300) == (
        "Aside · mLimMotorTorque", "Bside · PhaseCur", "Aside · PhaseCur",
    )
    assert input_caption(rows, "", metrics, 400) == "输入 X  Bside · mLimMotorTorque [Nm]"
    assert rows[0].input_label in full_input(rows, "")
    assert "[Nm]" not in input_caption([_row("a", unit="")], "", metrics, 300)
    assert input_caption([], "原标签", metrics, 100) == "原标签"


def test_colliding_suffixes_and_identical_display_names_remain_distinct(qapp):
    metrics = QFontMetrics(qapp.font())
    stem = "CXEX_D6_BasicPlatform_Aside_V2_3.iMCIRQ_PhaseCur_"
    rows = [_row(stem + "mdf32"), _row(stem + "mdf64")]
    names = output_names(rows, metrics, 210)
    assert "mdf32" in names[0] and "mdf64" in names[1]
    rows.extend(_row("测量信号" * 12 + str(i) + "输出" * 10) for i in range(12))
    rows.extend((_row("A/B"), _row("A/B", source="file2")))
    for width in (75, 175, 260):
        names = output_names(rows, metrics, width)
        assert len(set(names)) == len(rows)
        assert all(metrics.horizontalAdvance(name) <= width for name in names)


def test_plain_text_details_keep_embedded_slashes_and_numbered_sources(qapp):
    metrics = QFontMetrics(qapp.font())
    row = _row("A/B [1]")
    assert output_names([row], metrics, 200) == ("A/B [1]",)
    assert pair_details(row) == "Δf 0.5 Hz\n• warning"
    row.tooltip = "warning / keep exactly"
    assert pair_details(row) == row.tooltip


def test_elision_preserves_difference_in_middle_before_numbering(qapp):
    metrics = QFontMetrics(qapp.font())
    rows = [_row("common_" * 7 + side + "_output" * 8) for side in ("Left", "Right")]
    left, right = output_names(rows, metrics, 145)
    assert "Left" in left and "Right" in right
    rows = [_row("A/B", source="a"), _row("A/B", source="b"), _row("1 · A/B")]
    assert len(set(output_names(rows, metrics, 145))) == 3
