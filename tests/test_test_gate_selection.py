"""Resolver tests for scripts/select_test_gate.py.

Synthetic add/delete/rename/shared-fixture/unknown/cross-module cases run in a
throwaway project. A few checks pin the real route map to files that exist.
These tests never launch the repository full suite.
"""
from __future__ import annotations

import json
import shlex
import subprocess
import sys
from pathlib import Path

from scripts.select_test_gate import (
    FileChange,
    _acceptance_command,
    discover_changes_from_git,
    format_ledger,
    load_routes,
    select_gate,
)


REPO_ROOT = Path(__file__).resolve().parents[1]
REAL_ROUTES = REPO_ROOT / "scripts" / "test_gate_routes.json"


def _write(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )


def _mini_routes() -> dict:
    return {
        "schema_version": 1,
        "policy": {"never_claim_full_coverage_from_focused": True},
        "acceptance_sets": {
            "focused": {
                "when": "daily",
                "command": "{python} -m pytest {nodes} -q",
                "result_scope": "PASS applies only to selected nodes.",
            },
            "full_integration": {
                "when": "milestone",
                "commands": [
                    "{python} -m pytest --ignore=tests/acquisition_ui",
                    "{python} -m pytest tests/acquisition_ui",
                ],
                "result_scope": "default non-slow integration only",
            },
            "slow": {"when": "perf", "command": "{python} -m pytest -m slow -o addopts="},
            "real_file": {
                "when": "samples",
                "command": "{python} -m pytest tests/integration/test_real.py -q",
            },
        },
        "infra": {
            "pytest_config": ["pytest.ini", "conftest.py"],
            "conftest": ["conftest.py", "tests/conftest.py"],
            "shared_helpers": ["tests/conftest.py"],
            "required_nodes": ["tests/test_conftest_autouse_scope.py"],
            "infra_regressions": [
                "tests/test_conftest_autouse_scope.py",
                "tests/test_qsettings_isolation.py",
            ],
            "requires_stable_integration_gate": True,
        },
        "selector": {
            "id": "selector",
            "source_paths": [
                "scripts/select_test_gate.py",
                "scripts/test_gate_routes.json",
            ],
            "owner_tests": ["tests/test_test_gate_selection.py"],
            "boundary_tests": [],
        },
        "owners": [
            {
                "id": "signal",
                "label": "signal/filter/spectrogram",
                "source_paths": ["mf4_analyzer/signal/"],
                "owner_tests": ["tests/test_filters.py"],
                "boundary_tests": ["tests/test_signal_no_gui_import.py"],
                "suggested_extra_gates": [],
            },
            {
                "id": "io",
                "label": "IO/real-file",
                "source_paths": ["mf4_analyzer/io/"],
                "owner_tests": ["tests/test_head_hdf.py"],
                "boundary_tests": [],
                "suggested_extra_gates": ["real_file"],
            },
        ],
    }


def _mini_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "gate-repo"
    repo.mkdir(parents=True)
    _write(repo / "pytest.ini", "[pytest]\n")
    _write(repo / "conftest.py", "# collector identity repair stub\n")
    _write(repo / "scripts" / "select_test_gate.py", "print('selector')\n")
    _write(
        repo / "scripts" / "test_gate_routes.json",
        json.dumps(_mini_routes(), indent=2) + "\n",
    )
    _write(repo / "mf4_analyzer" / "signal" / "filters.py", "def lowpass(x):\n    return x\n")
    _write(repo / "mf4_analyzer" / "io" / "head_hdf.py", "def load(path):\n    return path\n")
    _write(repo / "tests" / "__init__.py", "")
    _write(repo / "tests" / "conftest.py", "import pytest\n")
    for name in (
        "test_filters.py",
        "test_signal_no_gui_import.py",
        "test_head_hdf.py",
        "test_conftest_autouse_scope.py",
        "test_qsettings_isolation.py",
        "test_test_gate_selection.py",
    ):
        _write(repo / "tests" / name, "def test_ok():\n    assert True\n")
    _write(
        repo / "tests" / "ui" / "test_helper.py",
        "def harness():\n    return 1\n\ndef test_helper_self():\n    assert harness() == 1\n",
    )
    _write(
        repo / "tests" / "ui" / "test_mid.py",
        "from tests.ui.test_helper import harness\n"
        "def mid():\n    return harness() + 1\n"
        "def test_mid():\n    assert mid() == 2\n",
    )
    _write(
        repo / "tests" / "ui" / "test_leaf.py",
        "from tests.ui.test_mid import mid\n"
        "def test_leaf():\n    assert mid() == 2\n",
    )
    _write(repo / "tests" / "ui" / "__init__.py", "")
    return repo


def _select(repo: Path, changes: list[FileChange], **kwargs):
    return select_gate(
        changes,
        repo_root=repo,
        routes=_mini_routes(),
        include_event_summary=False,
        python=sys.executable,
        **kwargs,
    )


def test_add_source_selects_owner_and_boundary(tmp_path):
    repo = _mini_repo(tmp_path)
    _write(repo / "mf4_analyzer" / "signal" / "spectrogram.py", "def compute():\n    return 0\n")
    report = _select(repo, [FileChange("mf4_analyzer/signal/spectrogram.py", "add")])
    assert report.selected == [
        "tests/test_filters.py",
        "tests/test_signal_no_gui_import.py",
    ]
    assert {reason.via for reason in report.reasons["tests/test_filters.py"]} == {"owner"}
    assert {reason.via for reason in report.reasons["tests/test_signal_no_gui_import.py"]} == {
        "boundary"
    }
    assert report.unmapped == []
    assert report.coverage_claim == "focused-mapped"
    assert report.claims_full_coverage is False
    assert "fully covered" not in format_ledger(report).lower()
    assert "focused PASS is not full PASS" in format_ledger(report)


def test_delete_product_still_selects_owner_tests(tmp_path):
    repo = _mini_repo(tmp_path)
    (repo / "mf4_analyzer" / "io" / "head_hdf.py").unlink()
    report = _select(repo, [FileChange("mf4_analyzer/io/head_hdf.py", "delete")])
    assert "tests/test_head_hdf.py" in report.selected
    extra_ids = {gate["id"] for gate in report.suggested_extra_gates}
    assert "real_file" in extra_ids
    assert "tests/test_head_hdf.py" not in report.missing_selected


def test_delete_test_file_is_not_a_pytest_node(tmp_path):
    repo = _mini_repo(tmp_path)
    (repo / "tests" / "test_filters.py").unlink()
    report = _select(repo, [FileChange("tests/test_filters.py", "delete")])
    assert "tests/test_filters.py" not in report.selected
    assert all((repo / node).is_file() for node in report.selected)


def test_rename_maps_new_path_and_drops_missing_old_test(tmp_path):
    repo = _mini_repo(tmp_path)
    old = repo / "tests" / "test_filters.py"
    new = repo / "tests" / "test_filters_renamed.py"
    old.rename(new)
    report = _select(
        repo,
        [
            FileChange(
                "tests/test_filters_renamed.py",
                "rename",
                previous_path="tests/test_filters.py",
            )
        ],
    )
    assert "tests/test_filters_renamed.py" in report.selected
    assert "tests/test_filters.py" not in report.selected

    product_repo = _mini_repo(tmp_path / "product-rename")
    product = _select(
        product_repo,
        [
            FileChange(
                "mf4_analyzer/signal/filters_new.py",
                "rename",
                previous_path="mf4_analyzer/signal/filters.py",
            )
        ],
    )
    assert "tests/test_filters.py" in product.selected
    assert "tests/test_signal_no_gui_import.py" in product.selected


def test_from_diff_tracks_add_delete_rename_untracked(tmp_path):
    repo = _mini_repo(tmp_path)
    _write(repo / ".gitignore", "__pycache__/\n.pytest_cache/\n")
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "Test Gate")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "initial")

    _write(repo / "mf4_analyzer" / "signal" / "new_filter.py", "x = 1\n")
    (repo / "mf4_analyzer" / "io" / "head_hdf.py").unlink()
    old = repo / "tests" / "test_filters.py"
    new = repo / "tests" / "test_filters_moved.py"
    _git(repo, "mv", str(old.relative_to(repo)), str(new.relative_to(repo)))
    _write(repo / "mystery.txt", "untracked\n")

    changes = discover_changes_from_git(repo)
    kinds = {(item.path, item.kind) for item in changes}
    assert ("mf4_analyzer/signal/new_filter.py", "add") in kinds
    assert ("mf4_analyzer/io/head_hdf.py", "delete") in kinds
    assert ("mystery.txt", "add") in kinds
    renamed = [item for item in changes if item.kind == "rename"]
    assert any(item.path.endswith("test_filters_moved.py") for item in renamed)

    report = _select(repo, changes)
    assert "tests/test_signal_no_gui_import.py" in report.selected
    assert "tests/test_head_hdf.py" in report.selected
    assert "tests/test_filters_moved.py" in report.selected
    assert any(item["path"] == "mystery.txt" for item in report.unmapped)
    assert report.coverage_sufficient is False
    assert report.coverage_claim == "needs-coordinator-inspection"


def test_shared_conftest_is_wide_and_requires_autouse_scope(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(repo, [FileChange("tests/conftest.py", "modify")])
    assert "tests/test_conftest_autouse_scope.py" in report.selected
    assert "tests/test_qsettings_isolation.py" in report.selected
    extra_ids = {gate["id"] for gate in report.suggested_extra_gates}
    assert "full_integration" in extra_ids
    assert report.coverage_sufficient is False
    assert report.coverage_claim == "infra-wide-requires-integration"
    joined = " ".join(report.commands)
    assert joined.strip().startswith(sys.executable) or "test_conftest_autouse_scope.py" in joined


def test_pytest_ini_is_wide(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(repo, [FileChange("pytest.ini", "modify")])
    assert "tests/test_conftest_autouse_scope.py" in report.selected
    assert report.coverage_claim == "infra-wide-requires-integration"


def test_unknown_path_does_not_claim_coverage_or_default_all(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(repo, [FileChange("docs/unmapped.md", "add")])
    assert report.selected == []
    assert report.unmapped[0]["path"] == "docs/unmapped.md"
    assert "coordinator must inspect" in report.unmapped[0]["action"]
    assert report.coverage_sufficient is False
    assert report.coverage_claim == "needs-coordinator-inspection"
    assert report.claims_full_coverage is False
    joined = " ".join(report.commands)
    assert "-m pytest -q" not in joined
    assert "unmapped" in joined
    ledger = format_ledger(report)
    assert "coverage_claim: needs-coordinator-inspection" in ledger
    assert "claims_full_coverage: false" in ledger


def test_cross_module_product_plus_helper_combo(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(
        repo,
        [
            FileChange("mf4_analyzer/signal/filters.py", "modify"),
            FileChange("tests/ui/test_helper.py", "modify"),
        ],
    )
    assert "tests/test_filters.py" in report.selected
    assert "tests/test_signal_no_gui_import.py" in report.selected
    assert "tests/ui/test_helper.py" in report.selected
    assert "tests/ui/test_mid.py" in report.selected
    assert "tests/ui/test_leaf.py" in report.selected
    helper_reasons = {
        reason.via for reason in report.reasons["tests/ui/test_leaf.py"]
    }
    assert "test-helper-consumer" in helper_reasons


def test_helper_consumers_are_multi_level(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(repo, [FileChange("tests/ui/test_helper.py", "modify")])
    assert report.selected == [
        "tests/ui/test_helper.py",
        "tests/ui/test_leaf.py",
        "tests/ui/test_mid.py",
    ]


def test_helper_graph_is_not_cached_across_mutation(tmp_path):
    repo = _mini_repo(tmp_path)
    extra = repo / "tests" / "ui" / "test_extra.py"
    _write(extra, "def test_extra():\n    assert True\n")
    first = _select(repo, [FileChange("tests/ui/test_helper.py", "modify")])
    assert "tests/ui/test_extra.py" not in first.selected
    extra.write_text(
        "from tests.ui.test_helper import harness\n"
        "def test_extra():\n    assert harness() == 1\n",
        encoding="utf-8",
    )
    second = _select(repo, [FileChange("tests/ui/test_helper.py", "modify")])
    assert "tests/ui/test_extra.py" in second.selected
    extra.write_text("def test_extra():\n    assert True\n", encoding="utf-8")
    third = _select(repo, [FileChange("tests/ui/test_helper.py", "modify")])
    assert "tests/ui/test_extra.py" not in third.selected


def test_selected_nodes_exist_via_collection(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(
        repo,
        [FileChange("mf4_analyzer/signal/filters.py", "modify")],
        collect_validate=True,
    )
    assert report.collect_validation is not None
    assert report.collect_validation["ok"] is True
    collected = report.collect_validation["collected"]
    assert any(item.startswith("tests/test_filters.py") for item in collected)
    assert any(
        item.startswith("tests/test_signal_no_gui_import.py") for item in collected
    )
    assert report.collect_validation["missing"] == []
    command = report.collect_validation["command"]
    assert set(command[-2:]) == {
        "tests/test_filters.py",
        "tests/test_signal_no_gui_import.py",
    }


def test_selector_own_tests_are_selected(tmp_path):
    repo = _mini_repo(tmp_path)
    report = _select(repo, [FileChange("scripts/select_test_gate.py", "modify")])
    assert report.selected == ["tests/test_test_gate_selection.py"]
    self_change = _select(
        repo, [FileChange("tests/test_test_gate_selection.py", "modify")]
    )
    assert "tests/test_test_gate_selection.py" in self_change.selected


def test_real_route_nodes_exist():
    routes = load_routes(REAL_ROUTES)
    missing = []
    for owner in [routes["selector"], *routes["owners"]]:
        for spec in list(owner.get("owner_tests") or []) + list(
            owner.get("boundary_tests") or []
        ):
            path = REPO_ROOT / spec
            if spec.endswith("/") or path.is_dir():
                if not path.is_dir():
                    missing.append(spec)
                continue
            if not path.is_file():
                missing.append(spec)
    for spec in routes["infra"]["required_nodes"] + routes["infra"]["infra_regressions"]:
        if not (REPO_ROOT / spec).is_file():
            missing.append(spec)
    for spec in routes["acceptance_sets"]["real_file"]["nodes"]:
        if not (REPO_ROOT / spec).is_file():
            missing.append(spec)
    assert missing == []


def test_real_filters_owner_example_collects():
    report = select_gate(
        [FileChange("mf4_analyzer/signal/filters.py", "modify")],
        repo_root=REPO_ROOT,
        routes_path=REAL_ROUTES,
        collect_validate=True,
        include_event_summary=False,
        python=sys.executable,
    )
    assert "tests/test_filters.py" in report.selected
    assert "tests/test_signal_no_gui_import.py" in report.selected
    assert report.unmapped == []
    assert report.coverage_claim == "focused-mapped"
    assert report.claims_full_coverage is False
    assert report.collect_validation is not None
    assert report.collect_validation["ok"] is True
    assert report.collect_validation["missing"] == []


def test_real_ultraview_helper_selects_consumers():
    report = select_gate(
        [FileChange("tests/ui/test_ultraview_page.py", "modify")],
        repo_root=REPO_ROOT,
        routes_path=REAL_ROUTES,
        include_event_summary=False,
        python=sys.executable,
    )
    assert "tests/ui/test_ultraview_page.py" in report.selected
    assert "tests/ui/test_ultraview_author_multiselect.py" in report.selected
    assert "tests/ui/test_ultraview_page_wiring.py" in report.selected
    reasons = {
        reason.via
        for reason in report.reasons["tests/ui/test_ultraview_author_multiselect.py"]
    }
    assert "test-helper-consumer" in reasons


def test_broad_owner_fallback_formats_inspection_ledger():
    report = select_gate(
        repo_root=REPO_ROOT,
        routes=load_routes(REAL_ROUTES),
        changes=[FileChange("mf4_analyzer/ui/pg_canvas/cursor_sampling.py", "modify")],
        python=sys.executable,
    )
    ledger = format_ledger(report)
    assert "broad fallback canvas: direct owner coverage needs review" in ledger
    assert "tests/ui/test_cursor_sampling.py" in ledger
    assert "tests/ui/test_cursor_sampling_single_entry.py" in ledger


def test_dry_run_cli_prints_ledger_only(tmp_path):
    repo = _mini_repo(tmp_path)
    completed = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "select_test_gate.py"),
            "--repo-root",
            str(repo),
            "--routes",
            str(repo / "scripts" / "test_gate_routes.json"),
            "--files",
            "mf4_analyzer/signal/filters.py",
            "--no-event-summary",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert completed.returncode == 0, completed.stderr
    assert "dry-run; commands not executed" in completed.stdout
    assert "tests/test_filters.py" in completed.stdout
    assert "fully covered" not in completed.stdout.lower()
    assert "focused PASS is not full PASS" in completed.stdout


def test_missing_test_runs_does_not_invent_slow_numbers(tmp_path):
    repo = _mini_repo(tmp_path)
    report = select_gate(
        [FileChange("mf4_analyzer/signal/filters.py", "modify")],
        repo_root=repo,
        routes=_mini_routes(),
        include_event_summary=True,
        python=sys.executable,
    )
    assert report.slow_node_summary is None
    assert any("test-runs" in note for note in report.notes)


def _write_argv_stub(directory: Path) -> Path:
    """Harmless interpreter stand-in that records argv and exits.

    Not a real pytest host: extra-gate strings can be split and launched
    against this stub without running real-file/native/frozen suites.
    """

    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / "python"
    stub.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "Path(__file__).with_name('argv.json').write_text(\n"
        "    json.dumps(sys.argv), encoding='utf-8'\n"
        ")\n",
        encoding="utf-8",
    )
    return stub


def test_acceptance_command_quotes_python_and_nodes_round_trip():
    """Token-boundary POSIX/shlex quoting; do not wrap the finished command."""

    python = "/Users/donghang/Downloads/data analyzer/.venv/bin/python"
    nodes = ["tests/integration/test with space.py", "tests/test_ok.py"]
    command = _acceptance_command(
        python,
        "{python} -m pytest {nodes} -q",
        nodes,
    )
    tokens = shlex.split(command)
    assert tokens == [python, "-m", "pytest", *nodes, "-q"]
    assert command.startswith(shlex.quote(python))
    assert command != shlex.quote(
        f"{python} -m pytest {shlex.join(nodes)} -q"
    )
    assert tokens[0] != "/Users/donghang/Downloads/data"


def test_real_extra_gates_quote_spaced_interpreter_via_select_gate(tmp_path):
    """Real routes + spaced interpreter: extra gates share focused shlex quoting."""

    stub = _write_argv_stub(
        tmp_path / "Downloads" / "data analyzer" / ".venv" / "bin"
    )
    python = str(stub)
    report = select_gate(
        [
            FileChange("mf4_analyzer/io/loader.py", "modify"),
            FileChange("mf4_analyzer/acquisition/preflight.py", "modify"),
            FileChange("mf4_analyzer/batch.py", "modify"),
            FileChange("conftest.py", "modify"),
        ],
        repo_root=REPO_ROOT,
        routes_path=REAL_ROUTES,
        include_event_summary=False,
        python=python,
    )
    assert report.collect_validation is None
    assert any(
        reason.source == "mf4_analyzer/io/loader.py"
        for reasons in report.reasons.values()
        for reason in reasons
    )
    assert "tests/test_head_hdf.py" in report.selected

    extra = {gate["id"]: gate for gate in report.suggested_extra_gates}
    assert {"real_file", "native", "frozen", "full_integration"} <= extra.keys()
    assert "mf4_analyzer/io/loader.py" in extra["real_file"]["why"]

    routes = load_routes(REAL_ROUTES)
    expected_tails = {
        "real_file": [
            "-m",
            "pytest",
            "tests/integration/test_head_hdf_realfile.py",
            "tests/integration/test_t08_order_cot_e2e.py",
            "-q",
        ],
        "native": [
            "-m",
            "pytest",
            "tests/test_native_import_boundaries.py",
            "tests/test_windows_runtime_dependencies.py",
            "tests/test_windows_runtime_verifier.py",
            "-q",
        ],
        "frozen": [
            "-m",
            "pytest",
            "tests/test_packaging_imports.py",
            "tests/test_windows_build_script.py",
            "tests/test_frozen_batch_acceptance.py",
            "tests/test_frozen_batch_render_smoke.py",
            "-q",
        ],
        "full_integration": ["scripts/run_test_gate.py", "--full-suite"],
    }
    for gate_id, expected_tail in expected_tails.items():
        tokens = shlex.split(extra[gate_id]["command"])
        assert tokens[0] == python
        assert tokens[1:] == expected_tail
        assert tokens[0] != str(tmp_path / "Downloads" / "data")
        raw_template = routes["acceptance_sets"][gate_id].get("command")
        if raw_template is None:
            raw_template = routes["acceptance_sets"][gate_id]["commands"][0]
        assert extra[gate_id]["command"] == _acceptance_command(python, raw_template)

    focused_tokens = shlex.split(report.commands[0])
    assert focused_tokens[0] == python
    assert focused_tokens[1:3] == ["-m", "pytest"]
    assert focused_tokens[-1] == "-q"
    assert report.commands == [
        shlex.join([python, "-m", "pytest", *[
            node for node in report.selected if node.startswith("tests/acquisition_ui/") == acquisition
        ], "-q"])
        for acquisition in (False, True)
    ]

    real_tokens = shlex.split(extra["real_file"]["command"])
    completed = subprocess.run(
        [sys.executable, *real_tokens],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert completed.returncode == 0, completed.stderr
    recorded = json.loads((stub.with_name("argv.json")).read_text(encoding="utf-8"))
    assert Path(recorded[0]) == stub
    assert recorded[1:] == expected_tails["real_file"]


def test_current_owner_routes_select_direct_tests_without_broad_parent(monkeypatch):
    import scripts.select_test_gate as selector

    # Route queries share one immutable source snapshot in this test only.
    # The separate mutation regression still exercises uncached live scans.
    graph = selector.scan_test_helper_graph(REPO_ROOT)
    monkeypatch.setattr(selector, "scan_test_helper_graph", lambda _root: graph)
    cases = {
        "mf4_analyzer/io/import_limits.py": ("tests/test_import_limits.py", "tests/test_audio_loader.py"),
        "mf4_analyzer/io/native_signal_store.py": ("tests/test_native_signal_store.py", "tests/test_audio_loader.py"),
        "mf4_analyzer/analysis_signal_prepare.py": ("tests/test_analysis_signal_prepare.py", None),
        "mf4_analyzer/ui/pg_canvas/line_canvas.py": ("tests/ui/test_pg_line_canvas.py", "tests/ui/test_pg_timedomain_canvas.py"),
        "mf4_analyzer/ui/project_io.py": ("tests/test_project_io_analysis_views.py", "tests/ui/test_heatmap_run_lifecycle.py"),
        "mf4_analyzer/ui/main_window/_project_io_mixin.py": ("tests/ui/test_heatmap_run_lifecycle.py", None),
        "mf4_analyzer/ui/main_window/_view_mixin.py": ("tests/ui/test_view_switch_reentrancy.py", "tests/ui/test_view_tabbar.py"),
        "mf4_analyzer/ui/chart_stack/ultraview/chrome_islands.py": ("tests/ui/test_ultraview_navigation_minimap.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/chart_stack/ultraview/author_chrome.py": ("tests/ui/test_ultraview_width_slider.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/chart_stack/ultraview/card_guides.py": ("tests/ui/test_ultraview_card_guides.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/chart_stack/ultraview/board_toast.py": ("tests/ui/test_ultraview_board_toast.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/main_window/ultraview_capture_coordinator.py": ("tests/ui/test_ultraview_capture.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/widgets/channel_tree.py": ("tests/ui/test_channel_widget.py", "tests/ui/test_heatmap_run_lifecycle.py"),
        "mf4_analyzer/ui/main_window/heatmap_selection.py": ("tests/ui/test_heatmap_tree_selection.py", "tests/ui/test_analysis_jobs.py"),
        "mf4_analyzer/ui/main_window/heatmap_run_status.py": ("tests/ui/test_heatmap_run_lifecycle.py", "tests/ui/test_heatmap_tree_selection.py"),
        "mf4_analyzer/ui/main_window/heatmap_multichannel.py": ("tests/ui/test_heatmap_run_lifecycle.py", None),
        "mf4_analyzer/ui/main_window/fft_time_coordinator.py": ("tests/ui/test_fft_time_coordinator.py", "tests/ui/test_heatmap_order_queue.py"),
        "mf4_analyzer/ui/main_window/_fft_time_mixin.py": ("tests/ui/test_heatmap_run_lifecycle.py", "tests/ui/test_heatmap_order_queue.py"),
        "mf4_analyzer/ui/main_window/_order_mixin.py": ("tests/ui/test_heatmap_order_queue.py", "tests/ui/test_fft_time_coordinator.py"),
        "mf4_analyzer/ui/main_window/_analysis_mixin.py": ("tests/ui/test_heatmap_run_lifecycle.py", None),
        "mf4_analyzer/ui/main_window/window.py": ("tests/ui/test_compute_progress_integration.py", None),
        "mf4_analyzer/ui/analysis_jobs.py": ("tests/ui/test_analysis_jobs.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/compute_progress.py": ("tests/ui/test_frf_multichannel.py", "tests/ui/test_frf_canvas.py"),
        "mf4_analyzer/ui/main_window/_frf_mixin.py": ("tests/ui/test_frf_multichannel.py", "tests/ui/test_heatmap_tree_selection.py"),
        "mf4_analyzer/ui/main_window/frf_coordinator.py": ("tests/ui/test_analysis_jobs.py", "tests/ui/test_heatmap_tree_selection.py"),
        "mf4_analyzer/ui/view_template_preview.py": ("tests/ui/test_view_template_preview.py", None),
        "mf4_analyzer/ui/view_template_preview_store.py": ("tests/ui/test_view_template_preview.py", None),
        "mf4_analyzer/ui/pg_canvas/template_preview.py": ("tests/ui/test_view_template_canvas_preview.py", "tests/ui/test_pg_timedomain_canvas.py"),
        "mf4_analyzer/ui/widgets/view_template_thumb.py": ("tests/ui/test_view_template_thumb.py", None),
        "mf4_analyzer/ui/hints.py": ("tests/ui/test_hints.py", None),
        "mf4_analyzer/ui/quickref.py": ("tests/ui/test_quickref.py", None),
    }
    for source, (required, unrelated) in cases.items():
        report = select_gate([FileChange(source, "modify")], repo_root=REPO_ROOT)
        assert required in report.selected, source
        assert report.coverage_sufficient, source
        if unrelated:
            assert unrelated not in report.selected, source
        if source.endswith("line_canvas.py"):
            assert "tests/ui/test_pg_canvas_backref_invariants.py" in report.selected

    # A template preview only reads the canvas. A concurrent renderer change
    # must still receive the broader canvas tests and owner review.
    renderer = "mf4_analyzer/ui/pg_canvas/renderer.py"
    mixed = select_gate([
        FileChange("mf4_analyzer/ui/pg_canvas/template_preview.py", "modify"),
        FileChange(renderer, "modify"),
    ], repo_root=REPO_ROOT)
    assert {"tests/ui/test_view_template_canvas_preview.py",
            "tests/ui/test_pg_timedomain_canvas.py"} <= set(mixed.selected)
    assert {entry["path"] for entry in mixed.unmapped} == {renderer}

    for source, expected in {
        "mf4_analyzer/ui/main_window/import_coordinator.py": {
            "tests/test_import_process.py", "tests/test_import_transport.py",
            "tests/test_import_limits.py", "tests/test_loader_resource_limits.py",
            "tests/test_source_adapters.py",
        },
        "mf4_analyzer/ui/project_source_match.py": {
            "tests/test_project_source_match.py", "tests/ui/test_project_restore.py",
        },
        "mf4_analyzer/ui/main_window/project_dirty.py": {
            "tests/ui/test_project_session.py", "tests/ui/test_project_dirty_guard.py",
        },
        "mf4_analyzer/ui/main_window/heatmap_multichannel.py": {
            "tests/ui/test_import_registration_contract.py",
        },
        "mf4_analyzer/ui/main_window/_channel_scope_mixin.py": {
            "tests/ui/test_import_registration_contract.py",
        },
        "mf4_analyzer/io/channel_edit_log.py": {"tests/ui/test_project_session.py"},
        "mf4_analyzer/ui/time_curve_bindings.py": {"tests/ui/test_time_plot_sample_truth.py"},
        "mf4_analyzer/ui/main_window/_view_mixin.py": {"tests/ui/test_view_activation_timing.py"},
        "mf4_analyzer/ui/main_window/_state_holders.py": {"tests/ui/test_view_activation_timing.py"},
        "mf4_analyzer/ui/pg_canvas/canvas.py": {
            "tests/ui/test_pg_line_canvas.py", "tests/ui/test_subplot_left_axis_metrics.py",
            "tests/ui/test_timedomain_mode_switch_empty_frame.py",
        },
        "mf4_analyzer/ui/pg_canvas/overlay_axes.py": {
            "tests/ui/test_subplot_left_axis_metrics.py", "tests/ui/test_overlay_grid_ticks.py",
        },
        "mf4_analyzer/ui_kit/axis_metrics.py": {
            "tests/ui/test_subplot_left_axis_metrics.py", "tests/ui/test_stacked_left_axis_metrics.py",
        },
        "mf4_analyzer/ui/chart_stack/stack.py": {"tests/ui/test_split_routing.py"},
        "mf4_analyzer/ui/chart_stack/toolbar.py": {
            "tests/ui/test_toolbar_section_contract.py", "tests/ui/test_view_switch_integration.py",
        },
        "scripts/_time_view_switch_probe.py": {"tests/test_time_view_switch_probe.py"},
        "scripts/probe_view_switch_quality.py": {"tests/test_time_view_switch_probe.py"},
        "mf4_analyzer/ui/pg_canvas/cursor.py": {
            "tests/ui/test_custom_x_cursor_contract.py",
            "tests/ui/test_cursor_sampling.py",
            "tests/ui/test_time_plot_sample_truth.py",
        },
    }.items():
        report = select_gate([FileChange(source, "modify")], repo_root=REPO_ROOT)
        assert report.coverage_sufficient, source
        assert expected <= set(report.selected), source

    for source in (
        "mf4_analyzer/ui/main_window/_view_mixin.py",
        "mf4_analyzer/ui/main_window/_project_io_mixin.py",
        "mf4_analyzer/ui/main_window/window.py",
        "mf4_analyzer/ui/main_window/_state_holders.py",
        "mf4_analyzer/ui/main_window/_channel_scope_mixin.py",
        "mf4_analyzer/ui/view_bridge.py",
    ):
        report = select_gate([FileChange(source, "modify")], repo_root=REPO_ROOT)
        assert report.coverage_sufficient, source
        assert {
            "tests/ui/test_time_view_ownership.py",
            "tests/ui/test_time_view_random_operations.py",
            "tests/ui/test_time_view_capture_gate.py",
        } <= set(report.selected), source


def test_broad_io_fallback_is_a_suggestion_not_sufficient_coverage():
    report = select_gate([FileChange("mf4_analyzer/io/future_reader.py", "add")], repo_root=REPO_ROOT)
    assert report.selected  # retain the useful candidate list
    assert not report.coverage_sufficient
    assert report.coverage_claim == "needs-coordinator-inspection"


def test_explicit_route_keeps_independent_owner_matches(tmp_path):
    repo = _mini_repo(tmp_path)
    routes = _mini_routes()
    routes["owners"].extend([
        {"id": "precise", "source_paths": ["mf4_analyzer/io/reader.py"],
         "supersedes": ["io"], "owner_tests": ["tests/test_filters.py"]},
        {"id": "shared", "source_paths": ["mf4_analyzer/io/reader.py"],
         "owner_tests": ["tests/test_signal_no_gui_import.py"]},
    ])
    report = select_gate([FileChange("mf4_analyzer/io/reader.py", "modify")], repo_root=repo, routes=routes)
    assert "tests/test_head_hdf.py" not in report.selected
    assert "tests/test_filters.py" in report.selected
    assert "tests/test_signal_no_gui_import.py" in report.selected


def test_qss_fragment_routes_to_whole_sheet_and_owning_controls():
    report = select_gate(
        [FileChange('mf4_analyzer/ui_kit/resources/qss/analyzer/import_notice.qss', 'modify')],
        repo_root=REPO_ROOT, routes_path=REAL_ROUTES,
    )
    assert report.unmapped == []
    assert {'tests/ui_kit/test_qss_scope.py', 'tests/ui_kit/test_stylesheet_parses.py',
            'tests/ui/test_import_notice.py', 'tests/ui/test_file_navigator.py'} <= set(report.selected)
    assert 'tests/ui/test_batch_method_buttons.py' not in report.selected
    assert 'tests/ui_kit/test_icon_cache.py' not in report.selected


def test_qss_manifest_routes_to_shared_controls_and_platform_boundaries():
    report = select_gate(
        [FileChange('mf4_analyzer/ui_kit/qss_source.py', 'modify')],
        repo_root=REPO_ROOT, routes_path=REAL_ROUTES,
    )
    assert report.unmapped == []
    assert {'tests/ui_kit/test_qss_scope.py', 'tests/ui_kit/test_combo_corner_radius.py',
            'tests/ui_kit/test_segmented_choice.py', 'tests/ui/test_surface_layering.py',
            'tests/acquisition_ui/test_visual_stylesheet_contract.py'} <= set(report.selected)
    assert 'tests/ui/test_inspector.py' not in report.selected

    assert len(report.commands) == 2
    assert 'tests/acquisition_ui/' not in report.commands[0]
    assert shlex.split(report.commands[1])[-2:] == [
        'tests/acquisition_ui/test_visual_stylesheet_contract.py', '-q',
    ]


def test_feature_themes_select_their_own_consumers(monkeypatch):
    from scripts import select_test_gate as gate

    # No test helpers change between these selections. Scan this snapshot once.
    graph = gate.scan_test_helper_graph(REPO_ROOT)
    monkeypatch.setattr(gate, "scan_test_helper_graph", lambda root: graph)
    expected = {
        "batch": {"test_batch_method_buttons", "test_batch_header_render", "test_batch_compact_contract"},
        "dialogs": {"test_dbc_choice_dialog", "test_channel_editor_expression", "test_file_navigator"},
        "view_chrome": {"test_view_tabbar", "test_recent_open_popup", "test_chart_stack", "test_view_template_manager"},
        "import_feedback": {"test_file_navigator", "test_import_notice"},
    }
    for theme, owners in expected.items():
        path = f"mf4_analyzer/ui_kit/themes/{theme}.py"
        report = select_gate([FileChange(path, "modify")], repo_root=REPO_ROOT, routes_path=REAL_ROUTES)
        selected = {Path(node).stem for node in report.selected}
        assert not report.unmapped
        assert owners | {"test_qss_scope", "test_stylesheet_parses", "test_qss_theme"} <= selected, theme
        unrelated = set.union(*expected.values()) - owners
        assert not selected.intersection(unrelated | {"test_icon_cache", "test_visual_stylesheet_contract"}), theme

    # A feature's narrower route must not suppress another file's shared gate.
    mixed = select_gate([
        FileChange("mf4_analyzer/ui_kit/themes/batch.py", "modify"),
        FileChange("mf4_analyzer/ui_kit/themes/precision_light.py", "modify"),
    ], repo_root=REPO_ROOT, routes_path=REAL_ROUTES)
    assert expected["batch"] | {"test_icon_cache", "test_visual_stylesheet_contract"} <= {
        Path(node).stem for node in mixed.selected
    }
    assert len(mixed.commands) == 2


def test_interaction_changes_suggest_native_timing_outside_pytest():
    sources = (
        "mf4_analyzer/ui/pg_canvas/line_canvas.py",
        "mf4_analyzer/signal/_envelope_cutils.py",
        "mf4_analyzer/ui/chart_stack/page_transition.py",
        "mf4_analyzer/ui/chart_stack/stack.py",
        "mf4_analyzer/ui/main_window/window.py",
        "mf4_analyzer/ui/main_window/import_coordinator.py",
        "mf4_analyzer/app.py",
    )
    report = select_gate([FileChange(src, "modify") for src in sources], repo_root=REPO_ROOT)
    extra = {gate["id"]: gate for gate in report.suggested_extra_gates}
    assert "benchmark_timedomain_interaction --assert-standards" in extra["first_pan"]["command"]
    assert "probe_switch_smoothness --scenario section --reps 4 --assert-standards" in extra["section_switch"]["command"]
    for gate in ("first_pan", "section_switch"):
        assert all(source in extra[gate]["why"] for source in sources)
    assert all(node.startswith("tests/") for node in report.selected)


def test_analysis_random_and_capture_gates_follow_save_and_projection():
    sources = (
        "mf4_analyzer/ui/main_window/_analysis_mixin.py",
        "mf4_analyzer/ui/main_window/window.py",
        "mf4_analyzer/ui/main_window/_project_io_mixin.py",
        "mf4_analyzer/ui/project_io.py",
    )
    report = select_gate([FileChange(src, "modify") for src in sources], repo_root=REPO_ROOT)
    for node in (
        "tests/ui/test_analysis_random_operations.py",
        "tests/ui/test_view_interaction_roundtrip.py",
        "tests/ui/test_analysis_view_capture_gate.py",
    ):
        assert set(sources) <= {reason.source for reason in report.reasons[node]}
