"""Embedded settings page, organized by category.

Categories: Appearance, Playback, Browser, Desktop Integration,
Diagnostics, About. Advanced/diagnostic controls live in the Diagnostics
category so ordinary users are not overwhelmed. All widget attribute
names are preserved from the previous flat form (main window wiring and
``apply_to``depend on them).
"""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..services.configuration import REGION_LABELS, AppConfig


def _page(title: str) -> tuple[QWidget, QFormLayout]:
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(20, 16, 20, 16)
    layout.setSpacing(14)
    heading = QLabel(title)
    heading.setObjectName("settingsPageTitle")
    heading.setStyleSheet("font-size: 16px; font-weight: bold;")
    layout.addWidget(heading)
    form = QFormLayout()
    form.setSpacing(10)
    layout.addLayout(form)
    layout.addStretch()
    return widget, form


class SettingsPage(QWidget):
    CATEGORIES = ("Appearance", "Playback", "Browser", "Desktop Integration", "Diagnostics", "About")

    def __init__(self, config: AppConfig, parent=None):
        super().__init__(parent)
        self.config = config
        root = QHBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(16)

        self.category_list = QListWidget()
        self.category_list.setObjectName("settingsCategories")
        self.category_list.setFixedWidth(180)
        self.category_list.setAccessibleName("Settings categories")
        for name in self.CATEGORIES:
            item = QListWidgetItem(name)
            item.setSizeHint(QSize(0, 36))
            self.category_list.addItem(item)
        self.category_list.setSpacing(2)
        self.category_list.setCurrentRow(0)
        root.addWidget(self.category_list)

        self.stack = QStackedWidget()
        right_box = QVBoxLayout()
        right_box.setSpacing(12)
        right_box.addWidget(self.stack, 1)
        root.addLayout(right_box, 1)
        self.category_list.currentRowChanged.connect(self.stack.setCurrentIndex)

        # --- Appearance ---------------------------------------------------
        appearance, appearance_form = _page("Appearance")
        self.theme_combo = QComboBox()
        self.theme_combo.addItems(["system", "light", "dark"])
        self.theme_combo.setCurrentText(config.theme)
        self.theme_combo.setAccessibleName("Theme")
        appearance_form.addRow("Theme", self.theme_combo)
        hint = QLabel("Dark is the default. System follows your desktop colour scheme.")
        hint.setWordWrap(True)
        appearance_form.addRow("", hint)
        self.stack.addWidget(appearance)

        # --- Playback -----------------------------------------------------
        playback, playback_form = _page("Playback")
        self.width_spin = QSpinBox(); self.width_spin.setRange(640, 4096); self.width_spin.setValue(config.window_width)
        self.height_spin = QSpinBox(); self.height_spin.setRange(480, 4096); self.height_spin.setValue(config.window_height)
        playback_form.addRow("Window width", self.width_spin)
        playback_form.addRow("Window height", self.height_spin)
        self.queue_check = QCheckBox("Show queue panel on startup")
        self.queue_check.setChecked(getattr(config, "queue_visible", True))
        playback_form.addRow("", self.queue_check)
        playback_hint = QLabel(
            "The Amazon page player owns playback order. The queue panel "
            "mirrors it and stages previews; it cannot insert tracks into "
            "Amazon's own queue."
        )
        playback_hint.setWordWrap(True)
        playback_form.addRow("", playback_hint)
        self.stack.addWidget(playback)

        # --- Browser --------------------------------------------------------
        browser, browser_form = _page("Browser")
        self.region_combo = QComboBox()
        for code, label in REGION_LABELS.items():
            self.region_combo.addItem(label, code)
        idx = self.region_combo.findData(config.region)
        if idx >= 0:
            self.region_combo.setCurrentIndex(idx)
        browser_form.addRow("Region", self.region_combo)
        self.homepage_edit = QLineEdit(config.homepage_url)
        browser_form.addRow("Homepage URL", self.homepage_edit)
        self.download_dir_edit = QLineEdit(config.download_dir or "")
        self.download_dir_edit.setPlaceholderText("Default (XDG Downloads)")
        browser_form.addRow("Download folder", self.download_dir_edit)
        browser_hint = QLabel(
            "Sign-in is handled by Amazon in the persistent profile. "
            "Use File → Clear site data to sign out explicitly."
        )
        browser_hint.setWordWrap(True)
        browser_form.addRow("", browser_hint)
        self.stack.addWidget(browser)

        # --- Desktop Integration -------------------------------------------
        desktop, desktop_form = _page("Desktop Integration")
        self.tray_check = QCheckBox("Enable system tray"); self.tray_check.setChecked(config.tray_enabled)
        self.min_tray_check = QCheckBox("Minimize to tray"); self.min_tray_check.setChecked(config.minimize_to_tray)
        self.media_keys_check = QCheckBox("Enable media keys"); self.media_keys_check.setChecked(config.media_keys_enabled)
        desktop_form.addRow("", self.tray_check)
        desktop_form.addRow("", self.min_tray_check)
        desktop_form.addRow("", self.media_keys_check)
        mpris_hint = QLabel("MPRIS/media keys reflect confirmed playback only — never an unconfirmed 0:00 claim.")
        mpris_hint.setWordWrap(True)
        desktop_form.addRow("", mpris_hint)
        self.stack.addWidget(desktop)

        # --- Diagnostics (advanced) -----------------------------------------
        diagnostics, diagnostics_form = _page("Diagnostics")
        self.dev_diag_check = QCheckBox("Developer diagnostics"); self.dev_diag_check.setChecked(config.developer_diagnostics)
        self.verbosity_combo = QComboBox(); self.verbosity_combo.addItems(["info", "debug"]); self.verbosity_combo.setCurrentText(config.diagnostics_verbosity)
        diagnostics_form.addRow("", self.dev_diag_check)
        diagnostics_form.addRow("Log verbosity", self.verbosity_combo)
        playback_row = QHBoxLayout()
        self.playback_run_btn = QPushButton("Run diagnostics")
        self.playback_run_btn.setToolTip("Collect playback and DRM diagnostics")
        self.playback_copy_btn = QPushButton("Copy diagnostic report")
        self.playback_copy_btn.setToolTip("Copy the redacted diagnostic report")
        self.playback_docs_btn = QPushButton("Open troubleshooting documentation")
        playback_row.addWidget(self.playback_run_btn)
        playback_row.addWidget(self.playback_copy_btn)
        playback_row.addWidget(self.playback_docs_btn)
        playback_row.addStretch()
        diagnostics_form.addRow("Playback diagnostics", playback_row)
        diag_hint = QLabel(
            "Reports are redacted (no cookies, tokens, or account data). "
            "A generic CDM session success does not prove Amazon authorized playback."
        )
        diag_hint.setWordWrap(True)
        diagnostics_form.addRow("", diag_hint)
        self.stack.addWidget(diagnostics)

        # --- About ------------------------------------------------------------
        about = QWidget()
        about_layout = QVBoxLayout(about)
        about_layout.setContentsMargins(16, 16, 16, 16)
        about_title = QLabel("Aurora Music Desktop")
        about_title.setStyleSheet("font-size: 20px; font-weight: bold;")
        about_layout.addWidget(about_title)
        about_layout.addWidget(QLabel(f"Version {__version__}"))
        about_layout.addWidget(QLabel("Built with Python, PySide6/Qt WebEngine, and MPRIS."))
        about_layout.addWidget(QLabel("License: MIT (see the project LICENSE)."))
        about_layout.addStretch()
        self.stack.addWidget(about)

        # --- footer actions ---------------------------------------------------
        footer = QVBoxLayout()
        btns = QHBoxLayout()
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setDefault(True)
        self.reset_btn = QPushButton("Reset to defaults")
        self.reset_btn.setStyleSheet("background: transparent; border: 1px solid #3d365e;")
        btns.addStretch()
        btns.addWidget(self.reset_btn)
        btns.addWidget(self.apply_btn)
        footer.addLayout(btns)
        self.status = QLabel("")
        footer.addWidget(self.status)
        right_box.addLayout(footer)

    def apply_to(self, config):
        code = self.region_combo.currentData()
        if code:
            config.region = code
        config.homepage_url = self.homepage_edit.text().strip() or config.homepage_url
        config.window_width = self.width_spin.value()
        config.height_spin = self.height_spin.value()
        config.theme = self.theme_combo.currentText()
        config.tray_enabled = self.tray_check.isChecked()
        config.minimize_to_tray = self.min_tray_check.isChecked()
        config.media_keys_enabled = self.media_keys_check.isChecked()
        config.developer_diagnostics = self.dev_diag_check.isChecked()
        config.diagnostics_verbosity = self.verbosity_combo.currentText()
        config.queue_visible = self.queue_check.isChecked()
        download_dir = self.download_dir_edit.text().strip()
        config.download_dir = download_dir or None
        config.validate()

    def set_playback_actions(self, run, copy_report, open_docs) -> None:
        """Wire the playback diagnostics actions (provided by the main window)."""
        self.playback_run_btn.clicked.connect(run)
        self.playback_copy_btn.clicked.connect(copy_report)
        self.playback_docs_btn.clicked.connect(open_docs)
