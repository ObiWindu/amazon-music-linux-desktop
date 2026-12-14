"""Revamp UI tests: queue panel ops, player bar state, settings categories."""

import pytest

from amazon_music_desktop.services.configuration import AppConfig
from amazon_music_desktop.ui.player_bar import PlayerBar
from amazon_music_desktop.ui.queue_panel import QueuePanel
from amazon_music_desktop.ui.settings_page import SettingsPage


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def test_panel_remove_move_and_clear_upcoming(qapp):
    panel = QueuePanel()
    panel.set_manual_queue(True)
    panel.add_songs([{"title": "A"}, {"title": "B"}, {"title": "C"}])
    panel.list.setCurrentRow(2)
    assert panel.move_selected(-1) is True
    assert panel.songs() == ["A", "C", "B"]
    assert panel.remove_selected() is True
    assert panel.songs() == ["A", "B"]
    panel.on_track("A")  # consume A as current
    assert panel.clear_upcoming() == 1
    assert panel.songs() == ["A"]
    assert panel.entries()[0]["current"] is True


def test_panel_clear_upcoming_keeps_history(qapp):
    panel = QueuePanel()
    panel.on_track("Played")
    panel.set_manual_queue(True)
    panel.add_songs(["Next"])
    assert panel.clear_upcoming() == 1
    assert panel.songs() == ["Played"]


def test_panel_shuffle_upcoming_seeded(qapp):
    def build():
        panel = QueuePanel()
        panel.set_manual_queue(True)
        panel.add_songs([{"title": t} for t in ("A", "B", "C", "D")])
        panel.on_track("A")
        panel.shuffle_upcoming(seed=7)
        return panel.songs()

    songs = build()
    assert songs[0] == "A"
    assert sorted(songs) == ["A", "B", "C", "D"]
    assert build() == songs


def test_panel_manager_mirror_tracks_rows(qapp):
    panel = QueuePanel()
    panel.set_manual_queue(True)
    panel.add_songs([{"title": "A", "track_id": "t1"}, {"title": "A", "track_id": "t1"}])
    panel.on_track("A", track_id="t1")
    manager = panel.queue_manager
    assert len(manager.entries) == 2  # duplicates survive in the model too
    assert manager.current is not None
    assert manager.current.title == "A"


def test_panel_drag_drop_enabled(qapp):
    from PySide6.QtWidgets import QAbstractItemView

    panel = QueuePanel()
    assert panel.list.dragDropMode() == QAbstractItemView.DragDropMode.InternalMove
    assert panel.list.contextMenuPolicy().name == "CustomContextMenu"


def test_player_bar_state_label_and_queue_toggle(qapp):
    bar = PlayerBar()
    bar.set_playback_state("Stalled — position not advancing")
    assert bar.state_label.text() == "Stalled — position not advancing"
    bar.set_queue_open(True)
    assert bar.queue_btn.isChecked() is True
    seen = []
    bar.queue_toggle_requested.connect(lambda: seen.append(1))
    bar.queue_btn.click()
    assert seen == [1]


def test_player_bar_accessible_names_and_artwork_initials(qapp):
    bar = PlayerBar()
    for btn in (bar.play_btn, bar.next_btn, bar.prev_btn, bar.shuffle_btn, bar.repeat_btn, bar.queue_btn):
        assert btn.accessibleName()
    bar.set_state({"title": "Never Gonna Give You Up", "artist": "Rick", "cur": 1, "dur": 200, "paused": False})
    assert bar.artwork_label.text() == "NG"


def test_player_bar_adjust_volume_emits(qapp):
    bar = PlayerBar()
    bar.vol_slider.setValue(40)
    seen = []
    bar.volume_changed.connect(seen.append)
    assert bar.adjust_volume(10) == 50
    assert seen and seen[-1] == 50
    assert bar.adjust_volume(-100) == 0


def test_settings_categories_and_roundtrip(qapp):
    cfg = AppConfig.default()
    page = SettingsPage(cfg)
    assert page.category_list.count() == 6
    assert page.category_list.item(0).text() == "Appearance"
    assert page.category_list.item(5).text() == "About"
    # switching category switches the visible page
    page.category_list.setCurrentRow(3)
    assert page.stack.currentIndex() == 3
    page.theme_combo.setCurrentText("dark")
    page.queue_check.setChecked(False)
    page.apply_to(cfg)
    cfg.validate()
    assert cfg.theme == "dark"
    assert cfg.queue_visible is False


def test_queue_rows_use_two_line_delegate_but_keep_single_line_text(qapp):
    panel = QueuePanel()
    panel.set_manual_queue(True)
    panel.add_songs([{"title": "Song", "artist": "Artist"}])
    # text identity unchanged (songs()/entries() contract intact)
    assert panel.songs() == ["Song — Artist"]
    delegate = panel.list.itemDelegate()
    assert delegate is not None
    from PySide6.QtWidgets import QStyleOptionViewItem

    hint = delegate.sizeHint(QStyleOptionViewItem(), panel.list.model().index(0, 0))
    assert hint.height() >= 44  # two-line row height


def test_queue_panel_is_resizable_not_fixed_240(qapp):
    panel = QueuePanel()
    assert panel.minimumWidth() == 264
    assert panel.maximumWidth() >= 340


def test_play_button_is_larger_and_accent_filled(qapp):
    bar = PlayerBar()
    assert bar.play_btn.width() == 54
    assert bar.play_btn._accent_fill is True
    assert bar.prev_btn.width() == 42


def test_player_bar_steps_aside_at_narrow_width(qapp):
    from PySide6.QtWidgets import QApplication

    bar = PlayerBar()
    bar.show()
    bar.resize(500, 98)
    QApplication.processEvents()
    assert bar.volume_area.isVisible() is False
    bar.resize(900, 98)
    QApplication.processEvents()
    assert bar.volume_area.isVisible() is True


def test_settings_pages_have_headings(qapp):
    page = SettingsPage(AppConfig.default())
    from PySide6.QtWidgets import QLabel

    texts = [w.text() for w in page.findChildren(QLabel) if w.objectName() == "settingsPageTitle"]
    assert sorted(texts) == ["Appearance", "Browser", "Desktop Integration", "Diagnostics", "Playback"]


def test_diagnostics_stage_list_populated(qapp):
    from amazon_music_desktop.browser.playback_diagnostics import PlaybackDiagnostics
    from amazon_music_desktop.ui.diagnostics_dialog import DiagnosticsDialog

    diag = PlaybackDiagnostics()
    diag.note_page_loaded(ok=True)
    dialog = DiagnosticsDialog(None, playback_diagnostics=diag, developer_diagnostics=False)
    assert dialog.stage_list.count() == 10
    first = dialog.stage_list.item(0).text()
    assert "[PASS]" in first
    assert dialog.text.toPlainText()  # full report still present


def test_settings_preserves_existing_control_names(qapp):
    page = SettingsPage(AppConfig.default())
    for attr in (
        "region_combo", "homepage_edit", "width_spin", "height_spin", "theme_combo",
        "tray_check", "min_tray_check", "media_keys_check", "dev_diag_check",
        "verbosity_combo", "download_dir_edit", "playback_run_btn", "playback_copy_btn",
        "playback_docs_btn", "apply_btn", "reset_btn",
    ):
        assert hasattr(page, attr), attr
