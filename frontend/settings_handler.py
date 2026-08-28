"""Settings dialog + hot-apply of changed backend config.

Opens the SettingsDialog with the current config, persists changes to
config.yaml, and hot-applies them: frontend-owned settings are applied
in-memory immediately, backend-owned settings by restarting only the
backend whose section changed (it re-reads config.yaml on spawn).

Extracted verbatim from frontend/main.py when the monolithic entry point was
split into domain modules.
"""

import logging
import os
import time
from pathlib import Path

from PySide6.QtCore import QTimer

from frontend.process_manager import probe_backend_health
from frontend.settings_window import SettingsDialog
from shared.config import save_config

logger = logging.getLogger(__name__)

# Async backend-readiness verification (settings hot-apply): poll the
# reborn backend's health port on a QTimer instead of blocking the Qt main
# thread in a synchronous wait (which froze the UI for up to 15 s per
# backend).
HEALTH_POLL_INTERVAL_MS = 250
BACKEND_HEALTH_WAIT_S = 15.0


class SettingsHandler:
    """One instance per frontend process — wired to the tray and pet menu.

    Args:
        window: The PetWindow — model reload / always-on-top / resize-mode
                UI lives here.
        config: Shared AppConfig, mutated in place (same object the rest of
                the process reads).
        chat: ChatController — its in-flight state is reset when the LLM or
              GSV backend hot-restarts.
        proactive: ProactiveController — its monitor cache is cleared when
                   the monitor backend hot-restarts.
        proc_manager: ProcessManager — spawns/restarts backend subprocesses.

    Backend readiness after a hot-restart is verified asynchronously: a
    QTimer polls ``probe_backend_health`` every HEALTH_POLL_INTERVAL_MS
    until PONG or a BACKEND_HEALTH_WAIT_S deadline — never a synchronous
    blocking wait on the Qt main thread.
    """

    def __init__(self, window, config, chat, proactive, proc_manager):
        self._window = window
        self._config = config
        self._chat = chat
        self._proactive = proactive
        self._proc_manager = proc_manager
        # Backend readiness after a hot-restart is verified asynchronously
        # (QTimer polling) so the settings dialog never freezes the UI.
        self._health_timer = QTimer()
        self._health_timer.setInterval(HEALTH_POLL_INTERVAL_MS)
        self._health_timer.timeout.connect(self._poll_backend_health)
        self._pending_health: dict[str, float] = {}  # name -> deadline (monotonic)

    def show(self):
        """Open the settings dialog with current config values."""
        config = self._config
        # Snapshot backend sections BEFORE the dialog mutates `config` —
        # after save, any section that actually changed is hot-applied by
        # restarting only the affected backend (it re-reads config.yaml
        # on spawn), instead of bouncing the whole app.
        old_llm = config.llm.model_copy(deep=True)
        old_gsv = config.gsv.model_copy(deep=True)
        old_monitor = config.monitor.model_copy(deep=True)
        # The dialog is data-driven: it reads every editable config field
        # straight from `config` and returns the same keys via
        # collect_values(), so no per-field wiring lives here anymore.
        dialog = SettingsDialog(config, parent=self._window)
        # Opening/closing the settings dialog counts as user interaction —
        # otherwise the idle clock keeps running while the user edits settings.
        self._window.note_interaction()
        if dialog.exec() == SettingsDialog.Accepted:
            logger.info("Settings saved — applying changes...")

            values = dialog.collect_values()
            frontend_v = values["frontend"]

            # ── Apply Live2D settings ──
            self._window.set_always_on_top(frontend_v["always_on_top"])
            config.frontend.always_on_top = frontend_v["always_on_top"]

            new_dir = frontend_v["model_dir"]
            new_name = frontend_v["model_name"]
            if new_dir and new_name:
                resolved = Path(new_dir) / new_name
                # Support both Cubism 3+ (*.model3.json) and Cubism 2.x
                # (model.json) — mirroring find_model's patterns, otherwise
                # switching to a v2 model could never reload
                candidates = list(resolved.glob("*.model3.json")) or list(resolved.glob("model.json"))
                if candidates:
                    self._window.load_model(str(candidates[0]))
                    # Keep the saved free-resize scale on the new canvas
                    if config.frontend.pet_scale != 1.0:
                        self._window.apply_pet_scale(config.frontend.pet_scale)
                else:
                    logger.warning(
                        f"No model descriptor (*.model3.json / model.json) found in {resolved}"
                    )
            # Don't write empty strings when the user cleared the fields —
            # empty model_dir/model_name would break the next find_model
            if new_dir:
                config.frontend.model_dir = new_dir
            if new_name:
                config.frontend.model_name = new_name

            # ── Apply everything else (LLM / TTS / Monitor / Sleep / Dive) ──
            # collect_values() keys map 1:1 onto the config models, so a
            # flat loop replaces all the per-field assignments. The three
            # frontend keys above are handled explicitly (they carry window
            # side-effects / empty-string guards); everything else — incl.
            # backend-owned sections — is plain setattr. Backend sections
            # are hot-applied below by restarting only the backend whose
            # section changed (it re-reads config.yaml at startup).
            for section, kv in values.items():
                for key, value in kv.items():
                    if (section, key) in {
                        ("frontend", "always_on_top"),
                        ("frontend", "model_dir"),
                        ("frontend", "model_name"),
                    }:
                        continue
                    setattr(getattr(config, section), key, value)

            # Apply immediately — show/hide the roast-now button without restart
            self._window.set_proactive_visible(config.monitor.dev_proactive_button)

            logger.info(
                f"LLM config updated: engine={config.llm.engine}, "
                f"model={config.llm.model}, personality={config.llm.personality}, "
                f"temperature={config.llm.temperature}, max_tokens={config.llm.max_tokens}"
            )
            logger.info(
                f"TTS config updated: engine={config.gsv.engine}, "
                f"gpt_model={config.gsv.gptsovits_gpt_model_path}, "
                f"sovits_model={config.gsv.gptsovits_sovits_model_path}, "
                f"text_lang={config.gsv.text_lang}, "
                f"top_k={config.gsv.top_k}, top_p={config.gsv.top_p}, "
                f"temperature={config.gsv.temperature}, "
                f"speed_factor={config.gsv.speed_factor}, "
                f"split_method={config.gsv.text_split_method}, seed={config.gsv.seed}, "
                f"sample_rate={config.gsv.sample_rate}, streaming={config.gsv.streaming}, "
                f"streaming_mode={config.gsv.streaming_mode}"
            )
            logger.info(
                f"Monitor config updated: vision_api={config.monitor.vision_api}, "
                f"screenshot_interval={config.monitor.screenshot_interval_s}, "
                f"screenshot_enabled={config.monitor.screenshot_enabled}, "
                f"proactive_enabled={config.monitor.proactive_enabled}, "
                f"proactive_interval={config.monitor.proactive_interval_s}"
            )

            # Persist all changes to config.yaml so they survive restarts
            save_config(config)
            logger.info("Config written to config.yaml")

            # ── Hot-apply backend settings ──
            # Each backend holds its own copy of config loaded at startup,
            # so a saved change only takes effect once that backend
            # restarts. Restart ONLY the backend whose section changed —
            # it re-reads config.yaml on spawn. Frontend-owned settings
            # above were already applied in-memory.
            external_backends = os.environ.get("LIVE2DPET_EXTERNAL_BACKENDS") == "1"
            changed = {
                "llm": config.llm != old_llm,
                "gsv": config.gsv != old_gsv,
                "monitor": config.monitor != old_monitor,
            }
            for name, dirty in changed.items():
                if not dirty:
                    continue
                if external_backends:
                    logger.warning(
                        f"{name} settings changed — restart the {name} backend "
                        "manually to apply them (external mode)"
                    )
                    continue
                logger.info(f"{name} settings changed — hot-restarting backend")
                if name == "llm":
                    # The backend about to die may hold an in-flight request —
                    # drop the pending state and recreate the REQ socket so
                    # the strict send→recv alternation starts clean. Chat
                    # history lives in the LLM process, so it resets too
                    # (expected — the engine/model itself changed).
                    self._chat.reset_for_restart("llm")
                    self._proc_manager.restart("llm_backend")
                elif name == "gsv":
                    self._chat.reset_for_restart("gsv")
                    self._proc_manager.restart("gsv_backend")
                else:
                    # Cached monitor data describes the pre-restart backend —
                    # clear it so nothing edge-triggers on stale readings.
                    self._proactive.reset_cache()
                    self._proc_manager.restart("monitor_backend")
                # Verify the reborn backend answers PONG asynchronously —
                # never block the Qt main thread waiting for it.
                self._wait_backend_async([name])

        # ── Free-resize mode: user clicked "自由调整形象大小" ──
        # Settings were already applied/saved above; now the pet goes into
        # adjustment mode (wheel / corner handle, "确定" to confirm).
        if dialog.resize_mode_requested():
            self._window.enter_resize_mode()

    def _wait_backend_async(self, names: list) -> None:
        """Start async health polling for freshly restarted backends.

        The UI returns to the event loop immediately; each name is probed
        every HEALTH_POLL_INTERVAL_MS until it answers PONG or its
        BACKEND_HEALTH_WAIT_S deadline passes.
        """
        deadline = time.monotonic() + BACKEND_HEALTH_WAIT_S
        for name in names:
            self._pending_health[name] = deadline
        if not self._health_timer.isActive():
            self._health_timer.start()

    def _poll_backend_health(self) -> None:
        """One poll round: drop names that answer PONG or passed their
        deadline; stop the timer when nothing is pending."""
        now = time.monotonic()
        for name in list(self._pending_health):
            if probe_backend_health(self._config, name):
                del self._pending_health[name]
                logger.info(f"Backend '{name}' is up (health PONG)")
            elif now >= self._pending_health[name]:
                del self._pending_health[name]
                logger.warning(
                    f"Backend '{name}' still not answering after "
                    f"{BACKEND_HEALTH_WAIT_S:.0f}s — continuing anyway"
                )
        if not self._pending_health:
            self._health_timer.stop()
