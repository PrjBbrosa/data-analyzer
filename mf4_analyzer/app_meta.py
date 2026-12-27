"""Single source of truth for app identity, release URL, and asset paths."""
from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "TraceLab"
APP_VERSION = "v8.7.3"
WINDOW_TITLE = f"{APP_NAME} {APP_VERSION}"
APP_CREDIT = "GC02689"

# Feishu release/download page opened by the status-bar version button.
RELEASE_URL = "https://jcnubq178nzc.feishu.cn/wiki/LkfAwEotfiSO6GktmPvcYPRznhd"


def asset_path(*parts: str) -> Path:
    """Resolve a bundled asset path. PyInstaller exposes the bundle root via
    ``sys._MEIPASS``; in dev fall back to the repo root (parent of this
    package)."""
    base = getattr(sys, "_MEIPASS", None)
    root = Path(base) if base is not None else Path(__file__).resolve().parent.parent
    return root.joinpath("assets", *parts)


APP_ICON_SIZES = (16, 32, 48, 64, 128, 256, 512)
# File stem of each theme's icon set. The original icon is the EXE's own, so
# its shortcuts need no separate .ico.
_APP_ICON_STEMS = {"precision_light": "tracelab", "graphite": "tracelab_graphite"}


def app_icon_path(theme: str, size: int) -> Path:
    """PNG of the application icon for a theme; an unknown theme gets the original."""
    return asset_path("icons", f"{_APP_ICON_STEMS.get(theme, 'tracelab')}_{size}.png")


def app_shortcut_icon_path(theme: str) -> Path | None:
    """.ico a Windows shortcut uses for a theme; ``None`` means the EXE's own icon."""
    stem = _APP_ICON_STEMS.get(theme, "tracelab")
    return None if stem == "tracelab" else asset_path("icons", f"{stem}.ico")


def startup_panel_path(theme: str) -> Path:
    """Startup panel background for a theme. It sits with the icons, which every
    package already carries. The Windows launcher builds the same name."""
    return asset_path("icons", f"startup_panel_{theme}.png")
