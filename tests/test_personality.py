"""Tests for llm_backend.personality — personality system and prompt builder."""

import pytest

from llm_backend.personality import (
    PERSONALITY_MAP,
    Personality,
    build_system_prompt,
    get_personality,
)


# ──────────────────────────────────────────────
# Personality definitions
# ──────────────────────────────────────────────

class TestPersonalities:
    """Test built-in personality definitions."""

    def test_all_personalities_have_required_fields(self):
        """Every built-in personality must have name, tone, and speech_style."""
        for name, p in PERSONALITY_MAP.items():
            assert p.name == name
            assert len(p.tone) > 10, f"{name}: tone too short"
            assert len(p.speech_style) > 5, f"{name}: speech_style too short"
            assert len(p.constraints) > 0, f"{name}: no constraints"

    def test_builtin_personalities(self):
        """Verify the set of built-in personalities."""
        names = set(PERSONALITY_MAP.keys())
        assert "friendly" in names
        assert "tsundere" in names
        assert "calm" in names
        assert "mischievous" in names
        assert "shy" in names

    def test_friendly_is_default_example_source(self):
        """Friendly personality has example emotions (used as fallback)."""
        friendly = PERSONALITY_MAP["friendly"]
        assert len(friendly.example_emotions) >= 2

    def test_all_personalities_have_chinese_display_names(self):
        """Display names should contain Chinese text."""
        for p in PERSONALITY_MAP.values():
            assert any('一' <= c <= '鿿' for c in p.display_name), \
                f"{p.name}: display_name has no Chinese characters"


# ──────────────────────────────────────────────
# get_personality — lookup and fallback
# ──────────────────────────────────────────────

class TestGetPersonality:
    """Test personality lookup."""

    def test_exact_match(self):
        """Lookup by exact name."""
        p = get_personality("friendly")
        assert p.name == "friendly"

    def test_case_insensitive(self):
        """Lookup should be case-insensitive."""
        p = get_personality("TSUNDERE")
        assert p.name == "tsundere"

    def test_unknown_falls_back_to_friendly(self):
        """Unknown personality names fall back to friendly."""
        p = get_personality("nonexistent")
        assert p.name == "friendly"


# ──────────────────────────────────────────────
# build_system_prompt
# ──────────────────────────────────────────────

class TestBuildSystemPrompt:
    """Test system prompt construction."""

    def test_prompt_contains_character_name(self):
        """System prompt should include the character name."""
        personality = PERSONALITY_MAP["friendly"]
        prompt = build_system_prompt(personality, character_name="小助手")
        assert "小助手" in prompt

    def test_prompt_contains_output_format_instructions(self):
        """System prompt must instruct JSON output format."""
        personality = PERSONALITY_MAP["friendly"]
        prompt = build_system_prompt(personality, character_name="Pet")
        assert "emotion" in prompt
        assert "reply" in prompt
        assert "JSON" in prompt or "json" in prompt

    def test_prompt_contains_emotion_list(self):
        """System prompt should list valid emotions."""
        personality = PERSONALITY_MAP["friendly"]
        prompt = build_system_prompt(personality, character_name="Pet")
        assert "happy" in prompt
        assert "sad" in prompt
        assert "neutral" in prompt

    def test_prompt_contains_personality_tone(self):
        """System prompt should embed the personality tone."""
        personality = PERSONALITY_MAP["tsundere"]
        prompt = build_system_prompt(personality, character_name="Pet")
        assert "傲娇" in prompt or "tsundere" in prompt.lower()

    def test_prompt_with_screen_context(self):
        """Screen context should be included when provided."""
        personality = PERSONALITY_MAP["friendly"]
        screen_ctx = "用户正在浏览一个编程网站，屏幕上有很多代码。"
        prompt = build_system_prompt(
            personality, character_name="Pet", screen_context=screen_ctx
        )
        assert screen_ctx in prompt
        assert "屏幕" in prompt
        # ability boundary: pet can only talk, must not promise actions
        assert "无法操作电脑" in prompt

    def test_prompt_without_screen_context(self):
        """Without screen context, no screen section should appear."""
        personality = PERSONALITY_MAP["friendly"]
        prompt = build_system_prompt(personality, character_name="Pet")
        # The word "屏幕" should only appear if context is provided
        assert "主人当前屏幕内容" not in prompt

    def test_prompt_contains_examples(self):
        """System prompt should include few-shot examples."""
        personality = PERSONALITY_MAP["friendly"]
        prompt = build_system_prompt(personality, character_name="Pet")
        assert "示例" in prompt
        # Should contain at least one example reply
        assert "主人回来啦" in prompt or "工作辛苦了" in prompt

    def test_prompt_tsundere_examples(self):
        """Tsundere personality should have distinct examples."""
        personality = PERSONALITY_MAP["tsundere"]
        prompt = build_system_prompt(personality, character_name="Pet")
        assert "哼" in prompt
