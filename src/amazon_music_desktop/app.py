"""Application startup and shutdown."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from .browser.drm_diagnostics import configure_widevine, detect_freeworld, ensure_widevine_user_dir
from .browser.profile import ProfileManager
from .main_window import MainWindow
from .services.configuration import ConfigService, ensure_dirs
from .services.logging_service import get_logger, setup_logging

_SINGLE_INSTANCE_NAME = "amazon-music-desktop-single-instance"


def _raise_existing_instance() -> bool:
    """Ask an already-running instance to raise its window. True if one answered."""
    sock = QLocalSocket()
    sock.connectToServer(_SINGLE_INSTANCE_NAME)
    if not sock.waitForConnected(250):
        return False
    sock.write(b"raise\n")
    sock.waitForBytesWritten(250)
    sock.disconnectFromServer()
    return True


def _start_single_instance_server() -> QLocalServer | None:
    server = QLocalServer()
    if not server.listen(_SINGLE_INSTANCE_NAME):
        QLocalServer.removeServer(_SINGLE_INSTANCE_NAME)
        if not server.listen(_SINGLE_INSTANCE_NAME):
            log = get_logger("app")
            log.warning("could not start single-instance server: %s", server.errorString())
            return None
    return server


def _setup_high_dpi() -> None:
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    _setup_high_dpi()

    config_service = ConfigService()
    config = config_service.load()
    setup_logging(config.diagnostics_verbosity)
    log = get_logger("app")
    log.info("starting Amazon Music Desktop")

    ensure_dirs()
    cdm = ensure_widevine_user_dir()
    configure_widevine(cdm)
    if cdm is None:
        log.warning("starting without Widevine CDM: protected playback will fail")
    freeworld = detect_freeworld()
    if freeworld is False:
        # Verified 2026-10-29: stock QtWebEngine 6.11.2 decodes AAC and MP3
        # (decodeAudioData OK), so this is informational only. Protected
        # playback depends on the Widevine CDM + license, not this package.
        log.info("libavcodec-freeworld not installed (Fedora freeworld codec library from RPM Fusion free; not needed for in-app audio)")

    app = QApplication(argv)
    # Single instance: a second process would share the WebEngine profile
    # storage and corrupt it. Ask the running instance to raise instead.
    if _raise_existing_instance():
        log.info("another instance is already running; raising it and exiting")
        return 0
    single_instance_server = _start_single_instance_server()
    app.setApplicationName("Amazon Music Desktop")
    # load stylesheet
    qss = Path(__file__).resolve().parent / "resources" / "styles" / "app.qss"
    if qss.exists():
        try:
            app.setStyleSheet(qss.read_text(encoding="utf-8"))
        except OSError as exc:
            log.warning("could not load stylesheet: %s", exc)
    app.setApplicationDisplayName("Amazon Music Desktop")
    app.setOrganizationName("Aurora")
    app.setOrganizationDomain("amazon-music-desktop.local")

    # icon
    icon_path = Path(__file__).resolve().parent / "resources" / "icons" / "app.png"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    profile_manager = ProfileManager()
    try:
        # A scheduled site-data wipe runs inside create_profile, before
        # the profile object exists; let it fail loudly (marker kept
        # for retry) instead of starting signed-in after the user
        # confirmed sign-out.
        profile = profile_manager.create_profile()
    except (OSError, RuntimeError) as exc:
        log.error("could not create WebEngine profile: %s", exc)
        print(f"amazon-music-desktop: could not create profile: {exc}", file=sys.stderr)
        return 1

    window = MainWindow(config_service, profile_manager, profile)
    if single_instance_server is not None:
        def _on_single_instance_connection() -> None:
            conn: QLocalSocket | None = single_instance_server.nextPendingConnection()
            while conn is not None:
                try:
                    conn.readAll()
                except Exception:
                    pass
                conn.disconnectFromServer()
                conn.deleteLater()
                window.show_and_raise()
                conn = single_instance_server.nextPendingConnection() if single_instance_server.hasPendingConnections() else None

        single_instance_server.newConnection.connect(_on_single_instance_connection)
        if single_instance_server.hasPendingConnections():
            _on_single_instance_connection()
    window.show()

    # restore geometry not stored in config beyond size
    window.resize(config.window_width, config.window_height)
    if config.window_x is not None and config.window_y is not None:
        window.move(config.window_x, config.window_y)

    # handle clean shutdown: save config on quit
    def on_quit():
        try:
            cfg = config_service.config
            cfg.window_width = window.width()
            cfg.window_height = window.height()
            cfg.window_x = window.x()
            cfg.window_y = window.y()
            # After a site-data wipe the saved session URL is pointless
            # (and would reopen a signed-in page deep link); relaunch
            # at the configured homepage instead.
            cfg.last_url = None if getattr(window, "_site_data_clearing", False) else window.current_url()
            config_service.save()
        except Exception as exc:
            log.warning("config save on quit failed: %s", exc)
    app.aboutToQuit.connect(on_quit)

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
