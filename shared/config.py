"""Configuration loader with Pydantic validation.

Reads config.yaml and overlays environment variables for secrets.
All four processes use this single source of truth for settings.
"""

import os
from pathlib import Path
from typing import Literal, Optional

import yaml
from pydantic import BaseModel, Field


# ──────────────────────────────────────────────
# Nested config models
# ──────────────────────────────────────────────

class ZeroMQConfig(BaseModel):
    """ZeroMQ socket endpoint configuration."""
    llm_port: int = 15555
    llm_pub_port: int = 15558  # PUB socket for streaming ChatChunk
    gsv_port: int = 15556
    gsv_pub_port: int = 15559  # PUB socket for streaming audio chunks
    monitor_port: int = 15557
    # Dedicated health check ports — separate from the main REP ports so
    # health checks remain responsive even when a backend is busy processing
    # a long request (e.g. TTS synthesis or LLM inference).
    llm_health_port: int = 15561
    gsv_health_port: int = 15560
    # Monitor backend is PUB-only on monitor_port (it can't receive control
    # messages there), so it gets a health REP port too: PING/PONG and
    # SHUTDOWN both arrive here.
    monitor_health_port: int = 15562
    # Timeouts in milliseconds
    send_timeout_ms: int = 5000
    recv_timeout_ms: int = 5000
    linger_ms: int = 1000
    # Health check
    heartbeat_interval_s: float = 2.0
    heartbeat_timeout_s: float = 10.0


class FrontendConfig(BaseModel):
    """Desktop window & Live2D settings."""
    window_width: int = 400
    window_height: int = 400
    # Relative scale applied on top of the model canvas size (set via the
    # free-resize mode in settings; runtime-clamped to screen/min sizes)
    pet_scale: float = Field(1.0, ge=0.1, le=10.0)
    always_on_top: bool = True
    frameless: bool = True
    transparent_background: bool = True
    # Live2D model path (relative to project root)
    model_name: str = "default"
    model_dir: str = "frontend/models"
    # Interaction
    click_to_chat: bool = True
    drag_enabled: bool = True
    # Idle behavior
    idle_motion_interval_s: float = 30.0
    idle_speech_enabled: bool = True
    # Random sleep episodes: after the pet is untouched for `sleep_idle_min_s`,
    # each idle session rolls `sleep_probability` once to fall asleep with eyes
    # closed for a random `sleep_min_s`..`sleep_max_s`; clicking the pet while
    # asleep startles it awake (motion + LLM line via ChatRequest event="wake").
    sleep_enabled: bool = True
    sleep_check_interval_s: float = 1.0  # sleep state-machine check cadence
    sleep_idle_min_s: float = 120.0  # untouched for this long before a roll is allowed
    sleep_probability: float = Field(0.5, ge=0.0, le=1.0)  # roll per idle session
    sleep_min_s: float = 15.0  # shortest sleep episode (seconds)
    sleep_max_s: float = 180.0  # longest sleep episode (seconds)
    wake_speech_enabled: bool = True  # startled wake asks the LLM for a line
    # Edge dive: at irregular random intervals the pet runs off the nearest
    # screen edge (smooth eased glide, character rotated so the head aims at
    # the screen center), waits off-screen for a random spell, then crawls
    # back in through a random edge (head toward center the whole way) and
    # finally rotates back upright. The pet must be untouched for
    # `dive_idle_min_s` before a dive may start; the next dive is scheduled
    # in [dive_interval_min_s, dive_interval_max_s] after each one finishes.
    dive_enabled: bool = True
    dive_check_interval_s: float = 1.0  # dive state-machine check cadence
    dive_interval_min_s: float = 300.0  # shortest gap between dives (seconds)
    dive_interval_max_s: float = 1200.0  # longest gap between dives (seconds)
    dive_move_s: float = 2.5  # exit / re-entry glide duration (seconds)
    dive_upright_s: float = 0.8  # final rotate-back-to-upright duration
    dive_offscreen_min_s: float = 15.0  # shortest off-screen spell (seconds)
    dive_offscreen_max_s: float = 60.0  # longest off-screen spell (seconds)
    dive_idle_min_s: float = 15.0  # untouched this long before a dive may start
    # Click feedback sound (path relative to project root, empty = disabled)
    # and its cooldown between plays
    click_sound_path: str = ""
    click_sound_cooldown_s: float = 3.0


class LLMConfig(BaseModel):
    """LLM backend settings."""
    engine: Literal["ollama", "openai", "openrouter"] = "ollama"
    model: str = "qwen2.5:7b"
    base_url: str = "http://localhost:11434/v1"
    api_key: str = ""  # set via env var LIVE2DPET_LLM_API_KEY
    # Generation parameters
    max_tokens: int = 512
    temperature: float = 0.8
    # Personality
    personality: str = "friendly"  # references personality template
    character_name: str = "Pet"
    character_description: str = ""  # custom character description (overrides personality tone if non-empty)
    user_identity: str = "主人"  # how the LLM sees the user (e.g. "主人", "搭档", "前辈")
    # History
    max_history_messages: int = 20
    summarization_enabled: bool = True


class GSVConfig(BaseModel):
    """Voice synthesis backend settings."""
    engine: Literal["cosyvoice", "gptsovits"] = "cosyvoice"
    # CosyVoice settings
    cosyvoice_model_dir: str = ""
    cosyvoice_api_url: str = "http://localhost:50000"
    # GPT-SoVITS settings
    gptsovits_api_url: str = "http://localhost:9880"
    gptsovits_gpt_model_path: str = ""  # path to GPT model weights (e.g., GPT_weights_v2/e15.ckpt)
    gptsovits_sovits_model_path: str = ""  # path to SoVITS model weights (e.g., SoVITS_weights_v2/e28s.pth)
    # Reference audio for voice cloning
    ref_audio_dir: str = "gsv_backend/voices"
    default_ref_audio: str = "default_reference.wav"
    default_prompt_text: str = ""
    # Reference audio language (api_v2: prompt_lang). Must be one of the
    # server's supported languages or /tts returns 400.
    default_prompt_lang: Literal[
        "auto", "auto_yue", "en", "zh", "ja", "yue", "ko",
        "all_zh", "all_ja", "all_yue", "all_ko",
    ] = "zh"
    # Target text language (api_v2: text_lang). "auto" lets the server
    # detect per-segment; pick a concrete language for more stable output.
    text_lang: Literal[
        "auto", "auto_yue", "en", "zh", "ja", "yue", "ko",
        "all_zh", "all_ja", "all_yue", "all_ko",
    ] = "auto"
    # GPT-SoVITS sampling parameters, passed straight to /tts
    top_k: int = 15
    top_p: float = 1.0
    temperature: float = 1.0
    # Global speed multiplier applied on top of the per-emotion style speed
    speed_factor: float = 1.0
    # Text split method (api_v2: text_split_method): cut0..cut5
    text_split_method: str = "cut5"
    # Random seed for reproducibility (-1 = random)
    seed: int = -1
    # Audio output
    sample_rate: int = 24000
    streaming: bool = True
    streaming_mode: int = 1  # 0=off, 1=best quality, 2=normal, 3=fast
    # Debug: export each audio chunk as a separate WAV file to debug_audio/
    debug_audio_export: bool = Field(default=False, description="Export audio chunks to debug_audio/ folder")
    # Emotion → voice style mapping
    emotion_styles: dict = Field(default_factory=lambda: {
        "happy":   {"speed": 1.1, "prompt": "用开心愉快的语气说"},
        "sad":     {"speed": 0.9, "prompt": "用悲伤低落的语气说"},
        "angry":   {"speed": 1.2, "prompt": "用生气愤怒的语气说"},
        "neutral": {"speed": 1.0, "prompt": "用平静自然的语气说"},
        "excited": {"speed": 1.3, "prompt": "用兴奋激动的语气说"},
        "gentle":  {"speed": 0.95, "prompt": "用温柔亲切的语气说"},
        "surprised": {"speed": 1.15, "prompt": "用惊讶的语气说"},
        "fearful": {"speed": 1.05, "prompt": "用害怕担忧的语气说"},
    })


class MonitorConfig(BaseModel):
    """System monitor backend settings."""
    # Polling intervals in seconds
    hw_poll_interval_s: float = 2.0
    screenshot_interval_s: float = 30.0
    # Screenshot settings
    screenshot_enabled: bool = True  # privacy kill-switch: capture & vision off
    screenshot_quality: int = 80
    screenshot_max_width: int = 1920
    # Vision API for screen analysis
    vision_api: Literal["openai", "claude", "qwen"] = "openai"
    vision_model: str = "gpt-4o-mini"
    vision_api_key: str = ""  # set via env var LIVE2DPET_VISION_API_KEY
    vision_api_base_url: str = ""
    # Context analysis
    context_analysis_prompt: str = "简要描述屏幕上的内容，用户正在做什么，限20字以内。"
    context_suggestion_enabled: bool = True
    # Proactive ambient comments (frontend trigger cadence & thresholds)
    proactive_enabled: bool = True
    proactive_interval_s: float = 300.0  # trigger check cadence in the frontend (5 min)
    proactive_cpu_high_threshold: float = 80.0  # sustained avg over last ~3 polls
    proactive_battery_low_threshold: float = 20.0
    # After a sleep episode the pet needs a visible-awake beat before
    # ambient chatter: edges that accumulated during sleep (e.g. an
    # app_switch) would otherwise fire on the first tick after waking,
    # reading as "the sleeping pet roasted". Silent for this many seconds
    # after any wake (natural or startled); manual roasts are unaffected.
    proactive_wake_grace_s: float = 10.0
    # [DEV] show a "roast now" button under the chat input to trigger an
    # immediate proactive comment instead of waiting for the interval timer
    dev_proactive_button: bool = False
    # [DEV] roast-now 收集窗口内额外拍&分析 3 次截图（前端工作线程复用
    # monitor_backend 视觉模块），把视觉摘要并入吐槽 context，验证多模态链路
    dev_roast_vision: bool = False
    # roast-now: the frontend samples the foreground window over a random
    # window in [min, max] seconds after the click before asking the LLM,
    # so the roast reflects what the user does AFTER clicking (e.g. a
    # switch back to the editor) instead of the pet's own window
    roast_collect_min_s: float = 5.0
    roast_collect_max_s: float = 10.0
    # Rule-based suggestion thresholds (suggestions.py fallback)
    suggestion_ram_threshold: float = 90.0
    suggestion_disk_threshold: float = 95.0


class LoggingConfig(BaseModel):
    """Logging configuration."""
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    format: str = "%(asctime)s | %(name)-12s | %(levelname)-8s | %(message)s"
    date_format: str = "%H:%M:%S"
    log_dir: str = "logs"
    max_file_size_mb: int = 10
    backup_count: int = 3


# ──────────────────────────────────────────────
# Top-level config
# ──────────────────────────────────────────────

class AppConfig(BaseModel):
    """Root configuration aggregating all sections."""
    zeromq: ZeroMQConfig = Field(default_factory=ZeroMQConfig)
    frontend: FrontendConfig = Field(default_factory=FrontendConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    gsv: GSVConfig = Field(default_factory=GSVConfig)
    monitor: MonitorConfig = Field(default_factory=MonitorConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)


# ──────────────────────────────────────────────
# Config loader
# ──────────────────────────────────────────────

def _find_project_root() -> Path:
    """Find project root by looking for config.yaml or pyproject.toml."""
    current = Path.cwd()
    for ancestor in [current, *current.parents]:
        if (ancestor / "config.yaml").exists() or (ancestor / "pyproject.toml").exists():
            return ancestor
    return current


def load_config(config_path: Optional[str | Path] = None) -> AppConfig:
    """Load and validate configuration from YAML file.

    Resolution order (later overrides earlier):
    1. config.yaml in project root
    2. Environment variables (LIVE2DPET_* prefix)

    Environment variable mapping:
        LIVE2DPET_LLM_API_KEY     → llm.api_key
        LIVE2DPET_VISION_API_KEY  → monitor.vision_api_key
        LIVE2DPET_LLM_BASE_URL    → llm.base_url
        LIVE2DPET_GSV_ENGINE      → gsv.engine
    """
    project_root = _find_project_root()

    if config_path is None:
        config_path = project_root / "config.yaml"

    config_path = Path(config_path)

    # Load YAML
    raw_data: dict = {}
    if config_path.exists():
        with open(config_path, "r", encoding="utf-8") as f:
            raw_data = yaml.safe_load(f) or {}

    # Apply environment variable overrides
    _apply_env_overrides(raw_data)

    # Validate via Pydantic
    config = AppConfig(**raw_data)

    # Resolve paths relative to project root
    _resolve_paths(config, project_root)

    return config


# Keys injected from LIVE2DPET_* env vars by the last load_config() call.
# save_config() consults this so secrets provided via environment variables
# (env-only setups) are never persisted back into config.yaml in plaintext.
_env_injected_keys: set[tuple[str, str]] = set()


def _apply_env_overrides(raw: dict) -> None:
    """Overlay environment variables onto raw config dict."""
    _env_injected_keys.clear()
    env_map = {
        "LIVE2DPET_LLM_API_KEY":       ("llm", "api_key"),
        "LIVE2DPET_VISION_API_KEY":     ("monitor", "vision_api_key"),
        "LIVE2DPET_LLM_BASE_URL":      ("llm", "base_url"),
        "LIVE2DPET_LLM_ENGINE":        ("llm", "engine"),
        "LIVE2DPET_LLM_MODEL":         ("llm", "model"),
        "LIVE2DPET_GSV_ENGINE":        ("gsv", "engine"),
        "LIVE2DPET_GSV_API_URL":       ("gsv", "gptsovits_api_url"),
        # Machine-specific model paths — overridable so config.yaml stays shareable
        "LIVE2DPET_GSV_GPT_MODEL_PATH":  ("gsv", "gptsovits_gpt_model_path"),
        "LIVE2DPET_GSV_SOVITS_MODEL_PATH": ("gsv", "gptsovits_sovits_model_path"),
        "LIVE2DPET_VISION_MODEL":      ("monitor", "vision_model"),
        "LIVE2DPET_DEBUG_AUDIO":       ("gsv", "debug_audio_export"),
    }

    for env_var, (section, key) in env_map.items():
        value = os.environ.get(env_var)
        if value:
            raw.setdefault(section, {})[key] = value
            _env_injected_keys.add((section, key))


def _resolve_paths(config: AppConfig, project_root: Path) -> None:
    """Resolve relative paths in config to absolute paths."""
    # Resolve model_dir
    if not Path(config.frontend.model_dir).is_absolute():
        config.frontend.model_dir = str(
            project_root / config.frontend.model_dir
        )

    # Resolve ref_audio_dir
    if not Path(config.gsv.ref_audio_dir).is_absolute():
        config.gsv.ref_audio_dir = str(
            project_root / config.gsv.ref_audio_dir
        )

    # Resolve log_dir
    if not Path(config.logging.log_dir).is_absolute():
        config.logging.log_dir = str(
            project_root / config.logging.log_dir
        )

    # Resolve click sound path (empty = disabled)
    if config.frontend.click_sound_path and not Path(config.frontend.click_sound_path).is_absolute():
        config.frontend.click_sound_path = str(
            project_root / config.frontend.click_sound_path
        )


def save_config(config: AppConfig, config_path: Optional[str | Path] = None) -> None:
    """Persist the in-memory AppConfig back to config.yaml.

    Converts absolute paths back to project-relative paths before writing,
    and preserves all config sections with their original structure.

    Args:
        config: The AppConfig instance to persist.
        config_path: Optional path to the YAML file. Defaults to project root's
                     config.yaml.
    """
    project_root = _find_project_root()

    if config_path is None:
        config_path = project_root / "config.yaml"

    config_path = Path(config_path)

    # Dump model to dict
    data = config.model_dump()

    # Drop keys that came from environment variables — an env-only setup
    # must not leak API keys into config.yaml the first time settings are
    # saved. Keys the user typed into config.yaml itself are preserved.
    for section, key in _env_injected_keys:
        data.get(section, {}).pop(key, None)

    # Convert absolute paths back to project-relative so the config file
    # stays portable and doesn't embed machine-specific absolute paths.
    def _relativize(key_path: list[str]) -> None:
        """Convert an absolute path field to project-relative, in-place."""
        d = data
        for key in key_path[:-1]:
            d = d[key]
        last = key_path[-1]
        value = d[last]
        if value and not Path(value).is_absolute():
            return
        try:
            rel = str(Path(value).relative_to(project_root))
            d[last] = rel
        except (ValueError, TypeError):
            pass  # path is outside project root, leave as-is

    _relativize(["frontend", "model_dir"])
    _relativize(["frontend", "click_sound_path"])
    _relativize(["gsv", "ref_audio_dir"])
    _relativize(["logging", "log_dir"])

    # Write YAML with clean formatting
    with open(config_path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True, sort_keys=False)
