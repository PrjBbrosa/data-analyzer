# tests/ui/test_toolbar_branding.py
from PyQt5.QtCore import Qt


def test_no_cockpit_button(qapp):
    from mf4_analyzer.ui.toolbar import Toolbar
    tb = Toolbar()
    # The visible Cockpit button was removed; the entry now lives on the logo.
    assert not hasattr(tb, "btn_acquisition_cockpit")


def test_logo_triple_click_opens_cockpit(qtbot):
    from mf4_analyzer.ui.toolbar import Toolbar
    tb = Toolbar()
    qtbot.addWidget(tb)
    fired = []
    tb.acquisition_cockpit_requested.connect(lambda: fired.append(True))

    qtbot.mouseClick(tb._logo_label, Qt.LeftButton)
    qtbot.mouseClick(tb._logo_label, Qt.LeftButton)
    assert fired == []                       # two clicks must not trigger
    qtbot.mouseClick(tb._logo_label, Qt.LeftButton)
    assert fired == [True]                    # the third consecutive click does


def test_toolbar_shows_logo(qapp):
    from mf4_analyzer.ui.toolbar import Toolbar
    tb = Toolbar()
    assert tb._logo_label.parentWidget() is tb._right_widget
    pm = tb._logo_label.pixmap()
    assert pm is not None and not pm.isNull()
    assert tb._logo_label.toolTip() == "博世华域转向系统有限公司\n仅限公司内使用"


def test_graphite_logo_preserves_lockup_with_readable_type():
    import numpy as np
    from PyQt5.QtGui import QImage

    from mf4_analyzer.app_meta import asset_path

    def pixels(filename):
        image = QImage(str(asset_path("branding", filename))).convertToFormat(QImage.Format_RGBA8888)
        assert not image.isNull()
        return np.frombuffer(image.constBits().asstring(image.sizeInBytes()), dtype=np.uint8).reshape(
            image.height(), image.width(), 4)

    light = pixels("bosch_hasco_logo.png")
    dark = pixels("bosch_hasco_logo_graphite.png")
    assert light.shape == dark.shape == (171, 1860, 4)
    glyphs = (light[:, :1110, 3] == 255) & (light[:, :1110, :3].max(axis=2) < 30)
    assert np.count_nonzero(glyphs) > 30_000
    assert tuple(np.median(dark[:, :1110][glyphs], axis=0)) == (227, 225, 220, 255)
    for region in (dark[:, 1175:1380], dark[:, 1380:]):
        alpha = region[..., 3]
        assert np.count_nonzero(alpha == 255) > 5_000
        assert np.count_nonzero((alpha > 0) & (alpha < 255)) > 100

    # Red letter edges should fade through alpha without a white matte.
    wordmark = dark[:, 1380:]
    visible_rgb = wordmark[..., :3][wordmark[..., 3] >= 64].astype(int)
    assert np.all(visible_rgb[:, 0] - visible_rgb[:, 1:].max(axis=1) > 100)
