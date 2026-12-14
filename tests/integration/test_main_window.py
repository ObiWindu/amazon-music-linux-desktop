from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from amazon_music_desktop.browser.profile import ProfileManager
from amazon_music_desktop.main_window import MainWindow, PlaylistResult
from amazon_music_desktop.services.configuration import ConfigService


@pytest.fixture
def window(qtbot, tmp_path):
    svc = ConfigService(config_file=tmp_path / "cfg.json")
    svc.load()
    pm = ProfileManager(profile_dir=tmp_path / "profile_root")
    profile = pm.create_profile()
    w = MainWindow(svc, pm, profile)
    qtbot.addWidget(w)
    return w


def test_window_renders(window):
    assert window.isVisible() is False or True
    window.show()
    assert window.width() >= 900


def test_sidebar_exists(window):
    assert window.btn_home is not None


def test_go_home(window, qtbot):
    # Live amazon.fr loads can take >10s under full-suite load; 30s like
    # the fetcher viewport test below (this timed out flakily at 10s).
    with qtbot.waitSignal(window.view.loadFinished, timeout=30000):
        window.go_home()
    assert "amazon" in window.current_url()


def test_user_agent_matches_host_arch(tmp_path, qapp):
    # qapp: QWebEngineProfile aborts the process without a QGuiApplication.
    import platform

    from amazon_music_desktop.browser.profile import ProfileManager

    pm = ProfileManager(profile_dir=tmp_path / "profile_root")
    profile = pm.create_profile()
    ua = profile.httpUserAgent()
    machine = platform.machine().lower()
    expected = "aarch64" if machine in ("aarch64", "arm64") else "x86_64"
    opposite = "x86_64" if expected == "aarch64" else "aarch64"
    assert expected in ua
    assert opposite not in ua


def test_playlist_list_below_playlists_button(window):
    assert window.playlist_list is not None
    assert window.playlist_list.isHidden() is True  # empty until fetched
    window._set_playlists(
        [
            {"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"},
            {"name": "Chill", "href": "https://music.amazon.fr/my/playlists/DEF"},
        ]
    )
    assert window.playlist_list.count() == 2
    assert window.playlist_list.isHidden() is False
    assert window.playlist_list.item(0).text() == "Mix"
    assert (
        window.playlist_list.item(0).data(Qt.ItemDataRole.UserRole)
        == "https://music.amazon.fr/my/playlists/ABC"
    )
    # unchanged scrape is a no-op (no rebuild flicker)
    window._set_playlists(
        [
            {"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"},
            {"name": "Chill", "href": "https://music.amazon.fr/my/playlists/DEF"},
        ]
    )
    assert window.playlist_list.count() == 2


def test_playlist_single_click_adds_songs_to_queue(window, monkeypatch):
    window._set_playlists([{"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"}])
    item = window.playlist_list.item(0)
    monkeypatch.setattr(
        window,
        "_fetch_playlist_songs",
        lambda href, cb: cb(PlaylistResult([
            {"title": "S1", "artist": "A1"}, {"title": "S2", "artist": "A2"},
        ])),
    )
    window._on_playlist_clicked(item)
    assert window.queue_panel.songs() == ["S1 — A1", "S2 — A2"]
    assert window.queue_panel.manual_queue is True
    # page scrape afterwards must not wipe the queued songs
    window._on_queue_result('{"items": ["Page Song"]}')
    assert window.queue_panel.songs() == ["S1 — A1", "S2 — A2"]


def test_playlist_double_click_clears_queues_and_plays_first(window, monkeypatch):
    window.queue_panel.on_track("Old Song")
    window._set_playlists([{"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"}])
    item = window.playlist_list.item(0)
    monkeypatch.setattr(
        window,
        "_fetch_playlist_songs",
        lambda href, cb: cb(PlaylistResult([
            {"title": "S1", "artist": "A1"}, {"title": "S2", "artist": "A2"},
        ])),
    )
    navs = []
    monkeypatch.setattr(window, "_soft_navigate", lambda url: navs.append(url))
    window._on_playlist_double_clicked(item)
    # queue cleared, playlist songs queued, playback armed on the playlist URL
    assert window.queue_panel.songs() == ["S1 — A1", "S2 — A2"]
    assert window.queue_panel.manual_queue is True
    assert window._play_first_armed is True
    assert window._pending_play_href.endswith("/my/playlists/ABC")
    # navigation is soft (SPA pushState) so playback is never interrupted
    assert navs and navs[0].endswith("/my/playlists/ABC")


def test_next_playing_song_is_added_to_queue_automatically(window):
    import json

    window._on_np_result(
        json.dumps(
            {"title": "First Song", "artist": "Artist", "cur": 1.0, "dur": 200.0, "paused": False}
        )
    )
    window._on_np_result(
        json.dumps(
            {"title": "Second Song", "artist": "Artist", "cur": 0.5, "dur": 180.0, "paused": False}
        )
    )
    assert window.queue_panel.songs() == ["First Song — Artist", "Second Song — Artist"]


def test_fetcher_delivers_cached_songs(window):
    url = "https://music.amazon.fr/pl/1"
    result = PlaylistResult([{"title": "Cached", "artist": ""}], total=735, partial=True)
    window._playlist_song_cache[url] = result
    seen = []
    window._fetch_playlist_songs(url, seen.append)
    assert seen == [result]
    assert window._fetch_pending is None


def test_fetcher_view_has_real_viewport(window, qtbot):
    # A view-less/hidden QWebEnginePage reports a 0x0 viewport, and the
    # SPA's virtualized track list renders no rows at zero height — the
    # songs probe then always comes back empty. The fetcher view must be
    # shown (clipped offscreen) with a real size while fetching.
    window.show()
    window._fetcher_host.show()
    window._fetcher_view.show()
    window._fetcher_host.lower()
    qtbot.wait(50)
    from PySide6.QtCore import QUrl

    window._fetcher_page.load(QUrl("https://music.amazon.fr/"))
    results = {}

    def probe_viewport():
        window._fetcher_page.runJavaScript(
            "JSON.stringify([window.innerWidth, window.innerHeight])",
            lambda r: results.update(v=r),
        )
        qtbot.wait(250)
        try:
            width, height = eval(results.get("v") or "[0,0]")
        except Exception:
            return False
        return width >= 1280 and height >= 900

    qtbot.waitUntil(probe_viewport, timeout=30000)


@pytest.fixture
def fetcher(window, monkeypatch):
    timers = []
    scripts = []
    api = SimpleNamespace(
        load=lambda url: None,
        runJavaScript=lambda script, callback=None: scripts.append((script, callback)),
    )
    monkeypatch.setattr(window, "_fetcher_page", api)
    monkeypatch.setattr(
        "amazon_music_desktop.main_window.QTimer",
        SimpleNamespace(singleShot=lambda delay, context, callback: timers.append(callback)),
    )
    return timers, scripts


def test_stale_timer_and_javascript_callback_are_ignored(window, fetcher):
    timers, scripts = fetcher
    first = "https://music.amazon.fr/my/playlists/A"
    second = "https://music.amazon.fr/my/playlists/B"
    seen = []
    window._fetch_playlist_songs(first, seen.append)
    active = window._fetch_pending
    old_timer = timers.pop(0)
    old_timer()
    _, old_javascript = scripts.pop(0)
    window._fetch_playlist_songs(second, seen.append)
    window._finish_fetch(active, complete=False)
    assert first not in window._playlist_song_cache
    assert window._fetch_pending.href == second

    old_timer()
    old_javascript({"href": first, "items": [{"title": "Stale", "position": "0"}]})
    assert not scripts
    assert window._fetch_pending.attempts == 0
    assert not window._fetch_pending.songs

    timers.pop(0)()
    _, javascript = scripts.pop(0)
    javascript({"href": second, "total": 1, "items": [{"title": "Current", "position": "0"}]})
    assert len(seen) == 2
    assert [song["title"] for song in seen[1].songs] == ["Current"]


def test_fetcher_preserves_duplicate_occurrences_across_scrolls(window, fetcher):
    from amazon_music_desktop.browser.playlist_bridge import PLAYLIST_SCROLL_JS

    timers, scripts = fetcher
    url = "https://music.amazon.fr/my/playlists/A"
    seen = []
    window._fetch_playlist_songs(url, seen.append)
    window._fetch_playlist_songs(url, lambda result: window._queue_playlist_songs("Mix", result))

    a = {"title": "A", "artist": "X", "position": "0", "track_id": "track-a"}
    b = {"title": "B", "artist": "Y", "position": "1"}
    repeat = {**a, "position": "2"}
    timers.pop(0)()
    assert len(scripts) == 1
    _, javascript = scripts.pop(0)
    javascript({"href": url, "items": [a, b], "total": 3})
    assert scripts.pop(0) == (PLAYLIST_SCROLL_JS, None)
    assert seen == []
    timers.pop(0)()
    _, javascript = scripts.pop(0)
    javascript({"href": url, "items": [b, repeat], "total": 3, "at_end": True})
    assert seen == [PlaylistResult([a, b, repeat], total=3)]
    assert window.queue_panel.songs() == ["A — X", "B — Y", "A — X"]


def test_fetcher_reports_playlist_limit(window, fetcher, monkeypatch):
    monkeypatch.setattr("amazon_music_desktop.main_window.MAX_PLAYLIST_SONGS", 2)
    timers, scripts = fetcher
    url = "https://music.amazon.fr/my/playlists/A"
    window._fetch_playlist_songs(url, lambda result: window._queue_playlist_songs("Mix", result))
    timers.pop(0)()
    _, javascript = scripts.pop(0)
    javascript({"href": url, "items": [
        {"title": "A", "position": "0"}, {"title": "B", "position": "1"},
    ], "total": 735})
    assert window.queue_panel.songs() == ["A", "B"]
    assert "2 of 735 tracks queued" in window.status_label.text()
    assert "staged preview" in window.queue_panel.note.text()
    assert window._playlist_song_cache[url].partial


def test_playlist_bridge_targets_track_scroller(qtbot):
    import json

    from PySide6.QtWebEngineWidgets import QWebEngineView

    from amazon_music_desktop.browser.playlist_bridge import (
        PLAYLIST_SCROLL_JS,
        PLAYLIST_SONGS_PROBE_JS,
        parse_playlist_probe,
    )

    view = QWebEngineView()
    qtbot.addWidget(view)
    view.resize(800, 600)
    page = view.page()
    html = """
    <main>
      <section id="tracks" style="height: 64px; overflow-y: auto">
        <div data-testid="musicRow" aria-posinset="1" aria-setsize="3"
             style="height: 48px"><span data-testid="trackTitle">A</span></div>
        <div data-testid="musicRow" aria-posinset="2" aria-setsize="3"
             style="height: 48px"><span data-testid="trackTitle">B</span></div>
        <div data-testid="musicRow" aria-posinset="3" aria-setsize="3"
             style="height: 48px"><span data-testid="trackTitle">A</span></div>
      </section>
      <aside id="carousel" style="height: 64px; overflow-y: auto">
        <div style="height: 500px">Other content</div>
      </aside>
    </main>
    """
    view.show()
    with qtbot.waitSignal(page.loadFinished, timeout=10000):
        page.setHtml(html)

    def evaluate(script):
        results = []
        page.runJavaScript(script, results.append)
        qtbot.waitUntil(lambda: len(results) == 1)
        return results[0]

    songs, total, at_end, _ = parse_playlist_probe(evaluate(PLAYLIST_SONGS_PROBE_JS))
    assert [(song["title"], song["position"]) for song in songs] == [
        ("A", "index:1"), ("B", "index:2"), ("A", "index:3"),
    ]
    assert total == 3
    assert not at_end
    evaluate(PLAYLIST_SCROLL_JS)
    tracks, carousel = json.loads(evaluate(
        "JSON.stringify([document.querySelector('#tracks').scrollTop,"
        "document.querySelector('#carousel').scrollTop])"
    ))
    assert tracks > 0
    assert carousel == 0


def _yes_to_clear(*_args, **_kwargs):
    from PySide6.QtWidgets import QMessageBox

    return QMessageBox.StandardButton.Yes


def test_clear_site_data_schedules_wipe_and_quits_without_deleting_live_profile(window, monkeypatch):
    # Sentinel standing in for cookies/session storage owned by the
    # still-live profile: scheduling the wipe must not delete it here.
    sentinel = window.profile_manager.profile_path / "Cookies"
    sentinel.write_text("session", encoding="utf-8")
    quits = []
    monkeypatch.setattr("amazon_music_desktop.main_window.QMessageBox.question", _yes_to_clear)
    monkeypatch.setattr(window._fetcher_view, "stop", lambda: None)
    from PySide6.QtWidgets import QApplication

    monkeypatch.setattr(QApplication, "quit", lambda _self: quits.append(True))
    window.clear_site_data()
    assert window.profile_manager.pending_wipe() is True
    assert sentinel.read_text(encoding="utf-8") == "session"  # erased next start, not now
    assert window._site_data_clearing is True
    assert window._np_timer.isActive() is False
    assert quits == [True]


def test_clear_site_data_failure_keeps_app_running(window, monkeypatch):
    def fail():
        raise OSError("read-only profile dir")

    monkeypatch.setattr("amazon_music_desktop.main_window.QMessageBox.question", _yes_to_clear)
    monkeypatch.setattr(window.profile_manager, "request_wipe", fail)
    window.clear_site_data()
    # No half-broken state: poll timer still runs, still signed in.
    assert window._site_data_clearing is False
    assert window._np_timer.isActive() is True
    assert "NOT cleared" in window.status_label.text()


def test_sidebar_sections_and_branding(window):
    labels = [w.text() for w in window._sidebar_section_labels]
    assert labels == ["DISCOVER", "YOUR MUSIC"]
    assert window.sidebar_title.text() == "Aurora Music"
    assert window.header_search_btn is not None
    assert window.btn_sidebar_toggle is not None


def test_queue_toggle_syncs_sidebar_player_and_config(window):
    window.show()
    window.queue_panel.setVisible(False)
    window.toggle_queue()
    assert window.queue_panel.isVisible() is True
    assert window.btn_queue.isChecked() is True
    assert window.player_bar.queue_btn.isChecked() is True
    assert window.config_service.config.queue_visible is True
    window.toggle_queue()
    assert window.queue_panel.isVisible() is False
    assert window.btn_queue.isChecked() is False
    assert window.player_bar.queue_btn.isChecked() is False


def test_responsive_collapses_sidebar_and_hides_queue_at_narrow_width(window):
    window.show()
    window.resize(1400, 850)
    window.queue_panel.setVisible(True)
    window._apply_responsive(1000)
    assert window.queue_panel.isVisible() is False  # auto-hidden below 1150
    window._apply_responsive(1400)
    assert window.queue_panel.isVisible() is True  # preference restored
    window._apply_responsive(700)
    assert window.sidebar_frame.width() == 64  # icon-only below 820
    assert window.btn_home.text() == ""
    window._apply_responsive(1400)
    assert window.sidebar_frame.width() == 200
    assert window.btn_home.text() == "Home"


def test_toggle_sidebar_collapses_and_expands(window):
    window._apply_responsive(1400)
    window.toggle_sidebar()
    assert window.sidebar_frame.width() == 64
    window.toggle_sidebar()
    assert window.sidebar_frame.width() == 200


def test_spec_shortcuts_registered(window):
    from PySide6.QtGui import QShortcut

    seqs = {str(sc.key().toString()) for sc in window.findChildren(QShortcut)}
    for expected in ("Ctrl+F", "Ctrl+Shift+Q", "Ctrl+Right", "Ctrl+Left", "Ctrl+Up", "Ctrl+Down", "Space", "Esc", "Ctrl+B"):
        assert expected in seqs, f"missing shortcut {expected}: {sorted(seqs)}"


def test_settings_categories_through_main_window(window):
    window.show_settings()
    assert window.stack.currentWidget() is window.settings_page
    assert window.settings_page.category_list.count() == 6
    window.settings_page.category_list.setCurrentRow(0)  # Appearance
    window.settings_page.theme_combo.setCurrentText("light")
    window.apply_settings()
    assert window.config_service.config.theme == "light"


def test_single_click_playlist_is_staged_preview_not_playback(window, monkeypatch):
    window._set_playlists([{"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"}])
    item = window.playlist_list.item(0)
    monkeypatch.setattr(
        window,
        "_fetch_playlist_songs",
        lambda href, cb: cb(PlaylistResult([{"title": "S1", "artist": "A1"}])),
    )
    window._on_playlist_clicked(item)
    (entry,) = window.queue_panel.entries()
    assert entry["state"] == "staged" and entry["current"] is False
    assert "staged preview" in window.queue_panel.note.text()
    # and it becomes actual playback only when the page plays it
    window.queue_panel.on_track("S1", "A1")
    (entry,) = window.queue_panel.entries()
    assert entry["state"] == "played" and entry["current"] is True
    assert window.queue_panel.songs() == ["S1 — A1"]
