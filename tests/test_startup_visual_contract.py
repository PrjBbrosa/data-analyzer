"""Startup visual contract: one tip list, one clock rule, one resource hash."""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

import pytest

from mf4_analyzer.app_meta import APP_VERSION, startup_panel_path
from mf4_analyzer.startup_visual_contract import (
    SLOW_AFTER_MS,
    SLOW_STATUS,
    STAGE_PREPARING,
    THEME_COLORS,
    TIP_BATCH_SIZE,
    TIP_INTERVAL_MS,
    TIP_RECORDS,
    TIPS,
    StartupTip,
    choose_opening_index,
    content_hash,
    display_scale_for_work_area,
    rail_segment_offset,
    rail_visible_span,
    status_label,
    tip_batch,
    tip_batch_count,
    tip_batch_for_date,
    tip_by_id,
    tip_index_for_elapsed,
    validate_tip_records,
    visual_payload,
)
from mf4_analyzer.theme_choice import DEFAULT_THEME, THEME_IDS
from tools.generate_startup_launcher_resources import generate

ROOT = Path(__file__).resolve().parents[1]


def test_tip_catalog_is_is_four_whole_batches_of_ordered_ids():
    assert len(TIP_RECORDS) == len(TIPS) == 80
    assert tip_batch_count() == 4
    assert [tip.tip_id for tip in TIP_RECORDS] == [f"tip-{i:02d}" for i in range(1, 81)]
    assert len({tip.title for tip in TIP_RECORDS}) == 80
    assert len({tip.body for tip in TIP_RECORDS}) == 80
    assert TIPS[0] == ("找回全局视野", "点 Home 或按 Ctrl+R，查看已绘通道的全部范围。")
    assert any("电机转速" in tip.body for tip in TIP_RECORDS)
    validate_tip_records(TIP_RECORDS)
    assert tuple(tip for i in range(4) for tip in tip_batch(i)) == TIP_RECORDS


def test_batch_changes_on_monday_and_runs_through_all_four():
    monday = date(2026, 12, 21)
    weeks = [tip_batch_for_date(monday + timedelta(weeks=i)) for i in range(9)]
    assert sorted(weeks[:4]) == [0, 1, 2, 3]
    # The new year falls inside this run and must not repeat or skip a batch.
    assert all((b - a) % 4 == 1 for a, b in zip(weeks, weeks[1:]))
    for offset in range(7):
        assert tip_batch_for_date(monday + timedelta(days=offset)) == weeks[0]


def test_partial_batches_are_rejected():
    with pytest.raises(ValueError, match="whole batches"):
        tip_batch_count(TIP_RECORDS[:-1])
    with pytest.raises(ValueError, match="out of range"):
        tip_batch(4)


def test_opening_index_is_chosen_once_and_elapsed_does_not_reroll():
    rng = random.Random(7)
    opening = choose_opening_index(rng.randrange)
    again = choose_opening_index(rng.randrange)
    assert opening != again or len(TIP_RECORDS) == 1
    assert tip_index_for_elapsed(opening, 0) == opening
    assert tip_index_for_elapsed(opening, 4999) == opening
    assert tip_index_for_elapsed(opening, 5000) == (opening + 1) % TIP_BATCH_SIZE
    assert tip_index_for_elapsed(opening, 9999) == (opening + 1) % TIP_BATCH_SIZE
    assert tip_index_for_elapsed(opening, 10000) == (opening + 2) % TIP_BATCH_SIZE
    assert tip_index_for_elapsed(opening, 12000) == (opening + 2) % TIP_BATCH_SIZE
    assert tip_index_for_elapsed(3, 0) == 3
    assert tip_index_for_elapsed(3, TIP_INTERVAL_MS * TIP_BATCH_SIZE) == 3


def test_slow_status_does_not_reset_the_tip_sequence():
    assert status_label(STAGE_PREPARING, 11999) != SLOW_STATUS
    assert status_label(STAGE_PREPARING, SLOW_AFTER_MS) == SLOW_STATUS
    assert status_label(STAGE_PREPARING, 12000, slow=False) == SLOW_STATUS
    assert tip_index_for_elapsed(0, 12000) == 2
    assert status_label("loading_components", 0, slow=True) == SLOW_STATUS


def test_invalid_tip_lists_are_rejected():
    with pytest.raises(ValueError, match="empty"):
        validate_tip_records(())
    with pytest.raises(ValueError, match="duplicate"):
        validate_tip_records(
            (
                StartupTip("tip-01", "a", "b", 0),
                StartupTip("tip-01", "c", "d", 1),
            )
        )
    with pytest.raises(ValueError, match="missing"):
        validate_tip_records((StartupTip("tip-09", "title", "  ", 0),))
    with pytest.raises(ValueError, match="unknown"):
        tip_by_id("tip-99")
    with pytest.raises(ValueError, match="out of range"):
        tip_index_for_elapsed(TIP_BATCH_SIZE, 0)


def test_stage_and_scale_do_not_live_in_a_second_copy_of_the_version():
    payload = visual_payload()
    assert payload["app_version"] == APP_VERSION
    source = (ROOT / "mf4_analyzer" / "startup_visual_contract.py").read_text(encoding="utf-8")
    assert "APP_VERSION" in source
    assert 'APP_VERSION = "' not in source
    assert display_scale_for_work_area(2560, 1440) == 1.5
    assert display_scale_for_work_area(1920, 1080) == 1.0
    assert rail_segment_offset(0.0, 100.0) == pytest.approx(-26.0)
    assert rail_segment_offset(0.5, 100.0) == pytest.approx(37.0)


def test_rail_segment_is_cut_at_both_ends_of_the_track():
    assert rail_visible_span(-26.0, 100.0) == pytest.approx((0.0, 0.0))
    assert rail_visible_span(-10.0, 100.0) == pytest.approx((0.0, 16.0))
    assert rail_visible_span(37.0, 100.0) == pytest.approx((37.0, 26.0))
    assert rail_visible_span(90.0, 100.0) == pytest.approx((90.0, 10.0))


def _contrast(a: str, b: str) -> float:
    def luminance(color: str) -> float:
        channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_every_app_theme_has_readable_splash_colors():
    assert set(THEME_COLORS) == set(THEME_IDS)
    roles = {frozenset(colors) for colors in THEME_COLORS.values()}
    assert len(roles) == 1
    for colors in THEME_COLORS.values():
        for role in ("ink", "muted", "quiet"):
            assert _contrast(colors[role], colors["card"]) >= 4.5, role


def test_generated_resources_match_the_python_hash(tmp_path):
    manifest = generate(tmp_path)
    payload = visual_payload()
    assert manifest["content_hash"] == content_hash(payload)
    assert manifest["app_version"] == APP_VERSION
    assert manifest["tip_count"] == 80
    header = (tmp_path / "startup_resources.h").read_text(encoding="utf-8")
    assert APP_VERSION in header
    assert manifest["content_hash"] in header
    assert "tip-01" in header
    assert "tip-80" in header
    assert "kStartupTipBatchSize = 20;" in header
    assert "--startup-splash-child" in header
    assert "Microsoft YaHei UI" in header
    assert f'kStartupThemeIds[] = {{"{DEFAULT_THEME}"' in header
    assert THEME_COLORS["graphite"]["card"][1:].upper() in header
    # Where QSettings keeps appearance/theme on Windows.
    assert r'"Software\\MF4Analyzer\\DataAnalyzer\\appearance"' in header
    assert 'kStartupThemeRegistryValue[] = "theme"' in header
    saved = json.loads((tmp_path / "startup_resources.json").read_text(encoding="utf-8"))
    assert saved["content_hash"] == manifest["content_hash"]
    assert ROOT.joinpath("mf4_analyzer/startup_visual_contract.py").is_file()


def test_native_launcher_reads_the_packaged_panel_art():
    source = (ROOT / "native/startup_launcher/launcher_win32.cc").read_text(encoding="utf-8")
    assert r'L"_internal\\assets\\icons\\startup_panel_"' in source
    for theme in THEME_IDS:
        path = startup_panel_path(theme)
        assert path == ROOT / "assets" / "icons" / f"startup_panel_{theme}.png"
        assert path.is_file()
    # A GDI+ object that outlives GdiplusShutdown crashes on exit.
    assert source.rindex("state.background.reset();") < source.rindex("GdiplusShutdown(")
