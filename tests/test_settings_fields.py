"""Data-driven settings dialog: FIELDS table integrity + widget round-trip.

The dialog (frontend/settings_window.py) is built entirely from the
module-level ``FIELDS`` list of FieldSpec rows. These tests pin the table
to the config models (every declared key must exist, counts must not
drift) and verify the generic widget factory round-trips values 1:1.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from shared.config import AppConfig
from frontend.settings_window import (
    FIELDS,
    CollapsibleGroupBox,
    SettingsDialog,
)

VALID_WIDGETS = {"line", "text", "int", "float", "bool", "combo"}

# Per-section editable field counts — drift in FIELDS shows up here.
EXPECTED_COUNTS = {
    "frontend": 19,  # 3 Live2D + 7 sleep + 9 dive
    "llm": 12,
    "gsv": 20,
    "monitor": 13,
}

# Config fields deliberately kept OUT of the settings dialog — geometry /
# platform / interaction internals that are window- or code-level concerns,
# non-editable technical mappings, [DEV] roast features, rule thresholds.
# Adding a config field here requires EITHER a FIELDS row OR an entry in
# this table (test_every_editable_config_field_has_ui_row goes red otherwise).
NON_UI_FIELDS = {
    "frontend": {
        "window_width", "window_height", "pet_scale", "frameless",
        "transparent_background", "click_to_chat", "drag_enabled",
        "idle_motion_interval_s", "idle_speech_enabled",
        "click_sound_path", "click_sound_cooldown_s",
    },
    "llm": set(),
    "gsv": {"cosyvoice_model_dir", "emotion_styles"},
    "monitor": {
        "context_analysis_prompt", "proactive_cpu_high_threshold",
        "proactive_battery_low_threshold", "proactive_wake_grace_s",
        "dev_roast_vision", "roast_collect_min_s", "roast_collect_max_s",
        "suggestion_ram_threshold", "suggestion_disk_threshold",
    },
}


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_fields_match_config_models():
    """Every FIELDS row must point at a real config field, exactly once."""
    config = AppConfig()
    seen = set()
    actual: dict[str, int] = {}
    model_classes = {name: getattr(config, name).__class__ for name in EXPECTED_COUNTS}
    for spec in FIELDS:
        assert spec.section in EXPECTED_COUNTS, f"unknown section {spec.section}"
        assert spec.widget in VALID_WIDGETS, f"bad widget {spec.widget} for {spec.section}.{spec.key}"
        assert (spec.section, spec.key) not in seen, f"duplicate {spec.section}.{spec.key}"
        assert spec.key in model_classes[spec.section].model_fields, \
            f"unknown config key {spec.section}.{spec.key}"
        seen.add((spec.section, spec.key))
        actual[spec.section] = actual.get(spec.section, 0) + 1
    assert actual == EXPECTED_COUNTS


def test_every_tab_represented():
    tabs = {spec.tab for spec in FIELDS}
    assert tabs == {"live2d", "llm", "gsv", "monitor"}


def test_combo_fields_have_options():
    config = AppConfig()
    for spec in FIELDS:
        if spec.widget != "combo":
            assert spec.options is None, f"{spec.section}.{spec.key} has stray options"
            continue
        assert spec.options, f"{spec.section}.{spec.key} combo needs options"
        assert all(isinstance(o, tuple) and len(o) == 2 for o in spec.options), \
            f"{spec.section}.{spec.key} options must be (data, label) pairs"
        data_values = [data for data, _ in spec.options]
        current = getattr(getattr(config, spec.section), spec.key)
        assert current in data_values, \
            f"{spec.section}.{spec.key} default {current!r} not among combo options"


def test_spin_fields_have_bounds():
    for spec in FIELDS:
        if spec.widget in ("int", "float"):
            assert spec.min is not None and spec.max is not None, \
                f"{spec.section}.{spec.key} spin needs min/max"
            assert spec.min < spec.max


def test_roundtrip_defaults(qapp):
    """Widgets built from config defaults must read back the same values."""
    config = AppConfig()
    dialog = SettingsDialog(config)
    values = dialog.collect_values()
    assert set(values) == set(EXPECTED_COUNTS)
    for section, kv in values.items():
        model = getattr(config, section)
        assert len(kv) == EXPECTED_COUNTS[section]
        for key, value in kv.items():
            assert getattr(model, key) == value, \
                f"{section}.{key}: widget={value!r} config={getattr(model, key)!r}"


def test_roundtrip_after_edit(qapp):
    """A user edit flows back out through collect_values."""
    config = AppConfig()
    dialog = SettingsDialog(config)
    dialog._widgets["llm.max_tokens"].setValue(1024)
    dialog._widgets["gsv.top_p"].setValue(0.75)
    dialog._widgets["monitor.screenshot_enabled"].setChecked(False)
    dialog._widgets["llm.character_description"].setPlainText("  a cat from another world  ")
    values = dialog.collect_values()
    assert values["llm"]["max_tokens"] == 1024
    assert values["gsv"]["top_p"] == 0.75
    assert values["monitor"]["screenshot_enabled"] is False
    assert values["llm"]["character_description"] == "a cat from another world"


def test_dev_groups_start_collapsed(qapp):
    dialog = SettingsDialog(AppConfig())
    collapsibles = dialog.findChildren(CollapsibleGroupBox)
    assert len(collapsibles) == 2  # random sleep + edge dive
    assert all(group.collapsed for group in collapsibles)


def test_engine_hook_updates_defaults(qapp):
    dialog = SettingsDialog(AppConfig())
    combo = dialog._widgets["llm.engine"]
    combo.setCurrentIndex(combo.findData("openai"))
    assert dialog._widgets["llm.base_url"].text() == "https://api.openai.com/v1"
    assert dialog._widgets["llm.model"].text() == "gpt-4o-mini"
    assert dialog._widgets["llm.api_key"].placeholderText() == "sk-..."


def test_vision_api_hook_updates_defaults(qapp):
    dialog = SettingsDialog(AppConfig())
    combo = dialog._widgets["monitor.vision_api"]
    combo.setCurrentIndex(combo.findData("qwen"))
    assert dialog._widgets["monitor.vision_model"].text() == "qwen-vl-plus"
    assert dialog._widgets["monitor.vision_api_base_url"].text() == \
        "https://dashscope.aliyuncs.com/compatible-mode/v1"


def test_tts_engine_toggles_panels(qapp):
    dialog = SettingsDialog(AppConfig())
    combo = dialog._widgets["gsv.engine"]
    combo.setCurrentIndex(combo.findData("cosyvoice"))
    assert dialog._tts_panels["gptsovits"].isHidden()
    assert not dialog._tts_panels["cosyvoice"].isHidden()
    combo.setCurrentIndex(combo.findData("gptsovits"))
    assert not dialog._tts_panels["gptsovits"].isHidden()
    assert dialog._tts_panels["cosyvoice"].isHidden()


def test_every_editable_config_field_has_ui_row():
    """Reverse of test_fields_match_config_models: a config field added to
    an editable section must either get a FIELDS row or be listed in
    NON_UI_FIELDS — otherwise this test goes red."""
    config = AppConfig()
    ui_keys = {(spec.section, spec.key) for spec in FIELDS}
    for section in EXPECTED_COUNTS:
        model = getattr(config, section)
        for key in model.model_fields:
            assert (section, key) in ui_keys or key in NON_UI_FIELDS[section], \
                f"{section}.{key}: added to config but no FIELDS row and no NON_UI_FIELDS entry"


def test_non_ui_list_is_exact_complement():
    """NON_UI_FIELDS must be exactly the config-minus-FIELDS complement — a
    field that gained a UI row must drop out of the exclusion list."""
    config = AppConfig()
    ui_keys = {(spec.section, spec.key) for spec in FIELDS}
    for section in EXPECTED_COUNTS:
        model = getattr(config, section)
        model_keys = set(model.model_fields)
        ui_in_section = {key for (sec, key) in ui_keys if sec == section}
        assert NON_UI_FIELDS[section] == model_keys - ui_in_section, \
            f"{section}: NON_UI_FIELDS drifted from the config-FIELDS complement"
