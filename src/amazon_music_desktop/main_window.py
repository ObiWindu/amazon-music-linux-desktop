"""Main application window (Amazon Music-like shell)."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .browser.download_policy import default_download_dir, safe_filename, validate_destination
from .browser.navigation import NavigationDecision, NavigationPolicy
from .browser.playback_diagnostics import PlaybackDiagnostics
from .browser.playback_monitor import PLAYBACK_MONITOR_JS, PlaybackMonitor, PlaybackState
from .browser.player_bridge import (
    NOW_PLAYING_PROBE_JS,
    QUEUE_PROBE_JS,
    parse_probe_result,
    parse_queue_result,
    player_action_js,
    seek_js,
    volume_js,
)
from .browser.playlist_bridge import (
    MAX_PLAYLIST_SONGS,
    PLAYLIST_SCROLL_JS,
    PLAYLIST_SONGS_PROBE_JS,
    PLAYLISTS_PROBE_JS,
    order_playlist_songs,
    parse_playlist_probe,
    parse_playlists_result,
    play_first_song_js,
)
from .browser.profile import ProfileManager
from .integrations.mpris import MprisService
from .services.configuration import ConfigService
from .services.desktop_integration import create_tray, tray_available
from .services.logging_service import get_logger
from .ui.design_system import ThemeManager, build_qss, resolve_theme
from .ui.now_playing import NowPlayingWidget
from .ui.player_bar import PlayerBar
from .ui.queue_panel import QueuePanel
from .ui.settings_page import SettingsPage

log = get_logger("main_window")

# Toggle buttons whose local checked state must track the page: a click
# flips the button optimistically, and a missed page action flips it back
# so the bar never claims a mode the page did not take.
_TOGGLE_BUTTON_ATTRS = {"shuffle": "shuffle_btn", "repeat": "repeat_btn"}

# Client-side ("soft") navigation for the Amazon SPA. A full view.load()
# reloads the document and tears down the page's media element, which stops
# playback and reboots the SPA (so a route like the favorites filter never
# sticks). Pushing the URL and dispatching popstate lets the SPA's own
# router render the route inside the same document, so the player keeps
# playing. Only a target that cannot be pushed same-origin falls back to a
# full load.
_SOFT_NAV_JS = (
    "(function(){"
    "var target=__URL__;"
    "try{"
    "var u=new URL(target,location.href);"
    "if(u.origin!==location.origin)return 'cross-origin';"
    "if(location.href===u.href)return 'same';"
    "history.pushState(history.state,'',u.href);"
    "window.dispatchEvent(new PopStateEvent('popstate',{state:history.state}));"
    "return location.href===u.href?'pushed':'failed';"
    "}catch(e){return 'error';}"
    "})()"
)


@dataclass
class PlaylistResult:
    songs: list[dict[str, str]] = field(default_factory=list)
    total: int | None = None
    partial: bool = False

    def queue_summary(self, added: int) -> str:
        total = self.total or len(self.songs)
        if total > added:
            return (
                f"Loaded {added} of {total} tracks queued "
                f"({added} of {total} tracks queued). Additional tracks are available."
            )
        if self.partial:
            return f"{added} tracks queued (playlist incomplete)"
        return f"{added} tracks queued"


PlaylistCallback = Callable[[PlaylistResult], None]


@dataclass
class PlaylistFetch:
    href: str
    callbacks: list[PlaylistCallback]
    request_id: int = 0
    attempts: int = 0
    songs: dict[str, dict[str, str]] = field(default_factory=dict)
    total: int | None = None
    stable_end: bool = False


class WebPage(QWebEnginePage):
    def __init__(self, profile, policy, diagnostics=None, parent=None):
        super().__init__(profile, parent)
        self.policy = policy
        self.diagnostics = diagnostics

    def javaScriptConsoleMessage(self, level, message, line, source):
        log.info("JS console: %s %s (line %s)", level, message, line)
        diagnostics = self.diagnostics
        if diagnostics is not None and level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
            diagnostics.record_console_error(message, source=source, line=line)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        decision = self.policy.decide(url.toString())
        if decision == NavigationDecision.BLOCK:
            log.warning("blocked navigation: %s", url.toString()[:120])
            return False
        if decision == NavigationDecision.EXTERNAL:
            try:
                subprocess.Popen(["xdg-open", url.toString()])
            except Exception as exc:
                log.warning("xdg-open failed: %s", exc)
            return False
        return True

    def createWindow(self, window_type):
        return None


def _theme_icon(*names: str):
    """First available freedesktop/KDE icon from *names*, else a null icon."""
    from PySide6.QtGui import QIcon

    for name in names:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
    return QIcon()


def _sidebar_button(text: str, tooltip: str, *icon_names: str) -> QPushButton:
    """Sidebar nav button: theme icon + label, styled via #navButton QSS.

    In the collapsed rail the label is blanked by _apply_sidebar_state
    and the icon remains, with the tooltip carrying the name.
    """
    b = QPushButton(text)
    b.setObjectName("navButton")
    b.setToolTip(tooltip)
    b.setAccessibleName(text)
    b.setFlat(True)
    b.setMinimumHeight(36)
    icon = _theme_icon(*icon_names) if icon_names else _theme_icon()
    if not icon.isNull():
        b.setIcon(icon)
        b.setIconSize(QSize(18, 18))
    b.setCheckable(True)
    return b


class _BrowserHost(QWidget):
    """Hosts the web view so the page's bottom-docked player bar never shows.

    The view is sized taller than the host (host height + DOCK_PX). The page
    viewport is therefore taller than the visible area, so Amazon's
    bottom-docked player bar is laid out below the host rect. Qt clips child
    widgets to their parent, so that strip is never painted and never
    receives input, while the page keeps a fully functional player: no CSS,
    DOM, or layout interference — the native bottom bar is the only player
    surface visible and clickable in the app window.
    """

    DOCK_PX = 110

    def __init__(self, view: QWidget, parent: QWidget | None = None):
        super().__init__(parent)
        self._view = view
        view.setParent(self)
        view.move(0, 0)
        view.resize(self.width(), self.height() + self.DOCK_PX)
        view.show()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._view.resize(self.width(), self.height() + self.DOCK_PX)


class MainWindow(QMainWindow):
    def __init__(self, config_service: ConfigService, profile_manager: ProfileManager, profile, parent=None):
        super().__init__(parent)
        self.config_service = config_service
        self.profile_manager = profile_manager
        self.profile = profile
        self.policy = NavigationPolicy()

        self.setWindowTitle("Amazon Music Desktop")
        self.setMinimumSize(QSize(1000, 640))
        self._last_dur = 0.0
        self._track_key: tuple[str, str] = ("", "")
        self._poll_count = 0
        self._track_title = ""
        self._track_artist = ""
        self._encrypted_noted_at = 0.0
        self._last_media_session_state = ""
        # playlist fetching state: an offscreen page loads playlist URLs so
        # queuing a playlist never navigates (or stops playback on) the
        # visible view. A token guards against stale async results.
        self._fetch_pending: PlaylistFetch | None = None
        self._fetch_queue: list[tuple[str, PlaylistCallback]] = []
        self._playlist_song_cache: dict[str, PlaylistResult] = {}
        self._queued_playlist_urls: set[str] = set()
        self._pending_play_href = ""
        self._play_first_armed = False
        self._play_first_done = False
        self._site_data_clearing = False
        self._renderer_crashes: list[float] = []
        self._fetch_seq = 0
        self._last_confirmed = False
        # responsive state (spec 5.2): user preference vs width-forced hiding
        self._queue_pref = bool(getattr(config_service.config, "queue_visible", True))
        self._queue_auto_hidden = False
        self._sidebar_auto_collapsed = False
        self._sidebar_user_collapsed = False

        # playback observability (remediation spec 3): the monitor normalizes
        # browser media events, the diagnostics collector classifies failures.
        self.playback_diagnostics = PlaybackDiagnostics()
        self.monitor = PlaybackMonitor(on_state_changed=self._on_playback_state_changed)

        # Final layout is assembled below in one pass (sidebar + stack +
        # queue panel on top, player bar beneath) — no throwaway centrals.

        # sidebar
        sidebar = QFrame()
        self.sidebar_frame = sidebar
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(200)
        sidebar.setStyleSheet("background: #211d33; border-right: 1px solid #3d365e;")
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(10, 16, 10, 16)
        sb_layout.setSpacing(4)

        title = QLabel("Aurora Music")
        self.sidebar_title = title
        title.setStyleSheet("color: #c4b5fd; font-size: 16px; font-weight: bold; padding: 8px;")
        sb_layout.addWidget(title)
        subtitle = QLabel("Amazon Music for Linux")
        self.sidebar_subtitle = subtitle
        subtitle.setStyleSheet("color: #8d84b8; font-size: 11px; padding: 0 8px;")
        sb_layout.addWidget(subtitle)

        self.now_playing = NowPlayingWidget()
        sb_layout.addWidget(self.now_playing)

        def section_label(text: str) -> QLabel:
            label = QLabel(text)
            label.setStyleSheet("color: #8d84b8; font-size: 10px; font-weight: bold; padding: 8px 8px 2px;")
            sb_layout.addWidget(label)
            return label

        self._sidebar_section_labels = [section_label("DISCOVER")]
        # Text-only labels: colorful emoji glyphs clash with the purple
        # theme (same rule as the vector transport icons in player_bar).
        self.btn_home = _sidebar_button("Home", "Home", "go-home")
        self.btn_search = _sidebar_button("Search", "Search (Ctrl+F)", "system-search", "edit-find")
        sb_layout.addWidget(self.btn_home)
        sb_layout.addWidget(self.btn_search)

        self._sidebar_section_labels.append(section_label("YOUR MUSIC"))
        self.btn_library = _sidebar_button("Library", "Library", "library", "folder-music")
        self.btn_playlists = _sidebar_button("Playlists", "Playlists — fetches and lists your playlists below", "view-media-playlist", "folder-music")
        sb_layout.addWidget(self.btn_library)
        sb_layout.addWidget(self.btn_playlists)

        # user playlists fetched from the page, shown below the Playlists
        # button. Single click queues all songs, double click clears the
        # queue, queues the playlist and plays its first song.
        self.playlist_list = QListWidget()
        self.playlist_list.setObjectName("playlistList")
        self.playlist_list.setVisible(False)
        self.playlist_list.setMaximumHeight(180)
        sb_layout.addWidget(self.playlist_list)

        self.btn_favorites = _sidebar_button("Favorites", "Favorites", "starred", "favorite")
        sb_layout.addWidget(self.btn_favorites)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet("color: #b8aee6; font-size: 11px; padding: 4px 8px;")
        self.status_label.setWordWrap(True)
        sb_layout.addWidget(self.status_label)

        sb_layout.addStretch()

        self.btn_settings = _sidebar_button("Settings", "Settings", "preferences-system", "settings")
        self.btn_diagnostics = _sidebar_button("Diagnostics", "Diagnostics", "utilities-system-monitor", "dialog-information")
        self.btn_queue = _sidebar_button("Queue", "Toggle queue panel (Ctrl+Shift+Q)", "view-list", "media-playlist")
        sb_layout.addWidget(self.btn_settings)
        sb_layout.addWidget(self.btn_diagnostics)
        sb_layout.addWidget(self.btn_queue)

        # stacked content
        self.stack = QStackedWidget()

        # browser page: the view is docked with its bottom strip (where the
        # page's own player bar renders) outside the visible window area.
        self.view = QWebEngineView()
        self.page = WebPage(self.profile, self.policy, self.playback_diagnostics, self.view)
        self.view.setPage(self.page)
        self.browser_page = _BrowserHost(self.view)
        self.stack.addWidget(self.browser_page)

        # The offscreen playlist fetcher is created later, once the central
        # widget exists (see the layout assembly below).

        # settings page
        self.settings_page = SettingsPage(self.config_service.config)
        self.stack.addWidget(self.settings_page)

        # bottom bar: native player with animated transport controls. The
        # page's own player bar stays docked out of view; the native bar
        # mirrors it and drives it through browser.player_bridge.
        self.player_bar = PlayerBar(self)
        self.player_bar.play_btn.clicked.connect(lambda: self._player_js("toggle"))
        self.player_bar.prev_btn.clicked.connect(lambda: self._player_js("previous"))
        self.player_bar.next_btn.clicked.connect(lambda: self._player_js("next"))
        self.player_bar.shuffle_btn.clicked.connect(lambda: self._player_js("shuffle"))
        self.player_bar.repeat_btn.clicked.connect(lambda: self._player_js("repeat"))
        self.player_bar.volume_changed.connect(self._set_player_volume)
        self.player_bar.muted_changed.connect(self._set_player_muted)
        self.player_bar.seek_requested.connect(self._apply_player_seek)
        self.player_bar.queue_toggle_requested.connect(self.toggle_queue)

        # Assemble the final central layout once: top row (sidebar +
        # stack + right queue panel) above the bottom player bar.
        self.queue_panel = QueuePanel()
        self.queue_panel.clear_btn.clicked.connect(lambda: self._queued_playlist_urls.clear())
        self.queue_panel.setVisible(self._queue_pref)
        central = QWidget(self)
        self.setCentralWidget(central)
        outer_layout = QVBoxLayout(central)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        # Slim header: sidebar toggle, centered search field, queue and
        # settings ghost buttons. Branding lives in the sidebar only.
        header = QFrame()
        header.setObjectName("appHeader")
        header.setStyleSheet("background: #211d33; border-bottom: 1px solid #3d365e;")
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(8, 5, 8, 5)
        header_row.setSpacing(6)
        self.btn_sidebar_toggle = QPushButton("Menu")
        self.btn_sidebar_toggle.setObjectName("sidebarToggleButton")
        self.btn_sidebar_toggle.setToolTip("Collapse or expand the sidebar (Ctrl+B)")
        self.btn_sidebar_toggle.setAccessibleName("Toggle sidebar")
        toggle_icon = _theme_icon("sidebar-expand", "open-menu", "view-sidebar")
        if not toggle_icon.isNull():
            self.btn_sidebar_toggle.setIcon(toggle_icon)
            self.btn_sidebar_toggle.setIconSize(QSize(18, 18))
        self.btn_sidebar_toggle.clicked.connect(self.toggle_sidebar)
        header_row.addWidget(self.btn_sidebar_toggle)
        header_row.addStretch(1)
        self.header_search_btn = QPushButton("Search Amazon Music…")
        self.header_search_btn.setObjectName("headerSearchButton")
        self.header_search_btn.setToolTip("Search Amazon Music (Ctrl+F)")
        self.header_search_btn.setAccessibleName("Search")
        self.header_search_btn.setMinimumWidth(320)
        self.header_search_btn.setMaximumWidth(560)
        search_icon = _theme_icon("system-search", "edit-find")
        if not search_icon.isNull():
            self.header_search_btn.setIcon(search_icon)
            self.header_search_btn.setIconSize(QSize(16, 16))
        self.header_search_btn.clicked.connect(self._focus_search)
        header_row.addWidget(self.header_search_btn, 2)
        header_row.addStretch(1)
        self.header_queue_btn = QPushButton("Queue")
        self.header_queue_btn.setObjectName("headerQueueButton")
        self.header_queue_btn.setCheckable(True)
        self.header_queue_btn.setToolTip("Toggle queue panel (Ctrl+Shift+Q)")
        self.header_queue_btn.setAccessibleName("Toggle queue panel")
        queue_icon = _theme_icon("view-list", "media-playlist")
        if not queue_icon.isNull():
            self.header_queue_btn.setIcon(queue_icon)
            self.header_queue_btn.setIconSize(QSize(18, 18))
        self.header_queue_btn.clicked.connect(self.toggle_queue)
        header_row.addWidget(self.header_queue_btn)
        self.header_settings_btn = QPushButton("Settings")
        self.header_settings_btn.setObjectName("headerSettingsButton")
        self.header_settings_btn.setToolTip("Settings (Ctrl+,)")
        self.header_settings_btn.setAccessibleName("Open settings")
        settings_icon = _theme_icon("preferences-system", "settings")
        if not settings_icon.isNull():
            self.header_settings_btn.setIcon(settings_icon)
            self.header_settings_btn.setIconSize(QSize(18, 18))
        self.header_settings_btn.clicked.connect(self.show_settings)
        header_row.addWidget(self.header_settings_btn)
        outer_layout.addWidget(header)

        top_row = QWidget()
        tr = QHBoxLayout(top_row)
        tr.setContentsMargins(0, 0, 0, 0)
        tr.setSpacing(0)
        tr.addWidget(sidebar)
        tr.addWidget(self.stack, 1)
        tr.addWidget(self.queue_panel)

        outer_layout.addWidget(top_row, 1)
        outer_layout.addWidget(self.player_bar)

        # Offscreen playlist fetcher: a second WebEngine view that loads
        # playlist pages through the shared (authenticated) profile without
        # navigating the visible view, so queuing a playlist can never stop
        # playback. It must NOT be a view-less QWebEnginePage or a hidden
        # view: those report a 0x0 viewport, and the SPA's virtualized
        # track list renders no rows at zero height — the songs probe then
        # finds nothing and the fetch always fails ("No songs found").
        # Instead the fetcher host is a child of the central widget, sized
        # 1280x900 and lowered behind the visible layout (covered, but
        # shown): Chromium gives it a real viewport while the user never
        # sees it. Hidden again between fetches.
        self._fetcher_host = QWidget(central)
        self._fetcher_host.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._fetcher_host.resize(1280, 900)
        self._fetcher_view = QWebEngineView(self._fetcher_host)
        self._fetcher_view.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._fetcher_view.resize(1280, 900)
        self._fetcher_view.move(0, 0)
        self._fetcher_page = WebPage(self.profile, self.policy, None, self._fetcher_view)
        self._fetcher_view.setPage(self._fetcher_page)
        self._fetcher_host.lower()
        self._fetcher_host.hide()

        # web settings
        ws = self.page.settings()
        ws.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        ws.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        ws.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, False)
        ws.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        # The native bar drives the page's media element programmatically;
        # without this QtWebEngine blocks play() outside a user gesture.
        ws.setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)

        # signals
        self.view.urlChanged.connect(self._on_url_changed)

        self._np_timer = QTimer(self)
        self._np_timer.timeout.connect(self._poll_now_playing)
        self._np_timer.start(1000)
        self.view.loadStarted.connect(self._on_load_started)
        self.view.loadProgress.connect(self._on_load_progress)
        self.view.loadFinished.connect(self._on_load_finished)
        self.page.renderProcessTerminated.connect(self._on_render_terminated)
        self.profile.downloadRequested.connect(self._on_download_requested)

        # desktop integration: MPRIS after the page and widgets exist. On
        # systems without a session bus the service simply stays unregistered.
        self.mpris = MprisService(self)

        # wire
        self.btn_home.clicked.connect(lambda: self._nav("home"))
        self.btn_search.clicked.connect(lambda: self._nav("search"))
        self.btn_library.clicked.connect(lambda: self._nav("library"))
        self.btn_playlists.clicked.connect(self.show_playlists)
        self.playlist_list.itemClicked.connect(self._on_playlist_clicked)
        self.playlist_list.itemDoubleClicked.connect(self._on_playlist_double_clicked)
        self.btn_favorites.clicked.connect(lambda: self._nav("favorites"))
        self.btn_settings.clicked.connect(self.show_settings)
        self.btn_diagnostics.clicked.connect(self.show_diagnostics)
        self.btn_queue.clicked.connect(self.toggle_queue)
        self._wire_settings_page(self.settings_page)

        self._setup_tray()
        self._setup_shortcuts()
        self._sync_queue_toggles()
        self._apply_responsive(self.width())
        self._apply_theme(self.config_service.config.theme)

        cfg = self.config_service.config
        url = cfg.last_url or cfg.homepage_url
        if not url:
            url = self.config_service.region_url()
        self.view.load(QUrl(url))
        self._set_active(self.btn_home)

    def _set_active(self, btn):
        for b in (self.btn_home, self.btn_search, self.btn_library, self.btn_playlists, self.btn_favorites):
            b.setChecked(b is btn)

    def _region_base(self) -> str:
        return self.config_service.config.homepage_url.rstrip("/")

    def _nav(self, section: str):
        base = self._region_base()
        mapping = {
            "home": base + "/",
            "search": base + "/search",
            "library": base + "/my/library",
            "playlists": base + "/my/playlists",
            "favorites": base + "/my/music?filter=FAVORITES",
        }
        url = mapping.get(section, base + "/")
        self._soft_navigate(url)
        self._set_active({
            "home": self.btn_home, "search": self.btn_search, "library": self.btn_library,
            "playlists": self.btn_playlists, "favorites": self.btn_favorites,
        }[section])
        self.stack.setCurrentWidget(self.browser_page)

    def _soft_navigate(self, url: str) -> None:
        """Navigate the SPA without a document reload so playback never stops.

        Sidebar buttons (Home/Search/Library/Playlists/Favorites) must not
        interrupt the current song: a full ``view.load()`` destroys the
        page's media element. The URL is pushed and a popstate dispatched so
        the page's own router renders the route in the same document. Only a
        target that cannot be pushed same-origin falls back to a full load.
        """
        if self.current_url() == url:
            return
        js = _SOFT_NAV_JS.replace("__URL__", json.dumps(url))
        try:
            self.view.page().runJavaScript(
                js, lambda result, u=url: self._on_soft_nav_result(u, result)
            )
        except Exception as exc:
            log.warning("soft navigation failed to start: %s", exc)
            self.view.load(QUrl(url))

    def _on_soft_nav_result(self, url: str, result) -> None:
        if result in ("pushed", "same"):
            return
        log.info("soft navigation to %s returned %r; falling back to full load", url, result)
        self.view.load(QUrl(url))

    def show_settings(self):
        self.stack.setCurrentWidget(self.settings_page)
        self._set_active(self.btn_settings)

    def show_diagnostics(self):
        from .ui.diagnostics_dialog import DiagnosticsDialog
        DiagnosticsDialog(
            self,
            playback_diagnostics=self.playback_diagnostics,
            developer_diagnostics=self.config_service.config.developer_diagnostics,
        ).exec()

    def _playback_diagnostics_report(self) -> str:
        """Assemble the full, redacted diagnostic report (spec 5)."""
        from .ui.diagnostics_dialog import DiagnosticsDialog
        return DiagnosticsDialog(
            self,
            playback_diagnostics=self.playback_diagnostics,
            developer_diagnostics=self.config_service.config.developer_diagnostics,
        ).build_report()

    def _copy_playback_report(self) -> None:
        try:
            QApplication.clipboard().setText(self._playback_diagnostics_report())
            self.status_label.setText("Diagnostic report copied")
        except Exception as exc:
            log.warning("copy diagnostic report failed: %s", exc)

    def _open_troubleshooting(self) -> None:
        from .ui.diagnostics_dialog import find_troubleshooting_doc

        doc = find_troubleshooting_doc()
        if doc is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(doc)))
        else:
            self.status_label.setText("Documentation not found: TROUBLESHOOTING.md")

    def toggle_queue(self):
        visible = not self.queue_panel.isVisible()
        self._queue_pref = visible
        self._queue_auto_hidden = False
        self.queue_panel.setVisible(visible)
        self._sync_queue_toggles()
        try:
            self.config_service.config.queue_visible = visible
            self.config_service.save()
        except Exception as exc:
            log.debug("persisting queue visibility failed: %s", exc)

    def _sync_queue_toggles(self) -> None:
        visible = self.queue_panel.isVisible()
        for btn in (getattr(self, "btn_queue", None), getattr(self, "header_queue_btn", None)):
            if btn is not None:
                btn.blockSignals(True)
                btn.setChecked(visible)
                btn.blockSignals(False)
        bar = getattr(self, "player_bar", None)
        if bar is not None:
            bar.set_queue_open(visible)

    def toggle_sidebar(self):
        if self._sidebar_auto_collapsed and not getattr(self, "_sidebar_force_expanded", False):
            self._sidebar_force_expanded = True
            self._sidebar_user_collapsed = False
        elif getattr(self, "_sidebar_force_expanded", False):
            self._sidebar_force_expanded = False
            self._sidebar_user_collapsed = True
        else:
            self._sidebar_user_collapsed = not self._sidebar_user_collapsed
        self._apply_sidebar_state()

    def _apply_sidebar_state(self) -> None:
        collapsed = (self._sidebar_user_collapsed or self._sidebar_auto_collapsed) and not getattr(
            self, "_sidebar_force_expanded", False
        )
        sidebar = getattr(self, "sidebar_frame", None)
        if sidebar is None:
            return
        sidebar.setFixedWidth(64 if collapsed else 200)
        buttons = (
            getattr(self, "btn_home", None), getattr(self, "btn_search", None),
            getattr(self, "btn_library", None), getattr(self, "btn_playlists", None),
            getattr(self, "btn_favorites", None), getattr(self, "btn_settings", None),
            getattr(self, "btn_diagnostics", None), getattr(self, "btn_queue", None),
        )
        for btn in buttons:
            if btn is None:
                continue
            text = btn.property("fullText") or btn.text()
            if text and not btn.property("fullText"):
                btn.setProperty("fullText", text)
            btn.setText("" if collapsed else str(btn.property("fullText")))
        for label in getattr(self, "_sidebar_section_labels", []):
            label.setVisible(not collapsed)
        for widget_name in ("sidebar_title", "sidebar_subtitle", "now_playing", "playlist_list", "status_label"):
            widget = getattr(self, widget_name, None)
            if widget is not None and widget_name != "playlist_list":
                widget.setVisible(not collapsed)
        if collapsed and hasattr(self, "playlist_list"):
            self.playlist_list.setVisible(False)
        elif hasattr(self, "playlist_list") and self.playlist_list.count() > 0:
            self.playlist_list.setVisible(True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._apply_responsive(self.width())

    def _apply_responsive(self, width: int) -> None:
        # Queue panel: auto-hide below 1150px, restore preference above.
        if width < 1150:
            if self.queue_panel.isVisible() and not self._queue_auto_hidden:
                self._queue_auto_hidden = True
                self.queue_panel.setVisible(False)
                self._sync_queue_toggles()
        elif self._queue_auto_hidden:
            self._queue_auto_hidden = False
            self.queue_panel.setVisible(self._queue_pref)
            self._sync_queue_toggles()
        # Sidebar: icon-only below 820px.
        collapsed = width < 820
        if collapsed != self._sidebar_auto_collapsed:
            self._sidebar_auto_collapsed = collapsed
            self._apply_sidebar_state()

    def _focus_search(self) -> None:
        self._nav("search")
        QTimer.singleShot(900, self._try_focus_search_input)

    def _try_focus_search_input(self) -> None:
        try:
            self.view.page().runJavaScript(
                "(function(){var el=document.querySelector("
                "'input[type=\"search\"],input[name*=\"search\" i],input[placeholder*=\"Search\" i],"
                "input[placeholder*=\"Rechercher\" i]');"
                "if(el){el.focus();return 'focused';}return '';})()"
            )
        except Exception as exc:
            log.debug("search focus failed: %s", exc)

    def _typing_in_text_widget(self) -> bool:
        from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QTextEdit

        widget = QApplication.focusWidget()
        return isinstance(widget, (QLineEdit, QTextEdit, QPlainTextEdit))

    def _space_toggle(self) -> None:
        from PySide6.QtWidgets import QAbstractButton

        if self._typing_in_text_widget():
            return
        widget = QApplication.focusWidget()
        if isinstance(widget, QAbstractButton):
            return  # let the focused button handle Space itself
        self._player_js("toggle")

    def _escape(self) -> None:
        if self._typing_in_text_widget():
            QApplication.focusWidget().clearFocus()  # type: ignore[union-attr]
            return
        if self.queue_panel.isVisible() and self.width() < 1150:
            self._queue_auto_hidden = True
            self.queue_panel.setVisible(False)
            self._sync_queue_toggles()
            return
        if self.stack.currentWidget() is self.settings_page:
            self.stack.setCurrentWidget(self.browser_page)

    def show_playlists(self):
        """Playlists button: open the playlists page and fetch the list below it."""
        self._nav("playlists")
        # the SPA renders after load; probe a few times until cards appear
        for delay in (1500, 4000, 8000):
            QTimer.singleShot(delay, self._request_playlists)

    def _request_playlists(self):
        """Scrape the user's playlists from the current page into the sidebar list."""
        try:
            self.view.page().runJavaScript(PLAYLISTS_PROBE_JS, self._on_playlists_result)
        except Exception as exc:
            log.warning("playlists probe failed: %s", exc)

    def _on_playlists_result(self, result):
        items = parse_playlists_result(result)
        if items:
            self._set_playlists(items)

    def _set_playlists(self, items) -> None:
        """Rebuild the sidebar playlist list; an unchanged scrape is a no-op."""
        new = [(str(it.get("name") or ""), str(it.get("href") or "")) for it in items]
        current = []
        for index in range(self.playlist_list.count()):
            row = self.playlist_list.item(index)
            current.append((row.text(), row.data(Qt.ItemDataRole.UserRole) or ""))
        if current == new:
            return
        self.playlist_list.clear()
        for name, href in new:
            item = QListWidgetItem(name)
            item.setToolTip(href)
            item.setData(Qt.ItemDataRole.UserRole, href)
            self.playlist_list.addItem(item)
        self.playlist_list.setVisible(bool(new))

    def _on_playlist_clicked(self, item) -> None:
        """Single click on a playlist: add all its songs to the player queue."""
        href = item.data(Qt.ItemDataRole.UserRole) if item is not None else ""
        if not href:
            return
        name = item.text()
        self.status_label.setText(f"Fetching songs of {name}…")
        self._fetch_playlist_songs(
            href, lambda result: self._queue_playlist_songs(name, result, href)
        )

    def _on_playlist_double_clicked(self, item) -> None:
        """Double click: clear the queue, add the playlist, play its first song."""
        href = item.data(Qt.ItemDataRole.UserRole) if item is not None else ""
        if not href:
            return
        name = item.text()
        self.status_label.setText(f"Loading {name}…")
        self._fetch_playlist_songs(href, lambda result: self._play_playlist(name, href, result))

    @staticmethod
    def _is_playlist_url(url: str) -> bool:
        return "/playlists/" in url.split("?")[0].split("#")[0]

    def _maybe_queue_current_playlist(self) -> None:
        """Seed the queue when playback starts on a playlist page."""
        url = self.current_url()
        if not self._is_playlist_url(url) or url in self._queued_playlist_urls:
            return
        name = url.rstrip("/").split("/")[-1] or "playlist"

        def seed_queue(result: PlaylistResult) -> None:
            if self.current_url() == url and url not in self._queued_playlist_urls:
                if result.songs and not self.queue_panel.manual_queue:
                    self.queue_panel.clear_queue()
                # Playback started on this playlist page, so the page's
                # own context will play these songs in this order: the
                # staged rows represent the actual page queue and are
                # consumed one by one as each song starts playing.
                self._queue_playlist_songs(name, result, url)
                if result.songs:
                    self.queue_panel.set_queue_notice("Amazon page playlist — follows page playback")

        self._fetch_playlist_songs(url, seed_queue)

    def _queue_playlist_songs(self, name: str, result: PlaylistResult, href: str = "") -> None:
        """Stage a single-clicked playlist as a *preview* in the panel.

        This does not enqueue anything with the page player: Amazon's
        page queue is implicit (set by clicking in the page), so Next
        keeps following whatever the page is playing. Staged rows turn
        into played rows only if/when the page actually plays them.
        Double-click is the path that drives page playback.
        """
        if not result.songs:
            self.status_label.setText(f"No songs found for {name}")
            return
        self.queue_panel.set_manual_queue(True)
        added = self.queue_panel.add_songs(result.songs)
        if added and href:
            self._queued_playlist_urls.add(href)
        summary = result.queue_summary(added)
        self.queue_panel.set_queue_notice(
            f"{name}: staged preview — page controls playback "
            "(double-click the playlist to play it)"
        )
        self.status_label.setText(f"{name}: {summary} (staged preview)")

    def _play_playlist(self, name: str, href: str, result: PlaylistResult) -> None:
        self.queue_panel.set_manual_queue(True)
        self.queue_panel.clear_queue()
        self._queued_playlist_urls.clear()
        added = self.queue_panel.add_songs(result.songs)
        if added:
            self._queued_playlist_urls.add(href)
        summary = result.queue_summary(added)
        # Unlike a single click, this path drives the visible page to
        # the playlist and clicks its first song below, so these rows
        # are the page's actual playback context (consumed as played).
        self.queue_panel.set_queue_notice(f"{name}: playing via the Amazon page queue")
        self.status_label.setText(f"Playing {name} ({summary})")
        # Playback authority stays the visible page: navigate it to the
        # playlist (soft, so a playing song is not interrupted), then click
        # the first song once the SPA has rendered.
        self._pending_play_href = href
        self._play_first_armed = True
        self._play_first_done = False
        self._soft_navigate(href)

    def _fetch_playlist_songs(self, href: str, callback: PlaylistCallback) -> None:
        """Share in-flight fetches for the same URL and serialize page loads."""
        if self.policy.decide(href) != NavigationDecision.ALLOW:
            callback(PlaylistResult())
            return
        cached = self._playlist_song_cache.get(href)
        if cached is not None:
            callback(cached)
            return
        request = self._fetch_pending
        if request is None:
            self._start_fetch(href, callback)
        elif href == request.href:
            request.callbacks.append(callback)
        else:
            self._fetch_queue.append((href, callback))

    def _start_fetch(self, href: str, callback: PlaylistCallback) -> None:
        self._fetch_seq += 1
        request = PlaylistFetch(href, [callback], request_id=self._fetch_seq)
        self._fetch_pending = request
        try:
            self._fetcher_host.show()
            self._fetcher_view.show()
            self._fetcher_host.lower()
            self._fetcher_page.load(QUrl(href))
        except Exception as exc:
            log.warning("playlist fetch failed to start: %s", exc)
            self._finish_fetch(request, complete=False)
            return
        QTimer.singleShot(900, self, lambda: self._run_fetcher_probe(request))

    _FETCH_MAX_EMPTY_PROBES = 20
    _FETCH_MAX_PROBES = 100

    def _run_fetcher_probe(self, request: PlaylistFetch) -> None:
        if request is not self._fetch_pending:
            return
        request.attempts += 1
        try:
            self._fetcher_page.runJavaScript(
                PLAYLIST_SONGS_PROBE_JS, lambda result: self._on_fetcher_songs(request, result)
            )
        except Exception as exc:
            log.warning("playlist probe failed: %s", exc)
            self._finish_fetch(request, complete=False)

    def _on_fetcher_songs(self, request: PlaylistFetch, result) -> None:
        if request is not self._fetch_pending:
            return
        songs, total, at_end, href = parse_playlist_probe(result)
        expected = QUrl(request.href)
        observed = QUrl(href)
        # A probe can run while the previous document is still displayed.
        if (observed.host(), observed.path().rstrip("/")) != (
            expected.host(), expected.path().rstrip("/")
        ):
            songs, total, at_end = [], None, False

        previous_count = len(request.songs)
        for index, song in enumerate(songs):
            position = song.get("position", str(index))
            request.songs[position] = song
        count = len(request.songs)
        if total is not None:
            request.total = max(request.total or 0, total)
        # Probe the end twice to give a lazily appended batch time to render.
        stable_end = bool(count and at_end and count == previous_count)
        complete = (request.total == count and count > 0) or (
            stable_end and request.stable_end and request.total is None
        )
        request.stable_end = stable_end
        if complete or count > MAX_PLAYLIST_SONGS or (
            count >= MAX_PLAYLIST_SONGS and (request.total or 0) > count
        ):
            self._finish_fetch(request, complete=complete)
            return
        limit = self._FETCH_MAX_PROBES if count else self._FETCH_MAX_EMPTY_PROBES
        if request.attempts >= limit:
            self._finish_fetch(request, complete=False)
            return
        try:
            if songs and not at_end:
                self._fetcher_page.runJavaScript(PLAYLIST_SCROLL_JS)
        except Exception as exc:
            log.warning("playlist scroll failed: %s", exc)
            self._finish_fetch(request, complete=False)
            return
        QTimer.singleShot(450 if songs else 900, self, lambda: self._run_fetcher_probe(request))

    def _finish_fetch(self, request: PlaylistFetch, *, complete: bool) -> None:
        if request is not self._fetch_pending:
            return
        count = len(request.songs)
        result = PlaylistResult(
            order_playlist_songs(list(request.songs.values()))[:MAX_PLAYLIST_SONGS],
            max(request.total, count) if request.total is not None else (count if complete else None),
            not complete or count > MAX_PLAYLIST_SONGS,
        )
        self._fetch_pending = None
        self._fetcher_host.hide()
        reached_cap = (
            len(result.songs) == MAX_PLAYLIST_SONGS
            and max(request.total or 0, count) > MAX_PLAYLIST_SONGS
        )
        if result.songs and (complete or reached_cap):
            self._playlist_song_cache[request.href] = result
        for callback in request.callbacks:
            callback(result)
        while self._fetch_pending is None and self._fetch_queue:
            href, callback = self._fetch_queue.pop(0)
            self._fetch_playlist_songs(href, callback)

    def _try_play_first_song(self) -> None:
        """Click the first song of a double-clicked playlist (retried by timers)."""
        if self._site_data_clearing or not self._play_first_armed or self._play_first_done:
            return
        url = self.current_url()
        if self._pending_play_href and not url.startswith(self._pending_play_href.split("?")[0]):
            self._play_first_armed = False  # user navigated away; give up
            return
        try:
            self.view.page().runJavaScript(
                play_first_song_js(self.browser_page.DOCK_PX), self._on_play_first_result
            )
        except Exception as exc:
            log.warning("play-first-song failed: %s", exc)

    def _on_play_first_result(self, result) -> None:
        if result:
            self._play_first_done = True
            self._play_first_armed = False
            self.playback_diagnostics.record_player_action("playlist-play-first", str(result))

    def _wire_settings_page(self, page) -> None:
        page.apply_btn.clicked.connect(self.apply_settings)
        page.reset_btn.clicked.connect(self.reset_settings)
        page.set_playback_actions(
            run=self.show_diagnostics,
            copy_report=self._copy_playback_report,
            open_docs=self._open_troubleshooting,
        )

    def _apply_theme(self, theme: str) -> None:
        """Apply the configured theme via the design-system ThemeManager.

        Legacy bundled stylesheets load first (widget-specific rules),
        then the token-generated QSS overrides shared colors. The palette
        comes from the same tokens. Fixed dark surfaces with inline
        styles (sidebar, player bar) intentionally stay dark.
        """
        app = QApplication.instance()
        if not isinstance(app, QApplication):
            return
        tokens = resolve_theme(theme)
        manager = ThemeManager(app)
        manager.tokens = tokens
        # Palette from tokens matrices ThemeManager.apply() would set, but
        # keep the file-based QSS layering below.
        from PySide6.QtGui import QColor, QPalette

        palette = QPalette()
        for role, color in (
            (QPalette.ColorRole.Window, tokens.background),
            (QPalette.ColorRole.WindowText, tokens.text_primary),
            (QPalette.ColorRole.Base, tokens.surface_raised),
            (QPalette.ColorRole.AlternateBase, tokens.surface),
            (QPalette.ColorRole.Text, tokens.text_primary),
            (QPalette.ColorRole.Button, tokens.surface_raised),
            (QPalette.ColorRole.ButtonText, tokens.text_primary),
        ):
            palette.setColor(role, QColor(color))
        app.setPalette(palette)
        styles = Path(__file__).resolve().parent / "resources" / "styles"
        qss = ""
        base_qss = styles / "app.qss"
        if base_qss.exists():
            try:
                qss = base_qss.read_text(encoding="utf-8")
            except OSError:
                qss = ""
        if tokens.name == "light":
            light_qss = styles / "app-light.qss"
            if light_qss.exists():
                try:
                    qss += "\n" + light_qss.read_text(encoding="utf-8")
                except OSError:
                    pass
        qss += "\n" + build_qss(tokens)
        app.setStyleSheet(qss)

    def apply_settings(self):
        cfg = self.config_service.config
        self.settings_page.apply_to(cfg)
        self.config_service.save()
        from .services.logging_service import setup_logging

        setup_logging(cfg.diagnostics_verbosity)
        self.resize(cfg.window_width, cfg.window_height)
        self._apply_theme(cfg.theme)
        self._queue_pref = bool(getattr(cfg, "queue_visible", True))
        self._queue_auto_hidden = False
        self.queue_panel.setVisible(self._queue_pref)
        self._sync_queue_toggles()
        self._setup_media_shortcuts()
        self._refresh_tray()
        self.status_label.setText("Settings saved")
        self.stack.setCurrentWidget(self.browser_page)

    def _refresh_tray(self) -> None:
        tray = getattr(self, "tray", None)
        if tray is not None:
            tray.hide()
            tray.deleteLater()
            self.tray = None
        self._setup_tray()

    def reset_settings(self):
        self.config_service.reset()
        cfg = self.config_service.config
        idx = self.stack.indexOf(self.settings_page)
        old_page = self.settings_page
        self.stack.removeWidget(old_page)
        old_page.deleteLater()
        self.settings_page = SettingsPage(cfg)
        self._wire_settings_page(self.settings_page)
        self.stack.insertWidget(idx, self.settings_page)
        self.stack.setCurrentWidget(self.settings_page)
        # re-apply the live effects of the (now default) settings
        from .services.logging_service import setup_logging

        setup_logging(cfg.diagnostics_verbosity)
        self.resize(cfg.window_width, cfg.window_height)
        self._apply_theme(cfg.theme)
        self._setup_media_shortcuts()
        self._refresh_tray()

    def _player_js(self, action: str) -> None:
        js = player_action_js(action, self.browser_page.DOCK_PX)
        if js:
            attr = _TOGGLE_BUTTON_ATTRS.get(action)
            btn = getattr(self.player_bar, attr, None) if attr else None
            if btn is None and action == "toggle":
                btn = self.player_bar.play_btn
            try:
                self.view.page().runJavaScript(
                    js, lambda ok, a=action, b=btn: self._on_action_result(a, ok, b)
                )
            except Exception as exc:
                log.warning("player action %s failed: %s", action, exc)

    def _on_action_result(self, action: str, ok, btn=None) -> None:
        if not ok:
            log.warning("player action %s: no matching control on page", action)
            # observable, and never a false success: the UI state comes from
            # the page probe, not from the action
            self.playback_diagnostics.record_player_action_missed(action)
            if btn is not None and btn.isCheckable():
                # the click already flipped the toggle: flip it back so a
                # missed action never leaves a stale mode lit
                btn.blockSignals(True)
                btn.setChecked(not btn.isChecked())
                btn.blockSignals(False)
            elif btn is not None and action == "toggle" and hasattr(btn, "set_playing"):
                # undo the optimistic play/pause glyph flip from the press
                btn.set_playing(not btn.playing)
            return
        # record which dispatch strategy fired (media toggle, selector,
        # or geometry fallback); playback state still comes from the
        # monitor, so this is observability, not a success claim
        self.playback_diagnostics.record_player_action(action, str(ok))

    def _set_player_volume(self, value: int) -> None:
        try:
            self.view.page().runJavaScript(volume_js(volume=max(0, min(100, value)) / 100))
        except Exception as exc:
            log.warning("volume change failed: %s", exc)

    def _set_player_muted(self, muted: bool) -> None:
        try:
            self.view.page().runJavaScript(volume_js(muted=muted))
        except Exception as exc:
            log.warning("mute toggle failed: %s", exc)

    def _apply_player_seek(self, fraction: float) -> None:
        total = float(self._last_dur)
        if total <= 0:
            log.debug("seek ignored: no track duration yet")
            return
        target = float(max(0.0, min(1.0, fraction))) * total
        try:
            self.view.page().runJavaScript(seek_js(target))
            # MPRIS clients resync from the Seeked signal; the monitor's next
            # probe confirms the actual position.
            if self.mpris is not None:
                self.mpris.emit_seeked(target)
        except Exception as exc:
            log.warning("seek failed: %s", exc)

    def current_url(self) -> str:
        return self.view.url().toString()

    def go_home(self):
        self._nav("home")

    def clear_site_data(self):
        """Sign out by scheduling a wipe for the next startup, then quit.

        The profile/cache directories are NOT deleted here: a live
        QWebEngineProfile still owns that storage and would race the
        deletion or flush saved state back on exit. ProfileManager
        erases them on the next launch, before any profile exists
        (see browser/profile.py). If scheduling the wipe fails, the
        app stays fully usable — timers keep running and no quit
        happens — rather than being left half-broken.
        """
        if self._site_data_clearing:
            return
        reply = QMessageBox.question(
            self,
            "Clear site data",
            "This will sign you out. The app will quit now, and the saved "
            "site data will be erased before the next launch. Continue?",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            self.profile_manager.request_wipe()
        except OSError as exc:
            log.error("clear site data failed: could not schedule wipe: %s", exc)
            self.status_label.setText("Site data NOT cleared — still signed in")
            return
        self._site_data_clearing = True
        self._np_timer.stop()
        # Abort in-flight work against the profile so no pending probe
        # or fetch callback acts during shutdown. Callbacks that are
        # already queued check _fetch_pending / this flag and bail out.
        self._fetch_pending = None
        self._fetch_queue.clear()
        self._play_first_armed = False
        try:
            self._fetcher_view.stop()
        except Exception:
            pass
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _poll_now_playing(self):
        if self._site_data_clearing:
            return
        # Read-only probe of the page player state. The page DOM is never
        # modified from here (see _BrowserHost for player-bar suppression).
        # The media-event monitor is the primary state source; this probe
        # remains as the fallback (remediation spec 3.3).
        self._poll_count = (self._poll_count + 1) % 5
        try:
            self.view.page().runJavaScript(NOW_PLAYING_PROBE_JS, self._on_np_result)
            self.view.page().runJavaScript(PLAYBACK_MONITOR_JS, self._on_monitor_state)
            # In manual-queue mode the page scrape must not replace the
            # user-queued songs; otherwise mirror the page's up-next
            # queue so the panel is never stale, visible or not.
            if self._poll_count == 0 and not self.queue_panel.manual_queue:
                self.view.page().runJavaScript(QUEUE_PROBE_JS, self._on_queue_result)
                # Playlists are scraped on demand (button / playlists-page
                # load), not every 5 s forever.
        except Exception as exc:
            log.warning("now-playing poll failed: %s", exc)
        if self.monitor.detect_stalled():
            # detect_stalled flipped the state to STALLED; the transition is
            # surfaced by _on_playback_state_changed (UI, MPRIS, diagnostics).
            pass

    def _on_monitor_state(self, result) -> None:
        payload = None
        if isinstance(result, str) and result:
            try:
                payload = json.loads(result)
            except ValueError:
                payload = None
        self.monitor.update_from_browser(payload)
        for event in self.monitor.events:
            if event.name == "encrypted" and event.timestamp > self._encrypted_noted_at:
                self._encrypted_noted_at = event.timestamp
                self.playback_diagnostics.note_encrypted_media(event.timestamp)
        # Distinguish browser-claimed PLAYING from position-confirmed
        # playback in the status line (the 1 Hz poll is the only place that
        # observes confirmation flips, which are not state transitions).
        if self.monitor.state == PlaybackState.PLAYING and not self.monitor.confirmed:
            if self.status_label.text() != "Confirming playback…":
                self.status_label.setText("Confirming playback…")
        elif self.status_label.text() == "Confirming playback…":
            self.status_label.setText("")
        # Confirmation flips are not monitor transitions, but MPRIS must
        # stop reporting Stopped->Playing exactly when position advances.
        if self.monitor.confirmed != self._last_confirmed:
            was = self._last_confirmed
            self._last_confirmed = self.monitor.confirmed
            if self.monitor.state == PlaybackState.PLAYING:
                self.player_bar.set_playback_state(
                    "Playing" if self.monitor.confirmed else "Confirming playback…"
                )
                if self.mpris is not None and was != self.monitor.confirmed:
                    self.mpris.update_playback()
        # Media Session corroboration, recorded only on change so the
        # 1 Hz poll does not spam the diagnostics event log.
        session = self.monitor.media_session or {}
        ms_state = str(session.get("playbackState") or "none")
        if ms_state != self._last_media_session_state:
            self._last_media_session_state = ms_state
            self.playback_diagnostics.note_media_session(
                ms_state,
                bool(session.get("title") or session.get("artist") or session.get("album")),
            )

    def _on_queue_result(self, result):
        songs = parse_queue_result(result)
        if songs:
            # The page exposed its *real* up-next queue; that overrides the
            # locally tracked session songs until it goes away again.
            self.queue_panel.set_upcoming(songs)

    def _on_np_result(self, result):
        state = parse_probe_result(result)
        if state is None:
            return
        self._last_dur = float(state["dur"])
        title = state.get("title") or ""
        artist = state.get("artist") or ""
        playing = state["dur"] > 0 and not state["paused"]
        if state["dur"] > 0 and title:
            # Track-only feed: document.title ("Playlist - Amazon Music") and
            # other page-title junk never reach the queue panel. A song that
            # merely *loaded* (paused or not) counts — so the next playing
            # song is automatically added to the player queue as it starts.
            self.queue_panel.on_track(title, artist, album=str(state.get("album") or ""))
        track_key = (title, artist)
        # Artist metadata can arrive a poll after the title (or be absent):
        # same title with a missing/newly-known artist is the same track —
        # refresh the stored artist without restarting the pipeline, a
        # spurious MPRIS track advance, or a playlist re-queue.
        same_track_incomplete_artist = (
            title == self._track_title
            and (not artist or not self._track_artist or artist == self._track_artist)
        )
        if title and same_track_incomplete_artist and self._track_key != ("", ""):
            if artist and not self._track_artist:
                self._track_artist = artist
                self._track_key = track_key
                self.now_playing.set_track(title, artist)
        elif title and track_key != self._track_key:
            self._track_key = track_key
            self._track_title = title
            self._track_artist = artist
            self.now_playing.set_track(title, artist)
            # a new track is being played: the pipeline restarts
            self.playback_diagnostics.note_track_selected()
            if self.mpris is not None:
                self.mpris.advance_track()
            # starting a playlist from the page queues all its songs, not
            # only the one being played
            self._maybe_queue_current_playlist()
        self.player_bar.set_state(state)
        if self.mpris is not None:
            # Mirror toggle/volume evidence from the probe so the desktop
            # never shows state the page does not have (and vice versa).
            sync = getattr(self.mpris, "sync_state", None)
            if sync is not None:
                sync(
                    shuffle=state.get("shuffle"),
                    repeat=state.get("repeat"),
                    volume=(
                        (0.0 if state.get("muted") else state.get("volume"))
                        if state.get("dur", 0) > 0
                        else None
                    ),
                )
        self.now_playing.set_playing(playing)
    def _on_url_changed(self, url):
        current = self.status_label.text()
        if current in ("Playback failed", "Playback stalled", "Confirming playback…") or current.startswith("Loading"):
            return
        self.status_label.setText(url.host())

    def _on_load_started(self):
        self.status_label.setText("Loading\u2026")
        # A new document invalidates media events, positions, and pipeline
        # stages gathered from the previous one; reset both so stale
        # evidence is never attributed to the new page.
        self.monitor.reset(notify=True)
        try:
            self.playback_diagnostics.note_navigation(self.current_url())
        except Exception as exc:
            log.debug("navigation note failed: %s", exc)

    def _on_load_progress(self, progress):
        self.status_label.setText(f"Loading\u2026 {progress}%")

    def _on_load_finished(self, ok):
        if not ok:
            self.playback_diagnostics.note_page_loaded(url=self.current_url(), ok=False)
            self.status_label.setText("Failed to load")
            return
        self.playback_diagnostics.note_page_loaded(url=self.current_url(), ok=True)
        self.status_label.setText("")
        # Attach the read-only media-event instrumentation. Idempotent: the
        # page-side marker guard makes re-injection a no-op, and the SPA's
        # own re-navigations wipe it, so every load re-attaches.
        try:
            self.view.page().runJavaScript(PLAYBACK_MONITOR_JS, self._on_monitor_state)
        except Exception as exc:
            log.warning("playback instrumentation failed: %s", exc)
        if "playlists" in self.current_url():
            # playlists index loaded: scrape the playlist cards into the
            # sidebar list (the SPA renders after loadFinished)
            for delay in (1500, 4000, 8000):
                QTimer.singleShot(delay, self._request_playlists)
        if self._play_first_armed and not self._play_first_done:
            # a playlist was double-clicked: start its first song once the
            # page has rendered (a few retries; a no-op once one attempt
            # lands)
            for delay in (1200, 2800, 5500):
                QTimer.singleShot(delay, self._try_play_first_song)

    _STATE_LABELS: ClassVar[dict[PlaybackState, str]] = {
        PlaybackState.IDLE: "",
        PlaybackState.LOADING: "Loading…",
        PlaybackState.BUFFERING: "Buffering…",
        PlaybackState.PLAY_REQUESTED: "Play requested…",
        PlaybackState.PAUSED: "Paused",
        PlaybackState.STALLED: "Stalled — position not advancing",
        PlaybackState.ERROR: "Playback failed",
        PlaybackState.ENDED: "Ended",
        PlaybackState.UNKNOWN: "",
    }

    def _on_playback_state_changed(self, state) -> None:
        playing = state == PlaybackState.PLAYING
        self.now_playing.set_playing(playing)
        if state == PlaybackState.PLAYING:
            self.player_bar.set_playback_state(
                "Playing" if self.monitor.confirmed else "Confirming playback…"
            )
        else:
            self.player_bar.set_playback_state(self._STATE_LABELS.get(state, ""))
        if self.mpris is not None:
            self.mpris.update_playback()
        diagnostics = self.playback_diagnostics
        if state == PlaybackState.ERROR:
            diagnostics.record_media_error(self.monitor.last_error or "playback failed")
            self.status_label.setText("Playback failed")
        elif state == PlaybackState.STALLED:
            diagnostics.classify("playback stopped progressing")
            self.status_label.setText("Playback stalled")
        elif playing and self.monitor.duration > 0:
            # The page fired 'playing' with a known duration: the decoder is
            # running, which verifies media_decoding_started. audio_output is
            # verified only once the position actually advances — a stream
            # stuck at 0:00 decodes nothing audible.
            diagnostics.note_media_decoding()
            if self.monitor.position > 0:
                diagnostics.note_audio_output()

    def _on_render_terminated(self, status, code):
        self.playback_diagnostics.record_renderer_termination(status, code)
        log.error("render process terminated: status=%s code=%s", status, code)
        # Bounded reload: a persistently crashing page must not produce a
        # modal/reload loop. After 3 terminations within a minute, stop
        # reloading and say so in the status line (no modal dialogs).
        import time as _time

        now = _time.monotonic()
        self._renderer_crashes = [t for t in self._renderer_crashes if now - t < 60.0]
        self._renderer_crashes.append(now)
        if len(self._renderer_crashes) >= 3:
            self.status_label.setText("Renderer keeps crashing — reload stopped. Reload manually (Ctrl+R).")
            return
        self.status_label.setText("Renderer stopped — reloading…")
        QTimer.singleShot(500, lambda: self.view.reload())

    def _on_download_requested(self, download):
        suggested = safe_filename(download.downloadFileName())
        dest_dir = default_download_dir(self.config_service.config.download_dir)
        reply = QMessageBox.question(self, "Download file", f"Download {suggested} to {dest_dir}?")
        if reply != QMessageBox.StandardButton.Yes:
            download.cancel()
            return
        target = validate_destination(dest_dir, suggested)
        if target is None:
            download.cancel()
            return
        download.setDownloadDirectory(str(target.parent))
        download.setDownloadFileName(target.name)
        download.accept()

    def _setup_shortcuts(self):
        shortcuts = {
            "Ctrl+R": self.view.reload,
            "Alt+Left": self.view.back,
            "Alt+Right": self.view.forward,
            "Ctrl+H": self.go_home,
            "Ctrl+,": self.show_settings,
            "Ctrl+Q": self.close,
            "Ctrl+F": self._focus_search,
            "Ctrl+Shift+Q": self.toggle_queue,
            "Ctrl+B": self.toggle_sidebar,
            "Ctrl+Right": lambda: self._player_js("next"),
            "Ctrl+Left": lambda: self._player_js("previous"),
            "Ctrl+Up": lambda: self.player_bar.adjust_volume(10),
            "Ctrl+Down": lambda: self.player_bar.adjust_volume(-10),
            "Space": self._space_toggle,
            "Escape": self._escape,
        }
        for seq, slot in shortcuts.items():
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(slot)
        self._setup_media_shortcuts()

    def _setup_media_shortcuts(self) -> None:
        """(Re)register hardware media keys, honoring media_keys_enabled.

        MediaPlay/MediaPause map to the idempotent bridge actions (never a
        blind toggle); only the dedicated toggle key toggles.
        """
        for sc in getattr(self, "_media_shortcuts", []):
            sc.setEnabled(False)
            sc.deleteLater()
        self._media_shortcuts: list[QShortcut] = []
        if not self.config_service.config.media_keys_enabled:
            return
        for key, action in (
            (Qt.Key.Key_MediaPlay, "play"),
            (Qt.Key.Key_MediaPause, "pause"),
            (Qt.Key.Key_MediaTogglePlayPause, "toggle"),
            (Qt.Key.Key_MediaNext, "next"),
            (Qt.Key.Key_MediaPrevious, "previous"),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(lambda _checked=False, a=action: self._player_js(a))
            self._media_shortcuts.append(shortcut)

    def _setup_tray(self):
        self.tray = None
        cfg = self.config_service.config
        if not cfg.tray_enabled or not tray_available():
            return
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        show_act = menu.addAction("Show"); show_act.triggered.connect(self.show_and_raise)
        hide_act = menu.addAction("Hide"); hide_act.triggered.connect(self.hide)
        menu.addSeparator()
        # transport controls: the same page-player actions as the native bar
        prev_act = menu.addAction("Previous track")
        prev_act.triggered.connect(lambda: self._player_js("previous"))
        play_act = menu.addAction("Play/Stop")
        play_act.triggered.connect(lambda: self._player_js("toggle"))
        next_act = menu.addAction("Next track")
        next_act.triggered.connect(lambda: self._player_js("next"))
        menu.addSeparator()
        home_act = menu.addAction("Home"); home_act.triggered.connect(self.go_home)
        settings_act = menu.addAction("Settings"); settings_act.triggered.connect(self.show_settings)
        menu.addSeparator()
        quit_act = menu.addAction("Quit"); quit_act.triggered.connect(QApplication.instance().quit)
        from PySide6.QtGui import QIcon
        icon = self.windowIcon() if not self.windowIcon().isNull() else QIcon()
        self.tray = create_tray(icon, menu)
        if self.tray is not None:
            self.tray.activated.connect(lambda r: self.show_and_raise() if r == 2 else None)

    def show_and_raise(self):
        self.show(); self.raise_(); self.activateWindow()

    def closeEvent(self, event):
        cfg = self.config_service.config
        if cfg.minimize_to_tray and self.tray is not None:
            event.ignore()
            self.hide()
            if self.tray is not None:
                from PySide6.QtWidgets import QSystemTrayIcon
                self.tray.showMessage("Amazon Music Desktop", "Running in background", QSystemTrayIcon.MessageIcon.Information, 2000)
            return
        super().closeEvent(event)
