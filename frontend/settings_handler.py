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
from pathlib import Path

from frontend.settings_window import SettingsDialog
from shared.config import save_config

logger = logging.getLogger(__name__)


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
        wait_for_backends: process_manager.wait_for_backends — blocks until
                           a reborn backend answers PONG (bounded).
    """

    def __init__(self, window, config, chat, proactive, proc_manager, wait_for_backends):
        self._window = window
        self._config = config
        self._chat = chat
        self._proactive = proactive
        self._proc_manager = proc_manager
        self._wait_for_backends = wait_for_backends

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
        dialog = SettingsDialog(
            # Live2D
            model_dir=config.frontend.model_dir,
            model_name=config.frontend.model_name,
            always_on_top=config.frontend.always_on_top,
            # LLM
            llm_engine=config.llm.engine,
            llm_model=config.llm.model,
            llm_base_url=config.llm.base_url,
            llm_api_key=config.llm.api_key,
            llm_character_name=config.llm.character_name,
            llm_personality=config.llm.personality,
            llm_character_description=config.llm.character_description,
            llm_user_identity=config.llm.user_identity,
            llm_max_tokens=config.llm.max_tokens,
            llm_temperature=config.llm.temperature,
            llm_max_history_messages=config.llm.max_history_messages,
            llm_summarization=config.llm.summarization_enabled,
            # TTS / GSV
            tts_engine=config.gsv.engine,
            tts_gptsovits_api_url=config.gsv.gptsovits_api_url,
            tts_gptsovits_gpt_model_path=config.gsv.gptsovits_gpt_model_path,
            tts_gptsovits_sovits_model_path=config.gsv.gptsovits_sovits_model_path,
            tts_cosyvoice_api_url=config.gsv.cosyvoice_api_url,
            tts_ref_audio_dir=config.gsv.ref_audio_dir,
            tts_default_ref_audio=config.gsv.default_ref_audio,
            tts_default_prompt_text=config.gsv.default_prompt_text,
            tts_default_prompt_lang=config.gsv.default_prompt_lang,
            tts_text_lang=config.gsv.text_lang,
            tts_top_k=config.gsv.top_k,
            tts_top_p=config.gsv.top_p,
            tts_temperature=config.gsv.temperature,
            tts_speed_factor=config.gsv.speed_factor,
            tts_text_split_method=config.gsv.text_split_method,
            tts_seed=config.gsv.seed,
            tts_sample_rate=config.gsv.sample_rate,
            tts_streaming=config.gsv.streaming,
            tts_streaming_mode=config.gsv.streaming_mode,
            tts_debug_audio_export=config.gsv.debug_audio_export,
            # Monitor / Vision
            monitor_vision_api=config.monitor.vision_api,
            monitor_vision_model=config.monitor.vision_model,
            monitor_vision_api_key=config.monitor.vision_api_key,
            monitor_vision_api_base_url=config.monitor.vision_api_base_url,
            monitor_screenshot_interval_s=config.monitor.screenshot_interval_s,
            monitor_screenshot_quality=config.monitor.screenshot_quality,
            monitor_screenshot_max_width=config.monitor.screenshot_max_width,
            monitor_hw_poll_interval_s=config.monitor.hw_poll_interval_s,
            monitor_screenshot_enabled=config.monitor.screenshot_enabled,
            monitor_context_suggestion_enabled=config.monitor.context_suggestion_enabled,
            monitor_proactive_enabled=config.monitor.proactive_enabled,
            monitor_proactive_interval_s=config.monitor.proactive_interval_s,
            monitor_proactive_button=config.monitor.dev_proactive_button,
            # Sleep settings ([DEV])
            sleep_enabled=config.frontend.sleep_enabled,
            sleep_check_interval_s=config.frontend.sleep_check_interval_s,
            sleep_idle_min_s=config.frontend.sleep_idle_min_s,
            sleep_probability=config.frontend.sleep_probability,
            sleep_min_s=config.frontend.sleep_min_s,
            sleep_max_s=config.frontend.sleep_max_s,
            wake_speech_enabled=config.frontend.wake_speech_enabled,
            # Edge dive settings ([DEV])
            dive_enabled=config.frontend.dive_enabled,
            dive_check_interval_s=config.frontend.dive_check_interval_s,
            dive_interval_min_s=config.frontend.dive_interval_min_s,
            dive_interval_max_s=config.frontend.dive_interval_max_s,
            dive_move_s=config.frontend.dive_move_s,
            dive_upright_s=config.frontend.dive_upright_s,
            dive_offscreen_min_s=config.frontend.dive_offscreen_min_s,
            dive_offscreen_max_s=config.frontend.dive_offscreen_max_s,
            dive_idle_min_s=config.frontend.dive_idle_min_s,
            parent=self._window,
        )
        # Opening/closing the settings dialog counts as user interaction —
        # otherwise the idle clock keeps running while the user edits settings.
        self._window.note_interaction()
        if dialog.exec() == SettingsDialog.Accepted:
            logger.info("Settings saved — applying changes...")

            # ── Apply Live2D settings ──
            self._window.set_always_on_top(dialog.always_on_top())
            config.frontend.always_on_top = dialog.always_on_top()

            new_dir = dialog.model_dir()
            new_name = dialog.model_name()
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

            # ── Apply LLM settings (in-memory, not persisted to file yet) ──
            config.llm.engine = dialog.llm_engine()
            config.llm.model = dialog.llm_model()
            config.llm.base_url = dialog.llm_base_url()
            config.llm.api_key = dialog.llm_api_key()
            config.llm.character_name = dialog.llm_character_name()
            config.llm.personality = dialog.llm_personality()
            config.llm.character_description = dialog.llm_character_description()
            config.llm.user_identity = dialog.llm_user_identity()
            config.llm.max_tokens = dialog.llm_max_tokens()
            config.llm.temperature = dialog.llm_temperature()
            config.llm.max_history_messages = dialog.llm_max_history_messages()
            config.llm.summarization_enabled = dialog.llm_summarization()

            # ── Apply TTS / GSV settings ──
            config.gsv.engine = dialog.tts_engine()
            config.gsv.gptsovits_api_url = dialog.tts_gptsovits_api_url()
            config.gsv.gptsovits_gpt_model_path = dialog.tts_gptsovits_gpt_model_path()
            config.gsv.gptsovits_sovits_model_path = dialog.tts_gptsovits_sovits_model_path()
            config.gsv.cosyvoice_api_url = dialog.tts_cosyvoice_api_url()
            config.gsv.ref_audio_dir = dialog.tts_ref_audio_dir()
            config.gsv.default_ref_audio = dialog.tts_default_ref_audio()
            config.gsv.default_prompt_text = dialog.tts_default_prompt_text()
            config.gsv.default_prompt_lang = dialog.tts_default_prompt_lang()
            config.gsv.text_lang = dialog.tts_text_lang()
            config.gsv.top_k = dialog.tts_top_k()
            config.gsv.top_p = dialog.tts_top_p()
            config.gsv.temperature = dialog.tts_temperature()
            config.gsv.speed_factor = dialog.tts_speed_factor()
            config.gsv.text_split_method = dialog.tts_text_split_method()
            config.gsv.seed = dialog.tts_seed()
            config.gsv.sample_rate = dialog.tts_sample_rate()
            config.gsv.streaming = dialog.tts_streaming()
            config.gsv.streaming_mode = dialog.tts_streaming_mode()
            config.gsv.debug_audio_export = dialog.tts_debug_audio_export()

            # ── Apply Monitor / Vision settings (in-memory) ──
            # These are backend-owned settings: they are hot-applied below
            # by restarting only the backend whose section changed (it
            # re-reads config.yaml at startup) — no full app restart.
            config.monitor.vision_api = dialog.vision_api()
            config.monitor.vision_model = dialog.vision_model()
            config.monitor.vision_api_key = dialog.vision_api_key()
            config.monitor.vision_api_base_url = dialog.vision_api_base_url()
            config.monitor.screenshot_interval_s = dialog.screenshot_interval_s()
            config.monitor.screenshot_quality = dialog.screenshot_quality()
            config.monitor.screenshot_max_width = dialog.screenshot_max_width()
            config.monitor.hw_poll_interval_s = dialog.hw_poll_interval_s()
            config.monitor.screenshot_enabled = dialog.screenshot_enabled()
            config.monitor.context_suggestion_enabled = dialog.context_suggestion_enabled()
            config.monitor.proactive_enabled = dialog.proactive_enabled()
            config.monitor.proactive_interval_s = dialog.proactive_interval_s()
            config.monitor.dev_proactive_button = dialog.proactive_button_enabled()
            # Apply immediately — show/hide the roast-now button without restart
            self._window.set_proactive_visible(config.monitor.dev_proactive_button)

            # ── Apply sleep settings (hot — SleepController reads them live).
            # sleep_check_interval_s drives a timer started at boot, so that
            # one only takes effect after a restart. ──
            config.frontend.sleep_enabled = dialog.sleep_enabled()
            config.frontend.sleep_check_interval_s = dialog.sleep_check_interval_s()
            config.frontend.sleep_idle_min_s = dialog.sleep_idle_min_s()
            config.frontend.sleep_probability = dialog.sleep_probability()
            config.frontend.sleep_min_s = dialog.sleep_min_s()
            config.frontend.sleep_max_s = dialog.sleep_max_s()
            config.frontend.wake_speech_enabled = dialog.wake_speech_enabled()

            # ── Apply edge dive settings (hot — EdgeDiveController reads the
            # shared config live; dive_check_interval_s drives the event
            # throttle set at boot, so it only takes effect after a restart,
            # same as sleep's). ──
            config.frontend.dive_enabled = dialog.dive_enabled()
            config.frontend.dive_check_interval_s = dialog.dive_check_interval_s()
            config.frontend.dive_interval_min_s = dialog.dive_interval_min_s()
            config.frontend.dive_interval_max_s = dialog.dive_interval_max_s()
            config.frontend.dive_move_s = dialog.dive_move_s()
            config.frontend.dive_upright_s = dialog.dive_upright_s()
            config.frontend.dive_offscreen_min_s = dialog.dive_offscreen_min_s()
            config.frontend.dive_offscreen_max_s = dialog.dive_offscreen_max_s()
            config.frontend.dive_idle_min_s = dialog.dive_idle_min_s()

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
                # Block until the reborn backend answers PONG on its health
                # port (bounded — never hangs the UI forever).
                self._wait_for_backends(config, names=[name])

        # ── Free-resize mode: user clicked "自由调整形象大小" ──
        # Settings were already applied/saved above; now the pet goes into
        # adjustment mode (wheel / corner handle, "确定" to confirm).
        if dialog.resize_mode_requested():
            self._window.enter_resize_mode()
