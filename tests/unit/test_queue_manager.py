"""QueueManager: occurrence identity, duplicates, playlist positions (spec 4.1/4.2)."""

from amazon_music_desktop.player.queue_manager import (
    EntryState,
    QueueManager,
    RepeatMode,
)


def test_aa_preserves_both_occurrences():
    q = QueueManager()
    q.add_playlist([{"title": "A"}, {"title": "A"}])
    assert [e.title for e in q.entries] == ["A", "A"]
    assert q.entries[0].entry_id != q.entries[1].entry_id


def test_aba_consumption_order():
    q = QueueManager()
    q.add_playlist([{"title": "A"}, {"title": "B"}, {"title": "A"}])
    q.observe_playing("A")
    first = q.current
    q.observe_playing("B")
    q.observe_playing("A")  # encore occurrence, not the first row
    assert q.current is not first
    assert q.current.playlist_position == 2
    assert [e.state for e in q.entries] == [EntryState.PLAYED] * 3


def test_aab_current_highlight_correct_occurrence():
    q = QueueManager()
    q.add_playlist([{"title": "A"}, {"title": "A"}, {"title": "B"}])
    q.observe_playing("A")
    assert q.current.playlist_position == 0
    q.observe_playing("B")
    q.observe_playing("A")
    assert q.current.playlist_position == 1


def test_same_title_different_artists_distinct():
    q = QueueManager()
    q.add_track("Song", "Artist A")
    q.add_track("Song", "Artist B")
    found = q.consume_next_matching("Song", "Artist B")
    assert found is not None and found.artist == "Artist B"
    assert q.entries[0].state == EntryState.STAGED


def test_track_id_wins_over_title_collision():
    q = QueueManager()
    q.add_track("Song", "A", track_id="t1")
    q.add_track("Song", "A", track_id="t2")
    found = q.consume_next_matching("Song", "A", track_id="t2")
    assert found is not None and found.track_id == "t2"
    assert q.entries[0].state == EntryState.STAGED


def test_playlist_id_and_position_preserved():
    q = QueueManager()
    added, remaining = q.add_playlist(
        [{"title": "X", "position": "index:10"}, {"title": "Y", "position": "index:2"}],
        playlist_id="pl-1",
        total=735,
    )
    assert added == 2
    assert remaining == 733
    assert q.entries[0].playlist_id == "pl-1"
    assert q.entries[0].playlist_position == 10
    # (playlist_id, position) identity picks the right occurrence
    found = q.consume_next_matching(playlist_id="pl-1", playlist_position=2)
    assert found is not None and found.title == "Y"


def test_metadata_arriving_late_enriches_without_duplicate():
    q = QueueManager()
    entry = q.observe_playing("Song")
    again = q.observe_playing("Song", "Performer", track_id="t9")
    assert again is entry
    assert len(q.entries) == 1
    assert entry.artist == "Performer"
    assert entry.track_id == "t9"


def test_remove_move_clear_upcoming():
    q = QueueManager()
    a = q.add_track("A")
    q.add_track("B")
    c = q.add_track("C")
    assert q.move_up(c.entry_id)
    assert [e.title for e in q.entries] == ["A", "C", "B"]
    assert q.move_down(a.entry_id)
    assert [e.title for e in q.entries] == ["C", "A", "B"]
    q.mark_playing(q.entries[0])
    assert q.clear_upcoming() == 2
    assert [e.title for e in q.entries] == ["C"]
    assert q.remove(q.entries[0].entry_id)
    assert q.entries == []


def test_insert_next_after_current():
    q = QueueManager()
    q.add_track("A")
    q.add_track("B")
    q.observe_playing("A")
    inserted = q.insert_next("Interlude")
    assert inserted is not None
    assert [e.title for e in q.entries] == ["A", "Interlude", "B"]


def test_shuffle_upcoming_keeps_current_and_is_seeded():
    q = QueueManager()
    for name in ("A", "B", "C", "D", "E"):
        q.add_track(name)
    q.observe_playing("A")
    n = q.shuffle_upcoming(seed=42)
    assert n == 4
    assert q.entries[0].title == "A"
    assert sorted(e.title for e in q.entries) == ["A", "B", "C", "D", "E"]
    q2 = QueueManager()
    for name in ("A", "B", "C", "D", "E"):
        q2.add_track(name)
    q2.observe_playing("A")
    q2.shuffle_upcoming(seed=42)
    assert [e.title for e in q.entries] == [e.title for e in q2.entries]


def test_repeat_modes_prediction():
    q = QueueManager()
    q.add_track("A")
    q.add_track("B")
    q.observe_playing("A")
    assert q.next_entry().title == "B"
    q.observe_playing("B")
    assert q.next_entry() is None  # off: end of queue
    q.set_repeat_mode(RepeatMode.ALL)
    assert q.next_entry().title == "A"  # wraps
    q.set_repeat_mode("one")
    assert q.next_entry().title == "B"  # current again
    assert q.cycle_repeat() == RepeatMode.OFF


def test_blank_titles_never_added():
    q = QueueManager()
    assert q.add_track("") is None
    assert q.add_track("   ") is None
    added, remaining = q.add_playlist(["", {"title": "  "}, "Real"])
    assert added == 1
    assert remaining is None
    assert [e.title for e in q.entries] == ["Real"]
