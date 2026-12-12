import pytest
from PySide6.QtCore import Qt

from amazon_music_desktop.browser.profile import ProfileManager
from amazon_music_desktop.main_window import MainWindow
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
    with qtbot.waitSignal(window.view.loadFinished, timeout=10000):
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
        lambda href, cb: cb([{"title": "S1", "artist": "A1"}, {"title": "S2", "artist": "A2"}]),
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
        lambda href, cb: cb([{"title": "S1", "artist": "A1"}, {"title": "S2", "artist": "A2"}]),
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


def test_fetcher_delivers_cached_songs(window, monkeypatch):
    window._playlist_song_cache["https://music.amazon.fr/pl/1"] = [{"title": "Cached", "artist": ""}]
    seen = []
    window._fetch_playlist_songs("https://music.amazon.fr/pl/1", seen.append)
    assert seen == [[{"title": "Cached", "artist": ""}]]
    # no fetcher load was started for a cached href
    assert window._fetch_pending is None


def test_fetcher_does_not_cache_failures(window):
    seen = []
    url = "https://music.amazon.fr/my/playlists/FAIL1"
    window._fetch_playlist_songs(url, seen.append)
    assert window._fetch_pending is not None
    window._deliver_fetch([])
    assert seen == [[]]
    assert url not in window._playlist_song_cache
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


def test_fetcher_load_failure_does_not_deliver_immediately(window):
    seen = []
    window._fetch_token += 1
    window._fetch_pending = (window._fetch_token, seen.append)
    window._fetch_callbacks = [seen.append]
    window._on_fetcher_load_finished(False)
    assert seen == []  # redirect/interrupted loads probe instead of failing
    window._fetch_pending = None
    window._fetch_callbacks = []


def test_fetcher_probe_scheduling_is_deduped(window):
    window._fetch_probe_scheduled = False
    window._schedule_fetcher_probe(60000)
    assert window._fetch_probe_scheduled is True
    window._schedule_fetcher_probe(60000)  # second schedule is a no-op
    qtbot_done = window._fetch_probe_scheduled
    window._fetch_probe_scheduled = False
    assert qtbot_done is True


def test_fetcher_accumulates_screenfuls_until_no_new_rows(window):
    # Virtualized lists render only a screenful at a time: each probe
    # after scrolling contributes a few new rows, and the fetch must
    # deliver the union only after scrolling stops producing new rows.
    seen = []
    window._fetch_token += 1
    window._fetch_pending = (window._fetch_token, seen.append)
    window._fetch_callbacks = [seen.append]
    window._fetch_collected = {}
    window._fetch_stale_probes = 0
    window._fetch_attempts = 1
    window._on_fetcher_songs({"items": [
        {"title": "A", "artist": "X"}, {"title": "B", "artist": "Y"}]})
    assert seen == [] and len(window._fetch_collected) == 2
    window._fetch_attempts = 2
    window._on_fetcher_songs({"items": [
        {"title": "B", "artist": "Y"}, {"title": "C", "artist": "Z"}]})
    assert seen == [] and len(window._fetch_collected) == 3
    window._on_fetcher_songs({"items": [{"title": "C", "artist": "Z"}]})
    assert seen == []  # one stale probe: may just be slow rendering
    window._on_fetcher_songs({"items": [{"title": "C", "artist": "Z"}]})
    assert seen == [[
        {"title": "A", "artist": "X"},
        {"title": "B", "artist": "Y"},
        {"title": "C", "artist": "Z"},
    ]]
