# Aurora UI Revamp — Initial Repository Audit

Date: 2026-12-13 · Branch: `feature/aurora-ui-revamp` · Base: `main` @ `7a23578f7a66c84735136919484b82b5fc4ed896`
("Fix release versioning, queue identity, and profile cleanup")

## Baseline (executed, not assumed)

| Check | Result |
|---|---|
| `pytest tests/unit tests/security tests/packaging -q` | **285 passed** |
| `pytest tests/integration -q` | 42 passed, 1 failed — `test_go_home` times out (30 s) waiting for live `music.amazon.fr` load finished under suite load; network/environment-dependent, unrelated to UI code |
| `ruff check src tests` | clean |
| `mypy src --ignore-missing-imports` | clean (27 files) |

## Previously reported issues — verified against HEAD

Already fixed at HEAD (do **not** re-apply; regression tests exist):

- **Versioning P0** — automatic builds are `0.1.<run_number>`, publishing builds fail loud
  if they do not exceed every `v*` tag (`.github/workflows/package.yml`, packaging tests).
- **Queue identity P0 (partial)** — `ui/queue_panel.py` rows carry structured entries
  (uid/title/artist/track_id/state/position); staged duplicates consumed in order;
  same-title/different-artist distinct; late artist upgrades current row.
- **Profile cleanup P1** — two-phase wipe marker consumed before any profile exists on
  next start; failed scheduling keeps the app usable (`browser/profile.py`).
- **Playlist race-safety P1** — serialized offscreen fetches, request identity via
  `_fetch_pending` object identity, stale callbacks ignored, ordered by numeric position,
  partial results reported (`Loaded X of Y`), cap behaviour explicit.
- **Playback monitor P0 (mostly)** — `confirmed` distinguishes browser `playing` claim
  from advancing position; duration changes don't feed the stall watchdog; frozen
  `timeupdate`/`progress` don't promote.
- **CDM discovery** — scans fixed system roots incl. `/usr/lib/chromium`; arch-aware.
- **Redaction (partial)** — bearer/password/cookie/token patterns, URL sanitization,
  redaction at capture in `PlaybackDiagnostics`, handler-level `RedactingFilter`.

## Confirmed remaining gaps (this revamp addresses these)

1. No dedicated pure-Python queue model: identity/order/shuffle/repeat logic lives only
   inside the Qt panel; no move/remove/clear-upcoming/drag-reorder operations (P0/P1).
2. `PlaybackState` lacks `PLAY_REQUESTED`/`UNKNOWN`; `play` maps straight to BUFFERING,
   conflating "requested" with "buffering" (monitor spec §4.4).
3. MPRIS reports `Playing` for an unconfirmed (position-frozen) PLAYING claim (§4.5).
4. Redaction misses sensitive values in nested dicts by key name, quoted values,
   URL query secrets embedded in free text, `api_key`/`secret` keys (§4.7).
5. UI: no design-system module (hardcoded hex scattered across widgets), sidebar has no
   sections/collapse, no header/search affordance, no responsive breakpoints
   (fixed 180 px sidebar + 240 px queue at any width), settings is one flat form,
   diagnostics is a raw text dump with no visual pipeline/DRM stage ladder,
   player bar has no explicit playback-state label (status is colour/glyph only),
   no queue context menu / keyboard row operations, missing spec shortcuts
   (Space, Ctrl+F, Ctrl+Shift+Q, Ctrl+Arrows, Ctrl+Up/Down, Escape handling).
6. Playlist "loaded X of Y" exists in status line but no explicit continue/notice
   affordance in the queue panel beyond the summary text.

## Features that must be preserved

Page-player authority model (native bar drives/mirrors the page; page DOM never
mutated except transport clicks), offscreen fetcher viewport, soft SPA navigation,
 BrowserHost docked-strip hiding, two-phase profile wipe, MPRIS forwarding without
false success claims, redacted diagnostics, packaging version sync, all 285+43 tests.

## Honest limitations (unchanged by this revamp)

- Amazon exposes no supported API to append arbitrary tracks to its page queue;
  the native queue remains a mirror/staged preview unless a playlist is played
  through the page. The UI must say so.
- Amazon playback success depends on the account holder's signed-in session and
  Widevine deployment; it is **not** re-verified by this branch's automated tests.
- Manual KDE/GNOME/Asahi hardware testing is out of scope for this environment.
