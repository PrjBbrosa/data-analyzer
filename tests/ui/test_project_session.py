# tests/ui/test_project_session.py
import hashlib
import json
from pathlib import Path
import pytest

from mf4_analyzer import app_meta


from tests._helpers.dbc_choice import stub_dbc_dialog  # noqa: E402

def test_app_meta_constants():
    assert app_meta.APP_VERSION == "v8.7.4"
    assert app_meta.WINDOW_TITLE == "TraceLab v8.7.4"
    assert app_meta.RELEASE_URL.startswith("https://")


def test_project_restores_analysis_comparison_by_view_id(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    manager = window.analysis_managers["fft"]
    manager.new_view(activate=False)
    host = manager.get(0)
    peer = manager.get(1)
    host.name = "Alpha"
    peer.name = "Beta"
    assert window.open_comparison("fft", host.view_id, peer.view_id)
    assert window.set_comparison_axis_linked("fft", True)
    window.toolbar._set_mode("fft")
    project = tmp_path / "comparison.tlproj"
    assert window.save_project(project)

    raw = json.loads(project.read_text(encoding="utf-8"))
    row = raw["analysis_views"]["fft"]["comparisons"][host.view_id]
    assert row == {
        "peer": peer.view_id,
        "axis_linked": True,
        "levels_locked": False,
    }
    assert "peer" not in raw["analysis_views"]["fft"]["views"][0]["compare"]

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    relation = restored._comparison().relations_payload("fft")[host.view_id]
    assert relation["peer"] == peer.view_id
    assert relation["axis_linked"] is True
    assert restored._comparison().displayed("fft") == (host.view_id, peer.view_id)
    assert "peer" not in restored.analysis_managers["fft"].get(0).compare

    raw["analysis_views"]["fft"].pop("comparisons")
    bare = tmp_path / "bare.tlproj"
    bare.write_text(json.dumps(raw), encoding="utf-8")
    bare_window = MainWindow()
    qtbot.addWidget(bare_window)
    bare_window.open_project(bare)
    qtbot.waitUntil(lambda: not bare_window._imports.busy, timeout=15000)
    assert bare_window._comparison().peer_of("fft", host.view_id) is None
    assert not bare_window._comparison().is_open("fft")

    raw["analysis_views"]["fft"]["comparisons"] = {
        host.view_id: {
            "peer": "missing-view",
            "axis_linked": True,
            "levels_locked": False,
            "canvas": "not-stored",
        },
    }
    missing = tmp_path / "missing.tlproj"
    missing.write_text(json.dumps(raw), encoding="utf-8")
    missing_window = MainWindow()
    qtbot.addWidget(missing_window)
    notes = []
    missing_window.toast = lambda msg, level="info": notes.append((msg, level))
    missing_window.open_project(missing)
    qtbot.waitUntil(lambda: not missing_window._imports.busy, timeout=15000)
    assert missing_window._comparison().peer_of("fft", host.view_id) is None
    assert missing_window._comparison().peer_of("fft", "missing-view") is None
    assert any("目标 View 不在此项目中" in msg for msg, _level in notes)


def test_save_payload_drops_dangling_comparison_hosts(qtbot, qapp, tmp_path, caplog):
    import logging
    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    manager = window.analysis_managers["fft"]
    manager.new_view(activate=False)
    host = manager.get(0)
    peer = manager.get(1)
    assert window.open_comparison("fft", host.view_id, peer.view_id)
    window._comparison().replace_relations("fft", {
        host.view_id: {
            "peer": "missing-peer",
            "axis_linked": True,
            "levels_locked": False,
        },
        "missing-host": {
            "peer": peer.view_id,
            "axis_linked": False,
            "levels_locked": False,
        },
        peer.view_id: {
            "peer": host.view_id,
            "axis_linked": False,
            "levels_locked": False,
        },
    })
    with caplog.at_level(
        logging.INFO, logger="mf4_analyzer.ui.main_window._project_io_mixin",
    ):
        payload = window._analysis_views_payload()
    rows = payload["fft"].get("comparisons") or {}
    assert "missing-host" not in rows
    assert host.view_id not in rows
    assert rows[peer.view_id]["peer"] == host.view_id
    dropped = [
        record for record in caplog.records
        if "Dropped analysis comparison" in record.message
    ]
    assert len(dropped) == 1

    project = tmp_path / "dangling.tlproj"
    assert window.save_project(project)
    raw = json.loads(project.read_text(encoding="utf-8"))
    saved = raw["analysis_views"]["fft"].get("comparisons") or {}
    assert "missing-host" not in saved
    assert all(row.get("peer") != "missing-peer" for row in saved.values())
    notes = []
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.toast = lambda msg, level="info": notes.append(msg)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert not any("目标 View 不在此项目中" in msg for msg in notes)


def test_window_title_uses_app_meta(qtbot, qapp):
    from mf4_analyzer.ui.main_window import MainWindow
    mw = MainWindow()
    qtbot.addWidget(mw)
    assert mw.windowTitle() == app_meta.WINDOW_TITLE
    assert "未命名项目" not in mw.windowTitle()


def test_open_project_unsupported_schema_prompts_chinese_upgrade(qtbot,
    qapp, tmp_path, monkeypatch,
):
    """F-P2-18: unknown schema_version shows an actionable Chinese dialog."""
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    path = tmp_path / "future.tlproj"
    path.write_text(json.dumps({"schema_version": 999}), encoding="utf-8")
    warns = []
    monkeypatch.setattr(
        QMessageBox, "warning",
        lambda *args, **kwargs: warns.append(args) or None,
    )
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.open_project(path)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert warns
    assert warns[0][1] == "无法打开"
    assert warns[0][2] == (
        "该工程由更新版本的 TraceLab 保存（工程格式 v999），"
        "请升级到可以打开该工程的版本"
    )
    assert not mw.files


import csv


def _write_csv(path, n=40):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "rpm"])
        for i in range(n):
            w.writerow([i / 100.0, float(i)])


def _write_frf_csv(path, n=2_000):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time", "input", "output"])
        for i in range(n):
            w.writerow([i / 1_000.0, float(i % 13), float((i + 3) % 17)])


def _viewport_point_for_data(canvas, handle, x, y=None):
    from PyQt5.QtCore import QPointF

    vb = handle.view_box
    assert vb is not None
    if y is None:
        _x_range, y_range = vb.viewRange()
        y = (float(y_range[0]) + float(y_range[1])) / 2.0
    scene_pos = vb.mapViewToScene(QPointF(float(x), float(y)))
    return canvas._glw.mapFromScene(scene_pos)


def _add_remark_on_first_axis(canvas, x, y=None):
    assert canvas.axes_list, "expected a plotted axis before adding a remark"
    handle = canvas.axes_list[0]
    point = _viewport_point_for_data(canvas, handle, x, y)
    canvas._annotations._add_remark(point)
    assert canvas.remark_count() >= 1


def _drain_analysis_restore(qapp, win, rounds=80):
    """Pump the one-View-per-tick restore queue until the bar is released."""
    for _ in range(rounds):
        qapp.processEvents()
        queue = getattr(win, "_analysis_restore_queue", None) or []
        token = win._analysis_jobs.progress_token("restore")
        busy = any(
            win._analysis_jobs.is_busy(section)
            for section in ("fft_time", "order", "frf")
        )
        if not queue and token is None and not busy:
            return
    raise AssertionError("analysis restore did not finish")


def _write_jittered_csv(path, n=64, fs=500.0):
    import numpy as np

    nominal_dt = 1.0 / fs
    dts = np.resize(np.array([1.2 * nominal_dt, 0.8 * nominal_dt]), n - 1)
    time = np.concatenate(([0.0], np.cumsum(dts)))
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", "sig"])
        for index in range(n):
            writer.writerow([float(time[index]), float(index)])


def test_project_roundtrip_preserves_original_time_after_analysis(qapp, qtbot, tmp_path):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    csv_path = tmp_path / "jittered.csv"
    _write_jittered_csv(csv_path)
    proj = tmp_path / "prov.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fd = next(iter(mw.files.values()))
    original = fd.time_array.copy()
    assert not fd.is_time_axis_uniform()
    mw._check_uniform_or_prompt(fd, "fft")
    mw.save_project(proj)
    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert raw["files"][0]["time_source"] == "column"
    assert not raw["files"][0].get("time_axis_provenance")
    # Also exercise old automatic-repair projects: source timing is reloaded.
    raw["files"][0]["time_source"] = "auto_rebuilt"
    raw["files"][0]["fs"] = 200
    raw["files"][0]["time_axis_provenance"] = {
        "reason": "auto_nonuniform", "estimated_fs": 200,
    }
    proj.write_text(json.dumps(raw), encoding="utf-8")
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    restored = next(iter(mw2.files.values()))
    np.testing.assert_array_equal(restored.time_array, original)
    assert restored._time_source == "column"
    assert restored.time_axis_provenance is None
    assert mw2.chart_stack._time_card._time_axis_chip.isHidden()


def test_old_v3_project_without_time_axis_provenance_still_loads(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui import project_io as pio

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a)
    raw = {
        "schema_version": 3,
        "active_file": "f0",
        "current_mode": "time",
        "files": [
            {
                "fid": "f0",
                "path_abs": str(csv_a.resolve()),
                "path_rel": "a.csv",
                "fs": 100.0,
                "time_source": "column",
            }
        ],
        "views": [],
        "view_manager": {"active": 0, "split_pairs": {}},
        "analysis_views": {},
    }
    proj = tmp_path / "old-v3.tlproj"
    proj.write_text(json.dumps(raw), encoding="utf-8")
    loaded = pio.load_project_from_json(proj)
    assert loaded.files[0].time_axis_provenance is None

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.open_project(proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fd = next(iter(mw.files.values()))
    assert fd.time_axis_provenance is None
    assert mw.chart_stack._time_card._time_axis_chip.isHidden()


def test_save_project_writes_file(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui import project_io as pio
    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.view_manager.rename(0, "主视图")
    proj = tmp_path / "s.tlproj"
    mw.save_project(proj)

    doc = pio.load_project_from_json(proj)
    assert [f.path_abs for f in doc.files] == [str(csv_a.resolve())]
    assert doc.files[0].path_rel == "a.csv"
    assert doc.views[0]["name"] == "主视图"
    assert doc.current_mode == "time"


def test_save_project_writes_live_remarks_when_intent_empty(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=40)
    proj = tmp_path / "remarks.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(fid, "rpm")])
    mw.plot_time()
    qapp.processEvents()

    _add_remark_on_first_axis(mw.canvas_time, 0.10, 10.0)
    mw.canvas_time._annotations._intent = []
    assert mw.canvas_time.remark_count() >= 1

    mw.save_project(proj)
    payload = json.loads(proj.read_text(encoding="utf-8"))
    remarks = payload["views"][0]["remarks"]
    assert remarks
    assert remarks[0]["source"][1] == "rpm"
    assert isinstance(remarks[0]["x"], (int, float))
    assert isinstance(remarks[0]["y"], (int, float))


def test_open_project_roundtrip(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    csv_b = tmp_path / "b.csv"; _write_csv(csv_b)
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.view_manager.rename(0, "主视图")
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert [fd.filename for fd in mw2.files.values()] == ["a.csv", "b.csv"]
    assert mw2.view_manager.views[0].name == "主视图"
    assert mw2.chart_stack.current_mode() == "time"


def test_project_roundtrip_preserves_twenty_four_views_per_section(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.view_state import (
        MAX_VIEWS,
        TIME_DOMAIN_MAX_VIEWS,
        default_view_tab_color,
    )

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a)
    proj = tmp_path / "td24.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    assert mw.view_manager.max_views == TIME_DOMAIN_MAX_VIEWS
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    while mw.view_manager.new_view() != -1:
        pass
    assert len(mw.view_manager.views) == TIME_DOMAIN_MAX_VIEWS
    assert mw.view_manager.new_view() == -1
    names = []
    colors = []
    for idx, view in enumerate(mw.view_manager.views):
        name = f"TD {idx + 1}"
        mw.view_manager.rename(idx, name)
        names.append(name)
        colors.append(view.tab_color)
        assert view.tab_color == default_view_tab_color(idx)
    analysis_ids = {}
    for section, manager in mw.analysis_managers.items():
        for idx in range(1, 24):
            assert manager.new_view(activate=False) == idx, section
        manager.set_active(23)
        assert manager.new_view() == -1
        assert manager.duplicate(0) == -1
        analysis_ids[section] = [view.view_id for view in manager.views]
    assert mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert mw2.view_manager.max_views == TIME_DOMAIN_MAX_VIEWS
    assert [view.name for view in mw2.view_manager.views] == names
    assert [view.tab_color for view in mw2.view_manager.views] == colors
    assert mw2.view_manager.new_view() == -1
    assert set(mw2.analysis_managers) == {"fft", "fft_time", "frf", "order"}
    for section, manager in mw2.analysis_managers.items():
        assert manager.max_views == MAX_VIEWS, section
        assert [view.view_id for view in manager.views] == analysis_ids[section]
        assert manager.active == 23
        assert manager.new_view() == -1
        manager.delete_view(0)
        assert manager.duplicate(22) == 23


def test_project_roundtrip_preserves_navigator_file_and_channel_order(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    def _write(path, channels):
        with open(path, "w", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["time", *channels])
            for i in range(20):
                writer.writerow(
                    [i / 100.0, *[float(i + offset) for offset in range(len(channels))]]
                )

    csv_a = tmp_path / "a.csv"
    csv_b = tmp_path / "b.csv"
    _write(csv_a, ["rpm", "torque", "speed"])
    _write(csv_b, ["rpm", "torque"])
    proj = tmp_path / "ordered.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fids = list(mw.navigator_order.file_fids())
    assert len(fids) == 2
    assert mw.navigator_order.move_file_block([fids[0]], fids[1], "after")
    assert mw.navigator_order.move_channel(fids[0], "speed", "rpm", "before")
    mw.navigator.project_file_order(mw.navigator_order.file_fids())
    mw.navigator.channel_list.project_channel_order(
        fids[0], mw.navigator_order.channel_order(fids[0])
    )
    mw.save_project(proj)

    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 4
    assert [entry["path_rel"] for entry in raw["files"]] == ["b.csv", "a.csv"]
    assert raw["files"][1]["channel_order"][0] == "speed"

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    restored = list(mw2.navigator_order.file_fids())
    assert [mw2.files[fid].filename for fid in restored] == ["b.csv", "a.csv"]
    assert mw2.navigator.ordered_file_fids() == restored
    assert mw2.navigator_order.channel_order(restored[1])[0] == "speed"


def test_open_project_migrates_legacy_frf_range_to_explicit_seconds(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "frf.csv"
    project = tmp_path / "legacy-frf-range.tlproj"
    _write_frf_csv(csv_a)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    fid = next(iter(window.files))
    pane = window.analysis_managers["frf"].get(0).panes[0]
    pane.input_source = (fid, "input")
    pane.output_source = (fid, "output")
    pane.time_range = (0.25, 0.75)
    window.save_project(project)

    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["current_mode"] = "frf"
    frf_view = payload["analysis_views"]["frf"]["views"][0]
    frf_view["schema"] = 5
    frf_view["params"]["range_mode"] = "current_time"
    frf_view["panes"][0]["time_range"] = [0.25, 0.75]
    frf_view["panes"][0]["source_time_view_id"] = "legacy-time-view"
    project.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)

    assert restored.inspector.top.range_enabled()
    assert restored.inspector.top.range_values() == (0.25, 0.75)
    restored_pane = restored.analysis_managers["frf"].get(0).panes[0]
    assert restored_pane.time_range == (0.25, 0.75)
    assert restored_pane.source_time_view_id is None

    rewritten = tmp_path / "rewritten.tlproj"
    restored.save_project(rewritten)
    rewritten_frf = json.loads(rewritten.read_text(encoding="utf-8"))[
        "analysis_views"
    ]["frf"]["views"][0]
    assert "range_mode" not in rewritten_frf["params"]
    assert "source_time_view_id" not in rewritten_frf["panes"][0]


def test_project_roundtrip_preserves_per_source_name_xaxis(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui import project_io as pio
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    project = tmp_path / "logical-x.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel",
        resolver="per_source_name",
        source_fid=None,
        channel="rpm",
        label="Speed",
    )
    window._custom_xaxis_fid = None
    window._custom_xaxis_ch = None
    window._custom_xlabel = "Speed"
    window._capture_current_view()

    window.save_project(project)
    saved = pio.load_project_from_json(project)

    assert saved.views[0]["axis_opts"]["x_axis"] == {
        "mode": "channel",
        "resolver": "per_source_name",
        "fid": None,
        "channel": "rpm",
        "label": "Speed",
        "label_origin": "user",
    }

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)

    assert restored._custom_xaxis_spec == CustomXAxisSpec(
        mode="channel",
        resolver="per_source_name",
        source_fid=None,
        channel="rpm",
        label="Speed",
    )


def test_project_roundtrip_keeps_same_text_user_xaxis_label_origin(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui import project_io as pio
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    project = tmp_path / "same-label-origin.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window._custom_xaxis_spec = CustomXAxisSpec(
        mode="channel",
        resolver="per_source_name",
        channel="rpm",
        label="rpm",
        label_origin="user",
    )
    window._custom_xlabel = "rpm"
    window._capture_current_view()
    window.save_project(project)

    saved = pio.load_project_from_json(project)
    assert saved.views[0]["axis_opts"]["x_axis"]["label_origin"] == "user"

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert restored._custom_xaxis_spec.label_origin == "user"
    restored.inspector.top.set_xaxis_mode("time")
    assert restored.inspector.top.xaxis_label() == "rpm"


def test_open_project_migrates_legacy_xaxis_to_remapped_exact_source(qtbot,
    qapp, tmp_path,
):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import CustomXAxisSpec

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    project = tmp_path / "legacy-x.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    old_fid = next(iter(window.files))
    window.save_project(project)
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["views"][0].setdefault("axis_opts", {})["x_axis"] = {
        "mode": "channel",
        "fid": old_fid,
        "channel": "rpm",
        "label": "Legacy speed",
    }
    project.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    new_fid = next(iter(restored.files))

    assert restored._custom_xaxis_spec == CustomXAxisSpec(
        mode="channel",
        resolver="exact_source",
        source_fid=new_fid,
        channel="rpm",
        label="Legacy speed",
    )


def test_project_roundtrip_restores_timedomain_attached_file_subset(qtbot,
    qapp, tmp_path
):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    csv_b = tmp_path / "b.csv"; _write_csv(csv_b)
    project = tmp_path / "subset.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    _fid_a, fid_b = list(window.files)
    window.view_manager.get(0).attached_file_ids = [fid_b]
    window._project_view_controls(0)

    window.save_project(project)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()

    restored_b = next(
        fid for fid, fd in restored.files.items() if fd.filename == "b.csv"
    )
    restored_a = next(
        fid for fid, fd in restored.files.items() if fd.filename == "a.csv"
    )
    assert restored.view_manager.get(0).attached_file_ids == [restored_b]
    assert restored.navigator.get_attached_file_ids() == [restored_b]
    assert restored.channel_list._file_items[restored_a].isHidden()
    assert not restored.channel_list._file_items[restored_b].isHidden()


def test_project_roundtrip_preserves_explicit_empty_view(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    project = tmp_path / "empty.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window.view_manager.get(0).attached_file_ids = []
    window._project_view_controls(0)
    window.save_project(project)

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    restored.show()
    qapp.processEvents()

    assert restored.view_manager.get(0).attached_file_ids == []
    assert restored.navigator.get_attached_file_ids() == []
    assert restored.channel_list.empty_state.isVisible()


def test_legacy_project_without_attachment_field_attaches_restored_files(qtbot,
    qapp, tmp_path
):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    csv_b = tmp_path / "b.csv"; _write_csv(csv_b)
    project = tmp_path / "legacy.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window.save_project(project)
    payload = json.loads(project.read_text(encoding="utf-8"))
    for view in payload["views"]:
        view.pop("attached_file_ids", None)
    project.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)

    assert restored.view_manager.get(0).attached_file_ids == list(restored.files)
    assert restored.navigator.get_attached_file_ids() == list(restored.files)


def test_project_roundtrip_restores_timedomain_hidden_channels(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a)
    proj = tmp_path / "visibility.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(fid, "rpm")])
    mw.navigator.set_hidden_channels([(fid, "rpm")])
    mw._capture_current_view()
    mw.save_project(proj)

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()

    restored_fid = next(iter(restored.files))
    assert restored.view_manager.get(0).hidden_channels == [
        (restored_fid, "rpm")
    ]
    assert restored.navigator.get_hidden_channels() == [(restored_fid, "rpm")]
    assert restored.canvas_time.axes_list == []
    assert restored.canvas_time._empty_hint_text == (
        "已选择 1 个通道，当前均已隐藏"
    )


def test_project_roundtrip_restores_time_filter_state(qtbot, qapp, tmp_path):
    from mf4_analyzer.signal.filters import FilterSpec
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui import project_io as pio

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    panel = mw.inspector.filter_panel
    panel.set_enabled(True)
    panel.set_kind("带通")
    panel.set_band(5.0, 30.0)
    panel.set_order(6)
    panel.chk_orig.setChecked(False)
    panel.chk_filt.setChecked(True)
    mw.save_project(proj)

    doc = pio.load_project_from_json(proj)
    assert doc.filter is None
    view_filter = doc.views[0]["time_filter"]
    assert view_filter["enabled"] is True
    assert view_filter["spec"]["kind"] == "band"
    assert view_filter["spec"]["order"] == 6
    assert view_filter["spec"]["cutoff_lo"] == pytest.approx(5.0)
    assert view_filter["spec"]["cutoff_hi"] == pytest.approx(30.0)
    assert view_filter["show_original"] is False
    assert view_filter["show_filtered"] is True

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    restored = mw2.inspector.filter_panel
    assert restored.is_enabled() is True
    assert restored.filter_spec() == FilterSpec(
        "band", order=6, cutoff_lo=5.0, cutoff_hi=30.0
    )
    assert restored.show_original() is False
    assert restored.show_filtered() is True


def test_save_project_in_fft_mode_preserves_time_view_scope(qtbot, qapp, tmp_path):
    """A1: saving while FFT is active must not overwrite Time View 1.

    ``_capture_focused_view`` used to read the analysis-projected navigator and
    write its attachments/checked/colors into the focused time View — corrupting
    the ``.tlproj``. Guard lives inside ``_capture_focused_view`` itself.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    csv_b = tmp_path / "b.csv"; _write_csv(csv_b)
    proj = tmp_path / "a1-scope.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid_a, fid_b = list(mw.files)

    tv = mw.view_manager.get(0)
    tv.attached_file_ids = [fid_a]
    tv.checked = [(fid_a, "rpm")]
    tv.colors = {(fid_a, "rpm"): "#ff0000"}
    mw._project_view_controls(0)

    mw.chart_stack.set_mode("fft")
    mw.inspector.set_mode("fft")
    fft_state = mw.analysis_managers["fft"].get(0)
    fft_state.attached_file_ids = [fid_b]
    mw._project_analysis_attachments("fft", fft_state)

    expected_attached = list(tv.attached_file_ids)
    expected_checked = list(tv.checked)
    expected_colors = dict(tv.colors)

    mw.save_project(proj)

    tv_after = mw.view_manager.get(0)
    assert tv_after.attached_file_ids == expected_attached
    assert tv_after.checked == expected_checked
    assert tv_after.colors == expected_colors

    doc = json.loads(proj.read_text(encoding="utf-8"))
    saved_view = doc["views"][0]
    assert saved_view["attached_file_ids"] == expected_attached
    assert [tuple(row) for row in saved_view["checked"]] == expected_checked


def test_open_project_restores_non_time_mode_consistently(qtbot, qapp, tmp_path):
    # Reopening a project saved in a non-time mode must leave the chart,
    # the toolbar segment, and the inspector all agreeing on that mode —
    # not just the chart canvas (regression guard for the open_project
    # mode-restore path going through toolbar._set_mode).
    from mf4_analyzer.ui.main_window import MainWindow
    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.chart_stack.set_mode("fft")
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert mw2.chart_stack.current_mode() == "fft"
    assert mw2.toolbar.current_mode() == "fft"
    assert "频谱 · View 1" in mw2.navigator.channel_list.empty_state.text()


def test_open_project_keeps_analysis_empty_owner_after_time_view_restore(qtbot,
        qapp, tmp_path):
    """The final Time-view restore must not overwrite a visible analysis owner."""
    from mf4_analyzer.ui.main_window import MainWindow
    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    proj = tmp_path / "analysis-owner.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.view_manager.new_view() == 1
    mw.toolbar._set_mode("frf")
    assert mw.analysis_managers["frf"].new_view() == 1
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    assert mw2.chart_stack.current_mode() == "frf"
    assert mw2.view_manager.active == 1
    assert mw2.analysis_managers["frf"].active == 1
    assert "FRF · View 2" in mw2.navigator.channel_list.empty_state.text()


def test_open_project_preserves_source_bearing_views_without_computing(qtbot,
        qapp, tmp_path, monkeypatch):
    """All source-bearing Views restore intent, including inactive drafts."""
    from mf4_analyzer.ui.analysis_view_state import AnalysisViewState, PaneState
    from mf4_analyzer.ui.main_window import MainWindow
    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    # Give the Order view a source while the app is in 'time' mode — save then
    # preserves these sources (capture_sources only re-reads the navigator for
    # the CURRENT mode). Seed two FFT views to cover active and inactive drafts. Mutate the manager list directly so set_active
    # cannot rewrite the shared Time/FFT navigator mid-setup.
    mw.analysis_managers['order'].get(0).panes[0].sources = [(fid, 'rpm')]
    fft_mgr = mw.analysis_managers['fft']
    fft_mgr.get(0).panes[0].sources = [(fid, 'rpm')]
    fft_mgr.get(0).attached_file_ids = [fid]
    fft_mgr.views.append(AnalysisViewState(
        name="FFT 2",
        tab_color=fft_mgr.get(0).tab_color,
        panes=[PaneState(sources=[(fid, 'rpm')])],
        attached_file_ids=[fid],
    ))
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    recomputed = []
    monkeypatch.setattr(
        type(mw2), '_recompute_restored_analysis_view',
        lambda self, section, view_id: recomputed.append((section, view_id)),
    )
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert recomputed == []
    _drain_analysis_restore(qapp, mw2)
    assert recomputed == []
    assert not mw2._analysis_restore_pending
    assert mw2._analysis_jobs.progress_token("restore") is None
    assert len(mw2.analysis_managers['fft'].views) == 2
    for section in ('fft', 'order'):
        for state in mw2.analysis_managers[section].views:
            assert state.panes[0].sources[0][1] == 'rpm'


def test_open_project_keeps_inactive_fft_empty_until_clicking_compute(
        qapp, tmp_path, qtbot):
    """Switching restored active/inactive Views does not grant computation."""
    from mf4_analyzer.ui.analysis_view_state import AnalysisViewState, PaneState
    from mf4_analyzer.ui.main_window import MainWindow
    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=256)
    proj = tmp_path / "multi_fft.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    fft_mgr = mw.analysis_managers["fft"]
    fft_mgr.get(0).panes[0].sources = [(fid, "rpm")]
    fft_mgr.get(0).attached_file_ids = [fid]
    fft_mgr.views.append(AnalysisViewState(
        name="FFT 2",
        tab_color=fft_mgr.get(0).tab_color,
        panes=[PaneState(sources=[(fid, "rpm")])],
        attached_file_ids=[fid],
    ))
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    _drain_analysis_restore(qapp, mw2)

    fft_mgr2 = mw2.analysis_managers["fft"]
    assert len(fft_mgr2.views) == 2
    mw2.toolbar._set_mode("fft")
    qapp.processEvents()
    canvas = mw2.chart_stack.page_fft.pane_canvas(0)
    assert len(canvas._amp_curves) == 0
    other = 1 - fft_mgr2.active
    fft_mgr2.set_active(other)
    qapp.processEvents()
    assert len(canvas._amp_curves) == 0

    mw2.inspector.fft_ctx.btn_fft.click()
    assert len(canvas._amp_curves) >= 1


def test_fft_inspector_signal_is_saved_and_waits_for_compute_on_open(
        qapp, tmp_path, qtbot):
    """Inspector 单信号 persists as intent and remains ready for Compute."""
    from mf4_analyzer.ui.main_window import MainWindow
    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=256)
    proj = tmp_path / "fft_single.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.toolbar._set_mode("fft")
    mw._attach_files_to_active_context([fid])
    mw.navigator.set_checked_channels([])
    mw.inspector.fft_ctx.set_signal_candidates([("rpm", (fid, "rpm"))])
    mw.inspector.fft_ctx.combo_sig.setCurrentIndex(0)
    mw._capture_active_analysis_view("fft")
    assert mw.analysis_managers["fft"].get(0).panes[0].sources == [(fid, "rpm")]
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    _drain_analysis_restore(qapp, mw2)
    restored = mw2.analysis_managers["fft"].get(0).panes[0].sources
    assert restored and restored[0][1] == "rpm"
    mw2.toolbar._set_mode("fft")
    qapp.processEvents()
    canvas = mw2.chart_stack.page_fft.pane_canvas(0)
    assert len(canvas._amp_curves) == 0
    mw2.inspector.fft_ctx.btn_fft.click()
    assert len(canvas._amp_curves) >= 1


def test_open_project_multi_group_hdf_no_duplication(qtbot, qapp, tmp_path):
    """Regression: a 2-group .hdf must reload as 2 groups (not 4) on open_project.

    Bug: open_project called _load_one once per ProjectFileRef, so a 2-group
    .hdf with 2 refs → 2× _load_one → 4 groups. The fix deduplicates by path
    and assigns new fids in order from a single _load_one call.
    """
    import numpy as np
    from tests._helpers.head_hdf_factory import write_head_hdf
    from mf4_analyzer.ui.main_window import MainWindow

    n_scans = 8
    fast_samples = np.arange(n_scans * 2, dtype=float)  # factor 2, label_suffix "2x"
    slow_samples = np.arange(n_scans, dtype=float) * 5.0  # factor 1, label_suffix "1x"
    hdf = write_head_hdf(
        tmp_path / "synth.hdf",
        n_scans=n_scans,
        start_of_data=4096,
        channels=[
            {"name": "Accel", "factor": 2, "quantity": "acceleration",
             "unit": "m/s^2", "calibration": 1.0, "samples": fast_samples},
            {"name": "Speed", "factor": 1, "quantity": "speed of rotation",
             "unit": "deg/s", "calibration": 1.0, "samples": slow_samples},
        ],
    )

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(hdf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 2, "sanity: _load_one of a 2-group .hdf must yield 2 FileData"
    assert mw.view_manager.get(0).attached_file_ids == list(mw.files)

    proj = tmp_path / "multi.tlproj"
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    # THE regression: buggy code gives 4 (two _load_one calls × 2 groups each)
    assert len(mw2.files) == 2, (
        f"expected 2 groups after roundtrip, got {len(mw2.files)} — "
        "likely double-load bug in open_project"
    )
    suffixes = {fd.label_suffix for fd in mw2.files.values()}
    assert suffixes == {"2x", "1x"}, f"wrong label_suffixes after roundtrip: {suffixes}"
    assert mw2.view_manager.get(0).attached_file_ids == list(mw2.files)
    for fid, fd in mw2.files.items():
        assert fd.fs > 0, f"fid {fid} has non-positive fs={fd.fs}"


def test_open_project_keeps_simultaneous_file_time_and_does_not_rescale(qtbot,
        qapp, tmp_path, monkeypatch):
    """A saved simultaneous rate from the old channel-count formula is not reapplied.

    Manual overrides stay at the saved rate. View limits are not divided by
    the channel count, and the project file on disk is not rewritten.
    """
    import json

    import numpy as np

    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.head_hdf_factory import write_head_hdf

    n_scans = 16
    delta = 1.0 / 24000.0
    hdf = write_head_hdf(
        tmp_path / "sim.hdf",
        n_scans=n_scans,
        delta=delta,
        scan_mode="simultaneous",
        first_value=1.5,
        channels=[
            {"name": "A", "factor": 1, "quantity": "acceleration",
             "unit": "m/s^2", "calibration": 1.0,
             "samples": np.arange(n_scans, dtype=float)},
            {"name": "B", "factor": 1, "quantity": "acceleration",
             "unit": "m/s^2", "calibration": 1.0,
             "samples": np.arange(n_scans, dtype=float) + 1},
        ],
    )
    proj = tmp_path / "sim.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(hdf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert len(mw.files) == 1
    assert next(iter(mw.files.values())).fs == pytest.approx(24000.0)
    mw.save_project(proj)

    payload = json.loads(proj.read_text(encoding="utf-8"))
    legacy_fs = 24000.0 / 2.0
    payload["files"][0]["fs"] = legacy_fs
    payload["views"][0]["xlim"] = [0.25, 0.5]
    proj.write_text(json.dumps(payload), encoding="utf-8")

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    monkeypatch.setattr(mw2, "toast", lambda *args, **kwargs: None)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    restored = next(iter(mw2.files.values()))
    assert len(mw2.files) == 1
    assert restored.fs == pytest.approx(24000.0)
    assert restored.time_array[0] == pytest.approx(1.5)
    assert restored.time_array[1] - restored.time_array[0] == pytest.approx(delta)
    assert mw2.view_manager.get(0).xlim == (0.25, 0.5)
    notices = mw2._project_restore_health.timebase_notices
    assert any("simultaneous" in notice for notice in notices)
    assert json.loads(proj.read_text(encoding="utf-8"))["files"][0]["fs"] == legacy_fs

    payload["files"][0]["fs"] = 800.0
    payload["files"][0]["time_source"] = "manual"
    proj.write_text(json.dumps(payload), encoding="utf-8")
    mw3 = MainWindow()
    qtbot.addWidget(mw3)
    monkeypatch.setattr(mw3, "toast", lambda *args, **kwargs: None)
    mw3.open_project(proj)
    qtbot.waitUntil(lambda: not mw3._imports.busy, timeout=15000)
    manual = next(iter(mw3.files.values()))
    assert manual.fs == pytest.approx(800.0)
    assert manual.time_array[0] == pytest.approx(0.0)
    assert manual.time_array[1] == pytest.approx(1.0 / 800.0)
    assert mw3.view_manager.get(0).xlim == (0.25, 0.5)
    assert any("手动采样率" in notice for notice in mw3._project_restore_health.timebase_notices)


@pytest.mark.parametrize(("suffix", "legacy"), [("blf", False), ("blf", True), ("asc", False)])
def test_project_roundtrip_restores_can_dbc_binding_without_picker(
    qtbot, qapp, tmp_path, monkeypatch, suffix, legacy,
):
    pytest.importorskip("can", reason="python-can not installed (win32-gated)")
    pytest.importorskip("cantools", reason="cantools not installed")

    from PyQt5.QtCore import QSettings
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui import project_io as pio
    from tests._helpers.blf_factory import write_sample_asc, write_sample_blf, write_two_message_dbc

    settings = QSettings(str(tmp_path / "recent-dbc.ini"), QSettings.IniFormat)
    settings.clear()
    monkeypatch.setattr(
        MainWindow,
        "_blf_dbc_settings",
        lambda self: settings,
        raising=False,
    )

    dbc_dir = tmp_path / "dbc"
    dbc_dir.mkdir()
    dbc = write_two_message_dbc(dbc_dir / "bus.dbc")
    writer = write_sample_blf if suffix == "blf" else write_sample_asc
    log = writer(tmp_path / f"log.{suffix}", n=5)
    proj = tmp_path / "s.tlproj"
    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "cache"))

    mw = MainWindow()
    qtbot.addWidget(mw)
    stub_dbc_dialog(monkeypatch, mw, [dbc])
    mw._load_one(str(log))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.save_project(proj)

    doc = pio.load_project_from_json(proj)
    digest = hashlib.sha256(dbc.read_bytes()).hexdigest()
    assert doc.files[0].dbc_refs[0].sha256 == digest
    if legacy:
        payload = json.loads(proj.read_text(encoding="utf-8"))
        del payload["files"][0]["dbc_refs"][0]["sha256"]
        proj.write_text(json.dumps(payload), encoding="utf-8")

    settings.clear()
    settings.sync()

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    # No answers: the project's DBC binding must load without the dialog.
    stub_dbc_dialog(monkeypatch, mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    assert len(mw2.files) == 1
    fd = next(iter(mw2.files.values()))
    assert "EngineSpeed" in fd.channels
    assert fd.source_metadata["dbc_paths"] == [str(dbc.resolve())]
    assert fd.source_metadata["dbc_binding"]["members"][0]["sha256"] == digest
    assert not mw2._project_session_is_dirty()
    assert any("无法核验历史" in warning for warning in fd.source_metadata["warnings"]) is legacy
    if legacy:
        assert pio.load_project_from_json(proj).files[0].dbc_refs[0].sha256 is None
        assert mw2.save_project(proj)
        assert pio.load_project_from_json(proj).files[0].dbc_refs[0].sha256 == digest


@pytest.mark.parametrize(
    ("answer", "with_rule", "two_members"),
    [
        ("cancel", True, False),
        ("skip", False, False),
        ("locate", True, True),
        ("replace", True, False),
    ],
)
def test_missing_project_dbc_does_not_use_folder_rule(
    qtbot, tmp_path, monkeypatch, answer, with_rule, two_members,
):
    pytest.importorskip("can")
    pytest.importorskip("cantools")

    from PyQt5.QtCore import QSettings
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.blf_dbc_choice import DbcChoice
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import (
        write_engine_only_dbc, write_sample_blf, write_two_message_dbc,
    )

    settings = QSettings(str(tmp_path / "recent-dbc.ini"), QSettings.IniFormat)
    monkeypatch.setattr(MainWindow, "_blf_dbc_settings", lambda self: settings)
    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "cache"))
    dbc_a = write_two_message_dbc(tmp_path / "a.dbc")
    original_dbc = dbc_a.read_bytes()
    assert original_dbc.count(b"(0.01,") == 1
    dbc_b = tmp_path / "b.dbc"
    dbc_b.write_bytes(original_dbc.replace(b"(0.01,", b"(0.02,"))
    logs = tmp_path / "logs"
    logs.mkdir()
    log = write_sample_blf(logs / "a.blf", n=5)
    csv = tmp_path / "keep.csv"
    _write_csv(csv)
    project = tmp_path / "s.tlproj"

    window = MainWindow()
    qtbot.addWidget(window)
    saved_paths = (str(dbc_a),)
    if two_members:
        saved_paths = (str(write_engine_only_dbc(tmp_path / "engine.dbc")), *saved_paths)
    stub_dbc_dialog(monkeypatch, window, DbcChoice("open", saved_paths, remember=False))
    window._load_one(str(log))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    initial_fd = next(iter(window.files.values()))
    assert initial_fd.data["Speed"].iloc[0] == pytest.approx(20)
    assert initial_fd.channel_units["Speed"] == "km/h"
    window._load_one(str(csv))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert window.save_project(project)
    original_project = project.read_bytes()
    moved = dbc_a.rename(tmp_path / "moved.dbc")
    before_rule = None
    if with_rule:
        before_rule = window._dbc_library.remember([dbc_b])
        window._dbc_library.add_rule(before_rule.id, logs)
        before_rule = window._dbc_library.rule_for(logs)

    restored = MainWindow()
    qtbot.addWidget(restored)
    before_records = list(restored._dbc_library.records)
    if answer == "locate":
        relocated = (*saved_paths[:-1], str(moved))
        choice = stub_dbc_dialog(
            monkeypatch, restored, DbcChoice("relocate", relocated), DbcChoice("open", relocated),
        )
    else:
        choice = stub_dbc_dialog(monkeypatch, restored, {
            "cancel": None,
            "skip": DbcChoice("skip_source", ()),
            "replace": DbcChoice("open", (str(dbc_b),), rule=True),
        }[answer])
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)

    loaded_can = [fd for fd in restored.files.values() if "Speed" in fd.channels]
    unexpected_samples = [fd.data["Speed"].tolist() for fd in loaded_can]
    assert len(choice.calls) == (2 if answer == "locate" else 1), (
        f"project published {unexpected_samples} without confirmation"
    )
    saved_view = choice.view(0, "a.dbc")
    assert saved_view.state == "missing"
    assert saved_view.paths == tuple(str(Path(path).resolve()) for path in saved_paths)
    assert saved_view.missing == (str(dbc_a.resolve()),)
    if answer == "cancel":
        assert not restored.files and restored._project_path is None
    elif answer == "skip":
        assert [fd.filename for fd in restored.files.values()] == [csv.name]
        assert restored._project_restore_health.missing_paths == [str(log)]
    else:
        assert len(loaded_can) == 1
        assert len(restored.files) == 2
        assert loaded_can[0].channel_units["Speed"] == "km/h"
        expected = [20, 20, 21, 22, 23] if answer == "locate" else [40, 40, 42, 44, 46]
        assert unexpected_samples[0] == pytest.approx(expected)
        assert restored._project_session_is_dirty()
    assert project.read_bytes() == original_project
    assert restored._dbc_library.records == before_records
    assert restored._dbc_library.rule_for(logs) == before_rule


@pytest.fixture
def saved_can_project(qtbot, tmp_path, monkeypatch):
    pytest.importorskip("can")
    pytest.importorskip("cantools")

    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.blf_factory import write_sample_blf, write_two_message_dbc

    monkeypatch.setenv("TRACELAB_CACHE_DIR", str(tmp_path / "cache"))
    dbc = write_two_message_dbc(tmp_path / "bus.dbc")
    log = write_sample_blf(tmp_path / "log.blf", n=5)
    project = tmp_path / "s.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    stub_dbc_dialog(monkeypatch, window, [dbc])
    window._load_one(str(log))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(window.files) == 1
    assert window.save_project(project)
    return window, project, dbc, log


@pytest.mark.parametrize("failure", ["changed_bytes", "invalid_digest", "partial_digest"])
def test_saved_project_dbc_must_have_consistent_content_evidence(
    qtbot, tmp_path, monkeypatch, saved_can_project, failure,
):
    import os
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    window, project, dbc, _log = saved_can_project
    original = dbc.read_bytes()
    payload = json.loads(project.read_text(encoding="utf-8"))
    saved_digest = hashlib.sha256(original).hexdigest()
    assert payload["files"][0]["dbc_refs"][0]["sha256"] == saved_digest
    if failure == "changed_bytes":
        stat = dbc.stat()
        dbc.write_bytes(original.replace(b"(0.01,", b"(0.02,"))
        os.utime(dbc, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        assert dbc.stat().st_size == stat.st_size and dbc.stat().st_mtime_ns == stat.st_mtime_ns
        assert window.save_project(project)
        saved = json.loads(project.read_text(encoding="utf-8"))
        assert saved["files"][0]["dbc_refs"][0]["sha256"] == saved_digest
    elif failure == "invalid_digest":
        payload["files"][0]["dbc_refs"][0]["sha256"] = None
        project.write_text(json.dumps(payload), encoding="utf-8")
    else:
        other_dbc = tmp_path / "another.dbc"
        other_dbc.write_bytes(original)
        payload["files"][0]["dbc_refs"].append({
            "path_abs": str(other_dbc), "path_rel": other_dbc.name,
        })
        project.write_text(json.dumps(payload), encoding="utf-8")

    restored = MainWindow()
    qtbot.addWidget(restored)
    monkeypatch.setattr(QMessageBox, "warning", lambda *_args, **_kwargs: None)
    dialog = stub_dbc_dialog(monkeypatch, restored, None)
    before_restore = project.read_bytes()
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert len(dialog.calls) == 1
    assert not restored.files and restored._project_path is None
    assert project.read_bytes() == before_restore


def test_project_prefers_the_dbc_location_with_the_saved_digest(
    qtbot, tmp_path, monkeypatch, saved_can_project,
):
    from mf4_analyzer.ui.main_window import MainWindow

    _window, project, dbc, _log = saved_can_project
    new_folder = tmp_path / "moved"
    new_folder.mkdir()
    (new_folder / dbc.name).write_bytes(dbc.read_bytes().replace(b"(0.01,", b"(0.02,"))
    relocated_project = project.rename(new_folder / project.name)

    restored = MainWindow()
    qtbot.addWidget(restored)
    stub_dbc_dialog(monkeypatch, restored)
    restored.open_project(relocated_project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fd = next(iter(restored.files.values()))
    assert fd.data["Speed"].iloc[0] == pytest.approx(20)
    assert fd.source_metadata["dbc_paths"] == [str(dbc.resolve())]


def test_project_does_not_share_a_reload_between_different_dbc_bindings(
    qtbot, tmp_path, monkeypatch, saved_can_project,
):
    from mf4_analyzer.ui.main_window import MainWindow

    _window, project, dbc, _log = saved_can_project
    other = tmp_path / "another.dbc"
    changed = dbc.read_bytes().replace(b"(0.01,", b"(0.02,")
    other.write_bytes(changed)
    payload = json.loads(project.read_text(encoding="utf-8"))
    row = dict(payload["files"][0], fid="f1", dbc_refs=[{
        "path_abs": str(other), "path_rel": other.name,
        "sha256": hashlib.sha256(changed).hexdigest(),
    }])
    payload["files"].append(row)
    project.write_text(json.dumps(payload), encoding="utf-8")

    restored = MainWindow()
    qtbot.addWidget(restored)
    stub_dbc_dialog(monkeypatch, restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert [fd.data["Speed"].iloc[0] for fd in restored.files.values()] == pytest.approx([20, 40])


@pytest.mark.parametrize("keep", [True, False])
def test_project_replacement_asks_whether_to_keep_previous_dbc_exclusions(
    qtbot, tmp_path, monkeypatch, saved_can_project, keep,
):
    from mf4_analyzer.ui.main_window import MainWindow

    _window, project, dbc, _log = saved_can_project
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["files"][0]["dbc_excluded_keys"] = [0x123]
    project.write_text(json.dumps(payload), encoding="utf-8")
    replacement = tmp_path / "replacement.dbc"
    replacement.write_bytes(dbc.read_bytes().replace(b"(0.01,", b"(0.02,"))
    dbc.unlink()

    restored = MainWindow()
    qtbot.addWidget(restored)
    answers = []
    monkeypatch.setattr(
        restored, "_confirm_project_dbc_exclusions", lambda keys: answers.append(keys) or keep,
    )
    stub_dbc_dialog(monkeypatch, restored, [replacement])
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fd = next(iter(restored.files.values()))
    assert answers == [(0x123,)]
    assert fd.data["Speed"].iloc[0] == pytest.approx(40)
    assert ("EngineSpeed" in fd.channels) is not keep
    assert fd.source_metadata["dbc_binding"]["excluded_keys"] == ([0x123] if keep else [])


def test_can_decode_refuses_dbc_changed_after_the_gui_probe(
    qtbot, monkeypatch, saved_can_project,
):
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    _window, _project, dbc, log = saved_can_project
    before = dbc.read_bytes()
    opened = MainWindow()
    qtbot.addWidget(opened)
    broker = opened._imports.broker
    attempted = []

    def replace_before_decode(method, path, *, kwargs, **options):
        if method == "load_can_log":
            attempted.append(kwargs["dbc_binding"])
            dbc.write_bytes(before.replace(b"(0.01,", b"(0.02,"))
        return broker(method, path, kwargs=kwargs, **options)

    monkeypatch.setattr(opened._imports, "broker", replace_before_decode)
    messages = []
    monkeypatch.setattr(QMessageBox, "critical", lambda _window, title, text: messages.append((title, text)))
    stub_dbc_dialog(monkeypatch, opened, [dbc])
    opened._load_one(str(log))
    qtbot.waitUntil(lambda: not opened._imports.busy, timeout=15000)
    assert len(attempted) == 1
    assert not opened.files
    assert opened._imports.failures[-1]["code"] == "dbc_changed"
    assert messages[0][0] == "DBC 已变化"


def test_project_preserves_explicit_raw_can_payload_mode(qtbot, monkeypatch, saved_can_project):
    from mf4_analyzer.ui.main_window import MainWindow

    _window, project, _dbc, _log = saved_can_project
    payload = json.loads(project.read_text(encoding="utf-8"))
    payload["files"][0]["can_decode_mode"] = "raw"
    payload["files"][0]["dbc_refs"] = []
    project.write_text(json.dumps(payload), encoding="utf-8")

    restored = MainWindow()
    qtbot.addWidget(restored)
    stub_dbc_dialog(monkeypatch, restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fd = next(iter(restored.files.values()))
    assert any("byte0" in channel for channel in fd.channels)
    assert fd.source_metadata["can_decode_mode"] == "raw"
    assert restored.save_project(project)
    assert json.loads(project.read_text(encoding="utf-8"))["files"][0]["can_decode_mode"] == "raw"


def test_open_project_skips_missing(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from PyQt5.QtWidgets import QMessageBox
    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    csv_b = tmp_path / "b.csv"; _write_csv(csv_b)
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.save_project(proj)
    csv_b.unlink()  # make one file missing

    warned = {}
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda *a, **k: warned.setdefault("hit", True))
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert [fd.filename for fd in mw2.files.values()] == ["a.csv"]
    assert warned.get("hit") is True
    health = mw2._project_restore_health
    assert health.degraded is True
    assert health.missing_paths
    assert health.missing_old_fids


def test_degraded_project_save_clears_health_after_confirm(qtbot, qapp, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from PyQt5.QtWidgets import QMessageBox

    csv_a = tmp_path / "a.csv"; _write_csv(csv_a)
    csv_b = tmp_path / "b.csv"; _write_csv(csv_b)
    proj = tmp_path / "s.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.save_project(proj)
    csv_b.unlink()

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert restored._project_restore_health.degraded is True

    confirmed = []
    monkeypatch.setattr(
        restored,
        "_confirm_degraded_project_save",
        lambda *a, **k: confirmed.append(True) or True,
    )
    out = tmp_path / "rewritten.tlproj"
    assert restored.save_project(out) is True
    assert confirmed == [True]
    assert restored._project_restore_health.degraded is False
    assert out.is_file()


def test_project_roundtrip_preserves_per_channel_ylims(qtbot, qapp, tmp_path):
    """A3: ylims keys embed fid; remap_view_fids must rewrite them on reopen.

    Same-window reopen advances ``_fc`` so the remapped fid differs from the
    saved one — the only way this assertion stays red until remapping lands.
    """
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pg_canvas._shared import _view_state_channel_key

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=200)
    proj = tmp_path / "ylims-roundtrip.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    old_fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(old_fid, "rpm")])
    mw.plot_time()
    qapp.processEvents()

    plotted = mw.canvas_time.get_visible_ylims()
    assert plotted, "expected rpm subplot after plot_time"
    # ylims keys use the on-canvas display name (``[short] channel``), not the
    # bare navigator channel id — take the live key rather than reconstructing.
    old_key = next(iter(plotted))
    assert json.loads(old_key)[0] == old_fid
    lo, hi = plotted[old_key]
    span = hi - lo if hi > lo else 1.0
    saved_ylim = (lo + span * 0.2, hi - span * 0.2)
    mw.canvas_time.restore_visible_ylims({old_key: saved_ylim})
    qapp.processEvents()
    assert mw.canvas_time.get_visible_ylims()[old_key] == pytest.approx(saved_ylim)
    mw._capture_current_view()
    assert mw.view_manager.get(0).ylims[old_key] == pytest.approx(saved_ylim)
    mw.save_project(proj)

    payload = json.loads(proj.read_text(encoding="utf-8"))
    assert old_key in payload["views"][0]["ylims"]
    assert payload["views"][0]["ylims"][old_key] == pytest.approx(list(saved_ylim))

    mw.open_project(proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()

    new_fid = next(iter(mw.files))
    assert new_fid != old_fid
    _, channel_name = json.loads(old_key)
    new_key = _view_state_channel_key(new_fid, channel_name)
    assert old_key not in mw.view_manager.get(0).ylims
    assert mw.view_manager.get(0).ylims.get(new_key) == pytest.approx(saved_ylim)
    assert mw.canvas_time.get_visible_ylims().get(new_key) == pytest.approx(
        saved_ylim
    )


def test_viewstate_from_dict_skips_degenerate_ylims_and_xlim():
    """B6: residual / non-finite pairs must not resurrect a pathological window."""
    from mf4_analyzer.ui.view_state import ViewState
    from mf4_analyzer.ui_kit.ticks_math import _DEGENERATE_SPAN_RATIO

    mid = 35.0
    residue = mid * _DEGENERATE_SPAN_RATIO * 0.5
    ok_key = '["f0","ok"]'
    bad_key = '["f0","residue"]'
    nan_key = '["f0","nan"]'
    flat_key = '["f0","flat"]'

    state = ViewState.from_dict({
        "name": "V",
        "tab_color": "#2d7ff9",
        "xlim": [mid - residue / 2.0, mid + residue / 2.0],
        "ylims": {
            ok_key: [-10.0, 10.0],
            bad_key: [mid - residue / 2.0, mid + residue / 2.0],
            nan_key: [float("nan"), 1.0],
            flat_key: [5.0, 5.0],
        },
    })

    assert state.xlim is None
    assert state.ylims == {ok_key: (-10.0, 10.0)}


def test_file_removal_drops_ylims_for_closed_fid():
    """A3: close-file cleanup must scrub composite ylims keys for removed fids."""
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pg_canvas._shared import _view_state_channel_key
    from mf4_analyzer.ui.view_state import ViewState

    keep = _view_state_channel_key("f2", "speed")
    drop = _view_state_channel_key("f1", "speed")
    state = ViewState(
        name="Scoped",
        tab_color="#2d7ff9",
        attached_file_ids=["f1", "f2"],
        checked=[("f1", "speed"), ("f2", "speed")],
        ylims={
            drop: (-1.0, 1.0),
            keep: (-2.0, 2.0),
        },
    )

    MainWindow._filter_time_view_state_for_removed_fids(state, {"f1"})

    assert drop not in state.ylims
    assert state.ylims == {keep: (-2.0, 2.0)}


def test_file_and_channel_removal_prune_persisted_channel_axis_groups():
    """View-owned composite group ids cannot outlive their channel identity."""
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.view_state import ViewState

    state = ViewState(
        name="Scoped",
        tab_color="#2d7ff9",
        attached_file_ids=["f1", "f2"],
        checked=[("f1", "speed"), ("f2", "speed")],
        axis_opts={
            "channel_axis_groups": {
                '["f1","speed"]': "axis-1",
                '["f2","speed"]': "axis-2",
            },
        },
    )

    MainWindow._filter_time_view_state_for_removed_fids(state, {"f1"})
    assert state.axis_opts["channel_axis_groups"] == {
        '["f2","speed"]': "axis-2",
    }

    MainWindow._filter_time_view_state_for_removed_channels(
        state, {("f2", "speed")},
    )
    assert "channel_axis_groups" not in state.axis_opts


def test_load_wwt_reports_skipped_channels_once(qtbot, qapp, tmp_path, monkeypatch):
    """Real degraded skip (unknown tag) surfaces once: on the notice card.

    The View-import outcome names the same record as ``unknown_record``; it
    must not repeat it as a bottom toast next to the card.
    """
    from tests._helpers.import_notice import capture_notices, notice_text
    import numpy as np

    from mf4_analyzer.ui.main_window import MainWindow
    from tests.test_wwt_format import _make_header, _make_record

    n = 120
    vals = np.arange(n, dtype=np.float64)
    body = _make_record(b"Zeit", n, name=b"Time", unit=b"s")
    body += _make_record(b"Wxyz", n, name=b"Mystery", payload=b"\x01" * 37)
    body += _make_record(b"Real", n, name=b"Weg", unit=b"mm", payload=vals.tobytes())
    p = tmp_path / "skip.wwt"
    p.write_bytes(_make_header(3) + body)

    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    notices = capture_notices(monkeypatch, mw)
    monkeypatch.setattr(mw._wwt_import, "_ask_layout", lambda *a, **k: True)
    mw._load_one(str(p))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    fd = next(iter(mw.files.values()))
    skipped = fd.source_metadata.get("skipped_channels") or []
    aux_names = [
        item["name"] if isinstance(item, dict) else item
        for item in fd.source_metadata.get("wwt_auxiliary_records") or []
    ]
    assert "Mystery" in skipped
    assert "Mystery" not in aux_names

    assert len(notices) == 1
    assert notice_text(notices[0]).count("Mystery") == 1, notices
    assert not [msg for msg, _lv in toasts if "Mystery" in msg], toasts


def test_retained_auxiliary_does_not_toast_skipped(qtbot, qapp, tmp_path, monkeypatch):
    """RED: limit/line records stay in the store and must not yellow-toast 未导入."""
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt

    path = wwt.channel_xy_with_auxiliaries(tmp_path / "aux.wwt")
    mw = MainWindow()
    qtbot.addWidget(mw)
    from tests._helpers.import_notice import capture_notices, notice_text

    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    notices = capture_notices(monkeypatch, mw)
    monkeypatch.setattr(mw._wwt_import, "_ask_layout", lambda *a, **k: True)
    monkeypatch.setattr(mw, "plot_time", lambda *a, **k: None)
    monkeypatch.setattr(mw, "_apply_active_view", lambda *a, **k: None)
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    fd = next(iter(mw.files.values()))
    skipped = fd.source_metadata.get("skipped_channels") or []
    aux_entries = fd.source_metadata.get("wwt_auxiliary_records") or []
    aux_names = [
        item["name"] if isinstance(item, dict) else item
        for item in aux_entries
    ]
    assert wwt.LIMIT_HI in aux_names
    assert wwt.LIMIT_LO in aux_names
    assert wwt.LINE_X in aux_names
    assert wwt.LIMIT_HI not in skipped
    assert wwt.LIMIT_LO not in skipped
    assert wwt.LINE_X not in skipped
    assert wwt.CHAN_X in fd.data.columns and wwt.CHAN_Y in fd.data.columns
    assert wwt.LIMIT_HI not in fd.data.columns
    store = fd.source_metadata.get("wwt_record_store")
    assert store is not None
    store_names = [getattr(item, "name", None) for item in store]
    assert wwt.LIMIT_HI in store_names
    assert wwt.LIMIT_LO in store_names
    assert wwt.LINE_X in store_names

    warn = [(m, lv) for m, lv in toasts if lv in {"warning", "warn"}]
    leaked = [
        msg for msg, _lv in warn
        if "未导入" in msg and any(name in msg for name in aux_names)
    ]
    assert leaked == [], warn
    shown = "\n".join(notice_text(notice) for notice in notices)
    assert not any(name in shown for name in aux_names), notices


def test_load_zfd_illegal_dt_rejects_and_does_not_register(qtbot, qapp, tmp_path, monkeypatch):
    """Illegal ZFD timebase fails closed: no source, no success toast."""
    from PyQt5.QtWidgets import QMessageBox

    from mf4_analyzer.ui.main_window import MainWindow
    from tests.zfd_fixtures import write_minimal_zfd

    p = write_minimal_zfd(tmp_path / "bad-dt.zfd", dt=float("nan"), count=4)
    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    crits = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: crits.append(a))
    mw._load_one(str(p))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert mw.files == {}
    assert not any(lv == "success" for _m, lv in toasts)
    assert not any("已加载" in m for m, _lv in toasts)
    assert crits
    assert any("时间轴无效" in str(item) for item in crits)


def test_load_zfd_slow_dt_loads_without_estimate_toast(qtbot, qapp, tmp_path, monkeypatch):
    """Legal slow ZFD keeps declared dt and must not toast 估算."""
    from mf4_analyzer.ui.main_window import MainWindow
    from tests.zfd_fixtures import write_minimal_zfd

    p = write_minimal_zfd(tmp_path / "slow.zfd", dt=7200.0, count=4)
    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    mw._load_one(str(p))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(mw.files) == 1
    fd = next(iter(mw.files.values()))
    assert fd.fs == pytest.approx(1.0 / 7200.0)
    assert fd.time_array[1] - fd.time_array[0] == pytest.approx(7200.0)
    assert fd.source_metadata.get("fs_estimated") is False
    warn = [(m, lv) for m, lv in toasts if lv == "warning"]
    assert not any("估算" in m for m, _ in warn), toasts
    assert any(lv == "success" and "已加载" in m for m, lv in toasts)
    row = next(iter(mw.navigator._rows.values()))
    assert "估算" not in row.import_badge().toolTip()


def test_load_zfd_truncated_keeps_existing_source(qtbot, qapp, tmp_path, monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    from mf4_analyzer.ui.main_window import MainWindow
    from tests.zfd_fixtures import write_minimal_zfd, write_truncated_last_channel

    good = write_minimal_zfd(tmp_path / "good.zfd", dt=0.001, count=8)
    bad = write_truncated_last_channel(tmp_path / "cut.zfd", count=16, drop_bytes=24)
    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    crits = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: crits.append(a))
    mw._load_one(str(good))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    existing = dict(mw.files)

    toasts.clear()
    mw._load_one(str(bad))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert list(mw.files) == list(existing)
    assert next(iter(mw.files.values())).filename == "good.zfd"
    assert not any(lv == "success" for _m, lv in toasts)
    assert crits
    assert any("不完整" in str(item) for item in crits)


def test_open_project_zfd_truncated_file_is_visible_and_unregistered(qtbot,
    qapp, tmp_path, monkeypatch,
):
    from PyQt5.QtWidgets import QMessageBox

    from mf4_analyzer.ui.main_window import MainWindow
    from tests.zfd_fixtures import write_minimal_zfd, write_truncated_last_channel

    src = tmp_path / "session.zfd"
    write_minimal_zfd(src, dt=0.001, count=8)
    proj = tmp_path / "zfd-restore.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(src))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    mw.save_project(proj)
    write_truncated_last_channel(src, count=8, drop_bytes=20)

    crits = []
    warns = []
    toasts = []
    monkeypatch.setattr(QMessageBox, "critical", lambda *a, **k: crits.append(a))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warns.append(a))
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    monkeypatch.setattr(mw2, "toast", lambda msg, level="info": toasts.append((msg, level)))
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)

    assert list(mw2.files) == []
    health = mw2._project_restore_health
    visible = bool(crits) or bool(toasts) or bool(getattr(health, "degraded", False))
    assert visible
    assert not any("已加载" in m and lv == "success" for m, lv in toasts)


def test_load_hdf_reports_renamed_channels_summary(qtbot, qapp, tmp_path, monkeypatch):
    """D4: silent [idx] renames surface as one notice group after load."""
    import numpy as np

    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.head_hdf_factory import write_head_hdf
    from tests._helpers.import_notice import capture_notices, group_headings

    n = 4
    dup = lambda s: {
        "name": "Com_Motor_Torque", "factor": 1, "quantity": "torque",
        "unit": "Nm", "calibration": 1.0, "samples": s,
    }
    hdf = write_head_hdf(
        tmp_path / "dup.hdf", n_scans=n, delta=1.0, start_of_data=4096,
        channels=[dup(np.zeros(n)), dup(np.arange(n, dtype=float))])

    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    notices = capture_notices(monkeypatch, mw)
    mw._load_one(str(hdf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(notices) == 1, toasts
    assert "重名通道 · 1 个" in group_headings(notices[0])
    assert not [m for m, lv in toasts if lv == "warning"], toasts


def test_load_mat_reports_skipped_vars(qtbot, qapp, tmp_path, monkeypatch):
    """D3: MAT skipped_vars surface like HDF dropped_channels."""
    import numpy as np
    from scipy.io import savemat

    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.import_notice import capture_notices

    p = tmp_path / "skip.mat"
    savemat(str(p), {
        "t": np.arange(8, dtype=float) * 0.001,
        "sig": np.arange(8, dtype=float),
        "notes": np.array(["hello"]),
    })
    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda msg, level="info": toasts.append((msg, level)))
    notices = capture_notices(monkeypatch, mw)
    mw._load_one(str(p))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(notices) == 1, toasts
    groups = {g.code: g for g in notices[0].groups}
    assert groups["legacy:skipped_vars"].heading == "未导入变量 · 1 个"
    assert groups["legacy:skipped_vars"].examples == ("notes",)


def test_import_notice_dedupes_file_level_dropped_across_groups():
    """HDF dropped/renamed lists are file-level and copied into every raster group.

    Three groups × two dropped channels must count 「2 个」 once, not 「6 个」.
    """
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    smeta = {
        "dropped_channels": [
            {"name": "CAN 1@SQuadriga", "reason": "non-FLOAT32: UINT32"},
            {"name": "Label", "reason": "all-NaN"},
        ],
        "renamed_channels": [
            {"original": "Speed", "renamed": "Speed [2]"},
        ],
    }
    notice = summarize_import_notice([smeta, smeta, smeta])
    groups = {g.code: g for g in notice.groups}
    assert groups["legacy:dropped_channels"].heading == "未导入通道 · 2 个"
    assert groups["legacy:dropped_channels"].examples == ("CAN 1@SQuadriga", "Label")
    assert groups["legacy:renamed_channels"].heading == "重名通道 · 1 个"
    assert groups["legacy:renamed_channels"].examples == ("Speed → Speed [2]",)


def test_import_notice_surfaces_and_dedupes_source_warnings():
    """File-level HDF warnings are reported once across raster groups."""
    from mf4_analyzer.io.import_diagnostics import summarize_import_notice

    warning = "通道 L 含非有限样本，已原样保留"
    smeta = {"warnings": [warning]}
    notice = summarize_import_notice([smeta, smeta, smeta])
    assert [g.heading for g in notice.groups] == [warning]


def test_load_hdf_rejects_incomplete_ch_order(qtbot, qapp, tmp_path, monkeypatch):
    """A missing ch-order entry is a load error, not an estimated factor."""
    from PyQt5.QtWidgets import QMessageBox

    from mf4_analyzer.ui.main_window import MainWindow
    from tests.test_head_hdf_loader import _write_hdf_with_extra_channel_def

    hdf = _write_hdf_with_extra_channel_def(tmp_path / "assumed_factor.hdf")
    mw = MainWindow()
    qtbot.addWidget(mw)
    crits = []
    monkeypatch.setattr(
        QMessageBox, "critical", lambda *args, **kwargs: crits.append(args),
    )
    mw._load_one(str(hdf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert list(mw.files) == []
    assert crits
    assert any("不再按 1 估算" in str(args) for args in crits)


def test_load_zfd_reports_renamed_channels_summary(qtbot, qapp, tmp_path, monkeypatch):
    """F5: ZFD in-group [marker_id] renames surface like HDF/WWT/TDMS."""
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.import_notice import capture_notices, group_headings
    from tests.test_zfd_format import _write_zfd_duplicate_names

    zfd = _write_zfd_duplicate_names(tmp_path / "dup.zfd")
    mw = MainWindow()
    qtbot.addWidget(mw)
    toasts = []
    monkeypatch.setattr(
        mw, "toast", lambda msg, level="info": toasts.append((msg, level)),
    )
    notices = capture_notices(monkeypatch, mw)
    mw._load_one(str(zfd))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)

    assert len(notices) == 1, toasts
    assert "重名通道 · 1 个" in group_headings(notices[0])


def test_close_all_cancel_keeps_ultraview_board(qapp, qtbot, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.ultraview_state import UltraViewRef, add_ref, membership_set

    mw = MainWindow()
    qtbot.addWidget(mw)
    uv = mw._ultraview
    view_id = str(mw.view_manager.get(0).view_id)
    add_ref(uv.board, UltraViewRef("time", view_id))
    uv.board.name = "会话保留"
    mw.files["f1"] = object()
    mw.navigator.add_file = lambda *a, **kw: None
    mw.navigator.remove_file = lambda *a, **kw: None
    monkeypatch.setattr(mw, "_confirm_global_file_close", lambda *a, **k: False)

    mw.close_all()

    assert "f1" in mw.files
    assert uv.board.name == "会话保留"
    assert UltraViewRef("time", view_id) in membership_set(uv.board)


def test_project_roundtrip_restores_remarks_and_dual_cursor(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=40)
    proj = tmp_path / "overlay.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(fid, "rpm")])
    mw.plot_time()
    qapp.processEvents()

    _add_remark_on_first_axis(mw.canvas_time, 0.10, 10.0)
    live = mw.canvas_time.snapshot_remarks()
    assert live
    saved_x = live[0]["x"]
    saved_channel = live[0]["source"][1]
    assert live[0]["source"][0] == fid
    assert saved_channel == "rpm"

    mw.chart_stack.set_cursor_mode("dual")
    qapp.processEvents()
    mw.canvas_time.restore_cursor_placement({"ax": 0.10, "bx": 0.20})
    qapp.processEvents()
    mw._capture_focused_view()
    state = mw.view_manager.get(0)
    assert state.cursor_mode == "dual"
    assert state.cursor_placement["ax"] == pytest.approx(0.10)
    assert state.cursor_placement["bx"] == pytest.approx(0.20)
    assert state.remarks
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.resize(1200, 800)
    mw2.show()
    last_info = []
    last_rows = []
    mw2.canvas_time.dual_cursor_info.connect(last_info.append)
    mw2.canvas_time.dual_cursor_rows.connect(last_rows.append)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    qapp.processEvents()

    restored_fid = next(iter(mw2.files))
    restored = mw2.view_manager.get(0)
    assert restored.cursor_mode == "dual"
    assert restored.cursor_placement["ax"] == pytest.approx(0.10)
    assert restored.cursor_placement["bx"] == pytest.approx(0.20)
    assert restored.remarks[0]["source"] == [restored_fid, saved_channel]
    assert restored.remarks[0]["x"] == pytest.approx(saved_x)

    assert mw2.canvas_time.remark_count() == 1
    rebound = mw2.canvas_time.snapshot_remarks()
    assert rebound[0]["source"] == [restored_fid, saved_channel]
    assert rebound[0]["x"] == pytest.approx(saved_x)

    cursor = mw2.canvas_time._cursor
    assert cursor._ax == pytest.approx(0.10)
    assert cursor._bx == pytest.approx(0.20)
    assert cursor._cursor_a_items
    assert cursor._cursor_b_items
    assert all(item.isVisible() for item in cursor._cursor_a_items)
    assert all(item.isVisible() for item in cursor._cursor_b_items)

    assert mw2.chart_stack.cursor_pill_visible()
    emitted_rows = last_rows[-1] if last_rows else []
    visible_names = [ch for ch, _values in mw2.canvas_time.channel_data.items()]
    assert len(emitted_rows) == len(visible_names)
    blob = (last_info[-1] if last_info else "") + " ".join(
        str(row[0]) for row in emitted_rows
    )
    for name in visible_names:
        assert name in blob


@pytest.mark.parametrize("computed", [False, True])
def test_project_roundtrip_restores_pinned_cursors(qtbot, qapp, tmp_path, computed):
    from mf4_analyzer.ui.chart_stack.pinning.sampling import PinSampleEvaluator
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pinned_cursor_state import (
        collection_to_dict,
        empty_collection,
        next_record,
    )

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=40)
    proj = tmp_path / "pins.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    channel = "rpm"
    # 0.123 s lies between the 0.12 / 0.13 samples: the readout is the line.
    expected = 12.3
    if computed:
        from mf4_analyzer.io.channel_edit_log import fold_entries, replay
        from mf4_analyzer.signal.channel_recipe import make_dual

        channel = "double"
        expected = 24.6
        entry = make_dual(channel, "", "add", "rpm", "rpm")
        source = mw.files[fid]
        assert replay(source, [entry.to_dict()])[0].applied
        fold_entries(source.channel_edits, [entry])
        mw.navigator_order.refresh_channels(fid, source.get_signal_channels())
        mw.navigator.refresh_file(fid, source, channel_order=mw.navigator_order.channel_order(fid))
    mw.navigator.set_checked_channels([(fid, channel)])
    mw.plot_time()
    qapp.processEvents()
    before = mw.canvas_time.evaluate_single_cursor(0.123)[0]
    assert before.current_value == pytest.approx(expected)
    mw.save_project(proj)

    raw = json.loads(proj.read_text(encoding="utf-8"))
    saved_fid = raw["files"][0]["fid"]
    collection = empty_collection()
    collection, intent = next_record(collection, {
        "mode": "single",
        "domain": "time",
        "x": 0.123,
        "x_unit": "s",
        "bindings": [{"fid": saved_fid, "channel": channel}],
        "presentation": "full",
    })
    raw["views"][0]["pinned_cursors"] = collection_to_dict(collection)
    raw["views"][0]["cursor_placement"] = {"ax": 0.10, "bx": 0.20}
    raw["views"][0]["cursor_mode"] = "off"
    proj.write_text(json.dumps(raw), encoding="utf-8")

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.resize(1200, 800)
    mw2.show()
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    qapp.processEvents()

    restored_fid = next(iter(mw2.files))
    restored = mw2.view_manager.get(0)
    assert restored.cursor_mode == "off"
    assert restored.cursor_placement["ax"] == pytest.approx(0.10)
    assert restored.cursor_placement["bx"] == pytest.approx(0.20)
    assert restored.pinned_cursors.scope_id == collection.scope_id
    pin = restored.pinned_cursors.records[0]
    assert pin.record_id == intent.record_id
    assert pin.ordinal == 1
    assert pin.x == pytest.approx(0.123)
    assert pin.bindings[0].fid == restored_fid
    assert pin.bindings[0].channel == channel
    assert "current_value" not in raw["views"][0]["pinned_cursors"]["records"][0]
    sample = PinSampleEvaluator().evaluate_intent(mw2.canvas_time, pin)
    assert sample.x == pytest.approx(0.123)
    assert sample.channels[0].current_value == before.current_value
    if computed:
        assert sample.channels[0].read_mode == "computed"
    else:
        assert sample.channels[0].read_mode == "interpolated"


def test_open_project_does_not_write_old_fft_pins_into_new_project(qtbot,
    qapp, tmp_path,
):
    """F-P0-2: opening a new project must not save the previous FFT pin set."""
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record

    csv_old = tmp_path / "old.csv"
    csv_new = tmp_path / "new.csv"
    _write_csv(csv_old)
    _write_csv(csv_new)
    old_proj = tmp_path / "old.tlproj"
    new_proj = tmp_path / "new.tlproj"

    mw_old = MainWindow()
    qtbot.addWidget(mw_old)
    mw_old._load_one(str(csv_old))
    qtbot.waitUntil(lambda: not mw_old._imports.busy, timeout=15000)
    old_fid = next(iter(mw_old.files))
    page = mw_old.chart_stack.ensure_analysis_page_ready("fft")
    canvas = page.pane_canvas(0)
    collection = empty_collection()
    collection, _intent = next_record(collection, {
        "mode": "single",
        "domain": "frequency",
        "x": 12.0,
        "x_unit": "Hz",
        "bindings": [{"fid": old_fid, "channel": "rpm"}],
        "presentation": "full",
    })
    mw_old.chart_stack.set_pinned_cursors_for_canvas(canvas, collection)
    page._overlay_session_bound = True
    mw_old.save_project(old_proj)
    old_raw = json.loads(old_proj.read_text(encoding="utf-8"))
    assert old_raw["analysis_views"]["fft"]["views"][0]["panes"][0][
        "pinned_cursors"
    ]["records"]

    mw_seed = MainWindow()
    qtbot.addWidget(mw_seed)
    mw_seed._load_one(str(csv_new))
    qtbot.waitUntil(lambda: not mw_seed._imports.busy, timeout=15000)
    mw_seed.save_project(new_proj)

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.open_project(old_proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    mw.open_project(new_proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    mw.save_project(new_proj)

    raw = json.loads(new_proj.read_text(encoding="utf-8"))
    records = (
        raw["analysis_views"]["fft"]["views"][0]["panes"][0]
        .get("pinned_cursors", {})
        .get("records", [])
    )
    assert records == []


def test_open_project_restores_fft_pin_records_without_qt_loop_error(qtbot,
    qapp, tmp_path,
):
    """Restoring an FFT pin must finish in the Qt loop and keep the source records."""
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record

    csv_old = tmp_path / "old.csv"
    _write_csv(csv_old)
    old_proj = tmp_path / "old.tlproj"

    mw_old = MainWindow()
    qtbot.addWidget(mw_old)
    mw_old._load_one(str(csv_old))
    qtbot.waitUntil(lambda: not mw_old._imports.busy, timeout=15000)
    old_fid = next(iter(mw_old.files))
    page = mw_old.chart_stack.ensure_analysis_page_ready("fft")
    canvas = page.pane_canvas(0)
    collection = empty_collection()
    collection, intent = next_record(collection, {
        "mode": "single",
        "domain": "frequency",
        "x": 12.0,
        "x_unit": "Hz",
        "bindings": [{"fid": old_fid, "channel": "rpm"}],
        "presentation": "full",
    })
    mw_old.chart_stack.set_pinned_cursors_for_canvas(canvas, collection)
    page._overlay_session_bound = True
    mw_old.save_project(old_proj)

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.open_project(old_proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    restored_page = mw.chart_stack.page_fft
    restored_canvas = restored_page.pane_canvas(0)
    live = mw.chart_stack.pinned_cursors_for_canvas(restored_canvas)
    assert live is not None
    assert len(live.records) == 1
    assert live.records[0].domain == "frequency"
    assert live.records[0].record_id == intent.record_id
    assert live.records[0].mode == "single"


def test_open_project_restores_fft_dual_pin_then_new_project_stays_empty(qtbot,
    qapp, tmp_path,
):
    """Dual-cursor FFT pin restore must not leak into a subsequently opened project."""
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.pinned_cursor_state import empty_collection, next_record

    csv_old = tmp_path / "old.csv"
    csv_new = tmp_path / "new.csv"
    _write_csv(csv_old)
    _write_csv(csv_new)
    old_proj = tmp_path / "old.tlproj"
    new_proj = tmp_path / "new.tlproj"

    mw_old = MainWindow()
    qtbot.addWidget(mw_old)
    mw_old._load_one(str(csv_old))
    qtbot.waitUntil(lambda: not mw_old._imports.busy, timeout=15000)
    old_fid = next(iter(mw_old.files))
    page = mw_old.chart_stack.ensure_analysis_page_ready("fft")
    canvas = page.pane_canvas(0)
    collection = empty_collection()
    collection, intent = next_record(collection, {
        "mode": "dual",
        "domain": "frequency",
        "ax": 10.0,
        "bx": 40.0,
        "x_unit": "Hz",
        "bindings": [{"fid": old_fid, "channel": "rpm"}],
        "presentation": "full",
    })
    mw_old.chart_stack.set_pinned_cursors_for_canvas(canvas, collection)
    page._overlay_session_bound = True
    mw_old.save_project(old_proj)

    mw_seed = MainWindow()
    qtbot.addWidget(mw_seed)
    mw_seed._load_one(str(csv_new))
    qtbot.waitUntil(lambda: not mw_seed._imports.busy, timeout=15000)
    mw_seed.save_project(new_proj)

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.open_project(old_proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    live = mw.chart_stack.pinned_cursors_for_canvas(
        mw.chart_stack.page_fft.pane_canvas(0),
    )
    assert live is not None
    assert live.records[0].mode == "dual"
    assert live.records[0].record_id == intent.record_id
    assert live.records[0].ax == pytest.approx(10.0)
    assert live.records[0].bx == pytest.approx(40.0)

    mw.open_project(new_proj)
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    mw.save_project(new_proj)

    raw = json.loads(new_proj.read_text(encoding="utf-8"))
    records = (
        raw["analysis_views"]["fft"]["views"][0]["panes"][0]
        .get("pinned_cursors", {})
        .get("records", [])
    )
    assert records == []


def test_reopen_with_frf_view_keeps_time_dual_cursor_pill(qapp, tmp_path, qtbot):
    """Off-screen FRF restore must not clear the shared time-domain pill."""
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "pair.csv"
    _write_frf_csv(csv_a)
    proj = tmp_path / "time-plus-frf.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(fid, "input")])
    mw.plot_time()
    qapp.processEvents()

    mw.chart_stack.set_cursor_mode("dual")
    qapp.processEvents()
    mw.canvas_time.restore_cursor_placement({"ax": 0.10, "bx": 0.20})
    qapp.processEvents()

    frf_state = mw.analysis_managers["frf"].get(0)
    frf_state.attached_file_ids = [fid]
    pane = frf_state.panes[0]
    pane.input_source = (fid, "input")
    pane.output_source = (fid, "output")
    mw.save_project(proj)

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.resize(1200, 800)
    mw2.show()
    last_rows = []
    mw2.canvas_time.dual_cursor_rows.connect(last_rows.append)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    qapp.processEvents()
    _drain_analysis_restore(qapp, mw2)

    assert mw2.chart_stack.current_mode() == "time"
    assert mw2.chart_stack.cursor_pill_visible()
    emitted_rows = last_rows[-1] if last_rows else []
    visible_names = [ch for ch, _values in mw2.canvas_time.channel_data.items()]
    assert len(emitted_rows) == len(visible_names)
    cursor = mw2.canvas_time._cursor
    assert cursor._cursor_a_items
    assert cursor._cursor_b_items
    assert all(item.isVisible() for item in cursor._cursor_a_items)
    assert all(item.isVisible() for item in cursor._cursor_b_items)


def test_switch_to_frf_and_back_keeps_time_pill(qapp, tmp_path, qtbot):
    """Leaving FRF and returning to time must restore the dual-cursor pill."""
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "pair.csv"
    _write_frf_csv(csv_a)

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(fid, "input")])
    mw.plot_time()
    qapp.processEvents()

    mw.chart_stack.set_cursor_mode("dual")
    qapp.processEvents()
    mw.canvas_time.restore_cursor_placement({"ax": 0.10, "bx": 0.20})
    qapp.processEvents()
    assert mw.chart_stack.cursor_pill_visible()

    mw.toolbar._set_mode("frf")
    qapp.processEvents()
    mw.toolbar._set_mode("time")
    qapp.processEvents()
    qapp.processEvents()

    assert mw.chart_stack.current_mode() == "time"
    assert mw.chart_stack.cursor_pill_visible()
    cursor = mw.canvas_time._cursor
    assert all(item.isVisible() for item in cursor._cursor_a_items)
    assert all(item.isVisible() for item in cursor._cursor_b_items)


def test_view_switch_does_not_leak_remarks_across_time_views(qtbot, qapp, tmp_path):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=40)

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.navigator.set_checked_channels([(fid, "rpm")])
    mw.plot_time()
    qapp.processEvents()

    _add_remark_on_first_axis(mw.canvas_time, 0.10, 10.0)
    mw._capture_focused_view()
    assert mw.view_manager.get(0).remarks
    assert mw.canvas_time.remark_count() == 1

    mw._on_view_new()
    qapp.processEvents()
    assert mw.view_manager.active == 1
    mw._attach_files_to_focused_view([fid])
    mw.navigator.set_checked_channels([(fid, "rpm")])
    mw.plot_time()
    qapp.processEvents()
    assert mw.canvas_time.remark_count() == 0
    assert mw.view_manager.get(1).remarks == []

    mw._switch_view(0)
    qapp.processEvents()
    assert mw.canvas_time.remark_count() == 1
    assert mw.view_manager.get(0).remarks
    assert mw.view_manager.get(1).remarks == []

    mw._switch_view(1)
    qapp.processEvents()
    assert mw.canvas_time.remark_count() == 0
    assert mw.view_manager.get(1).remarks == []

    mw._switch_view(0)
    qapp.processEvents()
    assert mw.canvas_time.remark_count() == 1
    snap = mw.canvas_time.snapshot_remarks()
    assert snap[0]["source"][0] == fid
    assert snap[0]["source"][1] == "rpm"


def test_project_roundtrip_restores_fft_remarks_and_frequency_cursor(
        qapp, tmp_path, qtbot):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=256)
    proj = tmp_path / "fft_overlay.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw.resize(1200, 800)
    mw.show()
    qapp.processEvents()
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    mw.toolbar._set_mode("fft")
    qapp.processEvents()
    mw._attach_files_to_active_context([fid])
    mw.navigator.set_checked_channels([(fid, "rpm")])
    qapp.processEvents()
    mw.do_fft()
    qapp.processEvents()

    canvas = mw.chart_stack.page_fft.pane_canvas(0)
    assert canvas._amp_curves, "FFT compute must draw a spectrum"
    canvas.set_remark_enabled(True)
    canvas.add_remark_at("amp", 10.0, 0.0)
    live = canvas.snapshot_remarks()
    assert live
    saved_x = live[0]["x"]
    mw.chart_stack.page_fft._cards[0].set_cursor_mode("dual")
    canvas.set_dual_cursor_frequencies(8.0, 20.0)
    placement = canvas.snapshot_cursor_placement()
    assert placement is not None
    mw.save_project(proj)

    payload = json.loads(proj.read_text(encoding="utf-8"))
    pane = payload["analysis_views"]["fft"]["views"][0]["panes"][0]
    assert pane["remarks"][0]["source"][1] == "rpm"
    assert pane["cursor_placement"]["ax"] == pytest.approx(placement["ax"])

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.resize(1200, 800)
    mw2.show()
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    _drain_analysis_restore(qapp, mw2)
    mw2.toolbar._set_mode("fft")
    qapp.processEvents()

    canvas2 = mw2.chart_stack.page_fft.pane_canvas(0)
    restored_fid = next(iter(mw2.files))
    pane_state = mw2.analysis_managers["fft"].get(0).panes[0]
    assert pane_state.remarks[0]["source"] == [restored_fid, "rpm"]
    assert pane_state.remarks[0]["x"] == pytest.approx(saved_x)
    assert not canvas2._amp_curves
    mw2.inspector.fft_ctx.btn_fft.click()
    qapp.processEvents()
    assert canvas2.remark_count() == 1
    assert canvas2._cursor_a_frequency == pytest.approx(placement["ax"])
    assert canvas2._cursor_b_frequency == pytest.approx(placement["bx"])
    assert all(line.isVisible() for line in canvas2._cursor_a_lines)


def test_project_restore_rebuilds_wwt_record_rows_and_hidden_ids(qtbot,
    qapp, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt
    from tests._helpers.wwt_record_tree import record_binding_count, record_binding_roles

    path = wwt.measurement_plus_record_only_tolerance(path=tmp_path / "tol.wwt")
    proj = tmp_path / "wwt-records.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(mw._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    monkeypatch.setattr(mw, "plot_time", lambda *_a, **_k: None)
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    state = mw.view_manager.get(mw.view_manager.active)
    record = next(
        binding for binding in state.curve_bindings
        if binding.y_ref.kind == "wwt_record"
    )
    state.hidden_curve_binding_ids = [record.binding_id]
    mw.save_project(proj)

    restored = MainWindow()
    qtbot.addWidget(restored)
    monkeypatch.setattr(restored._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    monkeypatch.setattr(restored, "plot_time", lambda *_a, **_k: None)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()
    sync = getattr(restored, "_sync_record_curve_tree", None)
    if callable(sync):
        sync()
        qapp.processEvents()
    restored_state = restored.view_manager.get(restored.view_manager.active)
    assert record.binding_id in restored_state.hidden_curve_binding_ids
    assert record_binding_count(restored.navigator) == 1
    roles = record_binding_roles(restored.navigator)
    assert roles[0][2] == record.binding_id


def test_project_restore_migrates_live_proven_legacy_wwt_channel_binding(qtbot,
    qapp, tmp_path, monkeypatch,
):
    """Live-proven legacy conversion drops a singleton axis group on reload."""
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt

    path = wwt.channel_xy_with_auxiliaries(path=tmp_path / "legacy.wwt")
    project = tmp_path / "legacy.tlproj"
    source = MainWindow()
    qtbot.addWidget(source)
    monkeypatch.setattr(source._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    source._load_one(str(path))
    qtbot.waitUntil(lambda: not source._imports.busy, timeout=15000)
    qapp.processEvents()
    old_fid = next(iter(source.files))
    source.save_project(project)

    payload = json.loads(project.read_text(encoding="utf-8"))
    view = payload["views"][0]
    view["checked"] = []
    view["colors"] = {}
    view["curve_bindings"] = [{
        "binding_id": "legacy-channel",
        "y_ref": {
            "kind": "channel", "fid": old_fid, "channel": wwt.CHAN_Y,
            "record_index": None,
        },
        "x_ref": {
            "kind": "channel", "fid": old_fid, "channel": wwt.CHAN_X,
            "record_index": None,
        },
        "display_name": f"{wwt.CHAN_Y} [{wwt.CHAN_Y_UNIT}]",
        "unit": wwt.CHAN_Y_UNIT,
        "color": wwt.palette_hex(wwt.CHAN_Y_COLOR),
        "axis_id": "legacy-axis",
        "y_range": [wwt.CHAN_Y_LO, wwt.CHAN_Y_HI],
    }]
    view["hidden_curve_binding_ids"] = ["legacy-channel"]
    view["x_viewport_intent"] = {"source": "wwt_native"}
    view.setdefault("axis_opts", {}).update({
        "native_ticks": {"x": {"major": 20.0}},
        "x_viewport_intent": {"source": "wwt_native"},
    })
    project.write_text(json.dumps(payload), encoding="utf-8")

    restored = MainWindow()
    qtbot.addWidget(restored)
    monkeypatch.setattr(restored._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()

    state = restored.view_manager.get(restored.view_manager.active)
    fresh_fid = next(iter(restored.files))
    assert state.curve_bindings == []
    assert state.checked == [(fresh_fid, wwt.CHAN_Y)]
    assert state.colors[(fresh_fid, wwt.CHAN_Y)] == wwt.palette_hex(
        wwt.CHAN_Y_COLOR,
    )
    assert state.hidden_curve_binding_ids == []
    assert "channel_axis_groups" not in state.axis_opts
    assert "native_ticks" not in state.axis_opts
    assert "x_viewport_intent" not in state.axis_opts

    rewritten = tmp_path / "rewritten.tlproj"
    restored.save_project(rewritten)
    saved = json.loads(rewritten.read_text(encoding="utf-8"))["views"][0]
    assert "x_viewport_intent" not in saved
    assert "native_ticks" not in saved["axis_opts"]
    assert "channel_axis_groups" not in saved["axis_opts"]
    assert saved["curve_bindings"] == []


def test_project_restore_unremapable_record_has_no_ghost_row(qtbot,
    qapp, tmp_path, monkeypatch,
):
    from PyQt5.QtWidgets import QMessageBox

    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers import wwt_factory as wwt
    from tests._helpers.wwt_record_tree import record_binding_roles

    path = wwt.measurement_plus_record_only_tolerance(path=tmp_path / "tol.wwt")
    proj = tmp_path / "wwt-ghost.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    monkeypatch.setattr(mw._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    monkeypatch.setattr(mw, "plot_time", lambda *_a, **_k: None)
    mw._load_one(str(path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    qapp.processEvents()
    mw.save_project(proj)
    payload = json.loads(proj.read_text(encoding="utf-8"))
    mutated = False
    for view in payload.get("views") or []:
        for binding in view.get("curve_bindings") or []:
            y_ref = binding.get("y_ref") or {}
            if y_ref.get("kind") == "wwt_record":
                y_ref["record_index"] = 9999
                binding["y_ref"] = y_ref
                mutated = True
    assert mutated
    proj.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: None)
    restored = MainWindow()
    qtbot.addWidget(restored)
    monkeypatch.setattr(restored._wwt_import, "_ask_layout", lambda *_a, **_k: True)
    monkeypatch.setattr(restored, "plot_time", lambda *_a, **_k: None)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()
    sync = getattr(restored, "_sync_record_curve_tree", None)
    if callable(sync):
        sync()
        qapp.processEvents()
    roles = record_binding_roles(restored.navigator)
    assert all(role[4] != 9999 for role in roles)
    health = restored._project_restore_health
    live_bad = [
        binding
        for view in restored.view_manager.views
        for binding in view.curve_bindings
        if getattr(binding.y_ref, "kind", None) == "wwt_record"
        and getattr(binding.y_ref, "record_index", None) == 9999
    ]
    assert live_bad == []
    assert health.degraded or health.dropped_time_refs


def test_project_roundtrip_keeps_wwt_auto_xaxis_label_origin(
    qtbot, qapp, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui import project_io as pio
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import LABEL_ORIGIN_AUTO
    from tests._helpers import wwt_factory as wwt
    from tests.ui.test_wwt_import_flow import (
        _load_wwt_accepting_layout,
        _view_xaxis_spec,
    )

    path = wwt.multi_window_overlap_and_formula(tmp_path / "auto-origin.wwt")
    mw = _load_wwt_accepting_layout(qtbot, qapp, monkeypatch, path)
    layout_label = f"{wwt.WIN_A} [{wwt.CHAN_X_UNIT}]"
    assert mw._custom_xaxis_spec.label_origin == LABEL_ORIGIN_AUTO
    project = tmp_path / "wwt-auto-x.tlproj"
    assert mw.save_project(project) is True
    saved = pio.load_project_from_json(project)
    assert saved.views[0]["axis_opts"]["x_axis"]["label_origin"] == "auto"
    assert saved.views[0]["axis_opts"]["x_axis"]["label"] == layout_label

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.show()
    qapp.processEvents()
    monkeypatch.setattr(
        restored._wwt_import, "_ask_layout",
        lambda *_a, **_k: pytest.fail("layout dialog must not run"),
    )
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()
    assert restored._custom_xaxis_spec.label_origin == LABEL_ORIGIN_AUTO
    assert restored._custom_xaxis_spec.label == layout_label
    assert restored.inspector.top._xlabel_auto_from_channel is True
    restored.inspector.top.set_xaxis_mode("time")
    assert restored.inspector.top.xaxis_label() == ""
    assert _view_xaxis_spec(restored.view_manager.views[0]).label_origin == (
        LABEL_ORIGIN_AUTO
    )


def test_project_roundtrip_keeps_wwt_user_xaxis_label_origin(
    qtbot, qapp, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui import project_io as pio
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.time_xaxis import LABEL_ORIGIN_USER
    from tests._helpers import wwt_factory as wwt
    from tests.ui.test_wwt_import_flow import _load_wwt_accepting_layout

    path = wwt.multi_window_overlap_and_formula(tmp_path / "user-origin.wwt")
    mw = _load_wwt_accepting_layout(qtbot, qapp, monkeypatch, path)
    top = mw.inspector.top
    top.set_xaxis_label(wwt.CHAN_X, auto_from_channel=True)
    top.edit_xlabel.textEdited.emit(wwt.CHAN_X)
    top.btn_apply_xaxis.click()
    qapp.processEvents()
    assert mw._custom_xaxis_spec.label_origin == LABEL_ORIGIN_USER
    project = tmp_path / "wwt-user-x.tlproj"
    assert mw.save_project(project) is True
    saved = pio.load_project_from_json(project)
    assert saved.views[0]["axis_opts"]["x_axis"]["label_origin"] == "user"
    assert saved.views[0]["axis_opts"]["x_axis"]["label"] == wwt.CHAN_X

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.show()
    qapp.processEvents()
    monkeypatch.setattr(
        restored._wwt_import, "_ask_layout",
        lambda *_a, **_k: pytest.fail("layout dialog must not run"),
    )
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    qapp.processEvents()
    assert restored._custom_xaxis_spec.label_origin == LABEL_ORIGIN_USER
    assert restored._custom_xaxis_spec.label == wwt.CHAN_X
    restored.inspector.top.set_xaxis_mode("time")
    assert restored.inspector.top.xaxis_label() == wwt.CHAN_X


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _session_binding(mw):
    holder = mw._project_dirty
    uv = getattr(mw, "_ultraview", None)
    board = getattr(uv, "board", None) if uv is not None else None
    return {
        "files": tuple(mw.files),
        "n_views": len(mw.view_manager.views),
        "path": None if mw._project_path is None else str(mw._project_path),
        "holder_path": holder.path,
        "digest": holder.saved_digest,
        "revision": holder.revision,
        "save_point": holder.save_point,
        "board_name": getattr(board, "name", None),
        "board_refs": tuple(
            getattr(board, "refs", ()) or (),
        ) if board is not None else (),
    }


def test_close_project_then_import_b_save_goes_to_save_as(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from PyQt5.QtWidgets import QFileDialog
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    csv_b = tmp_path / "b.csv"
    _write_csv(csv_a, n=20)
    _write_csv(csv_b, n=24)
    project_a = tmp_path / "A.tlproj"
    project_b = tmp_path / "B.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.save_project(project_a) is True
    digest_a = _sha256(project_a)

    prompted = []
    monkeypatch.setattr(mw, "_prompt_unsaved_project", lambda: prompted.append("hit") or "cancel")
    assert mw.close_project() is True
    assert prompted == []
    assert mw._project_path is None
    assert mw._project_dirty.path is None
    assert mw._project_dirty.saved_digest is None
    assert not mw.files

    mw._load_one(str(csv_b))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    starts = []

    def _save_as(*args, **kwargs):
        start = args[2] if len(args) > 2 else kwargs.get("dir", "")
        starts.append(start)
        return (str(project_b), "")

    monkeypatch.setattr(QFileDialog, "getSaveFileName", _save_as)
    assert mw.save_project_via_dialog() is True
    assert starts == [""]
    assert _sha256(project_a) == digest_a
    assert project_b.exists()
    assert str(mw._project_path) == str(project_b)
    assert tuple(mw.files)


def test_close_project_save_writes_pre_clean_session(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=20)
    project_a = tmp_path / "A.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.save_project(project_a) is True
    mw.view_manager.rename(0, "工况A")
    assert mw._project_session_is_dirty()
    monkeypatch.setattr(mw, "_prompt_unsaved_project", lambda: "save")

    assert mw.close_project() is True
    payload = json.loads(project_a.read_text(encoding="utf-8"))
    assert payload["views"][0]["name"] == "工况A"
    assert not mw.files
    assert mw._project_path is None
    assert mw._project_dirty.path is None
    assert not mw._project_dirty.is_dirty

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project_a)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert restored.view_manager.views[0].name == "工况A"
    assert restored.files


def test_close_project_discard_leaves_disk_bytes(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=20)
    project_a = tmp_path / "A.tlproj"

    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.save_project(project_a) is True
    digest_a = _sha256(project_a)
    mw.view_manager.rename(0, "丢弃")
    monkeypatch.setattr(mw, "_prompt_unsaved_project", lambda: "discard")

    assert mw.close_project() is True
    assert _sha256(project_a) == digest_a
    assert not mw.files
    assert mw._project_path is None
    assert mw._project_dirty.path is None


def test_late_analysis_restore_after_close_does_not_rebuild(
    qapp, qtbot, tmp_path,
):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=16)
    project_a = tmp_path / "A.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.save_project(project_a) is True
    fft_id = str(mw.analysis_managers["fft"].get(0).view_id)
    mw._analysis_restore_pending.add(("fft", fft_id))
    mw._analysis_restore_queue = [("fft", fft_id)]

    assert mw.close_project() is True
    assert mw._analysis_restore_pending == set()
    assert mw._analysis_restore_queue == []
    mw._pump_analysis_restore()
    mw._recompute_restored_analysis_view("fft", fft_id)
    qapp.processEvents()
    assert not mw.files
    assert mw._project_path is None
    assert mw._project_dirty.path is None


def test_bound_empty_close_project_clears_board_and_binding(
    qapp, qtbot, tmp_path,
):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.ultraview_state import UltraViewRef, add_ref, membership_set

    csv_a = tmp_path / "a.csv"
    _write_csv(csv_a, n=16)
    project_a = tmp_path / "A.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_a))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    assert mw.save_project(project_a) is True
    mw.close_all(force=True)
    assert not mw.files
    assert str(mw._project_path) == str(project_a)
    assert mw._project_dirty.path == str(project_a)

    uv = mw._ultraview
    view_id = str(mw.view_manager.get(0).view_id)
    add_ref(uv.board, UltraViewRef("time", view_id))
    uv.board.name = "空项目Board"

    assert mw.close_project(already_confirmed=True) is True
    assert mw._project_path is None
    assert mw._project_dirty.path is None
    assert mw._project_dirty.saved_digest is None
    assert uv.board.name != "空项目Board"
    assert UltraViewRef("time", view_id) not in membership_set(uv.board)


def test_mf4_time_signal_reopen_keeps_axis_names_and_manual_fs(
    qapp, qtbot, tmp_path,
):
    """A Time-named MF4 signal stays selectable across save/reopen.

    The reloaded axis is the file clock. A manual sampling-rate override is
    still applied on top of that reload and is not rewritten back to the
    file rate.
    """
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    axis = [0.0, 0.1, 0.2, 0.3]
    path = write_signal_groups_mf4(tmp_path / "time-sig.mf4", [[
        ("Time", [10.0, 20.0, 30.0, 40.0], axis, "Nm"),
        ("sig", [1.0, 2.0, 3.0, 4.0], axis, "V"),
    ]])
    project = tmp_path / "time-sig.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    fid, fd = next(iter(window.files.items()))
    assert fd.get_signal_channels() == ["Time [0:1]", "sig"]
    assert fd.fs == pytest.approx(10.0)
    window.navigator.set_checked_channels([(fid, "Time [0:1]"), (fid, "sig")])
    window.plot_time()
    qapp.processEvents()
    assert window.save_project(project) is True

    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    restored_fd = next(iter(restored.files.values()))
    assert restored_fd.time_array.tolist() == pytest.approx(axis)
    assert restored_fd.fs == pytest.approx(10.0)
    assert restored_fd._time_source == "column"
    checked = {channel for _fid, channel in restored.view_manager.views[0].checked}
    assert checked == {"Time [0:1]", "sig"}

    fd.rebuild_time_axis(50.0, reason="manual")
    assert window.save_project(project) is True
    manual = MainWindow()
    qtbot.addWidget(manual)
    manual.open_project(project)
    qtbot.waitUntil(lambda: not manual._imports.busy, timeout=15000)
    manual_fd = next(iter(manual.files.values()))
    assert manual_fd._time_source == "manual"
    assert manual_fd.fs == pytest.approx(50.0)
    assert manual_fd.time_array.tolist() == pytest.approx(
        [index / 50.0 for index in range(4)]
    )
    manual_checked = {
        channel for _fid, channel in manual.view_manager.views[0].checked
    }
    assert manual_checked == {"Time [0:1]", "sig"}


def _write_eps_csv(path, *, torque=True, extra=(), count=16):
    import csv

    header = ["time", "rpm", *(["torque"] if torque else []), *extra]
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for index in range(count):
            row = [index / 10.0, float(index)]
            if torque:
                row.append(float((index % 4) - 1))
            row.extend(float(index + 3) for _name in extra)
            writer.writerow(row)


def _silence_editor(monkeypatch):
    from PyQt5.QtWidgets import QMessageBox

    monkeypatch.setattr(
        "mf4_analyzer.ui.dialogs.channel_editor.QMessageBox.warning",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "mf4_analyzer.ui.dialogs.channel_editor.QMessageBox.critical",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "mf4_analyzer.ui.dialogs.channel_editor.QMessageBox.question",
        lambda *args, **kwargs: QMessageBox.Yes,
    )


def _editor(mw, fid):
    from mf4_analyzer.ui.dialogs import ChannelEditorDialog

    return ChannelEditorDialog(None, mw.files, fid)


def _apply_editor(mw, dlg, monkeypatch):
    monkeypatch.setattr(mw, "_confirm_global_channel_delete", lambda _uses: True)
    mw._apply_channel_edits(
        dlg.current_fid,
        dict(dlg.new_channels),
        set(dlg.removed_channels),
        list(dlg._edit_log.entries),
    )


def _check_only(dlg, names):
    from PyQt5.QtCore import Qt

    wanted = set(names)
    for item in dlg._iter_export_items():
        item.setCheckState(Qt.Checked if item.text() in wanted else Qt.Unchecked)


def test_time_shift_default_import_cursor_analysis_export_and_reopen(qapp, qtbot, tmp_path, monkeypatch):
    import numpy as np
    import pandas as pd
    from PyQt5.QtCore import Qt
    from PyQt5.QtWidgets import QFileDialog

    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.io.signal_access import read_signal
    from mf4_analyzer.ui.drawers.channel_editor_drawer import ChannelEditorDrawer
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    source_path = tmp_path / "steer.csv"
    project_path = tmp_path / "shifted.tlproj"
    excel_path = tmp_path / "shifted.xlsx"
    _write_eps_csv(source_path, count=128)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(source_path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    fid, fd = next(iter(window.files.items()))
    assert not fd.is_native
    source = read_signal(fd, "rpm")

    drawer = ChannelEditorDrawer(window, window.files, fid)
    qtbot.addWidget(drawer)
    drawer.applied.connect(window._apply_channel_edits)
    drawer.staged_export_requested.connect(window._do_export_channels)
    dialog = drawer._inner
    drawer.show()
    qtbot.waitExposed(drawer)
    assert dialog.combo_op.findText("数值偏移（Y）") >= 0
    dialog.combo_op.setCurrentIndex(dialog.combo_op.findText("时间平移（X）"))
    dialog.combo_src.setCurrentText("rpm")
    dialog.spin_p.setValue(-25.25)
    assert dialog.lbl_param.geometry().bottom() < dialog.spin_p.geometry().top()
    assert dialog.spin_p.width() > dialog.spin_p.fontMetrics().horizontalAdvance(dialog.spin_p.text())
    assert not drawer.grab().isNull()
    qtbot.mouseClick(dialog.btn_create_single, Qt.LeftButton)
    name = "shifted_rpm"
    offset = -0.02525
    expected_time = source.time + offset
    np.testing.assert_allclose(dialog._native_staged[name]["time"], expected_time)
    _check_only(dialog, {name, "rpm"})
    assert dialog.chk_export_time.isChecked() and not dialog.chk_export_time.isEnabled()
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(excel_path), ""))
    dialog._on_export_clicked()
    exported = pd.read_excel(excel_path)
    np.testing.assert_allclose(exported.loc[exported.channel == name, "time"], expected_time)
    np.testing.assert_allclose(exported.loc[exported.channel == "rpm", "time"], source.time)

    _check_only(dialog, {name})
    wwt_path = tmp_path / "shifted.wwt"
    dialog.combo_export_format.setCurrentIndex(dialog.combo_export_format.findData("wwt"))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a: (str(wwt_path), ""))
    dialog._on_export_clicked()
    wwt = DataLoader.load_wwt(str(wwt_path))[0]["data"]
    np.testing.assert_allclose(wwt["Time"], expected_time)
    np.testing.assert_array_equal(wwt[name], source.values)

    drawer._on_applied()
    window.navigator.set_checked_channels([(fid, name)])
    window.plot_time()
    qapp.processEvents()
    reading, = window.canvas_time._cursor.evaluate_single_cursor(expected_time[3])
    assert reading.sample_time == pytest.approx(expected_time[3])
    assert reading.current_value == pytest.approx(source.values[3])
    assert window.inspector.top.spin_start.minimum() <= -0.025
    bounds = (0.17, 0.29)
    signal, fs = window._fft_fetch_signal(fid, name, time_range=bounds)
    np.testing.assert_array_equal(signal, [2, 3])
    assert fs == pytest.approx(10.0)
    _, _, heatmap_time, heatmap_signal, _ = window._fft_time_signal_for((fid, name), bounds)
    np.testing.assert_allclose(heatmap_time, expected_time[2:4])
    np.testing.assert_array_equal(heatmap_signal, signal)
    order_time, order_signal = window._order_sig_for((fid, name), bounds)
    np.testing.assert_array_equal(order_time, heatmap_time)
    np.testing.assert_array_equal(order_signal, signal)

    window.analysis_managers["fft"].get(0).panes[0].sources = [(fid, name)]
    assert window.save_project(project_path)
    raw = json.loads(project_path.read_text())
    assert raw["schema_version"] == 8
    assert raw["files"][0]["channel_edits"] == [{
        "op": "derive", "kind": "single", "fn": "time_shift", "name": name,
        "param": offset, "src": "rpm", "unit": "",
    }]
    restored_window = MainWindow()
    qtbot.addWidget(restored_window)
    restored_window.open_project(project_path)
    qtbot.waitUntil(lambda: not restored_window._imports.busy, timeout=15000)
    _drain_analysis_restore(qapp, restored_window)
    restored_fid, restored_fd = next(iter(restored_window.files.items()))
    restored = read_signal(restored_fd, name)
    np.testing.assert_allclose(restored.time, expected_time)
    np.testing.assert_array_equal(restored.values, source.values)
    assert (restored_fid, name) in restored_window.view_manager.get(0).checked
    assert restored_window.analysis_managers["fft"].get(0).panes[0].sources == [(restored_fid, name)]
    assert restored_window.inspector.top.spin_start.minimum() <= -0.025


def test_derived_channel_roundtrip_keeps_values_view_and_analysis_sources(
    qapp, qtbot, tmp_path, monkeypatch,
):
    import numpy as np
    from mf4_analyzer.ui import project_io as pio
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.view_state import _decode_channel_key

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "steer.csv"
    proj = tmp_path / "edited.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    fd = mw.files[fid]
    fd.channel_units["rpm"] = "rpm"
    fd.channel_units["torque"] = "Nm"
    dlg = _editor(mw, fid)
    dlg.combo_src.setCurrentText("rpm")
    dlg.combo_op.setCurrentIndex(0)
    dlg._create_single()
    name = "d_dt_rpm"
    before = np.asarray(dlg.new_channels[name][0], dtype=float)
    _apply_editor(mw, dlg, monkeypatch)
    assert mw._project_session_is_dirty()
    mw.navigator.set_checked_channels([(fid, name)])
    mw.navigator.set_channel_colors({(fid, name): "#112233"})
    mw.plot_time()
    qapp.processEvents()
    visible = mw.canvas_time.get_visible_ylims()
    ykey = next(key for key in visible if name in key)
    mw.canvas_time.restore_visible_ylims({ykey: (1.0, 4.0)})
    qapp.processEvents()
    assert mw.canvas_time.get_visible_ylims()[ykey] == pytest.approx((1.0, 4.0))
    mw.analysis_managers["fft"].get(0).panes[0].sources = [(fid, name)]
    mw.analysis_managers["order"].get(0).panes[0].rpm_source = (fid, name)
    frf = mw.analysis_managers["frf"].get(0).panes[0]
    frf.input_source = (fid, "rpm")
    frf.output_source = (fid, name)
    order_before = list(mw.navigator_order.channel_order(fid))
    assert mw.save_project(proj) is True

    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 5
    assert "channel_edits" in raw["files"][0]
    assert json.dumps(before.tolist()) not in proj.read_text(encoding="utf-8")
    assert raw["files"][0]["channel_order"] == order_before

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    _drain_analysis_restore(qapp, mw2)
    fid2 = next(iter(mw2.files))
    restored = mw2.files[fid2]
    assert np.array_equal(
        restored.data[name].to_numpy(dtype=float), before, equal_nan=True,
    )
    assert restored.channel_units[name] == "rpm"
    assert list(mw2.navigator_order.channel_order(fid2)) == order_before
    view = mw2.view_manager.get(0)
    assert (fid2, name) in view.checked
    assert view.colors[(fid2, name)] == "#112233"
    ylims = {
        _decode_channel_key(key)[1]: value
        for key, value in view.ylims.items()
        if name in str(_decode_channel_key(key)[1])
    }
    assert ylims, list(view.ylims)
    assert next(iter(ylims.values())) == pytest.approx((1.0, 4.0))
    assert mw2.analysis_managers["fft"].get(0).panes[0].sources[0][1] == name
    assert mw2.analysis_managers["order"].get(0).panes[0].rpm_source[1] == name
    assert mw2.analysis_managers["frf"].get(0).panes[0].output_source[1] == name
    disk = pio.canonical_project_digest(pio.load_project_from_json(proj))
    live = pio.canonical_project_digest(mw2._assemble_project_document(proj))
    assert disk == live
    assert not mw2._project_session_is_dirty()
    mw2.toolbar._set_mode("fft")
    qapp.processEvents()
    assert len(mw2.chart_stack.page_fft.pane_canvas(0)._amp_curves) == 0


def test_chain_delete_and_loader_delete_replay(qapp, qtbot, tmp_path, monkeypatch):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "chain.csv"
    proj = tmp_path / "chain.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    dlg = _editor(mw, fid)
    dlg.combo_op2.setCurrentIndex(0)
    dlg.combo_a.setCurrentText("rpm")
    dlg.combo_b.setCurrentText("torque")
    dlg.edit_name2.setText("sum_tq")
    dlg._create_dual()
    dlg.combo_src.setCurrentText("sum_tq")
    dlg.combo_op.setCurrentIndex(5)
    dlg._create_single()
    _check_only(dlg, {"sum_tq"})
    dlg._remove()
    expected = np.asarray(dlg.new_channels["abs_sum_tq"][0], dtype=float)
    assert "sum_tq" not in dlg.new_channels
    _apply_editor(mw, dlg, monkeypatch)
    assert "sum_tq" not in mw.files[fid].channels
    assert mw.save_project(proj) is True

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    fd = next(iter(mw2.files.values()))
    assert "sum_tq" not in fd.channels
    np.testing.assert_array_equal(fd.data["abs_sum_tq"].to_numpy(dtype=float), expected)

    gone = tmp_path / "gone.csv"
    gone_proj = tmp_path / "gone.tlproj"
    _write_eps_csv(gone)
    mw3 = MainWindow()
    qtbot.addWidget(mw3)
    mw3._load_one(str(gone))
    qtbot.waitUntil(lambda: not mw3._imports.busy, timeout=15000)
    fid3 = next(iter(mw3.files))
    dlg3 = _editor(mw3, fid3)
    _check_only(dlg3, {"torque"})
    dlg3._remove()
    _apply_editor(mw3, dlg3, monkeypatch)
    assert mw3.save_project(gone_proj) is True
    mw4 = MainWindow()
    qtbot.addWidget(mw4)
    mw4.open_project(gone_proj)
    qtbot.waitUntil(lambda: not mw4._imports.busy, timeout=15000)
    assert "torque" not in next(iter(mw4.files.values())).channels


def test_delete_then_same_name_derive_replays_the_derived_values(
    qapp, qtbot, tmp_path, monkeypatch,
):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "rename.csv"
    proj = tmp_path / "rename.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    rpm = mw.files[fid].data["rpm"].to_numpy(dtype=float)
    dlg = _editor(mw, fid)
    _check_only(dlg, {"torque"})
    dlg._remove()
    _apply_editor(mw, dlg, monkeypatch)
    dlg2 = _editor(mw, fid)
    dlg2.combo_op2.setCurrentIndex(2)
    dlg2.combo_a.setCurrentText("rpm")
    dlg2.combo_b.setCurrentText("rpm")
    dlg2.edit_name2.setText("torque")
    dlg2._create_dual()
    _apply_editor(mw, dlg2, monkeypatch)
    assert mw.save_project(proj) is True

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    got = next(iter(mw2.files.values())).data["torque"].to_numpy(dtype=float)
    np.testing.assert_array_equal(got, rpm * rpm)


def test_create_then_delete_does_not_write_schema_5(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "empty.csv"
    proj = tmp_path / "empty.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    dlg = _editor(mw, fid)
    dlg.combo_src.setCurrentText("rpm")
    dlg.combo_op.setCurrentIndex(5)
    dlg._create_single()
    _check_only(dlg, {"abs_rpm"})
    dlg._remove()
    assert dlg._edit_log.entries == []
    _apply_editor(mw, dlg, monkeypatch)
    assert mw.save_project(proj) is True
    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 4
    assert "channel_edits" not in raw["files"][0]
    assert "abs_rpm" not in raw["files"][0]["channel_order"]


def test_hdf_edit_is_stored_on_only_the_edited_group(qapp, qtbot, tmp_path, monkeypatch):
    import numpy as np
    from tests._helpers.head_hdf_factory import write_head_hdf
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    n_scans = 8
    hdf = write_head_hdf(
        tmp_path / "synth.hdf",
        n_scans=n_scans,
        start_of_data=4096,
        channels=[
            {"name": "Accel", "factor": 2, "quantity": "acceleration",
             "unit": "m/s^2", "calibration": 1.0,
             "samples": np.arange(n_scans * 2, dtype=float)},
            {"name": "Speed", "factor": 1, "quantity": "speed of rotation",
             "unit": "deg/s", "calibration": 1.0,
             "samples": np.arange(n_scans, dtype=float)},
        ],
    )
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(hdf))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(fid for fid, fd in mw.files.items() if "Accel" in fd.channels)
    dlg = _editor(mw, fid)
    dlg.combo_src.setCurrentText("Accel")
    dlg.combo_op.setCurrentIndex(3)
    dlg.spin_p.setValue(-1.0)
    dlg._create_single()
    _apply_editor(mw, dlg, monkeypatch)
    proj = tmp_path / "hdf.tlproj"
    assert mw.save_project(proj) is True
    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 5
    edited = [row for row in raw["files"] if row.get("channel_edits")]
    assert len(edited) == 1
    assert len(raw["files"]) == 2

    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert len(mw2.files) == 2
    owners = [
        fd.label_suffix for fd in mw2.files.values() if "offset_Accel" in fd.channels
    ]
    assert owners == ["2x"]


def test_skipped_recipe_is_visible_and_drops_view_refs(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from PyQt5.QtWidgets import QMessageBox
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "lose.csv"
    proj = tmp_path / "lose.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    dlg = _editor(mw, fid)
    dlg.combo_src.setCurrentText("torque")
    dlg.combo_op.setCurrentIndex(5)
    dlg._create_single()
    dlg.combo_src.setCurrentText("abs_torque")
    dlg.combo_op.setCurrentIndex(5)
    dlg._create_single()
    _apply_editor(mw, dlg, monkeypatch)
    mw.navigator.set_checked_channels([(fid, "abs_abs_torque")])
    mw.navigator.set_channel_colors({(fid, "abs_abs_torque"): "#abcdef"})
    mw.analysis_managers["fft"].get(0).panes[0].sources = [(fid, "abs_abs_torque")]
    assert mw.save_project(proj) is True
    _write_eps_csv(csv_path, torque=False)

    warnings = []
    monkeypatch.setattr(
        "PyQt5.QtWidgets.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    health = mw2._project_restore_health
    assert health.degraded
    reasons = [item[2] for item in health.skipped_channel_edits]
    assert "输入通道不存在" in reasons
    assert "依赖的上游配方被跳过" in reasons
    fd = next(iter(mw2.files.values()))
    assert "abs_torque" not in fd.channels
    assert "abs_abs_torque" not in fd.channels
    fid2 = next(iter(mw2.files))
    assert (fid2, "abs_abs_torque") not in mw2.view_manager.get(0).checked
    assert mw2.analysis_managers["fft"].get(0).panes[0].sources == []
    assert health.dropped_channel_edit_refs
    assert warnings
    assert warnings[0][1] == "项目恢复不完整"
    assert "未能重建的派生通道：2" in warnings[0][2]
    assert "已移除" in warnings[0][2]

    captured = {}
    original_set_title = QMessageBox.setWindowTitle

    def _set_title(box, title):
        # macOS QMessageBox may ignore native window titles. Assert the app's
        # request while still exercising the real widget and cancel default.
        captured["title"] = title
        original_set_title(box, title)

    def _exec(box):
        captured["info"] = box.informativeText()
        assert box.defaultButton().text() == "取消"
        box.done(0)

    monkeypatch.setattr(QMessageBox, "setWindowTitle", _set_title)
    monkeypatch.setattr(QMessageBox, "exec_", _exec)
    assert mw2.save_project(tmp_path / "again.tlproj") is False
    assert captured["title"] == "项目恢复不完整"
    assert "未能重建的派生通道：2" in captured["info"]


def test_loader_column_with_the_derived_name_is_not_overwritten(
    qapp, qtbot, tmp_path, monkeypatch,
):
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "clash.csv"
    proj = tmp_path / "clash.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    dlg = _editor(mw, fid)
    dlg.combo_src.setCurrentText("rpm")
    dlg.combo_op.setCurrentIndex(5)
    dlg._create_single()
    _apply_editor(mw, dlg, monkeypatch)
    assert mw.save_project(proj) is True
    _write_eps_csv(csv_path, extra=("abs_rpm",))
    warnings = []
    monkeypatch.setattr(
        "PyQt5.QtWidgets.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    fd = next(iter(mw2.files.values()))
    np.testing.assert_array_equal(
        fd.data["abs_rpm"].to_numpy(dtype=float),
        np.arange(16, dtype=float) + 3,
    )
    assert mw2._project_restore_health.skipped_channel_edits[0][2] == "输出名已被加载器通道占用"
    assert any("未能重建的派生通道" in args[2] for args in warnings)


def test_expression_that_becomes_all_invalid_is_skipped(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "expr.csv"
    proj = tmp_path / "expr.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    dlg = _editor(mw, fid)
    dlg.combo_op2.setCurrentIndex(dlg.CUSTOM_OP_INDEX)
    dlg.combo_a.setCurrentText("rpm")
    dlg.combo_b.setCurrentText("torque")
    dlg.edit_expr.setText("A+1")
    dlg.edit_name2.setText("expr_shift")
    dlg._create_dual()
    _apply_editor(mw, dlg, monkeypatch)
    assert mw.save_project(proj) is True
    raw = json.loads(proj.read_text(encoding="utf-8"))
    raw["files"][0]["channel_edits"][0]["expr"] = "sqrt(-1+0*A)"
    proj.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    monkeypatch.setattr(
        "PyQt5.QtWidgets.QMessageBox.warning",
        lambda *args, **kwargs: None,
    )
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    fd = next(iter(mw2.files.values()))
    assert "expr_shift" not in fd.channels
    assert mw2._project_restore_health.skipped_channel_edits[0][2] == "表达式结果全部无效"


def test_unlogged_channel_edit_warns_and_is_absent_after_reopen(
    qapp, qtbot, tmp_path, monkeypatch, caplog,
):
    import logging
    import numpy as np
    from mf4_analyzer.ui.main_window import MainWindow

    csv_path = tmp_path / "ghost.csv"
    proj = tmp_path / "ghost.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    n = len(mw.files[fid].data)
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda text, kind="info": toasts.append((text, kind)))
    mw._apply_channel_edits(fid, {"ghost": (np.arange(n, dtype=float), "u")}, set())
    assert mw._project_session_is_dirty()
    with caplog.at_level(
        logging.WARNING, logger="mf4_analyzer.ui.main_window._project_io_mixin",
    ):
        assert mw.save_project(proj) is True
    assert any("通道未随项目保存" in record.message and "ghost" in record.message
               for record in caplog.records)
    assert toasts[-1][1] == "warning"
    assert toasts[-1][0].startswith("已保存项目")
    assert "1 个通道未随项目保存" in toasts[-1][0]
    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert raw["schema_version"] == 4
    mw2 = MainWindow()
    qtbot.addWidget(mw2)
    mw2.open_project(proj)
    qtbot.waitUntil(lambda: not mw2._imports.busy, timeout=15000)
    assert "ghost" not in next(iter(mw2.files.values())).channels


def test_save_without_session_channels_toasts_saved_only(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.ui.main_window import MainWindow

    csv_path = tmp_path / "plain.csv"
    proj = tmp_path / "plain.tlproj"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    toasts = []
    monkeypatch.setattr(mw, "toast", lambda text, kind="info": toasts.append((text, kind)))
    assert mw.save_project(proj) is True
    assert toasts[-1] == ("已保存项目", "success")


def test_skipped_recipe_warns_with_real_counts_and_stays_clean(
    qapp, qtbot, tmp_path, monkeypatch, caplog,
):
    import logging
    import numpy as np
    from mf4_analyzer.signal.channel_recipe import RemoveEntry, make_single
    from mf4_analyzer.ui.main_window import MainWindow

    csv_path = tmp_path / "skip.csv"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    n = len(mw.files[fid].data)
    skipped = make_single("ghost_d", "", "abs", "no_such", None)
    removed = RemoveEntry(("rpm",))
    revision = mw._project_dirty.revision
    toasts = []
    status = []
    monkeypatch.setattr(mw, "toast", lambda text, kind="info": toasts.append((text, kind)))
    monkeypatch.setattr(mw, "_status_message", lambda message, timeout=0: status.append(message))
    monkeypatch.setattr(mw, "_confirm_global_channel_delete", lambda _uses: True)
    with caplog.at_level(logging.WARNING, logger="mf4_analyzer.ui.main_window.window"):
        mw._apply_channel_edits(
            fid,
            {"ghost_d": (np.arange(n, dtype=float), "")},
            {"rpm"},
            [removed, skipped],
        )
    assert mw._project_dirty.revision == revision + 1
    assert len(toasts) == 1
    text, kind = toasts[0]
    assert kind == "warning"
    assert "新增 0" in text and "删除 1" in text
    assert "ghost_d" in text and "输入通道不存在" in text
    assert any("编辑: +0 -1" in message for message in status)
    assert "ghost_d" not in mw.files[fid].channels
    assert "rpm" not in mw.files[fid].data.columns
    assert any("ghost_d" in record.message and "输入通道不存在" in record.message
               for record in caplog.records)

    # Nothing applied: the session stays at the same revision.
    nowhere = [make_single(f"miss_{index}", "", "abs", "no_such", None) for index in range(4)]
    revision = mw._project_dirty.revision
    toasts.clear()
    with caplog.at_level(logging.WARNING, logger="mf4_analyzer.ui.main_window.window"):
        mw._apply_channel_edits(
            fid,
            {entry.name: (np.arange(n, dtype=float), "") for entry in nowhere},
            set(),
            nowhere,
        )
    assert mw._project_dirty.revision == revision
    assert len(toasts) == 1
    text, kind = toasts[0]
    assert kind == "warning"
    assert "新增 0" in text and "删除 0" in text
    assert "未应用 4" in text and "等 4 条" in text
    assert "miss_0" in text and "miss_2" in text
    assert "miss_3" not in text


def test_applied_recipe_keeps_the_success_counts(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow

    _silence_editor(monkeypatch)
    csv_path = tmp_path / "ok.csv"
    _write_eps_csv(csv_path)
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fid = next(iter(mw.files))
    dlg = _editor(mw, fid)
    dlg.combo_src.setCurrentText("rpm")
    dlg.combo_op.setCurrentIndex(5)
    dlg._create_single()
    revision = mw._project_dirty.revision
    toasts = []
    status = []
    monkeypatch.setattr(mw, "toast", lambda text, kind="info": toasts.append((text, kind)))
    monkeypatch.setattr(mw, "_status_message", lambda message, timeout=0: status.append(message))
    _apply_editor(mw, dlg, monkeypatch)
    assert mw._project_dirty.revision == revision + 1
    assert toasts == [("通道已更新: 新增 1 · 删除 0", "success")]
    assert status == ["编辑: +1 -0"]
    assert "abs_rpm" in mw.files[fid].channels


def _write_split_mat(path, *, slow_extra=0, include_slow=True):
    """Two MAT groups: 100 Hz torque/speed, and 50 Hz rack."""
    import numpy as np
    from scipy.io import savemat

    payload = {
        "time": np.arange(100, dtype=float) / 100.0,
        "torque": np.linspace(1.0, 2.0, 100),
        "speed": np.linspace(0.0, 10.0, 100),
    }
    if include_slow:
        payload["zeit"] = np.arange(200, dtype=float) / 50.0
        payload["rack"] = np.full(200, 1.5)
        for index in range(slow_extra):
            payload[f"aux{index}"] = np.full(200, float(index))
    savemat(path, payload)


def _capture_warnings(monkeypatch):
    warnings = []
    monkeypatch.setattr(
        "PyQt5.QtWidgets.QMessageBox.warning",
        lambda *args, **kwargs: warnings.append(args),
    )
    return warnings


def _fid_with(window, name):
    return next(
        fid for fid, fd in window.files.items() if name in fd.channels
    )


def test_gui_load_stamps_the_batch_group_identity(qapp, qtbot, tmp_path):
    import numpy as np
    from tests._helpers.head_hdf_factory import write_head_hdf
    from mf4_analyzer.io.source_adapters import SourceAdapterRegistry
    from mf4_analyzer.ui.main_window import MainWindow

    hdf = write_head_hdf(
        tmp_path / "synth.hdf",
        n_scans=8,
        start_of_data=4096,
        channels=[
            {"name": "Accel", "factor": 2, "quantity": "acceleration",
             "unit": "m/s^2", "calibration": 1.0,
             "samples": np.arange(16, dtype=float)},
            {"name": "Speed", "factor": 1, "quantity": "speed of rotation",
             "unit": "deg/s", "calibration": 1.0,
             "samples": np.arange(8, dtype=float)},
        ],
    )
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(hdf))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    loaded = SourceAdapterRegistry.default().adapter_for(hdf).load_sources(str(hdf))
    gui = sorted(fd.source_metadata["group_id"] for fd in window.files.values())
    batch = sorted(item.group_id for item in loaded)
    assert gui == batch
    assert all(item.startswith("hdf:") for item in gui)


@pytest.mark.parametrize("manual_rate", [None, 80.0])
def test_reexported_mat_keeps_recipe_rate_and_view_with_its_source(
    qapp, qtbot, tmp_path, monkeypatch, manual_rate,
):
    """A same-path MAT whose groups load in a new order stays paired by identity."""
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.ui.main_window import MainWindow

    mat = tmp_path / "eps.mat"
    proj = tmp_path / "eps.tlproj"
    _write_split_mat(mat)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(mat))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(window.files) == 2
    slow = _fid_with(window, "rack")
    fast = _fid_with(window, "torque")
    assert window.files[slow].fs == pytest.approx(50.0)
    assert window.files[fast].fs == pytest.approx(100.0)
    if manual_rate is not None:
        window.files[slow].rebuild_time_axis(manual_rate)
    entry = make_single("scaled", "Nm", "scale", "rack", 2.0)
    window._apply_channel_edits(slow, {}, set(), [entry])
    window.navigator_order.apply_channel_order(slow, ["scaled", "rack"])
    window.navigator.set_checked_channels([(fast, "torque"), (slow, "rack")])
    assert window.save_project(proj) is True
    raw = json.loads(proj.read_text(encoding="utf-8"))
    assert all(
        str(row.get("source_group") or "").startswith("mat:length=")
        for row in raw["files"]
    )

    _write_split_mat(mat, slow_extra=2)
    warnings = _capture_warnings(monkeypatch)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert warnings == []
    assert not restored._project_restore_health.degraded
    assert len(restored.files) == 2
    slow2 = _fid_with(restored, "rack")
    fast2 = _fid_with(restored, "torque")
    assert restored.files[slow2].fs == pytest.approx(manual_rate or 50.0)
    assert restored.files[fast2].fs == pytest.approx(100.0)
    assert restored.files[slow2].data["scaled"].iloc[0] == pytest.approx(3.0)
    assert "scaled" not in restored.files[fast2].channels
    assert list(restored.navigator_order.channel_order(slow2)[:2]) == ["scaled", "rack"]
    checked = set(restored.view_manager.get(0).checked)
    assert (fast2, "torque") in checked
    assert (slow2, "rack") in checked


@pytest.mark.parametrize(
    "count, rate, same_group",
    [(200, 50.0, True), (300, 20.0, False)],
    ids=["same-identity", "changed-identity"],
)
def test_reexported_mat_replacement_group_keeps_its_measured_time_axis(
    qapp, qtbot, tmp_path, monkeypatch, count, rate, same_group,
):
    import numpy as np
    from scipy.io import savemat
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.project_source_match import UNVERIFIED_SOURCE_REASON

    mat = tmp_path / "eps.mat"
    proj = tmp_path / "eps.tlproj"
    _write_split_mat(mat)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(mat))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    slow = _fid_with(window, "rack")
    window.files[slow].rebuild_time_axis(80.0)
    window._apply_channel_edits(
        slow, {}, set(), [make_single("scaled", "Nm", "scale", "rack", 2.0)],
    )
    window.navigator.set_checked_channels([(slow, "rack")])
    assert window.save_project(proj)
    saved = proj.read_bytes()
    original = json.loads(saved)
    assert [slow, "rack"] in original["views"][0]["checked"]
    row = next(row for row in original["files"] if row["fid"] == slow)
    assert row["fs"] == 80.0
    assert row["time_source"] == "manual"

    measured = np.arange(count) / rate
    savemat(mat, {
        "time": np.arange(100) / 100.0,
        "torque": np.linspace(1.0, 2.0, 100),
        "speed": np.linspace(0.0, 10.0, 100),
        "zeit": measured,
        "other": np.arange(count, dtype=float),
    })
    reexported = mat.read_bytes()
    warnings = _capture_warnings(monkeypatch)
    restored = MainWindow()
    qtbot.addWidget(restored)
    previous = tmp_path / "previous.tlproj"
    csv = tmp_path / "previous.csv"
    _write_eps_csv(csv)
    restored._load_one(str(csv))
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert restored.save_project(previous)
    previous_bytes = previous.read_bytes()
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    replacement_id = _fid_with(restored, "other")
    replacement = restored.files[replacement_id]
    group_id = replacement.source_metadata["group_id"]
    assert (group_id == row["source_group"]) is same_group
    assert replacement.time_array[-1] == pytest.approx(measured[-1])
    assert replacement.fs == pytest.approx(rate)
    np.testing.assert_allclose(replacement.time_array, measured)
    assert "scaled" not in replacement.channels
    assert (replacement_id, "other") not in restored.view_manager.get(0).checked
    health = restored._project_restore_health
    assert health.degraded
    assert not health.missing_sources
    assert health.skipped_channel_edits == [
        (replacement_id, "scaled", UNVERIFIED_SOURCE_REASON),
    ]
    assert len(health.unverified_sources) == 1
    assert replacement.label_suffix in health.unverified_sources[0]
    assert health.unverified_sources[0] in warnings[0][2]
    assert "未套用采样率设置" in warnings[0][2]

    prompts = []
    monkeypatch.setattr(
        "PyQt5.QtWidgets.QMessageBox.exec_",
        lambda box: prompts.append(box.informativeText()) or 0,
    )
    assert restored.save_project_via_dialog() is False
    assert len(prompts) == 1
    assert "对应关系无法确认的来源" in prompts[0]
    assert health.degraded and restored._project_path == proj
    assert previous.read_bytes() == previous_bytes
    assert proj.read_bytes() == saved
    assert mat.read_bytes() == reexported

    copy = tmp_path / "confirmed.tlproj"
    monkeypatch.setattr(restored, "_confirm_degraded_project_save", lambda _: True)
    monkeypatch.setattr(
        "PyQt5.QtWidgets.QFileDialog.getSaveFileName", lambda *_: (str(copy), ""),
    )
    assert restored.save_project_as_via_dialog()
    assert not health.degraded and restored._project_path == copy
    copied = json.loads(copy.read_bytes())
    assert len(copied["files"]) == 2
    current = next(item for item in copied["files"] if item["fid"] == replacement_id)
    assert Path(current["path_abs"]) == mat.resolve()
    assert current["source_group"] == group_id
    assert current["fs"] == pytest.approx(rate)
    assert current["time_source"] == "column"
    assert not current.get("channel_edits")
    assert [replacement_id, "other"] not in copied["views"][0]["checked"]
    assert previous.read_bytes() == previous_bytes
    assert proj.read_bytes() == saved
    assert mat.read_bytes() == reexported


def test_fewer_mat_groups_do_not_load_the_file_twice(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.ui.main_window import MainWindow

    mat = tmp_path / "eps.mat"
    proj = tmp_path / "eps.tlproj"
    _write_split_mat(mat)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(mat))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    slow = _fid_with(window, "rack")
    fast = _fid_with(window, "torque")
    window._apply_channel_edits(
        slow, {}, set(), [make_single("scaled", "Nm", "scale", "rack", 2.0)],
    )
    window.navigator.set_checked_channels([(fast, "torque"), (slow, "rack")])
    assert window.save_project(proj) is True

    _write_split_mat(mat, include_slow=False)
    warnings = _capture_warnings(monkeypatch)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert len(restored.files) == 1
    only = next(iter(restored.files.values()))
    assert "torque" in only.channels
    assert "rack" not in only.channels
    assert only.fs == pytest.approx(100.0)
    health = restored._project_restore_health
    assert health.degraded
    assert health.missing_paths == []
    assert health.missing_sources
    assert "已不存在" in warnings[0][2]
    assert (next(iter(restored.files)), "torque") in restored.view_manager.get(0).checked


def test_block_reorder_roundtrip_keeps_the_split_source_recipe(
    qapp, qtbot, tmp_path, monkeypatch,
):
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.ui.main_window import MainWindow

    mat = tmp_path / "eps.mat"
    csv_path = tmp_path / "aux.csv"
    proj = tmp_path / "moved.tlproj"
    _write_split_mat(mat)
    _write_eps_csv(csv_path)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(mat))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    window._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    slow = _fid_with(window, "rack")
    window._apply_channel_edits(
        slow, {}, set(), [make_single("scaled", "Nm", "scale", "rack", 2.0)],
    )
    mat_fids = [
        fid for fid, fd in window.files.items() if fd.filepath.suffix == ".mat"
    ]
    csv_fid = next(
        fid for fid, fd in window.files.items() if fd.filepath.suffix == ".csv"
    )
    assert window.navigator_order.move_file_block([csv_fid], mat_fids, "before")
    window.navigator.project_file_order(window.navigator_order.file_fids())
    assert window.save_project(proj) is True

    warnings = _capture_warnings(monkeypatch)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert warnings == []
    order = [
        restored.files[fid].filepath.suffix
        for fid in restored.navigator_order.file_fids()
    ]
    assert order[0] == ".csv"
    slow2 = _fid_with(restored, "rack")
    assert restored.files[slow2].fs == pytest.approx(50.0)
    assert "scaled" in restored.files[slow2].channels
    assert not restored._project_session_is_dirty()


def test_legacy_same_name_groups_do_not_replay_onto_a_guess(
    qapp, qtbot, tmp_path, monkeypatch,
):
    """An old project with no group id and identical channel names stays unverified."""
    import pandas as pd
    from mf4_analyzer.io.loader import DataLoader
    from mf4_analyzer.signal.channel_recipe import make_single
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.ui.project_source_match import UNVERIFIED_SOURCE_REASON

    def group(t0, suffix):
        return {
            "data": pd.DataFrame({
                "Time": [t0, t0 + 0.01],
                "torque": [1.0, 3.0],
            }),
            "channels": ["Time", "torque"],
            "units": {"torque": "Nm"},
            "channel_metadata": {},
            "source_metadata": {"source_kind": "hdf"},
            "label_suffix": suffix,
        }

    calls = {"n": 0}

    def load(_fp):
        calls["n"] += 1
        if calls["n"] == 1:
            return [group(0.0, "A"), group(1.0, "B")]
        return [group(1.0, "B"), group(0.0, "A")]

    monkeypatch.setattr(DataLoader, "load_hdf", staticmethod(load))
    dummy = tmp_path / "double.hdf"
    dummy.write_bytes(b"")
    proj = tmp_path / "legacy.tlproj"
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(dummy))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    second = next(fid for fid, fd in window.files.items() if fd.label_suffix == "B")
    window._apply_channel_edits(
        second, {}, set(), [make_single("scaled", "Nm", "scale", "torque", 2.0)],
    )
    window.files[second].rebuild_time_axis(80.0, reason="manual")
    assert window.save_project(proj) is True
    raw = json.loads(proj.read_text(encoding="utf-8"))
    for row in raw["files"]:
        row.pop("source_group", None)
    proj.write_text(json.dumps(raw), encoding="utf-8")

    warnings = _capture_warnings(monkeypatch)
    before = calls["n"]
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(proj)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    assert calls["n"] == before + 1
    assert len(restored.files) == 2
    assert all("scaled" not in fd.channels for fd in restored.files.values())
    assert all(fd.fs == pytest.approx(100.0) for fd in restored.files.values())
    health = restored._project_restore_health
    assert health.degraded
    assert health.unverified_sources
    assert any(
        item[2] == UNVERIFIED_SOURCE_REASON for item in health.skipped_channel_edits
    )
    assert warnings
    assert "来源对应关系无法确认" in warnings[0][2]
    assert "未回放派生通道" in warnings[0][2]
    assert "未套用采样率设置" in warnings[0][2]


def test_recreated_channel_keeps_views_after_old_generation_fails(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    from mf4_analyzer.signal.channel_recipe import make_single, RemoveEntry
    _silence_editor(monkeypatch)
    csv = tmp_path / 'generations.csv'
    project = tmp_path / 'generations.tlproj'
    _write_eps_csv(csv)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    fid = next(iter(window.files))
    window._apply_channel_edits(fid, {}, [], edits=[
        make_single('X', '', 'abs', 'torque', None),
        make_single('old_child', '', 'abs', 'X', None),
        RemoveEntry(('X',)),
        make_single('X', '', 'abs', 'rpm', None),
        make_single('Y', '', 'abs', 'X', None),
    ])
    window.navigator.set_checked_channels([(fid, 'X'), (fid, 'Y')])
    window.analysis_managers['fft'].get(0).panes[0].sources = [(fid, 'X'), (fid, 'Y')]
    assert window.save_project(project)
    _write_eps_csv(csv, torque=False)
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(project)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fid2 = next(iter(restored.files))
    fd = restored.files[fid2]
    assert {'X', 'Y'} <= set(fd.channels)
    assert 'old_child' not in fd.channels
    assert {(fid2, 'X'), (fid2, 'Y')} <= set(restored.view_manager.get(0).checked)
    assert restored.analysis_managers['fft'].get(0).panes[0].sources == [(fid2, 'X'), (fid2, 'Y')]
    assert [r[1] for r in restored._project_restore_health.skipped_channel_edits] == ['old_child']


def test_malformed_remove_is_reported_without_aborting_project_restore(qapp, qtbot, tmp_path, monkeypatch):
    from mf4_analyzer.ui.main_window import MainWindow
    _silence_editor(monkeypatch)
    csv = tmp_path / 'invalid.csv'
    project = tmp_path / 'invalid.tlproj'
    _write_eps_csv(csv)
    window = MainWindow()
    qtbot.addWidget(window)
    window._load_one(str(csv))
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert window.save_project(project)
    raw = json.loads(project.read_text())
    raw['files'][0]['channel_edits'] = [{'op': 'remove', 'names': 123}]
    project.write_text(json.dumps(raw))
    window.open_project(project)
    qtbot.waitUntil(lambda: not window._imports.busy, timeout=15000)
    assert len(window.files) == 1
    assert 'torque' in next(iter(window.files.values())).channels
    assert window._project_restore_health.degraded
    assert window._project_restore_health.skipped_channel_edits[0][2] == '条目无法识别'


def test_unverified_source_reports_malformed_remove():
    from types import SimpleNamespace
    from mf4_analyzer.ui.main_window._project_io_mixin import _unverified_channel_edit_skips
    ref = SimpleNamespace(channel_edits=[{'op': 'remove', 'names': 123}])
    assert _unverified_channel_edit_skips(ref, 'f') == [('f', '', '条目无法识别')]


@pytest.fixture(autouse=True)
def _local_import_broker(monkeypatch):
    """Exercise GUI continuations with existing loader fakes; broker has its own gates."""
    from mf4_analyzer.io import DataLoader
    from mf4_analyzer.ui.main_window import import_coordinator

    def run(method, path, *, kwargs=None, cancel_check=None, progress_callback=None, limits=None):
        options = dict(kwargs or {})
        if method == "probe_can_summary":
            path = options.pop("summary")
        if progress_callback:
            progress_callback(-1.0, "读取表格" if method == "load_csv" else "读取数据")
        return getattr(DataLoader, method)(path, **options)

    monkeypatch.setattr(import_coordinator, "run_import", run)


def _write_burst_csv(path, n=601):
    """1/1/4 ms receive stamps of a 2 ms source: median 1000 Hz, mean 500 Hz."""
    import numpy as np

    dt = np.resize(np.array([0.001, 0.001, 0.004]), n - 1)
    time = np.concatenate(([0.0], np.cumsum(dt)))
    with open(path, "w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time", "sig"])
        for index in range(n):
            writer.writerow([f"{time[index]:.6f}", float(index)])


def test_project_restore_reestimates_a_time_column_rate(qapp, qtbot, tmp_path, monkeypatch):
    """Spec 2026-12-05 sampling-rate estimate D6 / A5.

    A column source's saved Fs was the loader's median estimate. Reopening
    keeps the fresh segment-mean rate and says so; a manual rate is kept.
    """
    from mf4_analyzer.ui.main_window import MainWindow

    csv_path = tmp_path / "burst.csv"
    _write_burst_csv(csv_path)
    proj = tmp_path / "burst.tlproj"
    mw = MainWindow()
    qtbot.addWidget(mw)
    mw._load_one(str(csv_path))
    qtbot.waitUntil(lambda: not mw._imports.busy, timeout=15000)
    fd = next(iter(mw.files.values()))
    assert fd.fs == pytest.approx(500.0, rel=1e-6)
    assert mw.save_project(proj) is True

    payload = json.loads(proj.read_text(encoding="utf-8"))
    assert payload["files"][0]["time_source"] == "column"
    payload["files"][0]["fs"] = 1000.0  # what the median estimate saved
    proj.write_text(json.dumps(payload), encoding="utf-8")
    old = MainWindow()
    qtbot.addWidget(old)
    monkeypatch.setattr(old, "toast", lambda *args, **kwargs: None)
    old.open_project(proj)
    qtbot.waitUntil(lambda: not old._imports.busy, timeout=15000)
    restored = next(iter(old.files.values()))
    assert restored.fs == pytest.approx(500.0, rel=1e-6)
    assert restored._time_source == "column"
    notices = old._project_restore_health.timebase_notices
    assert any("1000.00 → 500.00 Hz" in notice for notice in notices), notices

    payload["files"][0]["fs"] = 500.0
    proj.write_text(json.dumps(payload), encoding="utf-8")
    same = MainWindow()
    qtbot.addWidget(same)
    monkeypatch.setattr(same, "toast", lambda *args, **kwargs: None)
    same.open_project(proj)
    qtbot.waitUntil(lambda: not same._imports.busy, timeout=15000)
    assert not any("采样率估计" in n for n in same._project_restore_health.timebase_notices)

    payload["files"][0]["fs"] = 250.0
    payload["files"][0]["time_source"] = "manual"
    proj.write_text(json.dumps(payload), encoding="utf-8")
    manual = MainWindow()
    qtbot.addWidget(manual)
    monkeypatch.setattr(manual, "toast", lambda *args, **kwargs: None)
    manual.open_project(proj)
    qtbot.waitUntil(lambda: not manual._imports.busy, timeout=15000)
    manual_fd = next(iter(manual.files.values()))
    assert manual_fd.fs == pytest.approx(250.0)
    assert manual_fd._time_source == "manual"


def test_multi_expression_format_cancel_copy_and_reopen(qtbot, tmp_path, monkeypatch):
    import numpy as np
    from PyQt5.QtWidgets import QFileDialog, QMessageBox
    from mf4_analyzer.io.channel_edit_log import build_multi_entry
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    source = tmp_path / "bench.csv"
    _write_eps_csv(source, extra=("third",))
    win._load_one(str(source))
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=15000)
    fid, fd = next(iter(win.files.items()))
    path = tmp_path / "original.tlproj"
    copy = tmp_path / "new.tlproj"
    assert win.save_project(path)
    original = path.read_bytes()
    entry = build_multi_entry(fd, "merged", "Nm", "(A+B+C)/3",
                              {"A": "rpm", "B": "torque", "C": "third"}, {"mode": "direct"})
    expected = (fd.data.rpm + fd.data.torque + fd.data.third).to_numpy()/3
    win._apply_channel_edits(fid, {"merged": (expected, "Nm")}, set(), [entry])
    np.testing.assert_allclose(fd.data["merged"], expected)
    win.navigator.set_checked_channels([(fid, "merged")])
    win.plot_time()
    win.analysis_managers["fft"].get(0).panes[0].sources = [(fid, "merged")]
    assert win._project_session_is_dirty()

    def check_choices(box):
        assert "12" in box.text()
        assert box.defaultButton().text() == "取消"
        next(b for b in box.buttons() if b.text() == "另存副本…").click()
        return 0

    with monkeypatch.context() as patch:
        patch.setattr(QMessageBox, "exec_", check_choices)
        assert win._confirm_multi_output_project_save(copy, None) == "copy"
        assert win._confirm_multi_output_project_save(path, 11) == "copy"
    asked = []
    answers = iter(["cancel", "copy"])
    def answer(target, existing):
        asked.append((target, existing))
        return next(answers)
    monkeypatch.setattr(win, "_confirm_multi_output_project_save", answer)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(copy.with_suffix("")), ""))
    assert not win._save_project_from_ui(path)
    assert path.read_bytes() == original and win._project_session_is_dirty()
    assert win._save_project_from_ui(path)
    assert path.read_bytes() == original
    assert win._project_path == copy and not win._project_session_is_dirty()
    payload = json.loads(copy.read_text())
    assert payload["schema_version"] == 12
    assert payload["files"][0]["channel_edits"] == [entry.to_dict()]
    assert win._save_project_from_ui(copy) and len(asked) == 2
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(copy)
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fid2, fd2 = next(iter(restored.files.items()))
    np.testing.assert_allclose(fd2.data["merged"], expected)
    assert fd2.channel_units["merged"] == "Nm"
    assert (fid2, "merged") in restored.view_manager.get(0).checked
    assert restored.analysis_managers["fft"].get(0).panes[0].sources == [(fid2, "merged")]
    assert restored.save_project(copy)
    assert json.loads(copy.read_text())["files"][0]["channel_edits"] == [entry.to_dict()]


def test_multi_expression_moved_project_replays_mixed_clocks(qtbot, tmp_path):
    import numpy as np
    from mf4_analyzer.io.channel_edit_log import build_multi_entry
    from mf4_analyzer.signal.channel_recipe import CrossClockIntent, make_dual
    from mf4_analyzer.ui.main_window import MainWindow
    from tests._helpers.mf4_factory import write_signal_groups_mf4

    folder = tmp_path / "old"
    folder.mkdir()
    source = write_signal_groups_mf4(folder / "drive.mf4", [
        [("x", [0., 5., 10.], [0., .5, 1.])], [("y", [2., 6.], [0., 1.])],
    ])
    win = MainWindow()
    qtbot.addWidget(win)
    win.request_explicit_native_import(source)
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=15000)
    fid, fd = next(iter(win.files.items()))
    store = fd.native_store
    y_axis = store.channel("y").axis_id

    def add_y(name, parent, axis):
        return make_dual(name, "Nm", "add", parent, "y", source_revision=store.revision,
                         cross_clock=CrossClockIntent("a", ("linear", "zoh"), (axis, y_axis)))

    win._apply_channel_edits(fid, {}, set(), [add_y("pair", "x", store.channel("x").axis_id)])
    double = build_multi_entry(fd, "double", "Nm", "C*2", {"C": "pair"}, {"mode": "direct"})
    old_axis = fd.logical_channels["pair"]["axis_id"]
    win._apply_channel_edits(fid, {}, set(), [double, add_y("final", "double", old_axis)])
    win.navigator.set_checked_channels([(fid, "final")])
    win.plot_time()
    assert win.save_project(folder / "drive.tlproj")
    win.close()

    moved = folder.rename(tmp_path / "new")
    restored = MainWindow()
    qtbot.addWidget(restored)
    restored.open_project(moved / "drive.tlproj")
    qtbot.waitUntil(lambda: not restored._imports.busy, timeout=15000)
    fid, fd = next(iter(restored.files.items()))
    np.testing.assert_array_equal(fd.logical_channels["final"]["values"], [6., 16., 38.])
    assert (fid, "final") in restored.view_manager.get(0).checked
    assert restored.save_project(moved / "again.tlproj")
    saved = json.loads((moved / "again.tlproj").read_text())
    edits = saved["files"][0]["channel_edits"]
    assert len(edits) == 3
    assert edits[-1]["cross_clock"]["input_axes"][0] == fd.logical_channels["double"]["axis_id"]
    assert edits[-1]["cross_clock"]["input_axes"][0] != old_axis


@pytest.mark.parametrize("choice", ["original", "no_extension", "hardlink", "first_target"])
def test_multi_expression_save_as_copy_protects_open_project(qtbot, tmp_path, monkeypatch, choice):
    from PyQt5.QtWidgets import QFileDialog, QMessageBox
    from mf4_analyzer.io.channel_edit_log import build_multi_entry
    from mf4_analyzer.ui.main_window import MainWindow

    win = MainWindow()
    qtbot.addWidget(win)
    source = tmp_path / "bench.csv"
    _write_eps_csv(source)
    win._load_one(str(source))
    qtbot.waitUntil(lambda: not win._imports.busy, timeout=15000)
    original = tmp_path / "original.tlproj"
    assert win.save_project(original)
    before = original.read_bytes()
    assert json.loads(before)["schema_version"] < 12
    fid, fd = next(iter(win.files.items()))
    entry = build_multi_entry(fd, "twice", "Nm", "C*2", {"C": "torque"}, {"mode": "direct"})
    win._apply_channel_edits(fid, {"twice": (fd.data.torque.to_numpy() * 2, "Nm")}, set(), [entry])
    assert win._project_session_is_dirty()
    revision = win._project_dirty.revision

    target = tmp_path / "new.tlproj"
    copy = original
    if choice == "no_extension":
        copy = original.with_suffix("")
    elif choice == "hardlink":
        copy = tmp_path / "alias.tlproj"
        copy.hardlink_to(original)
    elif choice == "first_target":
        copy = target
    paths = [target, copy]
    notices = []

    def choose_copy(box):
        assert "12" in box.text()
        next(b for b in box.buttons() if b.text() == "另存副本…").click()
        return 0

    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *args: (str(paths.pop(0)), ""))
    monkeypatch.setattr(QMessageBox, "exec_", choose_copy)
    monkeypatch.setattr(QMessageBox, "information", lambda *args: notices.append(args))
    saved = win.save_project_as_via_dialog()
    assert not paths and not target.exists()
    assert original.read_bytes() == before
    if choice == "hardlink":
        assert copy.samefile(original)
    assert not saved and notices
    assert win._project_path == original
    assert win._project_dirty.revision == revision and win._project_session_is_dirty()
