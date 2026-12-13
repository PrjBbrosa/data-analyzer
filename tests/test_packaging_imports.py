from __future__ import annotations

import importlib
import importlib.util
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from mf4_analyzer.app_meta import APP_VERSION


REPO_ROOT = Path(__file__).resolve().parents[1]
APP_ARTIFACT_NAME = f"TraceLab{APP_VERSION.removeprefix('v')}"
SPEC_PATH = REPO_ROOT / "build" / "spec" / f"{APP_ARTIFACT_NAME}.spec"
WINDOWS_BUILD_SCRIPT = REPO_ROOT / "tools" / "build_windows_folder.ps1"
WINDOWS_RUN_WRAPPER = REPO_ROOT / "tools" / "run_windows_exe.bat"
FRF_GUIDE = REPO_ROOT / "mf4_analyzer" / "help" / "frf-guide.html"
ULTRAVIEW_GUIDE = REPO_ROOT / "mf4_analyzer" / "help" / "ultraview-guide.html"
QSS_ICON_FALLBACK_DIR = REPO_ROOT / "mf4_analyzer" / "ui_kit" / "resources" / "qss_icons"

REQUIRED_HIDDEN_IMPORTS = [
    "mf4_analyzer.io.asammdf_compat",
    "mf4_analyzer.ui_kit",
    "mf4_analyzer.ui_kit.icons",
    "mf4_analyzer.ui_kit.fonts",
    "mf4_analyzer.ui_kit.stylesheet",
    "mf4_analyzer.ui_kit.dialog_geometry",
    "mf4_analyzer.ui_kit.layout_diagnostics",
    "mf4_analyzer.ui_kit.message_dialog",
    "mf4_analyzer.ui_kit.widgets.searchable_combo",
    "mf4_analyzer.ui.layout_probe",
    "mf4_analyzer.ui.pg_canvases",
    "mf4_analyzer.signal.frf",
    "mf4_analyzer.batch_frf",
    "mf4_analyzer.ui.main_window.frf_coordinator",
    "mf4_analyzer.acquisition_capture",
    "mf4_analyzer.acquisition_capture.thresholds",
    "mf4_analyzer.acquisition_capture.health",
    "mf4_analyzer.acquisition_capture.ring_buffer",
    "mf4_analyzer.acquisition_capture.backends",
    "mf4_analyzer.acquisition_capture.controller",
    "mf4_analyzer.acquisition_capture.writer",
    "mf4_analyzer.acquisition_capture.session",
    "mf4_analyzer.acquisition_capture.search",
    "mf4_analyzer.acquisition_capture.a2l_events",
    "mf4_analyzer.acquisition_capture.config_store",
    "mf4_analyzer.acquisition_capture.preflight_estimates",
    "mf4_analyzer.acquisition_ui",
    "mf4_analyzer.acquisition_ui.main_window",
    "mf4_analyzer.acquisition_ui.state",
    "mf4_analyzer.acquisition_ui.review_modal",
    "mf4_analyzer.acquisition_ui.settings_dialog",
    "mf4_analyzer.acquisition_ui.history_tab",
    "mf4_analyzer.acquisition_ui.replay_tab",
]

WIDGET_MODULES = [
    "mf4_analyzer.acquisition_ui.widgets.health_strip",
    "mf4_analyzer.acquisition_ui.widgets.left_pane",
    "mf4_analyzer.acquisition_ui.widgets.live_cards",
    "mf4_analyzer.acquisition_ui.widgets.live_downsampler",
    "mf4_analyzer.acquisition_ui.widgets.right_panel",
]

PENDING_STAGE_MODULES = {
    "mf4_analyzer.acquisition_ui.settings_dialog",
    "mf4_analyzer.acquisition_ui.history_tab",
    "mf4_analyzer.acquisition_ui.replay_tab",
}


def test_pyinstaller_spec_lists_new_modules_and_style_data():
    if not SPEC_PATH.exists():
        pytest.skip(
            "PyInstaller spec is a build artifact; run "
            "tools/build_windows_folder.ps1 to regenerate before asserting."
        )
    text = SPEC_PATH.read_text(encoding="utf-8")

    for module_name in REQUIRED_HIDDEN_IMPORTS:
        assert module_name in text
    assert "style.qss" not in text
    assert "ui_kit" in text and "resources" in text
    assert "widgets.*" not in text
    assert (
        'collect_submodules("mf4_analyzer.acquisition_ui.widgets")' in text
        or "collect_submodules('mf4_analyzer.acquisition_ui.widgets')" in text
        or all(module_name in text for module_name in WIDGET_MODULES)
    )


def test_windows_build_script_lists_new_modules_and_widget_collection():
    text = WINDOWS_BUILD_SCRIPT.read_text(encoding="utf-8")

    for module_name in REQUIRED_HIDDEN_IMPORTS:
        assert module_name in text
    assert "mf4_analyzer\\ui_kit\\resources" in text
    assert "widgets.*" not in text
    assert "--collect-submodules" in text
    assert "mf4_analyzer.acquisition_ui.widgets" in text
    assert "pyqtgraph" in text
    # The upstream hook collects Qt templates; collecting every submodule also
    # pulls in examples and their test dependencies.
    assert '"--hidden-import", "pyqtgraph"' in text


@pytest.mark.parametrize("script_name", [
    "build_windows_folder.ps1",
    "build_windows_folder_lite.ps1",
    "build_windows_folder_lite_modular.ps1",
])
def test_windows_build_scripts_collect_and_validate_shared_qss_resources(script_name):
    assert len(list(QSS_ICON_FALLBACK_DIR.glob("*.png"))) == 14
    text = (REPO_ROOT / "tools" / script_name).read_text(encoding="utf-8")
    assert "style.qss" not in text
    assert '"--add-data", $AddDataQssIconFallbacks' in text
    assert '"_internal\\mf4_analyzer\\ui_kit\\resources\\qss"' in text
    assert '"mf4_analyzer\\ui_kit\\qss_source.py"' in text
    assert text.index('Verifying source QSS fragments') < text.index('"-m", "PyInstaller"')
    assert text.index('"-m", "PyInstaller"') < text.index('Verifying frozen QSS fragments')


def test_qss_resource_validation_uses_installed_paths_from_any_cwd(tmp_path):
    validator = REPO_ROOT / "mf4_analyzer" / "ui_kit" / "qss_source.py"
    manifest = runpy.run_path(str(validator))["QSS_MANIFEST"]
    root = tmp_path / "app/_internal/mf4_analyzer/ui_kit/resources"
    shutil.copytree(QSS_ICON_FALLBACK_DIR.parent, root)
    args = [sys.executable, str(validator), "--resource-dir", str(root / "qss")]
    subprocess.run(args, cwd=tmp_path, check=True, capture_output=True)
    assert (root / "qss_icons/icon_checkbox_checked.png").is_file()
    (root / "qss" / manifest[0]).unlink()
    result = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 1 and manifest[0] in result.stderr


@pytest.mark.parametrize("script_name", [
    "build_windows_folder.ps1", "build_windows_folder_lite.ps1",
    "build_windows_folder_lite_modular.ps1",
])
def test_asammdf_compatibility_module_and_review_list_are_bundled(script_name):
    text = (REPO_ROOT / "tools" / script_name).read_text(encoding="utf-8")
    assert '"mf4_analyzer.io.asammdf_compat"' in text
    assert "'mf4_analyzer\\io\\asammdf_reviewed.json');mf4_analyzer/io" in text
    assert '"--copy-metadata", "asammdf"' in text


def test_frf_guide_is_bundled_by_the_existing_help_data_contract():
    """The whole help tree is a frozen data root, including the FRF guide."""
    assert FRF_GUIDE.is_file()
    for script_name in ("build_windows_folder.ps1", "build_windows_folder_lite.ps1"):
        text = (REPO_ROOT / "tools" / script_name).read_text(encoding="utf-8")
        assert '"mf4_analyzer\\help"' in text
        assert '"--add-data", $AddDataHelp' in text


def test_ultraview_guide_is_bundled_by_the_existing_help_data_contract():
    assert ULTRAVIEW_GUIDE.is_file()
    for script_name in ("build_windows_folder.ps1", "build_windows_folder_lite.ps1"):
        text = (REPO_ROOT / "tools" / script_name).read_text(encoding="utf-8")
        assert '"mf4_analyzer\\help"' in text
        assert '"--add-data", $AddDataHelp' in text


def test_frf_modules_are_hidden_imports_in_both_windows_build_flavors():
    for script_name in ("build_windows_folder.ps1", "build_windows_folder_lite.ps1"):
        text = (REPO_ROOT / "tools" / script_name).read_text(encoding="utf-8")
        for module_name in (
            "mf4_analyzer.signal.frf",
            "mf4_analyzer.batch_frf",
            "mf4_analyzer.ui.main_window.frf_coordinator",
        ):
            assert module_name in text, f"{script_name} misses {module_name}"


def test_windows_run_wrapper_defaults_to_current_release_name():
    text = WINDOWS_RUN_WRAPPER.read_text(encoding="utf-8")

    assert f'set "APPNAME={APP_ARTIFACT_NAME}"' in text
    assert 'if not "%~1"=="" set "APPNAME=%~1"' in text


def test_packaging_hidden_import_modules_import_on_this_checkout():
    pending: list[str] = []
    imported: list[str] = []
    for module_name in REQUIRED_HIDDEN_IMPORTS + WIDGET_MODULES:
        if importlib.util.find_spec(module_name) is None:
            if module_name in PENDING_STAGE_MODULES:
                pending.append(module_name)
                continue
            raise AssertionError(f"packaging module is missing: {module_name}")
        importlib.import_module(module_name)
        imported.append(module_name)

    assert imported
    if pending:
        pytest.skip(
            "pending Stage 2-4 Cockpit modules are named in packaging but "
            f"not present in this checkout yet: {pending}"
        )


# Splash modules are reached by a static launcher import of
# ``startup_splash_child`` (which imports ``startup_feedback`` and
# ``ui.startup_splash``). Do not mechanically add them as hidden-imports.
STARTUP_SPLASH_MODULES = (
    "mf4_analyzer.startup_feedback",
    "mf4_analyzer.startup_splash_child",
    "mf4_analyzer.ui.startup_splash",
)
WINDOWS_BUILD_SCRIPTS = (
    "build_windows_folder.ps1",
    "build_windows_folder_lite.ps1",
    "build_windows_folder_lite_modular.ps1",
)


def test_startup_splash_modules_import_without_optional_extensions():
    """Modular packages omit media/MAT; splash must still import on this tree."""

    for module_name in STARTUP_SPLASH_MODULES:
        assert importlib.util.find_spec(module_name) is not None, module_name
        importlib.import_module(module_name)


def test_windows_builders_keep_startup_splash_in_analysis_closure():
    launcher = (REPO_ROOT / "MF4 Data Analyzer V1.py").read_text(encoding="utf-8")
    assert "startup_splash_child" in launcher
    assert "child_main" in launcher
    for script_name in WINDOWS_BUILD_SCRIPTS:
        text = (REPO_ROOT / "tools" / script_name).read_text(encoding="utf-8")
        assert "MF4 Data Analyzer V1.py" in text
        for module_name in STARTUP_SPLASH_MODULES:
            assert f'"--exclude-module", "{module_name}"' not in text, (
                f"{script_name} must not exclude {module_name}"
            )
        # Splash is reached via static analysis of the launcher child import;
        # builders must not exclude it and need not list mechanical hidden-imports.
        assert '"--exclude-module", "mf4_analyzer.startup_feedback"' not in text
        assert '"--exclude-module", "mf4_analyzer.startup_splash_child"' not in text
        assert '"--exclude-module", "mf4_analyzer.ui.startup_splash"' not in text
        # Keep the existing Qt/matplotlib exclusions; splash must not reintroduce them.
        assert "PyQt5.QtWebEngine" in text or "QtWebEngine" in text
        assert '"--exclude-module", "matplotlib"' in text
