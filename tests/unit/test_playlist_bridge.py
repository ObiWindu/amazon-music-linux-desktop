"""Unit tests for the playlist bridge (browser/playlist_bridge.py)."""

import json

from amazon_music_desktop.browser.playlist_bridge import (
    PLAYLIST_SONGS_PROBE_JS,
    PLAYLISTS_PROBE_JS,
    order_playlist_songs,
    parse_playlist_probe,
    parse_playlist_songs_result,
    parse_playlists_result,
    play_first_song_js,
)


def test_parse_playlists_result_from_json_string():
    payload = json.dumps(
        {"items": [{"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"}]}
    )
    assert parse_playlists_result(payload) == [
        {"name": "Mix", "href": "https://music.amazon.fr/my/playlists/ABC"}
    ]


def test_parse_playlists_result_from_dict():
    url = "https://music.amazon.fr/my/playlists/A"
    assert parse_playlists_result({"items": [{"name": "A", "href": url}]}) == [
        {"name": "A", "href": url}
    ]
    # untrusted / non-https hrefs are rejected (they flow into page loads)
    assert parse_playlists_result({"items": [{"name": "A", "href": "h"}]}) == []
    assert parse_playlists_result({"items": [{"name": "A", "href": "https://evil.example/x"}]}) == []


def test_parse_playlists_result_rejects_garbage():
    assert parse_playlists_result("not json") is None
    assert parse_playlists_result("") is None
    assert parse_playlists_result(42) is None
    assert parse_playlists_result({"items": "nope"}) is None
    assert parse_playlists_result(None) is None


def test_parse_playlists_result_skips_bad_entries():
    payload = {"items": [
        {"name": "", "href": "h"},
        {"name": "  ", "href": "h"},
        {"name": "No href"},
        {"href": "h"},
        "junk",
        {"name": "Ok", "href": "  https://music.amazon.fr/y  "},
    ]}
    assert parse_playlists_result(payload) == [{"name": "Ok", "href": "https://music.amazon.fr/y"}]


def test_parse_playlist_songs_result_from_json_string():
    payload = json.dumps({"items": [{"title": "Song", "artist": "Artist"}]})
    assert parse_playlist_songs_result(payload) == [{"title": "Song", "artist": "Artist"}]


def test_parse_playlist_songs_result_defaults_artist():
    payload = {"items": [{"title": "Song"}, {"title": "T", "artist": None}, {"artist": "x"}]}
    assert parse_playlist_songs_result(payload) == [
        {"title": "Song", "artist": ""},
        {"title": "T", "artist": ""},
    ]


def test_parse_playlist_songs_result_rejects_garbage():
    assert parse_playlist_songs_result("nope") is None
    assert parse_playlist_songs_result({"items": {"a": 1}}) is None
    assert parse_playlist_songs_result(["not", "a", "dict"]) is None


def test_playlists_probe_selectors_and_shape():
    assert 'a[href*="/playlists/"]' in PLAYLISTS_PROBE_JS
    # the bare index link must be excluded so only real playlists are listed
    assert "/\\/playlists\\/.+/" in PLAYLISTS_PROBE_JS
    assert "JSON.stringify({items:items})" in PLAYLISTS_PROBE_JS


def test_songs_probe_selectors_and_shape():
    assert "track" in PLAYLIST_SONGS_PROBE_JS
    assert "artist" in PLAYLIST_SONGS_PROBE_JS
    assert "JSON.stringify({items:items,total:total,at_end:atEnd" in PLAYLIST_SONGS_PROBE_JS


def test_play_first_song_js_substitutes_dock():
    js = play_first_song_js(110)
    assert "__DOCK__" not in js
    assert "var dock=110;" in js
    assert "var dock=0;" in play_first_song_js(-3)
    # must click a row, and never a control inside the docked player strip
    assert "window.innerHeight-dock" in js
    assert "__CLICK__" not in js


def test_playlist_scroll_js_exists():
    from amazon_music_desktop.browser.playlist_bridge import PLAYLIST_SCROLL_JS
    assert "scrollTop" in PLAYLIST_SCROLL_JS


def test_parse_playlist_songs_preserves_identity_and_duplicates():
    payload = {
        "items": [
            {"title": "Song", "artist": "A", "position": "index:1", "track_id": "/tracks/B1"},
            {"title": "Song", "artist": "A", "position": "index:5", "track_id": "/tracks/B1"},
            {"title": "Other", "artist": "", "position": "index:9", "track_id": ""},
        ]
    }
    songs = parse_playlist_songs_result(payload)
    # a repeated song in a playlist keeps both occurrences, each with its
    # own position/track identity for the queue panel to consume in order
    assert songs == [
        {"title": "Song", "artist": "A", "position": "index:1", "track_id": "/tracks/B1"},
        {"title": "Song", "artist": "A", "position": "index:5", "track_id": "/tracks/B1"},
        {"title": "Other", "artist": "", "position": "index:9"},
    ]


def test_order_playlist_songs_sorts_index_numerically():
    songs = [
        {"title": "ten", "position": "index:10"},
        {"title": "two", "position": "index:2"},
        {"title": "one", "position": "index:1"},
    ]
    assert [s["title"] for s in order_playlist_songs(songs)] == ["one", "two", "ten"]


def test_order_playlist_songs_sorts_offset_numerically():
    songs = [
        {"title": "b", "position": "offset:900:0"},
        {"title": "a", "position": "offset:120:4"},
    ]
    assert [s["title"] for s in order_playlist_songs(songs)] == ["a", "b"]


def test_order_playlist_songs_mixed_positions_keep_arrival_order():
    songs = [
        {"title": "x", "position": "index:9"},
        {"title": "y", "position": "offset:10:0"},
        {"title": "z"},
    ]
    assert [s["title"] for s in order_playlist_songs(songs)] == ["x", "y", "z"]


def test_parse_playlist_probe_roundtrip():
    payload = json.dumps(
        {
            "items": [{"title": "Song", "artist": "A", "position": "index:1", "track_id": "t1"}],
            "total": 1,
            "at_end": True,
            "href": "https://music.amazon.fr/my/playlists/ABC",
        }
    )
    songs, total, at_end, href = parse_playlist_probe(payload)
    assert songs == [{"title": "Song", "artist": "A", "position": "index:1", "track_id": "t1"}]
    assert total == 1 and at_end is True and href.endswith("/my/playlists/ABC")
