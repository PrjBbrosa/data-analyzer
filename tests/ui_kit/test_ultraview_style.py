"""The UltraView visual contract is shared, isolated, and QSS-renderable."""
from mf4_analyzer.ui_kit.ultraview_style import (
    ULTRAVIEW_PALETTE,
    ULTRAVIEW_QSS_TOKENS,
    ULTRAVIEW_TITANIUM,
    titanium_color,
    ultraview_color,
)


def test_selected_blue_roles_are_exact_and_separate_from_warning():
    assert ultraview_color("selected") == "#2F58B8"
    assert ultraview_color("selected_wash") == "#E6ECF8"
    assert ultraview_color("selected_hover") == "#EDF0F0"
    assert ultraview_color("selected_line") == "#2F58B8"
    assert ULTRAVIEW_QSS_TOKENS["UV_SELECTED"] == "#2F58B8"
    assert ULTRAVIEW_QSS_TOKENS["UV_SELECTED_WASH"] == "#E6ECF8"
    assert ULTRAVIEW_QSS_TOKENS["UV_WARNING"] == "#96590F"
    assert ULTRAVIEW_QSS_TOKENS["UV_SELECTED"] != ULTRAVIEW_QSS_TOKENS["UV_WARNING"]
    assert titanium_color("brand") == "#2F58B8"
    assert titanium_color("time_wash") == "#E4EAF4"
    assert titanium_color("danger") == "#B4493F"
    assert titanium_color("canvas") == "#F3F4F3"
    assert ULTRAVIEW_PALETTE["surface_solid"] == "#FFFFFF"
    assert ULTRAVIEW_TITANIUM is ULTRAVIEW_PALETTE
    assert "CONTROL_ACCENT" not in ULTRAVIEW_QSS_TOKENS
    assert "UV_AMBER" not in ULTRAVIEW_QSS_TOKENS
    assert "UV_RAIL_ACTIVE_START" not in ULTRAVIEW_QSS_TOKENS


def test_card_shell_is_translucent_while_preview_content_keeps_its_own_material():
    """The frosted perimeter must expose the board without fading plot pixels."""
    assert ULTRAVIEW_PALETTE["surface_frost"] == "rgba(255, 255, 254, 118)"
    assert ULTRAVIEW_PALETTE["surface_frost_edge"] == "rgba(255, 255, 255, 166)"


def test_every_ultraview_qss_token_is_renderable_and_uses_a_named_role():
    assert set(ULTRAVIEW_QSS_TOKENS) >= {
        "UV_CANVAS",
        "UV_SURFACE_SOLID",
        "UV_BRAND",
        "UV_SELECTED",
        "UV_SELECTED_WASH",
        "UV_SELECTED_HOVER",
        "UV_SELECTED_LINE",
        "UV_WARNING",
        "UV_SURFACE_SOFT",
        "UV_DANGER",
        "UV_TIME",
        "UV_TIME_LINE",
        "UV_ORDER",
    }
    assert all(str(value).strip() for value in ULTRAVIEW_QSS_TOKENS.values())


def test_analysis_icons_and_selection_follow_the_board_palette():
    from mf4_analyzer.ui_kit.themes import graphite, ultraview

    for theme, accent, selected_ink, families in (
        (ultraview, "#2F58B8", "#2F58B8",
         ("#3C69AE", "#77609F", "#2C837B", "#A0574A", "#A66C27")),
        (graphite, "#7A9CC6", "#E8ECF1",
         ("#8FB3D9", "#B3A2D1", "#7FBDB4", "#D79C8C", "#D4B074")),
    ):
        frame = theme.ULTRAVIEW_FRAME_COLORS
        assert tuple(frame[f"ULTRAVIEW_FRAME_{role}"] for role in
                     ("TIME", "FFT", "FFT_TIME", "ORDER", "FRF")) == families
        assert frame["ULTRAVIEW_FRAME_SELECTED_INK"] == selected_ink
        assert frame["ULTRAVIEW_FRAME_SELECTED"] == accent
        for role in ("AUTHOR_SELECTION", "AUTHOR_LAYER_SELECTION", "GHOST_LEGAL",
                     "MINIMAP_VIEWPORT_EDGE", "CARD_SELECTED_EDGE"):
            assert theme.ULTRAVIEW_COLORS[f"ULTRAVIEW_{role}"] == accent
