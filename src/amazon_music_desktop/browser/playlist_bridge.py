"""Bridge for fetching the user's Amazon Music playlists and their songs.

Like ``player_bridge``, everything here is read-only JavaScript against the
page DOM: the page is never mutated from Python (see the architecture note
there — touching the page's player DOM correlated with playback teardowns).

Two probes run against whatever page is loaded (the visible view for the
playlists index, an offscreen ``QWebEnginePage`` for individual playlists so
queuing a playlist never disturbs the page that is playing):

* ``PLAYLISTS_PROBE_JS`` scrapes playlist cards/links (name + absolute href)
  from a playlists index page.
* ``PLAYLIST_SONGS_PROBE_JS`` scrapes the track rows of a playlist page into
  ``{title, artist}`` items.
* ``PLAY_FIRST_SONG_JS`` clicks the first track row (or, as a fallback, the
  playlist header's play button outside the docked player strip) so a
  double-clicked playlist starts playing its first song.

All probes return JSON strings because QtWebEngine 6.11 delivers only
primitive values from ``runJavaScript``; the ``parse_*`` functions accept
both the JSON string and a plain dict (for stacks/tests that deliver dicts).
Amazon's internals differ per build, so selectors follow several naming
conventions; an empty result simply means "unavailable".
"""

from __future__ import annotations

import json
from typing import Any

from .navigation import NavigationDecision, classify_url

_MAX_PLAYLISTS = 60
MAX_PLAYLIST_SONGS = 500

# Scrape playlist entries (name + href) from a playlists index page. The
# index link itself ("/my/playlists") is skipped so only real playlists are
# listed. Anchors win because el.href is absolute; card containers refine
# the name when the anchor text is noisy.
PLAYLISTS_PROBE_JS = (
    "(function(){"
    "var items=[];var seen={};"
    "var anchors=document.querySelectorAll('a[href*=\"/playlists/\"]');"
    "for(var i=0;i<anchors.length&&items.length<" + str(_MAX_PLAYLISTS) + ";i++){"
    "var a=anchors[i];"
    "var href='';"
    "try{href=a.href||a.getAttribute('href')||'';}catch(e){href=a.getAttribute('href')||'';}"
    "if(!href)continue;"
    "var path=href.split('?')[0].split('#')[0].replace(/\\/+$/,'');"
    "if(!/\\/playlists\\/.+/.test(path))continue;"
    "if(seen[href])continue;"
    "var name=(a.getAttribute('aria-label')||a.textContent||'').replace(/\\s+/g,' ').trim();"
    "var card=null;"
    "try{card=a.closest('[data-testid*=\"playlist\" i]');}catch(e){}"
    "if(card){"
    "var n=(card.getAttribute('aria-label')||card.textContent||'').replace(/\\s+/g,' ').trim();"
    "if(n.length>name.length)name=n;}"
    "if(!name||name.length>120)continue;"
    "seen[href]=1;"
    "items.push({name:name.slice(0,80),href:href});"
    "}"
    "return JSON.stringify({items:items});"
    "})()"
)

# Scrape the track rows of a playlist page into {title, artist} items.
# Title/artist child elements are preferred; the row's aria-label/text is
# the fallback. Each playlist occurrence keeps its own position.
_PLAYLIST_ROW_SELECTORS = (
    '[data-testid*="track" i],'
    '[data-testid*="song" i],'
    '[data-testid*="musicRow" i],'
    '[data-testid*="playQueueItem" i],'
    'li[role="row"]'
)

# The substring selectors also match nested children of a row (a row's
# title/artist spans carry "track"/"song" in their own testids), which
# would queue the same song several times as partial rows. Keep only the
# outermost matching element of each row subtree.
_ROWS_TOPMOST_JS = (
    "var rows=document.querySelectorAll(__SEL__);"
    "var top=[];"
    "for(var i=0;i<rows.length;i++){"
    "var p=rows[i].parentElement;"
    "if(p&&p.closest(__SEL__))continue;"
    "top.push(rows[i]);}"
    "rows=top;"
)


def _topmost_rows_js() -> str:
    return _ROWS_TOPMOST_JS.replace("__SEL__", json.dumps(_PLAYLIST_ROW_SELECTORS))


# Choose the scrollable ancestor serving the most track rows. Ignore
# independent carousels and scroll only the selected container.
_PLAYLIST_CONTAINER_JS = """
var mainRows = rows.filter(row => row.closest('main,[role=main]'));
if (mainRows.length) rows = mainRows;
var root = document.scrollingElement;
var counts = new Map();
for (const row of rows) {
    var parent = row.parentElement;
    while (parent && parent !== root) {
        if (parent.clientHeight > 0 && parent.scrollHeight > parent.clientHeight &&
            /^(auto|scroll|overlay)$/.test(getComputedStyle(parent).overflowY)) break;
        parent = parent.parentElement;
    }
    parent = parent || root;
    counts.set(parent, (counts.get(parent) || 0) + 1);
}
var container = root;
for (const [candidate, count] of counts) {
    if (count > (counts.get(container) || 0)) container = candidate;
}
var origin = container === root ? 0 : container.getBoundingClientRect().top;
"""


PLAYLIST_SONGS_PROBE_JS = (
    "(function(){"
    + _topmost_rows_js()
    + _PLAYLIST_CONTAINER_JS
    + "function txt(el){return ((el&&el.textContent)||'').replace(/\\s+/g,' ').trim();}"
    "var items=[];var total=0;"
    "for(var i=0;i<rows.length&&items.length<" + str(MAX_PLAYLIST_SONGS + 1) + ";i++){"
    "var r=rows[i];"
    "if(container!==root&&!container.contains(r))continue;"
    "var rect=r.getBoundingClientRect();"
    "if(rect.width<40||rect.height<16)continue;"
    "var t=r.querySelector('[data-testid*=\"title\" i],[data-testid*=\"name\" i],[class*=\"title\" i],[class*=\"Title\" i]');"
    "var a=r.querySelector('[data-testid*=\"artist\" i],[data-testid*=\"subtitle\" i],[class*=\"artist\" i],[class*=\"Artist\" i],[class*=\"secondary\" i]');"
    "var title=t?txt(t):'';"
    "var artist=a?txt(a):'';"
    "if(!title){"
    "var label=(r.getAttribute('aria-label')||'').replace(/\\s+/g,' ').trim();"
    "if(label){var parts=label.split(/\\s+[—–-]\\s+/);title=parts[0].slice(0,80);artist=(parts[1]||'').slice(0,80);}"
    "else{title=txt(r).slice(0,80);}}"
    "title=(title||'').slice(0,80);artist=(artist||'').slice(0,80);"
    "if(!title)continue;"
    "var index=r.getAttribute('aria-posinset')||r.getAttribute('data-index')||r.getAttribute('aria-rowindex');"
    "var offset=Math.round(rect.top-origin+container.scrollTop);"
    "var position=index===null?'offset:'+offset+':'+Math.round(rect.left):'index:'+index;"
    "var link=r.querySelector('a[href*=\"/tracks/\"],a[href*=\"/songs/\"]');"
    "var trackId=r.getAttribute('data-track-id')||(link&&link.getAttribute('href'))||'';"
    "var grid=r.closest('[aria-rowcount]');"
    "var size=Number(r.getAttribute('aria-setsize')||(grid&&grid.getAttribute('aria-rowcount')));"
    "if(Number.isSafeInteger(size)&&size>total)total=size;"
    "items.push({title:title,artist:artist,position:position,track_id:trackId});"
    "}"
    "var atEnd=container.scrollTop+container.clientHeight>=container.scrollHeight-2;"
    "return JSON.stringify({items:items,total:total,at_end:atEnd,href:location.href});"
    "})()"
)

PLAYLIST_SCROLL_JS = (
    "(function(){"
    + _topmost_rows_js()
    + _PLAYLIST_CONTAINER_JS
    + "container.scrollTop+=Math.max(1,Math.floor(container.clientHeight*0.75));"
    "})()"
)


# Shared click helper (same event fan-out as player_bridge so React-style
# handlers react, not only .click()).
_CLICK_EL = (
    "var opt={bubbles:true,cancelable:true,composed:true};"
    "try{el.dispatchEvent(new PointerEvent('pointerdown',opt));}catch(e){}"
    "try{el.dispatchEvent(new MouseEvent('mousedown',opt));}catch(e){}"
    "try{el.click();}catch(e){}"
    "try{el.dispatchEvent(new PointerEvent('pointerup',opt));}catch(e){}"
    "try{el.dispatchEvent(new MouseEvent('mouseup',opt));}catch(e){}"
)

# Click the first track row of a playlist page so playback starts on the
# first song. Rows inside the docked player strip (bottom DOCK_PX of the
# viewport) are never clicked. Fallback: the header play button, again
# excluding the docked strip.
PLAY_FIRST_SONG_JS = (
    "(function(){"
    "var dock=__DOCK__;"
    + _topmost_rows_js()
    + "for(var i=0;i<rows.length;i++){"
    "var r=rows[i];var rect=r.getBoundingClientRect();"
    "if(rect.width<40||rect.height<20)continue;"
    "if(rect.top<0||rect.bottom>window.innerHeight-dock+8)continue;"
    "var btn=r.querySelector('button[data-testid*=\"play\" i],button[aria-label*=\"Écouter\" i],button[aria-label*=\"Play\" i]');"
    "var el=btn||r;"
    "__CLICK__"
    "return 'row:'+i;"
    "}"
    "var btns=document.querySelectorAll('button[data-testid*=\"play\" i],button[aria-label*=\"Écouter\" i],button[aria-label*=\"Play\" i],button[aria-label*=\"Lecture\" i]');"
    "for(var i=0;i<btns.length;i++){"
    "var b=btns[i];var r2=b.getBoundingClientRect();"
    "if(r2.width<24||r2.height<24)continue;"
    "if(r2.bottom>window.innerHeight-dock+8)continue;"
    "var el=b;"
    "__CLICK__"
    "return 'playbtn';"
    "}"
    "return '';"
    "})()"
).replace("__CLICK__", _CLICK_EL)


def play_first_song_js(dock_px: int = 110) -> str:
    """Return JS that starts playing the first song of the loaded playlist page."""
    return PLAY_FIRST_SONG_JS.replace("__DOCK__", str(max(0, int(dock_px))))


def parse_playlists_result(result: Any) -> list[dict[str, str]] | None:
    """Normalize the playlists-scrape payload to [{name, href}], or None."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, TypeError):
            return None
    if not isinstance(result, dict):
        return None
    items = result.get("items")
    if not isinstance(items, list):
        return None
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        href = item.get("href")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(href, str) or not href.strip():
            continue
        # Scraped hrefs flow into page loads / external opens downstream:
        # only trusted https URLs are usable playlist targets.
        if classify_url(href.strip()) != NavigationDecision.ALLOW:
            continue
        out.append({"name": name.strip(), "href": href.strip()})
    return out


def parse_playlist_songs_result(result: Any) -> list[dict[str, str]] | None:
    """Normalize the playlist-songs payload to [{title, artist}], or None."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except (ValueError, TypeError):
            return None
    if not isinstance(result, dict):
        return None
    items = result.get("items")
    if not isinstance(items, list):
        return None
    out: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = item.get("title")
        artist = item.get("artist")
        if not isinstance(title, str) or not title.strip():
            continue
        song = {"title": title.strip(), "artist": artist.strip() if isinstance(artist, str) else ""}
        for key in ("position", "track_id"):
            value = item.get(key)
            if isinstance(value, str) and value:
                song[key] = value
        out.append(song)
    return out


def order_playlist_songs(songs: list[dict[str, str]]) -> list[dict[str, str]]:
    """Order collected songs by their scraped row position.

    Scroll-batch probes append rows as they render, so arrival order is
    *usually* playlist order — but a re-rendered virtualized list can
    revisit rows out of order. Positions are ``index:<aria-posinset>``
    or ``offset:<px>:<left>``; when every song carries the same kind,
    sort numerically (index 2 before index 10 — a string sort would
    invert them). Mixed/unparseable positions keep arrival order
    (stable), since the two scales are not comparable.
    """
    parsed: list[tuple[str, int]] = []
    for song in songs:
        position = str(song.get("position") or "")
        kind, _, number = position.partition(":")
        try:
            value = int(number.split(":", 1)[0])
        except ValueError:
            return list(songs)
        if kind not in ("index", "offset"):
            return list(songs)
        parsed.append((kind, value))
    if len({kind for kind, _ in parsed}) > 1:
        return list(songs)
    return [song for _, song in sorted(zip(parsed, songs), key=lambda pair: pair[0][1])]


def parse_playlist_probe(result: Any) -> tuple[list[dict[str, str]], int | None, bool, str]:
    """Decode a track snapshot and its scroll position and count metadata."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            result = None
    if not isinstance(result, dict):
        return [], None, False, ""
    total = result.get("total")
    href = result.get("href")
    return (
        parse_playlist_songs_result(result) or [],
        total if type(total) is int and total > 0 else None,
        result.get("at_end") is True,
        href if isinstance(href, str) else "",
    )
