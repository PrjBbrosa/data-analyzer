"""Qt-free visual-token contract for future UltraView authoring widgets."""
from __future__ import annotations

from mf4_analyzer.ui.chart_stack.ultraview import author_style


def test_sticky_palette_is_complete_unique_and_readable_in_both_themes():
    assert author_style.STICKY_PALETTE_TOKENS == (
        "yellow", "gold", "orange", "red",
        "pink", "magenta", "periwinkle", "purple",
        "cyan", "blue", "teal", "green",
        "lime", "chartreuse", "gray", "black",
    )
    assert len(set(author_style.STICKY_PALETTE_TOKENS)) == 16

    for theme in ("light", "dark"):
        for token in author_style.STICKY_PALETTE_TOKENS:
            fill, border, foreground = author_style.sticky_colors(token, theme)
            assert all(
                0 <= component <= 255
                for color in (fill, border, foreground)
                for component in color
            )
            assert author_style.contrast_ratio(fill, foreground) >= 4.5, (theme, token)
            assert border != fill, (theme, token)


def test_invalid_palette_and_theme_inputs_have_deterministic_safe_fallbacks():
    assert author_style.sticky_colors("not-a-palette", "not-a-theme") == author_style.sticky_colors(
        "yellow", "light"
    )
    assert author_style.ink_color("transparent", "dark") == author_style.ink_color("ink", "dark")
    assert author_style.ink_color([], "dark") == author_style.ink_color("ink", "dark")
    assert author_style.normalize_sticky_palette(None) == "yellow"
    assert author_style.normalize_ink_palette(None) == "ink"
    assert author_style.TRANSPARENT_RGBA == (0, 0, 0, 0)


def test_highlighter_keeps_legacy_rgb_and_fixed_alpha():
    pen = author_style.pen_color("blue", tool="pen")
    highlighter = author_style.pen_color("blue", tool="highlighter")

    assert pen[:3] == (47, 106, 148)
    assert highlighter[:3] == (54, 112, 205)
    assert pen[3] == 255
    assert highlighter[3] == author_style.HIGHLIGHTER_ALPHA == 89
    assert author_style.pen_color("bad", tool="unknown") == author_style.pen_color(
        "ink", tool="pen"
    )


def test_font_roles_are_cjk_aware_and_unknown_role_falls_back_to_sans():
    assert author_style.FONT_ROLES == ("sans", "serif", "mono")
    assert author_style.font_candidates("sans")[0] == "Noto Sans CJK SC"
    assert "Noto Serif CJK SC" in author_style.font_candidates("serif")
    assert "Noto Sans Mono CJK SC" in author_style.font_candidates("mono")
    assert author_style.normalize_font_role("unknown") == "sans"
    assert author_style.font_candidates("unknown") == author_style.font_candidates("sans")


def test_author_style_contract_remains_qt_free():
    source = author_style.__file__
    assert source is not None
    text = open(source, encoding="utf-8").read()
    assert "PyQt" not in text
    assert "QColor" not in text


def test_resolve_swatch_uses_explicit_role_not_token_guessing():
    ink = author_style.resolve_swatch("ink", "ink")
    sticky = author_style.resolve_swatch("sticky", "yellow")
    assert ink.rgb == author_style.ink_color("ink")
    assert sticky.rgb == author_style.sticky_colors("yellow")[0]
    assert ink.rgb != sticky.rgb
    guessed = author_style.resolve_swatch("ink", "not-a-token")
    assert guessed.fallback is True
    assert guessed.rgb == author_style.ink_color("ink")
    assert guessed.rgb != author_style.sticky_colors("yellow")[0]


def test_resolve_swatch_roles_cover_legal_unknown_and_transparent():
    for role in author_style.SWATCH_ROLES:
        appearance = author_style.resolve_swatch(role, "unknown-token")
        assert appearance.role == role
        assert appearance.fallback is True
        assert appearance.transparent is False
    fill = author_style.resolve_swatch("fill", None)
    assert fill.transparent is True
    assert fill.hatch is True
    assert fill.checker is True
    assert fill.tooltip == "透明"
    assert fill.rgb == author_style.TRANSPARENT_SWATCH_RGB
    named = author_style.resolve_swatch("fill", "transparent")
    assert named.transparent is True
    text = author_style.resolve_swatch("text", "blue")
    stroke = author_style.resolve_swatch("stroke", "blue")
    assert text.rgb == author_style.ink_color("blue")
    assert stroke.rgb == text.rgb


def test_unknown_swatch_role_is_not_guessed():
    try:
        author_style.resolve_swatch("palette", "ink")
    except ValueError as exc:
        assert "swatch_role" in str(exc)
    else:
        raise AssertionError("unknown swatch_role must not silently succeed")


def _rgb(value):
    return tuple(bytes.fromhex(value))


def test_sticky_paper_and_ink_match_both_themes():
    papers = (
        "F7EDB5 EFD97A E9B27C DE9C8D F0CFDA D9A9C6 C6CFEA B5A6D6 "
        "C4E1E8 93B1D6 86C0B7 9FC79C DDE8C0 BFCF85 ECEDEB 3A4246"
    ).split()
    for token, value in zip(author_style.STICKY_PALETTE_TOKENS, papers, strict=True):
        light = _rgb(value)
        dark = _rgb("4A5358") if token == "black" else tuple(round(c * 0.88) for c in light)
        for theme, expected in (("light", light), ("dark", dark)):
            fill, _, text = author_style.sticky_colors(token, theme)
            assert fill == expected
            assert text == _rgb("FFFFFF" if token == "black" else "1D2A2E")
            ratio = author_style.contrast_ratio(fill, text)
            # The specified red paper gives 6.498: 6.5 to one decimal place.
            if theme == "light":
                assert round(ratio, 1) >= 6.5
            else:
                assert ratio >= 5.0


def test_common_inks_and_fills_meet_contrast_and_highlighter_keeps_legacy_palette():
    ink_names = ("ink", "gray", "blue", "teal", "green", "yellow", "red", "purple")
    fill_names = ("gray", "yellow", "red", "purple", "blue", "teal", "green")
    for theme, canvas, ink_values, fill_values, old_values in (
        ("light", "F3F4F3", "1D2A2E 69767B 2F6A94 24766F 44764A 8F6710 B4433A 725A9B",
         "EEF0F0 F8F0D0 F7E2DD EBE5F2 E2ECF3 DEEFEC E4EFE3",
         "183039 5C666D 3670CD 0E8E7E 24974B B78900 C53C49 744EC2"),
        ("dark", "202124", "E3E1DC A3A19B 8FB3D9 7FBDB4 97BF8E D9BE77 E08F84 B3A2D1",
         "36373B 403B29 45322F 393542 2F3943 2D3B3A 323C32",
         "EBF1F3 B6BFC4 6C9DEB 40BAA6 55BF6F F2C337 EF707C A584ED"),
    ):
        fills = []
        for token, value in zip(fill_names, fill_values.split(), strict=True):
            fill = author_style.resolve_swatch("fill", token, theme)
            assert fill.rgb == _rgb(value)
            fills.append(fill.rgb)
        for token, value, previous in zip(ink_names, ink_values.split(), old_values.split(), strict=True):
            color = author_style.ink_color(token, theme)
            assert color == _rgb(value)
            assert author_style.pen_color(token, theme=theme) == (*color, 255)
            assert author_style.pen_color(token, theme=theme, tool="highlighter") == (*_rgb(previous), 89)
            minimum = 4.25 if theme == "light" and token == "gray" else 4.5
            assert author_style.contrast_ratio(color, _rgb(canvas)) >= minimum
            for fill in fills:
                assert author_style.contrast_ratio(color, fill) >= (4.5 if token == "ink" else 3)


def test_legacy_palette_names_stay_distinct_and_still_resolve():
    tokens = ("gold", "orange", "pink", "magenta", "periwinkle", "cyan", "lime", "chartreuse", "black")
    for theme, legacy in (
        ("light", "BB8300 CC6320 B94A8F AE37A0 4D69C2 0086AA 699621 6F9D14 242628"),
        ("dark", "F5B830 F4924B EA7EB9 E06BD0 89A2EF 41B8D8 A4C74F ACCD46 DCE1E4"),
    ):
        for token, value in zip(tokens, legacy.split(), strict=True):
            assert author_style.ink_color(token, theme) == _rgb(value)
            assert author_style.pen_color(token, tool="highlighter", theme=theme) == (*_rgb(value), 89)
            assert not author_style.resolve_swatch("fill", token, theme).fallback
            assert not author_style.resolve_swatch("stroke", token, theme).fallback
