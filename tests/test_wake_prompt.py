"""Tests for build_wake_prompt — startled-wake prompt (pet clicked while asleep)."""

from llm_backend.personality import build_wake_prompt, get_personality


def _build(**kwargs):
    personality = kwargs.pop("personality", get_personality("friendly"))
    return build_wake_prompt(personality, **kwargs)


class TestBuildWakePrompt:
    def test_contains_character_name_and_tone(self):
        p = _build(character_name="千早爱音", character_description="")
        assert "千早爱音" in p
        assert "活泼可爱" in p  # default friendly tone

    def test_contains_all_personality_constraints(self):
        personality = get_personality("tsundere")
        p = build_wake_prompt(personality)
        for rule in personality.constraints:
            assert rule in p

    def test_wake_scenario_present(self):
        p = _build()
        assert "被吓醒了" in p or "被惊醒" in p
        assert "睡得香" in p
        assert "被吵醒" in p

    def test_no_screen_context_obsession(self):
        """The wake line must not drift into data/screen commentary.

        (The personality tone itself may mention screens — what matters is
        the wake-specific rule forbidding it.)
        """
        p = _build()
        assert "不要扯到屏幕内容" in p

    def test_no_questions_back(self):
        p = _build()
        assert "不要反问" in p

    def test_silence_forbidden(self):
        """A user click deserves a reaction — no silence escape hatch."""
        p = _build()
        assert "不允许沉默" in p
        assert "不能是空字符串" in p
        assert '{"emotion": "neutral", "reply": ""}' not in p
        assert "保持沉默" not in p

    def test_recent_history_injected(self):
        p = _build(recent_history=["主人辛苦了~", "别太累了哦"])
        assert "- 主人辛苦了~" in p
        assert "- 别太累了哦" in p

    def test_no_history_section_when_empty(self):
        p = _build(recent_history=None)
        assert "# 你近期说过的话" not in p

    def test_custom_character_description_overrides_tone(self):
        p = _build(character_description="你是一只话痨的鹦鹉")
        assert "话痨的鹦鹉" in p
        assert "活泼可爱" not in p

    def test_output_format_section_present(self):
        p = _build()
        assert "# 回复格式" in p
        assert '{"emotion": "情感标签", "reply": "你的话"}' in p
        assert "happy, sad, angry, neutral, excited, gentle, surprised, fearful" in p

    def test_examples_present(self):
        p = _build()
        assert "好：" in p
        assert "反例" in p
