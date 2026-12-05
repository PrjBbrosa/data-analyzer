"""Regression contracts for UI fixture teardown ownership.

The lifecycle assertion deliberately runs in a fresh child pytest process.
The second child item is entered only after pytest has completed teardown of
the first one, including every fixture finalizer and both pytest hook-wrapper
post-yield halves.  A test-body assertion would be too early to prove this
boundary.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest


_REPO_ROOT = Path(__file__).resolve().parents[2]
_THIS_FILE = Path(__file__).resolve()
_CHILD_ENV = "MF4_QT_FIXTURE_LIFECYCLE_CHILD"

# This is intentionally a strong reference.  pytest-qt stores only a weak
# reference for ``qtbot.addWidget``; keeping this reference lets the next item
# distinguish an undelivered DeferredDelete event from ordinary Python GC.
_CHILD_CHART_STACK = None

# Weak refs only. A strong module global would hide the item-list leak.
_PIN_OWNER_REFS = []
# Intentionally session-scoped. Releasing one item's records must not delete it.
_SESSION_ROUTER = None
_SESSION_PARENT = None


def _child_env() -> dict[str, str]:
    env = os.environ.copy()
    env[_CHILD_ENV] = "1"
    env["QT_QPA_PLATFORM"] = "offscreen"
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(_REPO_ROOT), env.get("PYTHONPATH")) if part
    )
    env["TMPDIR"] = "/tmp"
    env["MPLCONFIGDIR"] = "/tmp"
    return env


def _run_child() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            str(_THIS_FILE),
            "-k",
            "fixture_lifecycle_child",
        ],
        cwd=_REPO_ROOT,
        env=_child_env(),
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.skipif(
    os.environ.get(_CHILD_ENV) != "1",
    reason="executed only by the outer bounded child-process regression",
)
def test_fixture_lifecycle_child_creates_tracked_chart_stack(qapp, qtbot):
    """Exercise both pytest-qt ownership and ``_own_chartstacks`` tracking."""
    from PyQt5 import sip
    from mf4_analyzer.ui.chart_stack import ChartStack

    global _CHILD_CHART_STACK
    chart_stack = ChartStack()
    qtbot.addWidget(chart_stack)
    _CHILD_CHART_STACK = chart_stack
    assert not sip.isdeleted(chart_stack)


@pytest.mark.skipif(
    os.environ.get(_CHILD_ENV) != "1",
    reason="executed only by the outer bounded child-process regression",
)
def test_fixture_lifecycle_child_observes_prior_item_after_full_teardown(qapp):
    """This body starts only after the prior item's complete teardown."""
    from PyQt5 import sip

    assert _CHILD_CHART_STACK is not None
    assert sip.isdeleted(_CHILD_CHART_STACK), (
        "the prior item's ChartStack reached this item with DeferredDelete "
        "still pending; drain owned DeferredDelete events after pytest-qt has "
        "called deleteLater(), before the next item begins"
    )


@pytest.mark.skipif(
    os.environ.get(_CHILD_ENV) != "1",
    reason="executed only by the outer bounded child-process regression",
)
def test_fixture_lifecycle_child_records_pin_owner_weakrefs(qapp, qtbot, request):
    """Record owners that the item lists would otherwise keep alive."""
    import weakref

    from PyQt5 import sip
    from PyQt5.QtCore import QObject

    from mf4_analyzer.ui.chart_stack import ChartStack
    from mf4_analyzer.ui.chart_stack.pinning.key_router import PinKeyRouter

    global _SESSION_PARENT, _SESSION_ROUTER
    if _SESSION_ROUTER is None:
        _SESSION_PARENT = QObject()
        _SESSION_ROUTER = PinKeyRouter(_SESSION_PARENT, object())
    owned = request.node._pin_owned_routers
    if _SESSION_ROUTER in owned:
        owned.remove(_SESSION_ROUTER)
    assert not sip.isdeleted(_SESSION_ROUTER)

    stack = ChartStack()
    qtbot.addWidget(stack)
    controller = stack._pinned_cursors
    router = controller._router
    assert router in request.node._pin_owned_routers
    assert controller in request.node._pin_owned_controllers
    _PIN_OWNER_REFS[:] = [
        weakref.ref(stack),
        weakref.ref(controller),
        weakref.ref(router),
    ]
    assert all(ref() is not None for ref in _PIN_OWNER_REFS)
    assert router is not _SESSION_ROUTER


@pytest.mark.skipif(
    os.environ.get(_CHILD_ENV) != "1",
    reason="executed only by the outer bounded child-process regression",
)
def test_fixture_lifecycle_child_reclaims_pin_owners_after_full_teardown(qapp):
    """Previous item teardown must make pin owners collectable.

    ``QApplication`` and the explicitly retained session router stay. This
    body runs only after the previous item's fixture finalizers and teardown
    hook have both finished.
    """
    import gc

    from PyQt5 import sip
    from PyQt5.QtWidgets import QApplication

    gc.collect()
    assert _PIN_OWNER_REFS, "previous item did not record pin owners"
    alive = [ref() for ref in _PIN_OWNER_REFS if ref() is not None]
    assert alive == [], (
        "pin owners were still reachable after the previous item's full "
        "teardown; release the item's owner lists before the trailing collect"
    )
    assert QApplication.instance() is qapp
    assert _SESSION_ROUTER is not None and not sip.isdeleted(_SESSION_ROUTER)


def test_fixture_teardown_drains_owned_deferred_deletes_in_bounded_child():
    """ChartStack deletion and pin-owner collection share one child process."""
    result = _run_child()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "4 passed" in result.stdout, result.stdout


def test_static_source_ratchets_do_not_construct_qapplication(tmp_path):
    """AST ratchets under tests/ui must not pay session qapp / ChartStack."""
    plugin = tmp_path / "probe_plugin.py"
    out = tmp_path / "qapp-probe.txt"
    plugin.write_text(
        "import os\n"
        "from pathlib import Path\n"
        "\n"
        "observations = []\n"
        "def pytest_runtest_call(item):\n"
        "    from PyQt5.QtWidgets import QApplication\n"
        "    observations.append(QApplication.instance() is not None)\n"
        "def pytest_sessionfinish(session, exitstatus):\n"
        "    Path(os.environ['T3_QAPP_PROBE']).write_text(\n"
        "        'present' if any(observations) else 'none'\n"
        "    )\n",
        encoding="utf-8",
    )
    env = _child_env()
    env["T3_QAPP_PROBE"] = str(out)
    env["PYTHONPATH"] = os.pathsep.join(
        part for part in (str(tmp_path), env.get("PYTHONPATH")) if part
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "probe_plugin",
            "tests/ui/test_view_appearance_boundary.py",
            "tests/ui/test_main_window_state_ownership.py",
            "tests/ui/test_no_lambda_signal_connections.py",
            "tests/ui/test_import_boundaries.py",
        ],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert out.read_text(encoding="utf-8") == "none", result.stdout + result.stderr


def test_pin_filter_registry_matches_heap_scan_after_chart_stack_item(qapp):
    """Registry cross-check: a real ChartStack item must agree with gc.get_objects()."""
    from PyQt5.QtCore import QCoreApplication, QEvent

    from mf4_analyzer.ui.chart_stack import ChartStack
    from tests.ui import conftest as ui_conftest

    ui_conftest._ensure_pin_filter_registry()
    stack = ChartStack()
    try:
        heap_r, heap_c = ui_conftest._installed_from_heap()
        reg_r, reg_c = ui_conftest._installed_from_registry()
        assert {id(obj) for obj in heap_r} == {id(obj) for obj in reg_r}
        assert {id(obj) for obj in heap_c} == {id(obj) for obj in reg_c}
    finally:
        stack.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qapp.processEvents()


def test_failed_pin_filter_check_releases_records_and_still_fails(request, qapp):
    """A real installed filter still fails, and the item lists are cleared."""
    from PyQt5.QtCore import QObject

    from mf4_analyzer.ui.chart_stack.pinning.key_router import PinKeyRouter
    from tests.ui import conftest as ui_conftest

    ui_conftest._ensure_pin_filter_registry()
    parent = QObject()
    router = PinKeyRouter(parent, object())
    owned = request.node._pin_owned_routers
    if router in owned:
        owned.remove(router)
    router.install_application_filter()
    synthetic = type("Item", (), {})()
    synthetic.nodeid = "tests/ui/test_qt_fixture_lifecycle.py::synthetic_leak"
    synthetic._pin_owned_routers = [router]
    synthetic._pin_owned_controllers = []
    synthetic._pin_filter_baseline_routers = []
    try:
        with pytest.raises(pytest.fail.Exception, match="item-owned pin filters still installed"):
            ui_conftest._finish_item_pin_check(synthetic)
        assert synthetic._pin_owned_routers == []
        assert synthetic._pin_owned_controllers == []
        assert synthetic._pin_filter_baseline_routers == []
        assert router.application_filter_installed
        assert router in ui_conftest._ALL_PIN_ROUTERS
    finally:
        router.remove_application_filter()
        parent.deleteLater()
        qapp.processEvents()


def test_clean_pin_check_releases_records_so_owner_can_be_collected(request, qapp):
    """Passing check clears the item lists; nothing else retains the owner."""
    import gc
    import weakref

    from PyQt5.QtCore import QObject

    from mf4_analyzer.ui.chart_stack.pinning.key_router import PinKeyRouter
    from tests.ui import conftest as ui_conftest

    ui_conftest._ensure_pin_filter_registry()
    parent = QObject()
    router = PinKeyRouter(parent, object())
    owned = request.node._pin_owned_routers
    if router in owned:
        owned.remove(router)
    parent_ref = weakref.ref(parent)
    router_ref = weakref.ref(router)
    synthetic = type("Item", (), {})()
    synthetic.nodeid = "tests/ui/test_qt_fixture_lifecycle.py::synthetic_clean"
    synthetic._pin_owned_routers = [router]
    synthetic._pin_owned_controllers = []
    synthetic._pin_filter_baseline_routers = []
    ui_conftest._finish_item_pin_check(synthetic)
    assert synthetic._pin_owned_routers == []
    del parent, router, synthetic
    gc.collect()
    assert parent_ref() is None
    assert router_ref() is None
    assert qapp is not None


def test_pinned_cursor_filter_guard_surfaces_unexpected_import_failure(request):
    """F08: a broken controller import is infrastructure failure, not a pass."""
    import builtins

    from tests.ui import conftest as ui_conftest

    original_import = builtins.__import__

    def _fail_only_controller_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "mf4_analyzer.ui.chart_stack.pinned_cursor_controller":
            raise RuntimeError("synthetic controller import failure")
        return original_import(name, globals, locals, fromlist, level)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(builtins, "__import__", _fail_only_controller_import)
        with pytest.raises(RuntimeError, match="synthetic controller import failure"):
            ui_conftest._assert_pinned_cursor_filters_not_accumulated(request)


# ---------------------------------------------------------------------------
# MainWindow ownership guard.  A MainWindow is never reclaimed by GC, so one a
# test forgets to hand to ``qtbot`` would otherwise stay alive for the rest of
# the session and make every later app-wide style change repolish it.  See
# docs/analyzer/plans/2026-12-05-full-suite-mainwindow-leak-plan.md.
# ---------------------------------------------------------------------------

_MW_CHILD_ENV = "MF4_MAIN_WINDOW_LEAK_CHILD"
_MW_CHILD_REFS: dict[str, object] = {}


def _main_window_child_only():
    return pytest.mark.skipif(
        os.environ.get(_MW_CHILD_ENV) != "1",
        reason="executed only by the outer bounded child-process regression",
    )


def _live_main_windows():
    from PyQt5 import sip
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui.main_window import MainWindow

    return [
        widget
        for widget in QApplication.allWidgets()
        if isinstance(widget, MainWindow) and not sip.isdeleted(widget)
    ]


def _assert_child_ref_gone(key):
    import gc

    from PyQt5 import sip

    gc.collect()
    ref = _MW_CHILD_REFS[key]
    window = ref()
    assert window is None or sip.isdeleted(window), (
        f"the {key} MainWindow reached the next item; the ownership guard must "
        "delete an item's leftover windows before the next item starts"
    )
    assert _live_main_windows() == []


@pytest.fixture(scope="module")
def _module_owned_main_window(qapp):
    """A long-lived owner built outside any item: not an item leak."""
    from PyQt5 import sip

    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    yield window
    if not sip.isdeleted(window):
        window.close()
        sip.delete(window)


@_main_window_child_only()
def test_main_window_leak_child_a_unregistered_window_is_reported(qapp):
    import weakref

    from mf4_analyzer.ui.main_window import MainWindow

    _MW_CHILD_REFS["unregistered"] = weakref.ref(MainWindow())


@_main_window_child_only()
def test_main_window_leak_child_b_unregistered_window_was_reaped(qapp):
    _assert_child_ref_gone("unregistered")


@_main_window_child_only()
def test_main_window_leak_child_c_registered_window_passes(qapp, qtbot):
    import weakref

    from mf4_analyzer.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    _MW_CHILD_REFS["registered"] = weakref.ref(window)


@_main_window_child_only()
def test_main_window_leak_child_d_registered_window_was_deleted(qapp):
    _assert_child_ref_gone("registered")


@_main_window_child_only()
def test_main_window_leak_child_e_one_of_two_registered_is_reported(qapp, qtbot):
    import weakref

    from mf4_analyzer.ui.main_window import MainWindow

    saved = MainWindow()
    qtbot.addWidget(saved)
    restored = MainWindow()
    _MW_CHILD_REFS["pair"] = weakref.ref(restored)


@_main_window_child_only()
def test_main_window_leak_child_f_pair_leftover_was_reaped(qapp):
    _assert_child_ref_gone("pair")


@_main_window_child_only()
def test_main_window_leak_child_g_body_failure_still_reaps(qapp):
    import weakref

    from mf4_analyzer.ui.main_window import MainWindow

    _MW_CHILD_REFS["failed"] = weakref.ref(MainWindow())
    raise AssertionError("synthetic body failure")


@_main_window_child_only()
def test_main_window_leak_child_h_failed_item_window_was_reaped(qapp):
    _assert_child_ref_gone("failed")


@_main_window_child_only()
def test_main_window_leak_child_i_module_window_is_not_an_item_leak(
    _module_owned_main_window,
):
    from PyQt5 import sip

    assert not sip.isdeleted(_module_owned_main_window)


def test_main_window_leak_guard_reaps_and_reports_in_bounded_child():
    """Leftover windows fail their own item and never reach the next one."""
    env = _child_env()
    env[_MW_CHILD_ENV] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-rA",
            "-p",
            "no:cacheprovider",
            str(_THIS_FILE),
            "-k",
            "main_window_leak_child",
        ],
        cwd=_REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    out = result.stdout + result.stderr
    node = "tests/ui/test_qt_fixture_lifecycle.py::test_main_window_leak_child_"
    errors = {
        line.split(" - ", 1)[0].removeprefix("ERROR ").strip()
        for line in result.stdout.splitlines()
        if line.startswith("ERROR ")
    }
    failed = {
        line.split(" - ", 1)[0].removeprefix("FAILED ").strip()
        for line in result.stdout.splitlines()
        if line.startswith("FAILED ")
    }
    assert errors == {
        node + "a_unregistered_window_is_reported",
        node + "e_one_of_two_registered_is_reported",
        node + "g_body_failure_still_reaps",
    }, out
    assert failed == {node + "g_body_failure_still_reaps"}, out
    assert out.count("left 1 MainWindow(s) it created alive") == 3, out
    assert "synthetic body failure" in out, out
    # Observer items b/d/f/h/i passed: nothing leaked across an item boundary,
    # the registered window was deleted and the module-scoped owner survived.
    # a/c/e also pass their call phase; only g's body failure is a failure.
    assert "1 failed, 8 passed" in result.stdout, out
    assert "3 errors" in result.stdout, out


def test_main_window_registry_is_installed_for_ui_items(request):
    """Ratchet: the guard stays wired into every non-static UI item."""
    from mf4_analyzer.ui.main_window import MainWindow

    init = MainWindow.__init__
    assert init.__code__.co_name == "_tracking_main_window_init"
    assert hasattr(init, "__wrapped__")
    assert request.node._owned_main_windows == []
