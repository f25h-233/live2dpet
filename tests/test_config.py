"""Tests for shared/config.py — load/save round-trips and the env-key
persistence guard: API keys injected via LIVE2DPET_* env vars must never
be written back into config.yaml in plaintext, while keys the user typed
into the file itself are preserved.
"""

import yaml

from shared.config import load_config, save_config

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
