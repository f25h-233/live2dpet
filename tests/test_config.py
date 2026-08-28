"""Tests for shared/config.py — load/save round-trips and the env-key
persistence guard: API keys injected via LIVE2DPET_* env vars must never
be written back into config.yaml in plaintext, while keys the user typed
into the file itself are preserved.
"""

from pathlib import Path

import yaml

from shared.config import AppConfig, load_config, save_config

SECRET_ENV_VARS = ["LIVE2DPET_LLM_API_KEY", "LIVE2DPET_VISION_API_KEY"]


def _clear_secret_env(monkeypatch) -> None:
    """Isolate from any LIVE2DPET_* vars set on the developer machine."""
    for var in SECRET_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _write_yaml(path, data: dict) -> None:
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")


def test_load_override_env_over_yaml(monkeypatch, tmp_path):
    _clear_secret_env(monkeypatch)
    cfg_path = tmp_path / "config.yaml"
    _write_yaml(
        cfg_path,
        {"llm": {"api_key": "yaml-key", "model": "yaml-model"}},
    )
    monkeypatch.setenv("LIVE2DPET_LLM_API_KEY", "env-key")

    config = load_config(cfg_path)

    assert config.llm.api_key == "env-key"   # env wins over yaml
    assert config.llm.model == "yaml-model"  # non-overridden field untouched


def test_save_skips_env_injected_api_keys(monkeypatch, tmp_path):
    _clear_secret_env(monkeypatch)
    cfg_path = tmp_path / "config.yaml"
    _write_yaml(
        cfg_path,
        {"llm": {"api_key": ""}, "monitor": {"vision_api_key": ""}},
    )
    monkeypatch.setenv("LIVE2DPET_LLM_API_KEY", "llm-secret")
    monkeypatch.setenv("LIVE2DPET_VISION_API_KEY", "vision-secret")

    config = load_config(cfg_path)
    save_config(config, cfg_path)

    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert "api_key" not in saved.get("llm", {})
    assert "vision_api_key" not in saved.get("monitor", {})
    assert "llm-secret" not in cfg_path.read_text(encoding="utf-8")


def test_save_preserves_manually_written_api_keys(monkeypatch, tmp_path):
    _clear_secret_env(monkeypatch)
    cfg_path = tmp_path / "config.yaml"
    _write_yaml(cfg_path, {"llm": {"api_key": "typed-key"}})

    config = load_config(cfg_path)  # no env vars → key not marked as injected
    save_config(config, cfg_path)

    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert saved["llm"]["api_key"] == "typed-key"


ALL_ENV_VARS = [
    "LIVE2DPET_LLM_API_KEY", "LIVE2DPET_LLM_BASE_URL", "LIVE2DPET_LLM_ENGINE",
    "LIVE2DPET_LLM_MODEL", "LIVE2DPET_GSV_ENGINE", "LIVE2DPET_GSV_API_URL",
    "LIVE2DPET_GSV_GPT_MODEL_PATH", "LIVE2DPET_GSV_SOVITS_MODEL_PATH",
    "LIVE2DPET_VISION_API_KEY", "LIVE2DPET_VISION_MODEL",
    "LIVE2DPET_DEBUG_AUDIO",
]


def _clear_all_env(monkeypatch) -> None:
    """Isolate from every LIVE2DPET_* var that could be set on the dev machine."""
    for var in ALL_ENV_VARS:
        monkeypatch.delenv(var, raising=False)


def _config_path(tmp_path):
    return tmp_path / "config.yaml"


def test_load_defaults_when_no_yaml(monkeypatch, tmp_path):
    """No config.yaml → all pydantic defaults."""
    _clear_all_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    config = load_config()
    assert config.llm.engine == "ollama"
    assert config.llm.model == "qwen2.5:7b"
    assert config.frontend.sleep_enabled is True
    assert config.zeromq.heartbeat_timeout_s == 10.0


def test_load_yaml_overrides_defaults(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    cfg_path = _config_path(tmp_path)
    _write_yaml(cfg_path, {"llm": {"model": "custom-model"}, "gsv": {"engine": "gptsovits"}})

    config = load_config(cfg_path)

    assert config.llm.model == "custom-model"
    assert config.gsv.engine == "gptsovits"
    assert config.llm.engine == "ollama"  # untouched section keeps default


def test_load_resolves_relative_paths_against_project_root(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    monkeypatch.chdir(tmp_path)  # _find_project_root() walks up from cwd
    _write_yaml(
        cfg := _config_path(tmp_path),
        {
            "frontend": {"model_dir": "models/x"},
            "gsv": {"ref_audio_dir": "voices"},
            "logging": {"log_dir": "logs"},
        },
    )

    config = load_config(cfg)

    assert config.frontend.model_dir == str(tmp_path / "models/x")
    assert config.gsv.ref_audio_dir == str(tmp_path / "voices")
    assert config.logging.log_dir == str(tmp_path / "logs")


def test_save_roundtrip_preserves_all_sections(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    cfg_path = _config_path(tmp_path)
    _write_yaml(cfg_path, {"llm": {"temperature": 0.5}, "monitor": {"proactive_enabled": False}})

    config = load_config(cfg_path)
    config.llm.temperature = 0.7
    save_config(config, cfg_path)

    saved = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    assert saved["llm"]["temperature"] == 0.7
    assert saved["monitor"]["proactive_enabled"] is False
    # Defaults not in the original yaml are dumped too (full model dump)
    assert saved["llm"]["model"] == "qwen2.5:7b"


def test_save_relativizes_paths_back(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    _write_yaml(
        cfg := _config_path(tmp_path),
        {"frontend": {"model_dir": "models/x"}, "gsv": {"ref_audio_dir": "voices"}},
    )

    config = load_config(cfg)
    assert config.frontend.model_dir == str(tmp_path / "models/x")  # absolute in memory
    save_config(config, cfg)

    saved = yaml.safe_load(cfg_path_text := cfg.read_text(encoding="utf-8"))
    # Path.relative_to() uses the OS separator, so normalize to "/" for
    # a platform-independent assertion (Windows yields "models\\x").
    assert Path(saved["frontend"]["model_dir"]).as_posix() == "models/x"
    assert Path(saved["gsv"]["ref_audio_dir"]).as_posix() == "voices"


def test_save_keeps_outside_root_path_absolute(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    outside = str(tmp_path.parent / "outside" / "sounds")
    _write_yaml(
        cfg := _config_path(tmp_path),
        {"frontend": {"click_sound_path": outside}},
    )

    config = load_config(cfg)  # absolute path → untouched by _resolve_paths
    save_config(config, cfg)

    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert saved["frontend"]["click_sound_path"] == outside


def test_save_keeps_empty_path_empty(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    monkeypatch.chdir(tmp_path)
    _write_yaml(cfg := _config_path(tmp_path), {"frontend": {"click_sound_path": ""}})

    config = load_config(cfg)
    save_config(config, cfg)

    saved = yaml.safe_load(cfg.read_text(encoding="utf-8"))
    assert saved["frontend"]["click_sound_path"] == ""


def test_env_overrides_full_mapping(monkeypatch, tmp_path):
    _clear_all_env(monkeypatch)
    cfg_path = _config_path(tmp_path)
    _write_yaml(cfg_path, {})
    monkeypatch.setenv("LIVE2DPET_LLM_BASE_URL", "http://env-host:9999/v1")
    monkeypatch.setenv("LIVE2DPET_LLM_ENGINE", "openrouter")
    monkeypatch.setenv("LIVE2DPET_LLM_MODEL", "env-model")
    monkeypatch.setenv("LIVE2DPET_GSV_ENGINE", "gptsovits")
    monkeypatch.setenv("LIVE2DPET_GSV_API_URL", "http://gsv-env:9880")
    monkeypatch.setenv("LIVE2DPET_GSV_GPT_MODEL_PATH", "gpt.ckpt")
    monkeypatch.setenv("LIVE2DPET_GSV_SOVITS_MODEL_PATH", "sovits.pth")
    monkeypatch.setenv("LIVE2DPET_VISION_MODEL", "env-vision")
    monkeypatch.setenv("LIVE2DPET_DEBUG_AUDIO", "true")

    config = load_config(cfg_path)

    assert config.llm.base_url == "http://env-host:9999/v1"
    assert config.llm.engine == "openrouter"
    assert config.llm.model == "env-model"
    assert config.gsv.engine == "gptsovits"
    assert config.gsv.gptsovits_api_url == "http://gsv-env:9880"
    assert config.gsv.gptsovits_gpt_model_path == "gpt.ckpt"
    assert config.gsv.gptsovits_sovits_model_path == "sovits.pth"
    assert config.monitor.vision_model == "env-vision"
    assert config.gsv.debug_audio_export is True
