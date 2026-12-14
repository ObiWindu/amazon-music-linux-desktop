"""Right-side queue panel: mirrors (never replaces) the page player.

Playback authority and scope
-----------------------------
The Amazon page player is the only thing that actually plays audio, and
its queue is implicit: clicking a track/playlist in the page sets the
context the page's Next/Previous then walk. There is no page API to
append an arbitrary track to that queue, so this panel does **not**
claim to control playback order:

* Rows tagged ``upcoming`` mirror the page's own up-next scrape
  (``set_upcoming``) — that is the real order the page will play.
* Rows tagged ``staged`` are a *preview* added by the user (single-click
  a playlist, or the playlist context seeded when playback starts on a
  playlist page). Staged rows do not make the page play anything; a
  staged row becomes ``played`` only when the page actually starts
  playing that song (consuming the earliest matching staged entry).
* The ``played`` history is what actually played this session; the
  current played row is highlighted.

Double-clicking a playlist is the one path that drives playback: it
navigates the visible page to the playlist and clicks its first song,
after which the page's own context plays the rest.

Identity
--------
Every row carries a structured entry (uid, title, artist, track_id,
album, state) in its ``UserRole`` data. Matching is by that identity —
track_id when both sides have one, else title+artist — never by
searching row text for a title. Consequences the old text matching got
wrong, now correct:

* Same title, different (known) artist = a different song: new row.
* A repeated song in a playlist keeps separate staged rows, and
  playback consumes them in order (earliest unconsumed first).
* Artist metadata arriving a poll late upgrades the current row
  instead of duplicating it; a *different* known artist does not.
"""

from __future__ import annotations

import json
import random

from PySide6.QtCore import QPointF, QRect, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QPainter, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
)

from ..player.queue_manager import EntryState, QueueManager

ACCENT = "#7c6af7"
ROW_BACKGROUND = "#31324a"
MAX_ROWS = 500

_ENTRY_ROLE = Qt.ItemDataRole.UserRole


def _play_icon() -> QIcon:
    """Small filled play triangle marking the now-playing row."""
    pixmap = QPixmap(12, 12)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(ACCENT))
    painter.drawPolygon(
        QPolygonF([QPointF(2.0, 1.5), QPointF(11.0, 6.0), QPointF(2.0, 10.5)])
    )
    painter.end()
    return QIcon(pixmap)


def track_label(title: str, artist: str = "") -> str:
    """Return the single-line label for a song, or "" when not a song."""
    text = (title or "").strip()
    if not text:
        return ""
    artist = (artist or "").strip()
    return f"{text} — {artist}" if artist else text


def _norm(value: str) -> str:
    return (value or "").strip().casefold()


def _same_song(
    entry_title: str,
    entry_artist: str,
    entry_track_id: str,
    title: str,
    artist: str,
    track_id: str,
) -> bool:
    """Identity match between a stored entry and a fresh observation.

    track_id decides when both sides carry one. Otherwise title must
    match and artists must not conflict: an artist missing on either
    side is "unknown yet" (metadata can arrive a poll late), while two
    different known artists are different songs even with equal titles.
    """
    if track_id and entry_track_id:
        return track_id == entry_track_id
    if _norm(title) != _norm(entry_title):
        return False
    if artist and entry_artist:
        return _norm(artist) == _norm(entry_artist)
    return True


class _QueueDelegate(QStyledItemDelegate):
    """Two-line queue rows: title (bold when current) over artist, with a
    row number at the right. Item text stays the single-line label, so
    songs()/entries() and the identity logic are unchanged; this only
    affects painting. Falls back to default painting without an entry.
    """

    ROW_HEIGHT = 48

    def __init__(self, panel, parent=None):
        super().__init__(parent)
        self._panel = panel

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        hint.setHeight(self.ROW_HEIGHT)
        return hint

    def paint(self, painter, option, index):
        panel = self._panel
        item = panel.list.item(index.row()) if panel.list is not None else None
        entry = panel._entry(item) if item is not None else None
        if entry is None:
            super().paint(painter, option, index)
            return
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        is_current = entry.get("uid") is not None and entry.get("uid") == panel._current_uid
        if is_current:
            painter.fillRect(rect, QColor("#31324a"))
        elif option.state & QStyle.State_Selected:
            bg = QColor(ACCENT)
            bg.setAlpha(46)
            painter.fillRect(rect, bg)
        elif option.state & QStyle.State_MouseOver:
            painter.fillRect(rect, QColor("#2e2847"))
        # row number (muted, right-aligned)
        painter.setFont(QFont("Sans", 9))
        painter.setPen(QColor("#8d84b8"))
        painter.drawText(
            rect.adjusted(0, 0, -10, 0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            str(index.row() + 1),
        )
        text_rect = rect.adjusted(26 if is_current else 10, 5, -34, -5)
        title = str(entry.get("title") or item.text())
        artist = str(entry.get("artist") or "")
        title_font = QFont("Sans", 10)
        title_font.setBold(is_current)
        if entry.get("state") == "staged":
            title_font.setItalic(True)
        painter.setFont(title_font)
        painter.setPen(QColor(ACCENT) if is_current else QColor("#e8e4ff"))
        metrics = painter.fontMetrics()
        shown_title = metrics.elidedText(title, Qt.TextElideMode.ElideRight, max(10, text_rect.width()))
        if artist:
            painter.drawText(text_rect.x(), text_rect.y() + metrics.ascent(), shown_title)
            sub_font = QFont("Sans", 9)
            painter.setFont(sub_font)
            painter.setPen(QColor("#b8aee6"))
            sub_metrics = painter.fontMetrics()
            shown_artist = sub_metrics.elidedText(artist, Qt.TextElideMode.ElideRight, max(10, text_rect.width()))
            painter.drawText(text_rect.x(), text_rect.y() + metrics.ascent() + 4 + sub_metrics.ascent(), shown_artist)
        else:
            painter.drawText(text_rect.x(), text_rect.center().y() + metrics.ascent() // 2, shown_title)
        if is_current and not item.icon().isNull():
            item.icon().paint(painter, QRect(6, rect.center().y() - 6, 12, 12))
        painter.restore()


class QueuePanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("queuePanel")
        self.setMinimumWidth(264)
        self.setMaximumWidth(380)
        self.setStyleSheet("background: #211d33; border-left: 1px solid #3d365e;")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 16, 10, 16)
        header_row = QHBoxLayout()
        header = QLabel("Queue")
        header.setObjectName("queueHeader")
        header.setStyleSheet("color: #c4b5fd; font-size: 16px; font-weight: bold;")
        header.setToolTip(
            "Mirrors the Amazon page player. Staged songs are a preview — "
            "they play only when started in the page (double-click a playlist)."
        )
        header_row.addWidget(header)
        header_row.addStretch(1)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setObjectName("queueClearButton")
        self.clear_btn.setToolTip("Clear the queue and return to page-scrape mode")
        self.clear_btn.clicked.connect(self._on_clear_clicked)
        header_row.addWidget(self.clear_btn)
        layout.addLayout(header_row)
        self.subtitle = QLabel("Mirrors the Amazon page player")
        self.subtitle.setObjectName("queueSubtitle")
        self.subtitle.setStyleSheet("color: #8d84b8; font-size: 11px;")
        self.subtitle.setWordWrap(True)
        layout.addWidget(self.subtitle)
        tools_row = QHBoxLayout()
        self.clear_upcoming_btn = QPushButton("Clear next")
        self.clear_upcoming_btn.setObjectName("queueClearUpcomingButton")
        self.clear_upcoming_btn.setToolTip("Remove staged/upcoming tracks (keeps the playing track and history)")
        self.clear_upcoming_btn.clicked.connect(self.clear_upcoming)
        self.shuffle_btn = QPushButton("Shuffle")
        self.shuffle_btn.setObjectName("queueShuffleButton")
        self.shuffle_btn.setToolTip("Shuffle only the tracks after the current one")
        self.shuffle_btn.clicked.connect(lambda: self.shuffle_upcoming())
        tools_row.addWidget(self.clear_upcoming_btn)
        tools_row.addWidget(self.shuffle_btn)
        tools_row.addStretch(1)
        layout.addLayout(tools_row)
        self.note = QLabel("No songs yet — press play")
        self.note.setObjectName("queueNote")
        self.note.setStyleSheet("color: #b8aee6; font-size: 11px;")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.list = QListWidget()
        self.list.setObjectName("queueList")
        self.list.setStyleSheet(
            "background: #221d38; color: #e8e4ff; border: none; outline: none;"
        )
        self.list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_context_menu)
        self.list.setItemDelegate(_QueueDelegate(self, self.list))
        self.list.setUniformItemSizes(True)
        self.list.installEventFilter(self)
        try:
            self.list.model().rowsMoved.connect(lambda *_a: self._after_reorder())
        except Exception:
            pass
        layout.addWidget(self.list, 1)
        # Pure-Python mirror of the rows (player.queue_manager); kept in
        # sync after every mutation so ordering logic is testable without Qt.
        self.queue_manager = QueueManager()
        self._current_uid: int | None = None
        # Kept for callers/debug that read the last current label; row
        # identity itself is the entry uid above, never this string.
        self._current_key = ""
        self._manual = False
        self._queue_notice = ""
        self._next_uid = 1
        self._bold = QFont()
        self._bold.setBold(True)
        self._staged_font = QFont()
        self._staged_font.setItalic(True)
        self._play_icon = _play_icon()
        self._row_background = QColor(ROW_BACKGROUND)
        self._accent = QColor(ACCENT)
        self._sync_note()

    # -- entry helpers -------------------------------------------------

    def _entry(self, item: QListWidgetItem) -> dict | None:
        raw = item.data(_ENTRY_ROLE)
        if isinstance(raw, str) and raw:
            try:
                data = json.loads(raw)
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
        return None

    def _store_entry(self, item: QListWidgetItem, entry: dict) -> None:
        item.setData(_ENTRY_ROLE, json.dumps(entry))

    def _make_item(self, title: str, artist: str = "", track_id: str = "",
                   album: str = "", state: str = "upcoming", position: str = "") -> QListWidgetItem:
        label = track_label(title, artist)
        item = QListWidgetItem(label)
        entry = {
            "uid": self._next_uid,
            "title": (title or "").strip(),
            "artist": (artist or "").strip(),
            "track_id": track_id or "",
            "album": album or "",
            "state": state,
            "position": position or "",
        }
        self._next_uid += 1
        self._store_entry(item, entry)
        item.setToolTip(
            f"{label} (staged preview — not played yet)" if state == "staged" else label
        )
        if state == "staged":
            item.setFont(QFont(self._staged_font))
        return item

    def _update_item_text(self, item: QListWidgetItem, entry: dict) -> None:
        label = track_label(entry["title"], entry["artist"])
        if item.text() != label:
            item.setText(label)
            item.setToolTip(label if entry["state"] != "staged" else f"{label} (staged preview — not played yet)")

    def _current_item(self) -> QListWidgetItem | None:
        if self._current_uid is None:
            return None
        for index in range(self.list.count()):
            item = self.list.item(index)
            entry = self._entry(item)
            if entry is not None and entry.get("uid") == self._current_uid:
                return item
        return None

    def _current_row_index(self) -> int | None:
        item = self._current_item()
        return None if item is None else self.list.row(item)

    def entries(self) -> list[dict]:
        """Structured rows: uid/title/artist/track_id/state/current/label."""
        result = []
        for index in range(self.list.count()):
            item = self.list.item(index)
            entry = self._entry(item) or {"title": item.text(), "artist": "", "track_id": "", "state": "upcoming"}
            result.append(
                {
                    "uid": entry.get("uid"),
                    "title": entry.get("title", ""),
                    "artist": entry.get("artist", ""),
                    "track_id": entry.get("track_id", ""),
                    "state": entry.get("state", "upcoming"),
                    "current": entry.get("uid") is not None and entry.get("uid") == self._current_uid,
                    "label": item.text(),
                }
            )
        return result

    def _find_unplayed(self, title: str, artist: str, track_id: str) -> QListWidgetItem | None:
        """Earliest staged/upcoming entry matching this identity, if any."""
        for index in range(self.list.count()):
            item = self.list.item(index)
            entry = self._entry(item)
            if entry is None or entry.get("state") not in ("staged", "upcoming"):
                continue
            if _same_song(entry.get("title", ""), entry.get("artist", ""), entry.get("track_id", ""), title, artist, track_id):
                return item
        return None

    def _consume(self, item: QListWidgetItem, title: str, artist: str, track_id: str, album: str) -> None:
        """Mark a staged/upcoming entry as actually playing now."""
        entry = self._entry(item)
        if entry is None:
            return
        if artist and not entry.get("artist"):
            entry["artist"] = artist
        if track_id and not entry.get("track_id"):
            entry["track_id"] = track_id
        if album and not entry.get("album"):
            entry["album"] = album
        entry["state"] = "played"
        self._store_entry(item, entry)
        self._update_item_text(item, entry)
        self._current_uid = entry.get("uid")
        self._current_key = item.text()

    # -- playback observation ------------------------------------------

    def on_track(self, title: str, artist: str = "", track_id: str = "", album: str = "") -> None:
        """Record the song the page player is on (called every poll tick).

        Re-reporting the current song only re-affirms its entry. A
        staged/upcoming entry with this identity is consumed (that is
        the moment a preview row becomes actual playback); anything
        else appends a new played row — an encore is a distinct row.
        """
        title = (title or "").strip()
        artist = (artist or "").strip()
        label = track_label(title, artist)
        if not label:
            return
        current = self._current_item()
        if current is not None:
            entry = self._entry(current)
            if entry is not None and _same_song(
                entry.get("title", ""), entry.get("artist", ""), entry.get("track_id", ""), title, artist, track_id
            ):
                # Same song re-observed: adopt artist/track_id/album
                # that arrived late, never append a duplicate row.
                changed = False
                if artist and entry.get("artist") != artist:
                    entry["artist"], changed = artist, True
                if track_id and entry.get("track_id") != track_id:
                    entry["track_id"], changed = track_id, True
                if album and entry.get("album") != album:
                    entry["album"], changed = album, True
                if changed:
                    self._store_entry(current, entry)
                    self._update_item_text(current, entry)
                    self._current_key = current.text()
                self._highlight_current()
                return
        pending = self._find_unplayed(title, artist, track_id)
        if pending is not None:
            self._consume(pending, title, artist, track_id, album)
            self._highlight_current()
            self._sync_note()
            return
        item = self._make_item(title, artist, track_id, album, state="played")
        self.list.addItem(item)
        created = self._entry(item)  # just stored by _make_item
        self._current_uid = created.get("uid") if created is not None else None
        self._current_key = label
        self._trim_rows()
        self._highlight_current()
        self.list.scrollToBottom()
        self._sync_note()

    def _trim_rows(self) -> None:
        """Bound session growth: drop oldest non-current rows past MAX_ROWS."""
        while self.list.count() > MAX_ROWS:
            current = self._current_row_index()
            drop = 0 if current != 0 else 1
            item = self.list.takeItem(drop)
            del item

    def _on_clear_clicked(self) -> None:
        self.clear_history()
        self.set_manual_queue(False)

    def add_song(self, title: str, artist: str = "") -> None:
        self.on_track(title, artist)

    def set_manual_queue(self, manual: bool) -> None:
        """Switch between page-scrape mode and staged-preview mode.

        In staged (manual) mode the page's up-next scrape
        (``set_upcoming``) is a no-op so preview rows are never wiped
        by the poll. Staged rows remain a preview until the page
        actually plays them — see the module docstring.
        """
        self._manual = bool(manual)

    @property
    def manual_queue(self) -> bool:
        return self._manual

    def add_songs(self, songs) -> int:
        """Append songs as *staged* preview rows (e.g. a clicked playlist).

        Accepts labels (str), ``(title, artist)`` pairs, or
        ``{"title", "artist", "track_id", "position"}`` dicts. Each
        occurrence gets its own entry — a song repeated in a playlist
        occupies repeated rows, consumed in order as the page plays
        them. Staged rows never move the current highlight by
        themselves. Returns the number of tracks accepted.
        """
        added = 0
        for song in songs:
            title = artist = track_id = album = position = ""
            if isinstance(song, dict):
                title = str(song.get("title") or "")
                artist = str(song.get("artist") or "")
                track_id = str(song.get("track_id") or "")
                album = str(song.get("album") or "")
                position = str(song.get("position") or "")
            elif isinstance(song, (tuple, list)):
                parts = list(song) + ["", ""]
                title, artist = str(parts[0] or ""), str(parts[1] or "")
            else:
                title = str(song or "")
            if not track_label(title, artist):
                continue
            if self.list.count() >= MAX_ROWS:
                break
            self.list.addItem(self._make_item(title, artist, track_id, album, state="staged", position=position))
            added += 1
        if added:
            self._highlight_current()
            self.list.scrollToBottom()
            self._sync_note()
        return added

    def _highlight_current(self) -> QListWidgetItem | None:
        """Mark the current entry — bold, accent-colored text, tinted row
        background and a play icon — and reset every other row (staged
        rows keep their italic preview styling). Never scrolls."""
        current_uid = self._current_uid
        target = None
        for index in range(self.list.count()):
            row = self.list.item(index)
            entry = self._entry(row)
            if current_uid is not None and entry is not None and entry.get("uid") == current_uid:
                target = row
                row.setFont(self._bold)
                row.setForeground(self._accent)
                row.setBackground(self._row_background)
                row.setIcon(self._play_icon)
            else:
                row.setFont(QFont(self._staged_font) if entry and entry.get("state") == "staged" else QFont())
                row.setData(Qt.ItemDataRole.ForegroundRole, None)
                row.setData(Qt.ItemDataRole.BackgroundRole, None)
                row.setIcon(QIcon())
        return target

    def has_songs(self) -> bool:
        return self.list.count() > 0

    def set_note(self, note: str) -> None:
        self.note.setText(note or "")
        self.note.setVisible(bool(note))

    def set_queue_notice(self, notice: str) -> None:
        self._queue_notice = notice
        self._sync_note()

    def _sync_note(self) -> None:
        self._sync_queue_manager()
        if self.has_songs():
            self.set_note(self._queue_notice)
        else:
            self.set_note("No songs yet — press play")

    def _sync_queue_manager(self) -> None:
        """Rebuild the pure-Python QueueManager mirror from the list rows."""
        manager = getattr(self, "queue_manager", None)
        if manager is None:
            return
        manager.clear()
        for index in range(self.list.count()):
            item = self.list.item(index)
            entry = self._entry(item) or {}
            state_name = str(entry.get("state") or "upcoming")
            try:
                state = EntryState(state_name)
            except ValueError:
                state = EntryState.UPCOMING
            created = manager.add_track(
                str(entry.get("title") or item.text()),
                str(entry.get("artist") or ""),
                track_id=str(entry.get("track_id") or "") or None,
                album=str(entry.get("album") or "") or None,
                source="playlist" if state == EntryState.STAGED else "page",
                state=state,
            )
            if created is not None:
                # Keep the panel uid as the manager entry id (as text) so
                # panel <-> manager identities line up for callers.
                created.entry_id = str(entry.get("uid")) if entry.get("uid") is not None else created.entry_id
                if entry.get("uid") is not None and entry.get("uid") == self._current_uid:
                    manager.current_entry_id = created.entry_id

    def _after_reorder(self) -> None:
        self._highlight_current()
        self._sync_note()

    def eventFilter(self, obj, event) -> bool:
        if (
            obj is self.list
            and event.type() == event.Type.KeyPress
            and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
            and self.remove_selected()
        ):
            return True
        return super().eventFilter(obj, event)

    # -- row operations (spec 5.7) ------------------------------------------

    def _selected_row(self) -> int:
        return self.list.currentRow()

    def remove_entry(self, uid) -> bool:
        for index in range(self.list.count()):
            entry = self._entry(self.list.item(index))
            if entry is not None and entry.get("uid") == uid:
                return self._remove_at(index)
        return False

    def _remove_at(self, index: int) -> bool:
        if index < 0 or index >= self.list.count():
            return False
        entry = self._entry(self.list.item(index))
        if entry is not None and entry.get("uid") == self._current_uid:
            self._current_uid = None
            self._current_key = ""
        item = self.list.takeItem(index)
        del item
        self._highlight_current()
        self._sync_note()
        return True

    def remove_selected(self) -> bool:
        return self._remove_at(self._selected_row())

    def move_selected(self, delta: int) -> bool:
        row = self._selected_row()
        target = row + int(delta)
        if row < 0 or target < 0 or target >= self.list.count():
            return False
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)
        self._after_reorder()
        return True

    def clear_upcoming(self) -> int:
        """Remove staged/upcoming rows (keeps current + played history)."""
        removed = 0
        for index in range(self.list.count() - 1, -1, -1):
            entry = self._entry(self.list.item(index))
            if entry is None or entry.get("uid") == self._current_uid:
                continue
            if entry.get("state") in ("staged", "upcoming"):
                item = self.list.takeItem(index)
                del item
                removed += 1
        if removed:
            self._highlight_current()
            self._sync_note()
        return removed

    def shuffle_upcoming(self, seed: int | None = None) -> int:
        """Shuffle staged/upcoming rows after the current/last-played anchor."""
        anchor = self._current_row_index()
        if anchor is None:
            anchor = -1
            for index in range(self.list.count()):
                entry = self._entry(self.list.item(index))
                if entry is not None and entry.get("state") == "played":
                    anchor = index
        tail_indexes = [
            i for i in range(anchor + 1, self.list.count())
            if (self._entry(self.list.item(i)) or {}).get("state") in ("staged", "upcoming")
        ]
        if len(tail_indexes) < 2:
            return 0
        items = [self.list.item(i) for i in tail_indexes]
        for i in sorted(tail_indexes, reverse=True):
            self.list.takeItem(i)
        random.Random(seed).shuffle(items)
        insert_at = anchor + 1
        # Reinsert preserving positions of any played rows in the tail:
        # anchor+1 onward is rebuilt as played rows first (original order),
        # then the shuffled upcoming rows.
        played_after = []
        pos = anchor + 1
        while pos < self.list.count():
            entry = self._entry(self.list.item(pos))
            if entry is not None and entry.get("state") == "played":
                played_after.append(self.list.takeItem(pos))
            else:
                break
        for item in played_after:
            self.list.insertItem(insert_at, item)
            insert_at += 1
        for item in items:
            self.list.insertItem(insert_at, item)
            insert_at += 1
        self._after_reorder()
        return len(items)

    def _show_context_menu(self, pos) -> None:
        index = self.list.indexAt(pos)
        row = index.row() if index.isValid() else self._selected_row()
        if row < 0:
            return
        self.list.setCurrentRow(row)
        item = self.list.item(row)
        entry = self._entry(item) or {}
        menu = QMenu(self)
        play_next = menu.addAction("Play next")
        play_next.setEnabled(False)
        play_next.setToolTip(
            "Amazon's page player owns its queue — staged tracks play only "
            "when started in the page (double-click a playlist)."
        )
        menu.addAction("Move up", lambda: self.move_selected(-1))
        menu.addAction("Move down", lambda: self.move_selected(1))
        menu.addSeparator()
        menu.addAction("Remove", lambda: self.remove_selected())

        def copy_info() -> None:
            title = str(entry.get("title") or item.text())
            artist = str(entry.get("artist") or "")
            text = f"{title} — {artist}".strip(" —") if artist else title
            clipboard = QGuiApplication.clipboard()
            if clipboard is not None:
                clipboard.setText(text)

        menu.addAction("Copy track information", copy_info)
        menu.addSeparator()
        menu.addAction("Clear upcoming", lambda: self.clear_upcoming())
        menu.addAction("Shuffle upcoming", lambda: self.shuffle_upcoming())
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def set_upcoming(self, songs: list[str]) -> None:
        """Replace the contents with the page's *real* up-next queue.

        An empty scrape keeps history. An identical scrape is a no-op
        (only the highlight is re-applied). The current entry keeps its
        uid across rebuilds when the scrape contains its identity, so
        the next poll tick re-affirms it instead of duplicating it.
        In staged (manual) mode the scrape never replaces the list.
        """
        if self._manual:
            return
        rows = [str(song).strip() for song in songs if str(song).strip()]
        if not rows:
            return  # no usable scrape; keep whatever songs were tracked
        current_labels = [self.list.item(i).text() for i in range(self.list.count())]
        if current_labels == rows:
            self._highlight_current()
            self._sync_note()
            return
        current_entry = None
        current_item = self._current_item()
        current_text = current_item.text() if current_item is not None else ""
        if current_item is not None:
            current_entry = self._entry(current_item)
        preserved_uid: int | None = None
        self.list.clear()
        for text in rows:
            title, _, artist = text.partition("—")
            title, artist = title.strip(), artist.strip()
            item = self._make_item(title, artist, state="upcoming")
            if (
                preserved_uid is None
                and current_entry is not None
                and _same_song(
                    current_entry.get("title", ""), current_entry.get("artist", ""), "", title, artist, ""
                )
            ):
                entry = self._entry(item)  # just stored by _make_item
                if entry is not None:
                    entry["uid"] = current_entry["uid"]
                    entry["state"] = "played"
                    if current_entry.get("artist") and not entry.get("artist"):
                        entry["artist"] = current_entry["artist"]
                    # Keep the scrape's exact text: rewriting it here (e.g.
                    # adding an artist the scrape lacks) would make the
                    # next identical scrape look changed and rebuild.
                    self._store_entry(item, entry)
                    preserved_uid = entry["uid"]
            self.list.addItem(item)
        self._current_uid = preserved_uid
        if preserved_uid is None and current_text:
            # Current song not in the page queue scrape: keep its label
            # for reference but no row is highlighted until the next
            # observed track (which appends or consumes a row).
            self._current_key = current_text
        target = self._highlight_current()
        if target is not None:
            self.list.scrollToItem(target)
        else:
            self.list.scrollToTop()
        self._sync_note()

    def songs(self) -> list[str]:
        result = []
        for row in range(self.list.count()):
            result.append(self.list.item(row).text())
        return result

    def clear_history(self) -> None:
        self._queue_notice = ""
        self.list.clear()
        self._current_uid = None
        self._current_key = ""
        self._sync_note()

    def clear_queue(self) -> None:
        """Empty the panel (double-click on a playlist clears it)."""
        self.clear_history()
