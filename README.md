# Amazon Music Desktop (Aurora Music Desktop)

A native desktop application for Amazon Music on Linux, built with Python 3, PySide6, and Qt WebEngine (Chromium 140). Designed for Fedora Asahi Remix on Apple Silicon (AArch64), and packaged for Fedora, Debian/Ubuntu, and Arch Linux.

## Features

- Dedicated desktop window for Amazon Music using Amazon's own website and authentication.
- Persistent browser profile (login survives restarts) stored under `~/.local/share/amazon-music-desktop`.
- Regional homepage selection (France, US, UK, Germany) with persisted preference.
- Amazon Music-like shell: left sidebar (Home, Search, Library, Playlists, Favorites), embedded settings page, bottom player/status bar.
- Aurora UI revamp (0.2.0): central design system (`ui/design_system.py` — colour tokens, spacing/type scales, dark/light theme manager), sectioned collapsible sidebar, header search affordance, responsive layout (queue auto-hides below 1150 px, sidebar becomes icon-only below 820 px), categorized Settings, and a visual playback-pipeline + 9-stage DRM ladder in Diagnostics. See `docs/AURORA_UI_REVAMP_AUDIT.md` for the audit behind it and `docs/screenshots/` for captures of the running app (offscreen Qt captures; the embedded web area is blank there because the live Amazon page does not render in the headless capture environment — no placeholder Amazon content is shown).
- Purple theme throughout: the native player bar (vector transport icons, seek/time bar, volume) and the sidebar chrome are drawn in one purple palette (`#7c6af7` accent family) — no colorful emoji. The player bar now also shows the normalized playback state as text (Playing / Confirming playback… / Buffering… / Stalled / Playback failed) and a queue toggle.
- Queue operations: drag-to-reorder rows, context menu (move up/down, remove, copy track info, clear upcoming, shuffle upcoming; "Play next" is shown disabled with an explanation because Amazon's page player owns its queue), Delete-key removal, and a pure-Python `player/queue_manager.py` model (stable occurrence IDs, duplicates preserved, playlist positions kept) mirrored by the panel.
- Playlists in the sidebar: the **Playlists** button fetches your Amazon Music playlists and lists them below the button. Single-click a playlist to stage its songs as a preview in the queue panel; double-click to clear the panel, stage the playlist and start playing it through the Amazon page (the page then plays its own queue in order). The Amazon page player is the playback authority — the panel mirrors it and does not itself enqueue tracks with the page.
- Player queue: mirrors actual playback — the page's own up-next scrape when the page exposes it, plus each song as the page actually starts playing it (staged preview rows are consumed in order when the page plays them, duplicates included). The panel never overwrites staged rows with the scrape.
- Widevine DRM diagnostics and automatic user-level CDM directory setup.
- Playback monitor: normalized playback state from browser media events (not just DOM polling), with stall/error detection and a playback pipeline diagnostic model.
- Settings → Playback diagnostics: run diagnostics, copy a redacted report, open troubleshooting documentation.
- MPRIS D-Bus integration: desktop media controls and metadata sync (the browser page remains the playback authority).
- Origin security policy with hostname boundary checks; dangerous schemes blocked.
- Download confirmation and destination validation.
- Restrictive file permissions (0700) for profile and config data.
- Redacted logging; no credentials, cookies, or tokens stored in config.
- Optional system tray integration.
- Automated tests (unit, security, integration), lint (ruff), type checks (mypy).
- Packaging for RPM, Debian, and Arch; GitHub Actions CI.

## Playback & DRM status (honest)

| Level | Status |
|---|---|
| CDM detected | Yes — system (4.10.2662.3) and component-updated (4.10.3112.0) ARM64 builds; architecture-validated |
| CDM initialized | **Yes (as of 2026-11-03)** — headless EME probe creates MediaKeys + MediaKeySession with the 4.10.3112.0 ARM64 build loaded through the engine's user-level lookup path (`/proc` maps confirm our helpers hold exactly that binary); the distro stub path remains a 0-byte placeholder and the flag is still ignored on this build |
| License accepted | **Yes (user-reported 2026-12-13)** — tested with a signed-in Amazon account: sound plays correctly, i.e. Amazon's license service accepted that session. Historical record unchanged: 4.10.2662.3 (ARM64) was rejected (`VMP_VALIDATION_FAILED`, HTTP 400) on 2026-10-29 on the Fedora Asahi host |
| Playback verified | **Yes (user-reported 2026-12-13)** — audible playback confirmed by the account holder. Test-configuration details (host, CDM build, track/tier) were not recorded; see the timeline entry for scope |

2026-12-13 (x86_64 Arch host): after fixing CDM discovery to scan
`/usr/lib/chromium/WidevineCdm` (Debian/Arch system location), the
no-account probes pass with CDM 4.10.3112.0 — session probe
`CDM SESSION OK` / verdict `MATCH`, and the Widevine UAT test-server
license exchange `LICENSE EXCHANGE OK`. Later the same day the account
holder tested with a signed-in Amazon account and reported that the
sound plays correctly — the first end-to-end Amazon playback success
for this project (see `docs/LICENSE_VERIFICATION_RUNBOOK.md` and the
timeline entry).

Details and the full failure timeline: `evidence/PLAYBACK_FAILURE_TIMELINE.md`.

## Requirements

- Linux (AArch64 recommended; x86_64 may work with a compatible Widevine CDM).
- Python 3.11+
- PySide6 (with Qt WebEngine bindings)
- Qt 6 WebEngine (Chromium-based)
- A working audio subsystem (PipeWire/PulseAudio)
- A graphical desktop session (Wayland or X11)

### Widevine CDM

Widevine is required for protected playback. The default RPM does not bundle the proprietary CDM (licensing). Install it per distribution:

- **Fedora / Fedora Asahi Remix**: `sudo dnf install widevine-installer` (provides `/var/lib/widevine/libwidevinecdm.so`). On Apple Silicon, the installer handles the 16K-page-size fixup.
- **Fedora codecs note**: AAC/MP3 decode verified working in stock `qt6-qtwebengine` 6.11.2. On Fedora the freeworld codec library is `libavcodec-freeworld` (RPM Fusion free); no `qt6-qtwebengine-freeworld` build is published for Fedora 44 aarch64, and it isn't needed for in-app audio. If protected playback fails, the cause is on the Widevine side — use **Diagnostics → Test CDM session** and check the Selection vs loaded verdict. The app selects the newest manifest-valid CDM it can find, including component-updated builds under `~/.config/<app>/WidevineCdm/<version>/`, but Fedora's engine build ignores the selection flag (see `docs/DRM_COMPATIBILITY.md`).
- **Debian / Ubuntu**: install `chromium-widevine` (or Google Chrome) which provides a `WidevineCdm` directory under `~/.config/chromium` or `/usr/lib/chromium`.
- **Arch Linux**: install `chromium-widevine` from the AUR, or `google-chrome`.

For a private, local-only RPM that embeds an already-installed CDM, see `packaging/widevine/README.md`. Do not redistribute that build: Google's Widevine license prohibits it.

On first launch, the app creates or updates `~/.config/chromium/WidevineCdm` and `~/.config/google-chrome/WidevineCdm` to point at the newest manifest-valid CDM it finds (the distro package or a newer component-updated build). Run **Diagnostics** from the sidebar to verify detection, the selected CDM, and the Selection vs loaded verdict.

## Installation

Releases are published on GitHub. Automatic main-branch releases are
versioned `0.1.<run_number>` (e.g. `0.1.23-1`), which sorts above
`0.1.0` and below the next minor release in RPM, Debian, and Arch
ordering — so a downloaded release always installs as an upgrade over
`0.1.0` (and over the old broken `0.0.x` automatic builds, which sorted
below `0.1.0` and could never upgrade). There is no package repository
yet: to upgrade, download the newest release asset and reinstall it.

### Fedora (RPM)

```bash
gh release download --pattern '*.rpm'   # or download from the Releases page
sudo dnf install ./amazon-music-desktop-*.rpm
```

Then launch from the application menu or run `amazon-music-desktop`.

### Debian / Ubuntu

```bash
gh release download --pattern '*.deb'   # or download from the Releases page
sudo apt install ./amazon-music-desktop_*_all.deb
```

Or build locally:

```bash
cd packaging/debian
dpkg-buildpackage -us -uc -b
sudo apt install ../amazon-music-desktop_*_all.deb
```

### Arch Linux

```bash
gh release download --pattern '*.pkg.tar.zst'   # or download from the Releases page
sudo pacman -U amazon-music-desktop-*.pkg.tar.zst
```

Or build locally with `makepkg -si` in `packaging/arch` (see
`packaging/arch/README.md` for creating the source tarball first).

### From source

```bash
PYTHONPATH=src python3 -m amazon_music_desktop
```

Or use the helper:

```bash
./scripts/run-dev.sh
```

## Usage

1. Launch the application.
2. Sign in through Amazon's own login flow (no credentials are collected by the app).
3. Use the sidebar to navigate Home, Search, Library, Playlists, and Favorites. Clicking **Playlists** opens your playlists page and lists your playlists below the button: single-click a playlist to stage its songs as a preview in the queue panel on the right (the Amazon page still controls playback), double-click to clear the panel, stage the playlist and start playing it through the page.
4. Open **Settings** (sidebar) to change region, homepage, window size, tray, etc.
5. Use **Diagnostics** to inspect system, browser, Widevine, and playback-pipeline status (also under **Settings → Playback diagnostics**, with report copy and troubleshooting links).
6. **Clear site data** from the File menu to sign out: the app quits and erases the saved profile/cache before the next launch (the wipe marker is consumed before any WebEngine profile is created, so sign-out cannot be resurrected by a live profile flushing on exit).

## Keyboard shortcuts

| Shortcut | Action |
|---|---|
| Space | Play/Pause (ignored while typing or when a button has focus) |
| Ctrl+F | Search (navigates to Search and focuses its input, best effort) |
| Ctrl+R | Reload |
| Alt+Left | Back |
| Alt+Right | Forward |
| Ctrl+H | Home |
| Ctrl+, | Settings |
| Ctrl+Shift+Q | Toggle queue panel |
| Ctrl+B | Collapse/expand sidebar |
| Ctrl+Right / Ctrl+Left | Next / Previous track |
| Ctrl+Up / Ctrl+Down | Volume up / down |
| Escape | Leave settings / hide an auto-shown narrow queue / clear focus |
| Ctrl+Q | Quit |

## Data locations

| Purpose | Path |
|---|---|
| Config | `~/.config/amazon-music-desktop/` |
| Profile (cookies/session) | `~/.local/share/amazon-music-desktop/profile/` |
| Cache | `~/.local/share/amazon-music-desktop/cache/` |
| Logs | `~/.local/state/amazon-music-desktop/logs/` |

Profile directories use `0700` permissions. Package removal does not delete user data.

## Convert audio to MP3

`scripts/convert-to-mp3.sh` converts local audio files (any ffmpeg-supported codec) to MP3:

```bash
./scripts/convert-to-mp3.sh song.flac song.ogg
./scripts/convert-to-mp3.sh -b 256k -o ~/Music/mp3 *.m4a
```

It never overwrites (suffixed copies) and skips files already in MP3 unless `-f` is given. For local, user-owned files only — it cannot process DRM-protected streams.

On Fedora, install the full codec library from RPM Fusion free so the `ffmpeg` CLI can decode all formats: `sudo dnf install ffmpeg libavcodec-freeworld` (requires the RPM Fusion free repo). Stock Fedora ships `ffmpeg-free`/`libavcodec-free`, which lacks some codecs.

## Testing

```bash
./scripts/run-tests.sh
```

Or:

```bash
python3 -m pytest                # all tests
python3 -m pytest tests/unit tests/security   # unit + security
python3 -m pytest tests/integration            # GUI (needs display)
```

Lint and type checks:

```bash
python3 -m ruff check src tests
python3 -m mypy src --ignore-missing-imports
```

Release verification:

```bash
./scripts/verify-release.sh
```

## Packaging

- RPM spec: `packaging/rpm/amazon-music-desktop.spec`
- Debian: `packaging/debian/`
- Arch: `packaging/arch/PKGBUILD`

Build the RPM (on Fedora):

```bash
rpmbuild -ba packaging/rpm/amazon-music-desktop.spec
```

## Security

See `docs/SECURITY.md`. Highlights:

- No separate password system; authentication handled by Amazon.
- Navigation policy blocks `javascript:`, `data:`, `file:`, `ftp:`, `intent:` and validates hostnames with boundary checks.
- External links open in the system browser.
- Downloads require confirmation and validated destinations.
- Logs and support bundles redact sensitive data.
- No QWebChannel bridge; no privileged Python objects exposed to web content.

## Widevine / DRM limitations

- Detection of EME or `com.widevine.alpha` does not guarantee playback.
- Protected playback with the 2022 ARM64 CDM (4.10.2662.3, from the widevine-installer LaCrOS 120 image) is blocked server-side on Fedora Asahi. An instrumented live run shows: EME session created, `generateRequest` succeeds, then Amazon's license service (`music.amazon.fr/ZAZ/api/dmls/`) responds HTTP 400 with `com.amazon.digitalmusicdrmlicenseservice#ForbiddenException`, `denialReason: VMP_VALIDATION_FAILED` — "UNVERIFIED request not eligible for LD content". Amazon validates the Widevine Verified Media Path attestation, and that older build fails it.
- The app now discovers and selects the newest manifest-valid CDM across the system package and user-level Chromium component directories (`~/.config/<app>/WidevineCdm/<version>/_platform_specific/linux_arm64/`). On this host, 4.10.3112.0 is selected instead of 4.10.2662.3; Diagnostics reports the selected version plus a Selection vs loaded verdict. Note: on Fedora's engine build the selection is not honored (engine tries its own stub path), so since 2026-10-31 playback fails at CDM load, before any license request — the earlier `VMP_VALIDATION_FAILED` record dates from when a CDM loaded.
- The Amazon web player bar is never shown: the web view is docked so its bottom strip (where the page's player bar renders) is outside the visible window. The page player itself is left completely untouched — no CSS, DOM, or layout modification — because touching it correlated with playback teardowns. The native bottom bar is the only visible player surface.
- The native player bar (`src/amazon_music_desktop/ui/player_bar.py`) is fully functional and locale-independent: play/pause toggles the page media element directly; next/previous/shuffle/repeat click the page's transport buttons via known data-testid/aria-label patterns (fr, en) with a geometry fallback that addresses the [shuffle prev play next repeat] cluster inside Amazon's docked bar strip by x position. Every button is a monochrome vector icon painted in the purple theme palette (hover fill, press "pop", checked halo + accent ring, pulsing ring while playing) — the whole bar including the seek/time bar and volume slider blends with the sidebar chrome; the bar also mirrors title, elapsed/total time and volume, and supports click-to-seek, volume/mute and media-key shortcuts (Media Play/Pause/Next/Previous).
- The queue panel on the **right** (`src/amazon_music_desktop/ui/queue_panel.py`) **mirrors** the Amazon page player; it does not control playback order (the page's queue is implicit — set by clicking in the page — and there is no page API to append tracks to it, so Next/Previous always walk the page's queue). Every row is a structured entry (title/artist/track-id/state) with a stable identity: rows are tagged `upcoming` (the page's own up-next scrape), `staged` (a user playlist preview), or `played` (actually started by the page). A staged row becomes `played` only when the page plays that song, consuming the earliest matching staged occurrence — repeated songs and same-title/different-artist songs keep distinct rows. Same title with a different known artist is a different song; artist metadata arriving late upgrades the current row instead of duplicating it. A "No songs yet — press play" note is shown while the list is empty.
- The **Playlists** sidebar button fetches your playlists (read-only DOM scrape, `src/amazon_music_desktop/browser/playlist_bridge.py`) and lists them below the button. Single-click *stages* all of a playlist's songs as a preview in the panel — fetched through a hidden offscreen page so the currently playing page is never navigated away, and deliberately not enqueued with the page (Next keeps following the page). Double-click clears the panel, stages the playlist, navigates the visible page to it and clicks its first song, so the page's own playlist context plays the rest in order. Playlist scraping is best-effort against Amazon's DOM (several selector conventions are tried); when the page exposes nothing, the list stays empty and nothing is staged.
- Actual protected playback requires a valid Amazon account and subscription.
- See `docs/DRM_COMPATIBILITY.md` and `evidence/DRM_REPORT.md`.

## Troubleshooting

See `docs/TROUBLESHOOTING.md`. Common issues:

- **Missing WebEngine bindings**: install `qt6-qtwebengine` and `python3-pyside6`.
- **Widevine not detected**: install the distro CDM package; run Diagnostics.
- **Incompatible CDM**: check Diagnostics → CDM selected by Aurora, then verify its ELF architecture with `file <path>`.
- **Login loops**: clear site data via Settings → (or File menu).
- **Audio failures**: check PipeWire/PulseAudio.
- **Renderer crashes**: review logs in `~/.local/state/amazon-music-desktop/logs/`.

## Documentation

- `docs/ARCHITECTURE.md`
- `docs/SECURITY.md`
- `docs/DRM_COMPATIBILITY.md`
- `docs/LICENSE_VERIFICATION_RUNBOOK.md`
- `docs/TESTING.md`
- `docs/INSTALLATION.md`
- `docs/TROUBLESHOOTING.md`

## License

MIT (see `LICENSE`).
