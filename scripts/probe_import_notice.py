"""Cocoa probe for the import notice card and file-card badge.

Plan: docs/analyzer/plans/2026-12-12-import-feedback-notice-plan.md, 集成验收.
Offscreen draws, but it is not the product's platform, so this probe refuses
to run there (exit 2). It builds a real MainWindow under the production style
stack (Fusion + ``load_stylesheet`` + glass tooltips, like ``app.main``),
opens real sample files and judges the result automatically:

``moment``    the window right after each import (works on any tree, so the
              same command run on the pre-change tree gives the "before").
``card``      notice card inside the window, clear of the file rail, top
              aligned with the badge, summary at most three lines, both
              buttons inside the card.
``fold``      after 「收起」 the card is gone and the badge flashes.
``details``   the grouped details dialog fits the screen and lists groups.
``collapsed`` rail collapsed: card sits right of the strip, inside the window.
``narrow``    640 px wide window: card inside the window, above bottom chrome.

PNGs, sha256 and a JSON verdict go to ``--out``::

    TMPDIR=/tmp PYTHONPATH=<tree> .venv/bin/python scripts/probe_import_notice.py \
        --out .state/import-notice-probe/<label> [files...]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_SAMPLES = (
    "testdoc/mf4/2.W04_360_1s_rt_11201724.mf4",
    "testdoc/wwt/U-Can_EO3_000089.wwt",
    "testdoc/RWS/Axial_000031.zfd",
)


def _make_app():
    import qtawesome  # noqa: F401  production registers its font first
    from mf4_analyzer.qt_app_support import configure_high_dpi

    configure_high_dpi()
    from PyQt5.QtWidgets import QApplication

    from mf4_analyzer.ui_kit import load_stylesheet, setup_chinese_font
    from mf4_analyzer.ui_kit.glass_tooltip import install_glass_tooltips

    setup_chinese_font()
    app = QApplication(sys.argv[:1])
    if app.platformName() == "offscreen" or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
        print("probe_import_notice: refusing to run on the offscreen platform; "
              "a visual verdict needs the real platform (cocoa).", file=sys.stderr)
        sys.exit(2)
    from mf4_analyzer.ui.pg_canvas.fonts import apply_global_chart_font

    apply_global_chart_font(app)
    app.setStyle("Fusion")
    load_stylesheet(app)
    install_glass_tooltips(app)
    return app


def _pump(app, seconds=0.0, n=4):
    deadline = time.monotonic() + seconds
    while True:
        for _ in range(n):
            app.processEvents()
        if time.monotonic() >= deadline:
            return
        time.sleep(0.01)


def _save(image, path: Path) -> str:
    if image.isNull() or not image.save(str(path)):
        raise RuntimeError(f"could not render {path.name}: empty grab")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _rect(widget, host):
    from PyQt5.QtCore import QPoint, QRect

    return QRect(widget.mapTo(host, QPoint(0, 0)), widget.size())


def _box(rect):
    return [rect.x(), rect.y(), rect.width(), rect.height()]


def _load(app, window, path):
    window._load_one(str(path))
    deadline = time.monotonic() + 120
    while window._imports.busy and time.monotonic() < deadline:
        _pump(app, 0.05)
    _pump(app, 0.3)
    return not window._imports.busy


def _judge_card(window, card):
    reasons = []
    geo = card.geometry()
    if not window.rect().contains(geo):
        reasons.append(f"card {_box(geo)} leaves the window {_box(window.rect())}")
    nav = window.navigator
    if nav.isVisible() and nav.width() > 0 and geo.intersects(_rect(nav, window)):
        reasons.append("card covers the file rail")
    metrics = card._summary.fontMetrics()
    if card._summary.height() > metrics.lineSpacing() * 3 + 8:
        reasons.append(f"summary is {card._summary.height()} px high (> 3 lines)")
    for button in (card._btn_fold, card._btn_details):
        if not card.rect().contains(button.geometry()):
            reasons.append(f"{button.text()} is clipped by the card")
    return reasons


def run(app, out: Path, samples, *, tree_has_card: bool) -> dict:
    from mf4_analyzer.ui.main_window import MainWindow

    report = {"samples": [], "platform": app.platformName(),
              "dpr": app.primaryScreen().devicePixelRatio()}
    for sample in samples:
        path = Path(sample)
        entry = {"file": str(path), "checks": {}}
        report["samples"].append(entry)
        if not path.exists():
            entry["skipped"] = "sample missing (testdoc/ is local-only)"
            continue
        window = MainWindow()
        # The WinWert layout question is modal and would wait for a click;
        # answer "no" — the probe judges the import notice, not the Views.
        wwt_import = getattr(window, "_wwt_import", None)
        if wwt_import is not None and hasattr(wwt_import, "_ask_layout"):
            wwt_import._ask_layout = lambda *_args, **_kwargs: False
        window.setGeometry(app.primaryScreen().availableGeometry())
        window.show()
        _pump(app, 0.5)
        card = getattr(window, "_import_notice", None)
        if card is not None:
            card.set_reduced_motion(False)
            card.HOLD_MS = 60_000  # keep it up while we measure
        stem = path.stem.replace(" ", "_")[:40]
        if not _load(app, window, path):
            entry["error"] = "import did not finish in 120 s"
            window.close()
            continue
        entry["checks"]["moment"] = {
            "sha256": _save(window.grab().toImage(), out / f"{stem}_moment.png")}
        if not tree_has_card:
            window.close()
            window.deleteLater()
            _pump(app, 0.2)
            continue
        row = next(iter(window.navigator._rows.values()))
        badge = row.import_badge()
        entry["badge_state"] = badge.property("importState")
        entry["notice"] = None if card.notice() is None else {
            "title": card.notice().title, "summary": card.notice().summary,
            "groups": [g.heading for g in card.notice().groups]}
        if not card.isVisible():
            entry["checks"]["card"] = {"pass": entry["badge_state"] != "warn",
                                       "reasons": [] if entry["badge_state"] != "warn"
                                       else ["warn badge but no card"],
                                       "shown": False}
        else:
            reasons = _judge_card(window, card)
            badge_top = _rect(badge, window).top()
            if abs(card.y() - (badge_top - 6)) > 2 and card.y() not in (8,):
                reasons.append(f"card top {card.y()} not aligned with badge top {badge_top}")
            entry["checks"]["card"] = {
                "pass": not reasons, "reasons": reasons, "shown": True,
                "geometry": _box(card.geometry()), "badge": _box(_rect(badge, window)),
                "sha256": _save(window.grab().toImage(), out / f"{stem}_card.png"),
                "card_sha256": _save(card.grab().toImage(), out / f"{stem}_card_only.png"),
            }
            # Fold: flight then flash.
            card._btn_fold.click()
            flashed = False
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                _pump(app, 0.02)
                if badge.property("flash"):
                    flashed = True
                    _save(row.grab().toImage(), out / f"{stem}_fold_flash.png")
                    break
            reasons = []
            if card.isVisible():
                reasons.append("card still visible after 收起")
            if not flashed:
                reasons.append("badge never flashed after the fold")
            entry["checks"]["fold"] = {"pass": not reasons, "reasons": reasons}
            # Collapsed rail.
            from mf4_analyzer.ui.side_panels import Ev
            window._panel_ctrl_left._dispatch(Ev.CLICK)
            _pump(app, 0.4)
            card.show_notice(card.notice(), badge, on_details=row.show_import_details,
                             on_folded=row.flash_import_badge)
            _pump(app, 0.3)
            strip = window._strip_left
            reasons = _judge_card(window, card)
            if strip.isVisible() and card.x() <= _rect(strip, window).right():
                reasons.append("card overlaps the collapsed strip")
            entry["checks"]["collapsed"] = {
                "pass": not reasons, "reasons": reasons, "geometry": _box(card.geometry()),
                "sha256": _save(window.grab().toImage(), out / f"{stem}_collapsed.png")}
            window._panel_ctrl_left._dispatch(Ev.CLICK)
            _pump(app, 0.4)
            # Narrow window.
            window.showNormal()
            window.resize(640, 640)
            _pump(app, 0.5)
            card.show_notice(card.notice(), badge, on_details=row.show_import_details,
                             on_folded=row.flash_import_badge)
            _pump(app, 0.3)
            reasons = []
            if not window.rect().contains(card.geometry()):
                reasons.append(f"card {_box(card.geometry())} leaves window {_box(window.rect())}")
            bottom = window.rect().bottom() + 1 - window._toast_bottom_chrome_clearance()
            if card.geometry().bottom() + 1 > bottom:
                reasons.append("card overlaps the bottom chrome")
            entry["checks"]["narrow"] = {
                "pass": not reasons, "reasons": reasons, "geometry": _box(card.geometry()),
                "sha256": _save(window.grab().toImage(), out / f"{stem}_narrow.png")}
            card.dismiss()
            window.setGeometry(app.primaryScreen().availableGeometry())
            _pump(app, 0.4)
        # Details dialog.
        from mf4_analyzer.ui.widgets.import_diagnostics import ImportDiagnosticsDialog
        row.show_import_details()
        _pump(app, 0.4)
        dialog = row.findChild(ImportDiagnosticsDialog)
        reasons = []
        if dialog is None:
            reasons.append("details dialog did not open")
        else:
            screen = app.primaryScreen().availableGeometry()
            if not screen.contains(dialog.frameGeometry()):
                reasons.append("details dialog leaves the screen")
            if entry["badge_state"] != "none" and not dialog.group_headings():
                reasons.append("tinted badge but no groups in the details")
            entry["checks"]["details"] = {
                "pass": not reasons, "reasons": reasons, "groups": dialog.group_headings(),
                "sha256": _save(dialog.grab().toImage(), out / f"{stem}_details.png")}
            dialog.close()
        window.close()
        window.deleteLater()
        _pump(app, 0.3)
    checks = [c for s in report["samples"] for c in s["checks"].values() if "pass" in c]
    report["pass"] = bool(checks) and all(c["pass"] for c in checks)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", required=True)
    parser.add_argument("samples", nargs="*", default=list(DEFAULT_SAMPLES))
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    app = _make_app()
    try:
        import mf4_analyzer.ui.widgets.import_notice  # noqa: F401
        has_card = True
    except ImportError:
        has_card = False
    report = run(app, out, args.samples, tree_has_card=has_card)
    report["tree_has_card"] = has_card
    report["at"] = datetime.now().isoformat(timespec="seconds")
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps({"pass": report["pass"], "out": str(out)}, ensure_ascii=False))
    return 0 if report["pass"] or not has_card else 1


if __name__ == "__main__":
    sys.exit(main())
