"""Diagnostics dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from ..browser.drm_diagnostics import (
    CDM_PATH,
    CDM_SESSION_PROBE_JS,
    CDM_TEST_READ_JS,
    browser_info,
    cdm_install_status,
    cdm_probe_state,
    cdm_version,
    cdm_version_comparison,
    detect_freeworld,
    engine_cdm_status,
    find_usable_cdm,
    format_stage,
    observed_loaded_cdm,
    parse_cdm_session_result,
    run_stage_a,
    validate_cdm_manifest,
)
from ..services.health_check import collect_health
from ..services.logging_service import get_logger

log = get_logger("diagnostics")

def find_troubleshooting_doc() -> Path | None:
    """Locate TROUBLESHOOTING.md in packaged resources or a source checkout."""
    here = Path(__file__).resolve()
    candidates = [
        here.parent.parent / "resources" / "docs" / "TROUBLESHOOTING.md",
        here.parents[3] / "docs" / "TROUBLESHOOTING.md",
        here.parents[2] / "docs" / "TROUBLESHOOTING.md",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


_TROUBLESHOOTING_DOC = find_troubleshooting_doc()


def _same_path(a: object, b: object) -> bool:
    try:
        return Path(str(a)).resolve() == Path(str(b)).resolve()
    except OSError:
        return str(a) == str(b)


class DiagnosticsDialog(QDialog):
    def __init__(self, parent=None, playback_diagnostics=None, developer_diagnostics=None):
        super().__init__(parent)
        self._playback_diagnostics = playback_diagnostics
        if developer_diagnostics is None:
            cfg = getattr(getattr(parent, "config_service", None), "config", None)
            developer_diagnostics = bool(getattr(cfg, "developer_diagnostics", True))
        self._developer_diagnostics = bool(developer_diagnostics)
        self._ran = False
        self.setWindowTitle("Diagnostics")
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        # Structured stage list first (status word + label, never colour
        # alone); the full text report follows below it.
        self.stage_list = QListWidget()
        self.stage_list.setObjectName("diagnosticsStages")
        self.stage_list.setMaximumHeight(168)
        self.stage_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.stage_list.setAccessibleName("Playback pipeline stages")
        layout.addWidget(self.stage_list)
        self.text = QTextEdit()
        self.text.setReadOnly(True)
        layout.addWidget(self.text, 1)
        btns = QHBoxLayout()
        run_btn = QPushButton("Run diagnostics")
        run_btn.clicked.connect(self.run)
        cdm_btn = QPushButton("Test CDM session")
        cdm_btn.setToolTip("Create a Widevine MediaKeySession: proves the CDM loads")
        cdm_btn.clicked.connect(self.test_cdm_session)
        copy_btn = QPushButton("Copy report")
        copy_btn.setToolTip("Copy the redacted diagnostic report to the clipboard")
        copy_btn.clicked.connect(self.copy_report)
        docs_btn = QPushButton("Troubleshooting")
        docs_btn.setToolTip("Open the troubleshooting documentation")
        docs_btn.clicked.connect(self.open_troubleshooting)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btns.addWidget(run_btn)
        btns.addWidget(cdm_btn)
        btns.addWidget(copy_btn)
        btns.addWidget(docs_btn)
        btns.addWidget(close_btn)
        layout.addLayout(btns)
        self.run()

    def test_cdm_session(self) -> None:
        page = self._browser_page()
        if page is None:
            self.text.setPlainText("No browser page available for CDM test.")
            return
        self._cdm_page = page
        self._cdm_attempts = 0
        self._cdm_restarts = 0
        self.text.setPlainText(
            "Testing CDM session (creates MediaKeys + session)...\n"
            "the result appears within a few seconds."
        )
        # QtWebEngine does not resolve returned Promises to Python, so the
        # probe stores its result on window and we poll it back. The page
        # can reload while we wait (the SPA re-navigates during boot and
        # periodically), which wipes the marker - hence polling + one restart.
        try:
            page.runJavaScript(CDM_SESSION_PROBE_JS, self._on_probe_started)
        except Exception as exc:
            self.text.setPlainText(f"CDM session test failed to start: {exc}")
            return
        from PySide6.QtCore import QTimer

        QTimer.singleShot(1500, self._cdm_poll)

    def _browser_page(self):
        window = self.parent()
        return getattr(getattr(window, "view", None), "page", lambda: None)()

    def _on_probe_started(self, result) -> None:
        if result != "started":
            log.warning("CDM probe evaluate returned unexpected: %r", result)
            self._cdm_note(f"probe evaluate returned {result!r} (page may still be loading)")

    def _cdm_poll(self) -> None:
        if not self.isVisible():
            return
        page = self._cdm_page
        if page is None:
            return
        self._cdm_attempts += 1
        try:
            page.runJavaScript(CDM_TEST_READ_JS, self._cdm_on_poll)
        except Exception as exc:
            self._cdm_finish(f"CDM session test failed to read back: {exc}")

    def _cdm_on_poll(self, result) -> None:
        from PySide6.QtCore import QTimer

        if not self.isVisible():
            return
        state, raw = cdm_probe_state(result)
        if state == "missing":
            if self._cdm_restarts == 0:
                # The marker vanished: the document we probed was replaced.
                # Re-run the probe on the current document, keep polling.
                self._cdm_restarts += 1
                try:
                    self._cdm_page.runJavaScript(CDM_SESSION_PROBE_JS, self._on_probe_started)
                except Exception as exc:
                    self._cdm_finish(f"CDM session probe restart failed: {exc}")
                    return
            if self._cdm_attempts >= 8:
                self._cdm_finish(
                    "probe marker never appeared on the page\n"
                    "(the page kept reloading during the test, or JavaScript\n"
                    "evaluation was blocked). Retry once the page is loaded and idle."
                )
                return
        elif state == "progress":
            stage = str(raw.get("error", "")) if isinstance(raw, dict) else str(raw)
            if self._cdm_attempts >= 8:
                self._cdm_finish(f"probe did not finish (hung at: {stage})")
                return
            self._cdm_note(f"in progress: {stage}")
        else:
            if isinstance(raw, dict):
                stage_result = parse_cdm_session_result(raw)
                self._cdm_finish(format_stage(stage_result), ok=stage_result.ok)
            else:
                self._cdm_finish(f"unexpected raw value: {raw!r}")
            return
        QTimer.singleShot(1500, self._cdm_poll)

    # Visual pipeline + DRM ladder (spec 5.10/4.6): each stage shows a
    # status word (never colour alone), a short explanation, and the next
    # action. Evidence rules: a generic CDM session (UAT-style) success is
    # never presented as Amazon authorization.
    _PIPELINE_STAGES = (
        ("amazon_music_page_loaded", "Amazon page", "Open Home from the sidebar, then re-run."),
        ("track_selection_initiated", "Media request", "Start a track in the page or double-click a playlist."),
        ("encrypted_media_detected", "EME negotiation", "Play a protected track; encrypted-media events appear here."),
        ("cdm_initialization_attempted", "Widevine CDM", "Run 'Test CDM session' below."),
        ("license_acquisition_attempted", "License authorization", "Sign in, then play a track; check the log for license responses."),
        ("media_decoding_started", "Media decoding", "If stuck here, the position will not advance — see Troubleshooting."),
        ("audio_output_started", "Audio output", "Check PipeWire/PulseAudio and the system volume."),
    )

    @staticmethod
    def _status_word(status: str) -> str:
        return {
            "VERIFIED": "[PASS]",
            "FAILED": "[FAIL]",
            "UNKNOWN": "[NOT TESTED]",
            "NOT_APPLICABLE": "[--]",
        }.get(str(status).upper(), "[NOT TESTED]")

    def _visual_report(self, diagnostics, selected_cdm, comparison, observed) -> list[str]:
        lines = ["=== Playback pipeline ==="]
        for stage_name, label, action in self._PIPELINE_STAGES:
            stage = diagnostics.pipeline.get(stage_name) if diagnostics is not None else None
            status = stage.status.value if stage is not None else "UNKNOWN"
            word = self._status_word(status)
            if status in ("UNKNOWN", "NOT_APPLICABLE") or stage is None:
                lines.append(f"{label:<24} {word:<12} {action}")
            else:
                lines.append(f"{label:<24} {word:<12} {stage.error or ''}".rstrip())
        lines.append("")
        lines.append("=== DRM stages (honest ladder) ===")
        ladder: list[tuple[str, bool | None, str]] = []
        ladder.append(("1. CDM discovered", selected_cdm is not None,
                       f"selected: {selected_cdm or 'none'}"))
        arch_ok = None
        for cand in comparison.get("candidates", []):
            if cand.get("selected"):
                arch_ok = bool(cand.get("arch_match")) and bool(cand.get("manifest_valid", True))
        ladder.append(("2. CDM architecture + manifest verified", arch_ok,
                       "install the host-architecture CDM package" if arch_ok is False else ""))
        ladder.append(("3. CDM loaded by Qt WebEngine", bool(observed) if observed is not None else None,
                       "run 'Test CDM session', then re-run diagnostics" if not observed else ""))
        session_ok = getattr(self, "_cdm_probe_ok", None)
        ladder.append(("4. MediaKeys created", session_ok, "see 'Test CDM session' result below"))
        ladder.append(("5. MediaKeySession created", session_ok, "generic session success does not prove Amazon authorization"))
        ladder.append(("6. Generic (UAT) license accepted", None, "not tested by this app — do not treat as Amazon proof"))
        lic = diagnostics.pipeline.get("license_acquisition_attempted") if diagnostics is not None else None
        amazon_ok = None
        if lic is not None and lic.status.value == "FAILED":
            amazon_ok = False
        elif lic is not None and lic.status.value == "VERIFIED":
            amazon_ok = True
        ladder.append(("7. Amazon license accepted", amazon_ok,
                       "only confirmed by real protected playback with your account"))
        def _stage_truth(stage_name: str):
            stage = diagnostics.pipeline.get(stage_name) if diagnostics is not None else None
            if stage is None or stage.status.value == "UNKNOWN":
                return None
            return stage.status.value == "VERIFIED"

        ladder.append(("8. Protected audio decoded", _stage_truth("media_decoding_started"), ""))
        ladder.append(("9. Audio output confirmed", _stage_truth("audio_output_started"),
                       "requires the playback position to actually advance"))
        for label, ok, note in ladder:
            word = "[PASS]" if ok is True else ("[FAIL]" if ok is False else "[NOT TESTED]")
            lines.append(f"{label:<44} {word:<12} {note}".rstrip())
        lines.append("Note: stage 5/6 success is a generic CDM check only. "
                     "Amazon authorization is proven solely by audible protected playback.")
        lines.append("")
        return lines

    def _cdm_finish(self, message: str, ok: bool | None = None) -> None:
        self._cdm_probe_ok = ok
        # Live evidence from the CDM session probe feeds the pipeline model:
        # success here proves the CDM loads, nothing more.
        diagnostics = self._playback_diagnostics
        if diagnostics is not None and ok is not None:
            diagnostics.note_cdm_session(ok, error=None if ok else message)
        current = self.text.toPlainText()
        version = cdm_version(getattr(self, "_selected_cdm", None) or find_usable_cdm())
        self.text.setPlainText(
            current
            + "\n\n=== Widevine Stage C (live) ===\n"
            + message
            + "\n\nnote: a successful CDM session does not imply protected playback;"
            f"\nCDM selected by the app: {version}. If the probe fails with"
            "\n'CreateCdmFunc not available', the engine never loaded any CDM:"
            "\nthis build may ignore --widevine-cdm-path — check Diagnostics →"
            "\n'Engine default CDM path' for the 0-byte distro stub. The older"
            "\nARM64 build 4.10.2662.3 was additionally rejected by Amazon with"
            "\nVMP_VALIDATION_FAILED when it did load (2026-10-29)."
            "\nIf playback still fails, check the license response in the log."
        )

    def _cdm_note(self, message: str) -> None:
        current = self.text.toPlainText()
        self.text.setPlainText(current + f"\n{message}")

    def run(self) -> None:
        lines = []
        lines.append("=== System ===")
        for k, v in collect_health().items():
            if not self._developer_diagnostics and k in ("config_dir", "profile_dir"):
                v = Path(str(v)).name
            lines.append(f"{k}: {v}")
        lines.append("")
        lines.append("=== Browser ===")
        for k, v in browser_info().items():
            lines.append(f"{k}: {v}")
        lines.append("")
        selected_cdm = find_usable_cdm()
        self._selected_cdm = selected_cdm
        lines.append("=== Widevine Stage A ===")
        lines.append(format_stage(run_stage_a(selected_cdm)))
        lines.append("")
        lines.append(f"CDM system path: {CDM_PATH}")
        lines.append(f"CDM selected by the app (proposal only): {selected_cdm or 'none'}")
        lines.append(f"CDM version: {cdm_version(selected_cdm)}")
        lines.append(f"CDM install status: {cdm_install_status(selected_cdm)}")
        manifest_result = validate_cdm_manifest(selected_cdm or CDM_PATH)
        lines.append(
            "CDM manifest validity: "
            + (
                f"invalid: {manifest_result.error}"
                if not manifest_result.ok
                else "valid"
            )
        )
        lines.append(
            "CDM selection: newest manifest-valid, host-arch build across "
            "system, engine-default, and user-level Chromium directories "
            "(a proposal — see verdict below)"
        )
        freeworld = detect_freeworld()
        lines.append(f"libavcodec-freeworld (Fedora freeworld codec library): {freeworld}")
        lines.append("note: AAC/MP3 decode verified working in this WebEngine build;")
        lines.append("use 'Test CDM session' to check whether the CDM itself loads.")
        lines.append("")
        lines.append("=== CDM inventory ===")
        comparison = cdm_version_comparison(selected_cdm)
        for cand in comparison["candidates"]:
            marker = " (selected)" if cand["selected"] else ""
            if not cand["selected"] and not cand.get("eligible", True):
                marker += " (ineligible: manifest or arch fails selection)"
            version = cand["version"] or "unknown version"
            match = cand["arch_match"]
            match_s = (
                "host-matching arch"
                if match
                else ("ARCH MISMATCH" if match is False else "arch unknown")
            )
            valid = "manifest OK" if cand["manifest_valid"] else "manifest INVALID"
            lines.append(
                f"- {cand['path']}: {version}, {cand['arch']}, {match_s}, {valid}{marker}"
            )
        if not comparison["candidates"]:
            lines.append("- no CDM binaries discovered")
        lines.append(f"Qt WebEngine CDM load: {comparison['qt_webengine_loaded']}")
        lines.append("")
        lines.append("=== Engine default CDM path ===")
        lines.append(
            "Some engine builds ignore --widevine-cdm-path and always try "
            "their hardcoded distro path (observed on Fedora qt6-qtwebengine "
            "6.11.2, 2026-10-31). The app never writes here."
        )
        for entry in engine_cdm_status():
            if entry.get("state") == "missing":
                lines.append(f"- {entry['path']}: missing")
            else:
                lines.append(
                    f"- {entry['path']}: size={entry.get('size', '?')}, "
                    f"arch={entry.get('arch', '?')}, {entry.get('state', '')}"
                )
        observed = observed_loaded_cdm(scope="tree")
        if observed:
            for path in observed:
                marker = (
                    " (matches selected CDM)"
                    if selected_cdm is not None and _same_path(path, selected_cdm)
                    else ""
                )
                lines.append(f"Observed mapped CDM (live process): {path}{marker}")
        else:
            lines.append(
                "Observed mapped CDM (live process): none visible — "
                "run 'Test CDM session' first, then re-run diagnostics"
            )
        lines.append("")
        lines.append("=== Selection vs loaded verdict ===")
        lines.append(
            "The selected CDM is a proposal; only the mapped path above is "
            "ground truth for what the engine loaded."
        )
        if not observed:
            lines.append(
                "verdict: UNKNOWN — no CDM mapped into our processes yet "
                "(run 'Test CDM session' first, then re-run diagnostics)"
            )
        elif selected_cdm is not None and any(
            _same_path(path, selected_cdm) for path in observed
        ):
            lines.append(
                f"verdict: MATCH — the engine mapped the selected CDM ({selected_cdm})"
            )
        else:
            lines.append(
                f"verdict: MISMATCH — the app selected {selected_cdm or 'none'} "
                f"but the engine mapped {', '.join(observed)}; "
                "playback uses the mapped build"
            )
        # playback state + pipeline (remediation spec 5)
        monitor = getattr(self.parent(), "monitor", None)
        if monitor is not None:
            lines.append("")
            lines.append("=== Playback ===")
            state_line = f"state: {monitor.state.value}"
            if monitor.state.value == "PLAYING" and not monitor.confirmed:
                state_line += " (browser claim only — position not yet advancing)"
            lines.append(state_line)
            lines.append(f"position: {monitor.position:.1f}s / {monitor.duration:.1f}s")
            lines.append(f"last media event: {monitor.last_event or 'none'}")
            # Media Session corroboration: playbackState + metadata presence
            # only — titles/artists never enter the report (listening info).
            session = monitor.media_session or {}
            session_state = session.get("playbackState") or "none"
            has_metadata = bool(
                session.get("title") or session.get("artist") or session.get("album")
            )
            lines.append(
                f"media session: playbackState={session_state}, "
                f"metadata={'present' if has_metadata else 'absent'}"
            )
        from ..browser.playback_diagnostics import PlaybackDiagnostics

        diagnostics = self._playback_diagnostics or PlaybackDiagnostics()
        lines.append("")
        lines.append(diagnostics.to_report())
        self._refresh_stage_list(diagnostics)
        header = self._visual_report(diagnostics, selected_cdm, comparison, observed)
        self.text.setPlainText("\n".join(header + lines))
        self._ran = True

    def _refresh_stage_list(self, diagnostics) -> None:
        from ..browser.playback_diagnostics import (
            PLAYBACK_PIPELINE_LABELS,
            PLAYBACK_PIPELINE_STAGES,
        )

        self.stage_list.clear()
        for stage_name in PLAYBACK_PIPELINE_STAGES:
            stage = diagnostics.pipeline.get(stage_name)
            status = stage.status.value if stage is not None else "UNKNOWN"
            word = self._status_word(status)
            label = PLAYBACK_PIPELINE_LABELS.get(stage_name, stage_name)
            item = QListWidgetItem(f"{word}  {label}")
            if stage is not None and stage.error:
                item.setToolTip(str(stage.error))
            self.stage_list.addItem(item)

    def build_report(self) -> str:
        if not self._ran:
            self.run()
        return self.text.toPlainText()

    def copy_report(self) -> None:
        from PySide6.QtWidgets import QApplication

        self.run()
        QApplication.clipboard().setText(self.text.toPlainText())

    def open_troubleshooting(self) -> None:
        doc = find_troubleshooting_doc()
        if doc is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(doc)))
        else:
            self.text.append("Troubleshooting documentation not found.")
