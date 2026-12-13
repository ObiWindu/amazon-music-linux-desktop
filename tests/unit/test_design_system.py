"""Design system tokens must stay in sync with painted widget constants."""

from amazon_music_desktop.ui.design_system import (
    DARK,
    LIGHT,
    SPACING,
    build_qss,
    resolve_theme,
)
from amazon_music_desktop.ui.player_bar import ACCENT as BAR_ACCENT
from amazon_music_desktop.ui.queue_panel import ACCENT as PANEL_ACCENT


def test_dark_tokens_match_painted_constants():
    assert DARK.accent == BAR_ACCENT.name().lower()
    assert DARK.accent == PANEL_ACCENT.lower()


def test_build_qss_dark_and_light_differ():
    dark_qss = build_qss(DARK)
    light_qss = build_qss(LIGHT)
    assert DARK.accent in dark_qss
    assert LIGHT.accent in light_qss
    assert DARK.background in dark_qss
    assert LIGHT.background in light_qss
    assert dark_qss != light_qss
    # state selectors required by the spec (hover/focus/disabled)
    for selector in ("QPushButton:hover", "QPushButton:disabled", ":focus"):
        assert selector in dark_qss


def test_resolve_theme_explicit_values():
    assert resolve_theme("dark") is DARK
    assert resolve_theme("light") is LIGHT


def test_spacing_scale_is_the_spec_scale():
    assert SPACING == (4, 8, 12, 16, 24, 32, 48)


def test_dark_text_contrast_is_sane():
    # Relative luminance sanity: primary text must be much lighter than bg.
    def lum(hexcolor: str) -> float:
        r, g, b = (int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))
        def lin(c: float) -> float:
            return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)

    assert lum(DARK.text_primary) > lum(DARK.background) * 4
    assert lum(LIGHT.text_primary) < lum(LIGHT.background)
