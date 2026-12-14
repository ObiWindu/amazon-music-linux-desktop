"""Central design system: color tokens, spacing, type scale, theme manager.

All widgets should take colors/spacing from here rather than hardcoding
hex values inline. The player bar paints its own vectors (it needs exact
geometry) and keeps matching constants, asserted against these tokens in
tests. ``build_qss`` generates the application stylesheet for a theme so
dark/light stay in sync; legacy bundled ``app.qss`` files remain as the
base layer for widget-specific rules that predate the tokens.
"""

from __future__ import annotations

from dataclasses import dataclass

# Spacing scale (px) — use these instead of ad-hoc margins.
SPACING = (4, 8, 12, 16, 24, 32, 48)


@dataclass(frozen=True)
class ThemeTokens:
    name: str
    background: str
    surface: str
    surface_raised: str
    border: str
    text_primary: str
    text_secondary: str
    text_muted: str
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_text: str
    error: str
    success: str
    warning: str


DARK = ThemeTokens(
    name="dark",
    background="#1c1830",
    surface="#211d33",
    surface_raised="#251f3d",
    border="#3d365e",
    text_primary="#e8e4ff",
    text_secondary="#b8aee6",
    text_muted="#8d84b8",
    accent="#7c6af7",
    accent_hover="#8d7bf8",
    accent_pressed="#6a58e0",
    accent_text="#ffffff",
    error="#f87171",
    success="#4ade80",
    warning="#fbbf24",
)

LIGHT = ThemeTokens(
    name="light",
    background="#f4f2fa",
    surface="#ffffff",
    surface_raised="#ece8f8",
    border="#cfc6ea",
    text_primary="#241d47",
    text_secondary="#554a80",
    text_muted="#7a6fa3",
    accent="#6a58e0",
    accent_hover="#7c6af7",
    accent_pressed="#5948c8",
    accent_text="#ffffff",
    error="#dc2626",
    success="#15803d",
    warning="#b45309",
)

THEMES = {"dark": DARK, "light": LIGHT}

# Typography scale (px sizes used by widgets via font-size in QSS).
TYPE_SCALE = {
    "heading": 20,
    "section": 16,
    "body": 13,
    "small": 12,
    "caption": 11,
}

RADIUS = {"small": 6, "medium": 8, "large": 12}


def resolve_theme(setting: str) -> ThemeTokens:
    """Resolve a config theme value ('dark'|'light'|'system') to tokens."""
    if setting == "light":
        return LIGHT
    if setting == "dark":
        return DARK
    try:
        from PySide6.QtGui import QGuiApplication

        hints = QGuiApplication.styleHints()
        if hints is not None and str(hints.colorScheme()).endswith("Light"):
            return LIGHT
    except Exception:
        pass
    return DARK


def build_qss(tokens: ThemeTokens) -> str:
    """Generate the base application stylesheet from tokens.

    The player bar and queue panel intentionally stay on the dark
    surface in both themes: their vector icons are painted in light
    theme colors by ``ui/player_bar.py``, and a light bar would make
    them invisible.
    """
    t = tokens
    dark_surface = "#211d33"
    dark_text = "#e8e4ff"
    dark_secondary = "#b8aee6"
    return f"""
QMainWindow {{ background: {t.background}; }}
QDialog {{ background: {t.background}; color: {t.text_primary}; }}
QLabel {{ color: {t.text_primary}; }}
QFrame#playerBar {{ background: {dark_surface}; border-top: 1px solid {t.border}; }}
QFrame#queuePanel {{ background: {dark_surface}; border-left: 1px solid {t.border}; }}
QLabel#trackTitle {{ color: {dark_text}; font-size: {TYPE_SCALE['body']}px; font-weight: bold; }}
QLabel#seekTick {{ color: {dark_secondary}; font-size: 10px; }}
QLabel#queueHeader {{ color: #c4b5fd; font-size: {TYPE_SCALE['section']}px; font-weight: bold; }}
QLabel#queueNote {{ color: {dark_secondary}; font-size: {TYPE_SCALE['caption']}px; }}
QPushButton {{
    background: {t.accent}; color: {t.accent_text}; border: none;
    border-radius: {RADIUS['small']}px; padding: 6px 14px;
}}
QPushButton:hover {{ background: {t.accent_hover}; }}
QPushButton:pressed {{ background: {t.accent_pressed}; }}
QPushButton:disabled {{ background: {t.surface_raised}; color: {t.text_muted}; }}
QLineEdit, QComboBox, QSpinBox, QTextEdit {{
    background: {t.surface_raised}; color: {t.text_primary};
    border: 1px solid {t.border}; border-radius: {RADIUS['small']}px; padding: 4px;
}}
QListWidget {{ background: {t.surface_raised}; color: {t.text_primary}; border: none; outline: none; }}
QListWidget::item:selected {{ background: {t.accent}; color: {t.accent_text}; }}
QPushButton:focus, QListWidget:focus, QLineEdit:focus, QComboBox:focus {{
    outline: 1px solid {t.accent};
}}
/* Sidebar navigation (objectName navButton, set in main_window): flat
   rows with an accent bar for the active item instead of a filled pill. */
QPushButton#navButton {{
    background: transparent; color: {dark_text}; border: none;
    border-left: 3px solid transparent; text-align: left;
    padding: 8px 12px; font-size: {TYPE_SCALE['body']}px;
}}
QPushButton#navButton:hover {{ background: #2e2847; }}
QPushButton#navButton:checked {{
    background: #2e2847; color: #ffffff; font-weight: bold;
    border-left: 3px solid {t.accent};
}}
/* Header ghost buttons and the search-field button. */
QPushButton#sidebarToggleButton, QPushButton#headerSettingsButton,
QPushButton#headerQueueButton {{
    background: transparent; color: {dark_text}; border: none;
    padding: 6px 10px;
}}
QPushButton#sidebarToggleButton:hover, QPushButton#headerSettingsButton:hover,
QPushButton#headerQueueButton:hover {{ background: #2e2847; }}
QPushButton#headerQueueButton:checked {{ background: {t.accent}; color: #ffffff; }}
QPushButton#headerSearchButton {{
    background: #251f3d; color: {dark_secondary};
    border: 1px solid {t.border}; border-radius: 8px;
    text-align: left; padding: 7px 12px;
}}
QPushButton#headerSearchButton:hover {{ border-color: {t.accent}; color: {dark_text}; }}
QListWidget#queueList::item {{ padding: 6px 8px; }}
QListWidget#settingsCategories::item {{ padding: 8px 10px; }}
/* Thin modern scrollbars. */
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #3d365e; min-height: 24px; border-radius: 4px; }}
QScrollBar::handle:vertical:hover {{ background: {t.accent}; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #3d365e; min-width: 24px; border-radius: 4px; }}
QScrollBar::handle:horizontal:hover {{ background: {t.accent}; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: none; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
"""


class ThemeManager:
    """Applies token-based themes to the running QApplication."""

    def __init__(self, app=None) -> None:
        self._app = app
        self.tokens: ThemeTokens = DARK

    def apply(self, setting: str) -> ThemeTokens:
        from PySide6.QtGui import QColor, QPalette
        from PySide6.QtWidgets import QApplication

        app = self._app or QApplication.instance()
        self.tokens = resolve_theme(setting)
        t = self.tokens
        if isinstance(app, QApplication):
            palette = QPalette()
            roles = {
                QPalette.ColorRole.Window: t.background,
                QPalette.ColorRole.WindowText: t.text_primary,
                QPalette.ColorRole.Base: t.surface_raised,
                QPalette.ColorRole.AlternateBase: t.surface,
                QPalette.ColorRole.Text: t.text_primary,
                QPalette.ColorRole.Button: t.surface_raised,
                QPalette.ColorRole.ButtonText: t.text_primary,
            }
            for role, color in roles.items():
                palette.setColor(role, QColor(color))
            app.setPalette(palette)
            app.setStyleSheet(build_qss(t))
        return self.tokens
