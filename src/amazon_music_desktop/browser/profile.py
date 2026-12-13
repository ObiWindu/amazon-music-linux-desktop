"""WebEngine profile and persistent storage management.

Site-data cleanup lifecycle
---------------------------
A live ``QWebEngineProfile`` owns its on-disk storage (persistent
cookies, local storage, IndexedDB): deleting those files from the
running process races the profile's own writes, and the profile can
flush resurrect them on exit — sign-out that silently does not stick.
Cleanup is therefore two-phase:

1. ``request_wipe()`` (running app) only drops a marker file and the
   app quits cleanly, letting Qt shut the profile down by itself.
2. ``consume_pending_wipe()`` (next startup, *before* any profile is
   created) deletes the profile/cache directories and recreates them.

The marker is removed last, so a crash mid-wipe retries on the next
launch instead of starting signed-in under a "wiped" claim.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from PySide6.QtGui import QGuiApplication
from PySide6.QtWebEngineCore import QWebEngineProfile

from ..services.configuration import PROFILE_DIR
from ..services.logging_service import get_logger

log = get_logger("profile")

WIPE_MARKER_NAME = ".wipe-on-next-start"


class ProfileManager:
    def __init__(self, profile_dir: Path = PROFILE_DIR):
        self.profile_dir = profile_dir
        self.profile_path = profile_dir / "profile"
        self.cache_path = profile_dir / "cache"
        self._profile: QWebEngineProfile | None = None

    @property
    def wipe_marker_path(self) -> Path:
        return self.profile_dir / WIPE_MARKER_NAME

    def ensure_dirs(self) -> None:
        for d in (self.profile_dir, self.profile_path, self.cache_path):
            d.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(d, 0o700)
            except OSError as exc:
                log.warning("could not chmod %s: %s", d, exc)

    def request_wipe(self) -> Path:
        """Schedule a site-data wipe for the next startup.

        Only writes the marker: nothing belonging to a live profile is
        touched. Raises OSError if the marker cannot be written, so
        callers must not claim (or act as if) sign-out happened.
        """
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.profile_dir, 0o700)
        except OSError as exc:
            log.warning("could not chmod %s: %s", self.profile_dir, exc)
        marker = self.wipe_marker_path
        marker.write_text("wipe profile and cache on next start\n", encoding="utf-8")
        try:
            os.chmod(marker, 0o600)
        except OSError as exc:
            log.warning("could not chmod %s: %s", marker, exc)
        log.info("site-data wipe scheduled for next start")
        return marker

    def pending_wipe(self) -> bool:
        return self.wipe_marker_path.exists()

    def _remove_storage_dir(self, path: Path) -> None:
        """Delete one profile storage dir, refusing anything unexpected.

        Only the two known subdirectories of this profile dir may be
        removed; a symlink is unlinked itself, never followed.
        """
        if path.name not in ("profile", "cache") or path.parent.resolve() != self.profile_dir.resolve():
            raise RuntimeError(f"refusing to wipe unexpected path: {path}")
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
        if path.exists() or path.is_symlink():
            raise OSError(f"could not remove {path}")

    def consume_pending_wipe(self) -> bool:
        """Erase profile+cache if a wipe was scheduled. Safe pre-profile only.

        Must run before any QWebEngineProfile for this storage exists.
        Returns True when a wipe was performed. Raises OSError on
        failure, leaving the marker in place for a retry next launch.
        """
        if not self.pending_wipe():
            return False
        for path in (self.profile_path, self.cache_path):
            self._remove_storage_dir(path)
        self.ensure_dirs()
        self.wipe_marker_path.unlink(missing_ok=True)
        log.info("site data wiped before profile creation")
        return True

    def create_profile(self, off_the_record: bool = False) -> QWebEngineProfile:
        if QGuiApplication.instance() is None:
            # QWebEngineProfile without a QGuiApplication aborts the whole
            # process (Qt fatal), which is undebuggable for callers/tests.
            raise RuntimeError(
                "QGuiApplication must be created before QWebEngineProfile "
                "(create QApplication first, then ProfileManager.create_profile())"
            )
        self.ensure_dirs()
        if off_the_record:
            profile = QWebEngineProfile()
            log.info("created off-the-record profile")
            self._profile = profile
            return profile
        # Honor a scheduled wipe now, while no profile object exists
        # yet. An off-the-record profile above deliberately leaves the
        # marker untouched for the next persistent start. A failure
        # here propagates: starting signed-in would pretend the wipe
        # the user confirmed had happened.
        self.consume_pending_wipe()
        profile = QWebEngineProfile("amazon-music-desktop")
        profile.setPersistentStoragePath(str(self.profile_path))
        profile.setCachePath(str(self.cache_path))
        # keep http cache on disk
        profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.DiskHttpCache)
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.AllowPersistentCookies
        )
        # Architecture-aware UA: Amazon serves different builds per arch and
        # the Widevine VMP check covers the execution environment, so the UA
        # must never claim an architecture we are not running on.
        import platform as _platform

        _machine = _platform.machine().lower()
        _ua_arch = "aarch64" if _machine in ("aarch64", "arm64") else "x86_64"
        profile.setHttpUserAgent(
            f"Mozilla/5.0 (X11; Linux {_ua_arch}) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
        )
        log.info("created persistent profile at %s", self.profile_path)
        self._profile = profile
        return profile

    @property
    def profile(self) -> QWebEngineProfile | None:
        return self._profile

    def profile_permissions_ok(self) -> bool:
        try:
            st = self.profile_path.stat()
            return (st.st_mode & 0o777) == 0o700
        except OSError:
            return False
