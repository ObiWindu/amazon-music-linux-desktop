"""Dedicated queue manager: occurrence identity separate from track identity.

The Amazon page player remains the audio authority (see
``ui/queue_panel.py``): there is no supported page API to append arbitrary
tracks to its queue. This model is the application's *staged/mirrored*
queue — what the user added, what the page is playing, and what is next
in the page's own context. It never claims the page will play a staged
entry; an entry becomes ``played`` only when playback is observed
(``consume_next_matching`` / ``mark_playing``).

Identity hierarchy (spec 4.2):

1. stable Amazon track id, when both sides carry one;
2. page-provided entity id (also carried in ``track_id`` slots upstream);
3. (playlist_id, playlist_position) for playlist-originated entries;
4. otherwise title+artist with the "missing artist = unknown yet" rule.

Queue *occurrence* identity (``entry_id``) is always unique: the same
song legitimately appears many times and is never deduplicated here.
"""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass, field
from enum import Enum

ENTRY_STATES = ("staged", "upcoming", "played")


class EntryState(str, Enum):
    STAGED = "staged"
    UPCOMING = "upcoming"
    PLAYED = "played"


class RepeatMode(str, Enum):
    OFF = "off"
    ALL = "all"
    ONE = "one"


NEXT_REPEAT_MODES = (RepeatMode.OFF, RepeatMode.ALL, RepeatMode.ONE)


def _norm(value: str | None) -> str:
    return (value or "").strip().casefold()


def same_track(
    entry_title: str,
    entry_artist: str,
    entry_track_id: str,
    entry_playlist_id: str | None = None,
    entry_playlist_position: int | None = None,
    title: str = "",
    artist: str = "",
    track_id: str = "",
    playlist_id: str | None = None,
    playlist_position: int | None = None,
) -> bool:
    """Track-identity match between a stored entry and a fresh observation.

    Track id decides when both sides carry one. Playlist origin decides
    when both sides carry it. Otherwise title must match and artists must
    not conflict (missing on either side = metadata not arrived yet).
    """
    if track_id and entry_track_id:
        return track_id == entry_track_id
    if playlist_id and entry_playlist_id and playlist_position is not None and entry_playlist_position is not None:
        return playlist_id == entry_playlist_id and playlist_position == entry_playlist_position
    if _norm(title) != _norm(entry_title):
        return False
    if artist and entry_artist:
        return _norm(artist) == _norm(entry_artist)
    return True


@dataclass
class QueueEntry:
    entry_id: str
    title: str
    artist: str = ""
    album: str | None = None
    track_id: str | None = None
    playlist_id: str | None = None
    playlist_position: int | None = None
    artwork_url: str | None = None
    source: str = "manual"  # manual | playlist | page | session
    state: EntryState = EntryState.UPCOMING

    @property
    def label(self) -> str:
        title = (self.title or "").strip()
        artist = (self.artist or "").strip()
        return f"{title} — {artist}" if title and artist else title

    def matches(
        self,
        title: str = "",
        artist: str = "",
        track_id: str = "",
        playlist_id: str | None = None,
        playlist_position: int | None = None,
    ) -> bool:
        return same_track(
            self.title,
            self.artist,
            self.track_id or "",
            self.playlist_id,
            self.playlist_position,
            title=title,
            artist=artist,
            track_id=track_id,
            playlist_id=playlist_id,
            playlist_position=playlist_position,
        )

    def enrich(
        self,
        *,
        artist: str = "",
        album: str | None = None,
        track_id: str | None = None,
        artwork_url: str | None = None,
    ) -> bool:
        """Adopt late-arriving metadata; returns True when anything changed."""
        changed = False
        if artist and self.artist != artist:
            self.artist, changed = artist, True
        if album and self.album != album:
            self.album, changed = album, True
        if track_id and self.track_id != track_id:
            self.track_id, changed = track_id, True
        if artwork_url and self.artwork_url != artwork_url:
            self.artwork_url, changed = artwork_url, True
        return changed


@dataclass
class QueueManager:
    """Ordered queue occurrences with a current pointer and repeat mode."""

    entries: list[QueueEntry] = field(default_factory=list)
    current_entry_id: str | None = None
    repeat_mode: RepeatMode = RepeatMode.OFF
    shuffle: bool = False
    _past: list[str] = field(default_factory=list)

    # -- construction ----------------------------------------------------

    @staticmethod
    def new_entry_id() -> str:
        return uuid.uuid4().hex

    def _make(self, title: str, artist: str = "", **kwargs) -> QueueEntry:
        return QueueEntry(entry_id=self.new_entry_id(), title=title.strip(), artist=artist.strip(), **kwargs)

    def add_track(
        self,
        title: str,
        artist: str = "",
        *,
        track_id: str | None = None,
        album: str | None = None,
        artwork_url: str | None = None,
        source: str = "manual",
        state: EntryState = EntryState.STAGED,
    ) -> QueueEntry | None:
        """Append one occurrence (duplicates preserved). None for blank titles."""
        if not (title or "").strip():
            return None
        entry = self._make(
            title,
            artist,
            album=album,
            track_id=track_id,
            artwork_url=artwork_url,
            source=source,
            state=state,
        )
        self.entries.append(entry)
        return entry

    def add_playlist(
        self,
        songs,
        *,
        playlist_id: str | None = None,
        source: str = "playlist",
        total: int | None = None,
    ) -> tuple[int, int | None]:
        """Append a whole playlist as staged occurrences.

        Returns ``(added, remaining)`` where *remaining* is how many more
        tracks the playlist reports beyond what was staged (never silently
        truncated: callers surface "Loaded X of Y").
        """
        added = 0
        for index, song in enumerate(songs):
            if isinstance(song, dict):
                entry = self.add_track(
                    str(song.get("title") or ""),
                    str(song.get("artist") or ""),
                    track_id=str(song.get("track_id") or "") or None,
                    album=str(song.get("album") or "") or None,
                    artwork_url=song.get("artwork_url") or song.get("artwork"),
                    source=source,
                )
                if entry is not None:
                    entry.playlist_id = playlist_id
                    raw_pos = song.get("position")
                    entry.playlist_position = self._parse_position(raw_pos, index)
            elif isinstance(song, (tuple, list)):
                parts = list(song) + ["", ""]
                entry = self.add_track(str(parts[0] or ""), str(parts[1] or ""), source=source)
                if entry is not None:
                    entry.playlist_id = playlist_id
                    entry.playlist_position = index
            else:
                entry = self.add_track(str(song or ""), source=source)
                if entry is not None:
                    entry.playlist_id = playlist_id
                    entry.playlist_position = index
            if entry is not None:
                added += 1
        remaining = None
        if total is not None and total > added:
            remaining = total - added
        return added, remaining

    @staticmethod
    def _parse_position(raw, fallback: int) -> int:
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str):
            text = raw.strip()
            for prefix in ("index:", "offset:"):
                if text.startswith(prefix):
                    try:
                        return int(text[len(prefix):].split(":", 1)[0])
                    except ValueError:
                        return fallback
            try:
                return int(text)
            except ValueError:
                return fallback
        return fallback

    def insert_next(self, title: str, artist: str = "", **kwargs) -> QueueEntry | None:
        """Insert an occurrence right after the current/most-recent played entry."""
        entry = self.add_track(title, artist, **kwargs)
        if entry is None:
            return None
        self.entries.remove(entry)
        index = self._anchor_index()
        self.entries.insert(index + 1, entry)
        return entry

    def _anchor_index(self) -> int:
        if self.current_entry_id:
            for i, entry in enumerate(self.entries):
                if entry.entry_id == self.current_entry_id:
                    return i
        for i in range(len(self.entries) - 1, -1, -1):
            if self.entries[i].state == EntryState.PLAYED:
                return i
        return -1

    # -- queries ----------------------------------------------------------

    def get(self, entry_id: str) -> QueueEntry | None:
        for entry in self.entries:
            if entry.entry_id == entry_id:
                return entry
        return None

    @property
    def current(self) -> QueueEntry | None:
        return self.get(self.current_entry_id) if self.current_entry_id else None

    def upcoming(self) -> list[QueueEntry]:
        """Entries after the current one that have not played yet."""
        out: list[QueueEntry] = []
        seen_current = self.current_entry_id is None
        for entry in self.entries:
            if entry.entry_id == self.current_entry_id:
                seen_current = True
                continue
            if seen_current and entry.state != EntryState.PLAYED:
                out.append(entry)
        return out

    def played(self) -> list[QueueEntry]:
        return [e for e in self.entries if e.state == EntryState.PLAYED]

    # -- playback observation (page is the authority) ---------------------

    def mark_playing(self, entry: QueueEntry) -> QueueEntry:
        if self.current_entry_id and self.current_entry_id != entry.entry_id:
            self._past.append(self.current_entry_id)
        entry.state = EntryState.PLAYED
        self.current_entry_id = entry.entry_id
        return entry

    def consume_next_matching(
        self,
        title: str = "",
        artist: str = "",
        track_id: str = "",
        playlist_id: str | None = None,
        playlist_position: int | None = None,
        *,
        album: str | None = None,
        artwork_url: str | None = None,
    ) -> QueueEntry | None:
        """Earliest staged/upcoming occurrence matching this observation.

        Consuming in order is what makes A→A→B and A→B→A highlight the
        correct occurrence. Returns None when nothing matches (caller
        then appends a fresh played occurrence).
        """
        label = (title or "").strip()
        if not label and not track_id and not (playlist_id and playlist_position is not None):
            return None
        # Re-observation of the current entry only enriches it.
        current = self.current
        if current is not None and current.matches(title, artist, track_id, playlist_id, playlist_position):
            current.enrich(artist=artist, album=album, track_id=track_id or None, artwork_url=artwork_url)
            return current
        for entry in self.entries:
            if entry.state == EntryState.PLAYED:
                continue
            if entry.matches(title, artist, track_id, playlist_id, playlist_position):
                entry.enrich(artist=artist, album=album, track_id=track_id or None, artwork_url=artwork_url)
                return self.mark_playing(entry)
        return None

    def observe_playing(self, title: str, artist: str = "", track_id: str = "", **kwargs) -> QueueEntry | None:
        """Consume a matching occurrence, else append a new played one."""
        if not (title or "").strip():
            return None
        found = self.consume_next_matching(title, artist, track_id=track_id, **kwargs)
        if found is not None:
            return found
        entry = self.add_track(
            title,
            artist,
            track_id=track_id or None,
            album=kwargs.get("album"),
            artwork_url=kwargs.get("artwork_url"),
            source=kwargs.get("source", "page"),
            state=EntryState.PLAYED,
        )
        if entry is not None:
            self.mark_playing(entry)
        return entry

    # -- editing ------------------------------------------------------------

    def remove(self, entry_id: str) -> bool:
        for i, entry in enumerate(self.entries):
            if entry.entry_id == entry_id:
                del self.entries[i]
                if self.current_entry_id == entry_id:
                    self.current_entry_id = None
                return True
        return False

    def clear_upcoming(self) -> int:
        """Drop staged/upcoming entries after the anchor; keeps played+current."""
        anchor = self._anchor_index()
        kept: list[QueueEntry] = []
        removed = 0
        for i, entry in enumerate(self.entries):
            if entry.state != EntryState.PLAYED and i > anchor and entry.entry_id != self.current_entry_id:
                removed += 1
                continue
            kept.append(entry)
        self.entries = kept
        return removed

    def clear(self) -> None:
        self.entries.clear()
        self.current_entry_id = None
        self._past.clear()

    def move(self, entry_id: str, new_index: int) -> bool:
        for i, entry in enumerate(self.entries):
            if entry.entry_id == entry_id:
                target = max(0, min(len(self.entries) - 1, int(new_index)))
                self.entries.insert(target, self.entries.pop(i))
                return True
        return False

    def move_up(self, entry_id: str) -> bool:
        for i, entry in enumerate(self.entries):
            if entry.entry_id == entry_id:
                return self.move(entry_id, i - 1) if i > 0 else False
        return False

    def move_down(self, entry_id: str) -> bool:
        for i, entry in enumerate(self.entries):
            if entry.entry_id == entry_id:
                return self.move(entry_id, i + 1) if i < len(self.entries) - 1 else False
        return False

    def shuffle_upcoming(self, seed: int | None = None) -> int:
        """Shuffle staged/upcoming entries after the anchor (current stays)."""
        anchor = self._anchor_index()
        tail = [e for i, e in enumerate(self.entries) if i > anchor and e.state != EntryState.PLAYED]
        if len(tail) < 2:
            return 0
        shuffled = list(tail)
        random.Random(seed).shuffle(shuffled)
        head = self.entries[: anchor + 1]
        played_after = [e for e in self.entries[anchor + 1:] if e.state == EntryState.PLAYED]
        self.entries = head + played_after + shuffled
        self.shuffle = True
        return len(shuffled)

    # -- navigation semantics (page executes; model predicts) ---------------

    def next_entry(self) -> QueueEntry | None:
        """Entry the page would advance to under the repeat mode (prediction).

        Repeat-one returns the current entry; repeat-all wraps to the
        first unplayed/staged entry after exhausting the tail; off
        returns None at the end. This is a prediction for UI display —
        the page player remains the authority.
        """
        if self.repeat_mode == RepeatMode.ONE and self.current is not None:
            return self.current
        upcoming = self.upcoming()
        if upcoming:
            return upcoming[0]
        if self.repeat_mode == RepeatMode.ALL and self.entries:
            for entry in self.entries:
                if entry.entry_id != self.current_entry_id:
                    return entry
        return None

    def set_repeat_mode(self, mode: RepeatMode | str) -> RepeatMode:
        self.repeat_mode = RepeatMode(mode) if not isinstance(mode, RepeatMode) else mode
        return self.repeat_mode

    def cycle_repeat(self) -> RepeatMode:
        order = [RepeatMode.OFF, RepeatMode.ALL, RepeatMode.ONE]
        self.repeat_mode = order[(order.index(self.repeat_mode) + 1) % len(order)]
        return self.repeat_mode
