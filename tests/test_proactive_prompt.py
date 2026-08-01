"""Tests for build_proactive_prompt — proactive ambient-comment prompt."""

from llm_backend.personality import build_proactive_prompt, get_personality


def _build(**kwargs):
    personality = kwargs.pop("personality", get_personality("friendly"))
    return build_proactive_prompt(personality, **kwargs)


class TestBuildProactivePrompt:
    def test_contains_character_name_and_tone(self):
        p = _build(character_name="千早爱音", character_description="")
        assert "千早爱音" in p
        # default friendly tone present
        assert "活泼可爱" in p

    def test_contains_all_personality_constraints(self):
        personality = get_personality("tsundere")
        p = build_proactive_prompt(personality)
        for rule in personality.constraints:
            assert rule in p

    def test_silence_rules_present(self):
        p = _build()
        assert "保持沉默" in p
        assert '{"emotion": "neutral", "reply": ""}' in p
        assert "禁止出现" in p
        assert "不要重复你近期说过的话" in p
        assert "不要向主人提问" in p

    def test_ability_boundary_present(self):
        """Pet must never promise actions it cannot perform."""
        p = _build()
        assert "无法操作电脑" in p
        assert "绝不能承诺" in p

    def test_normal_values_not_worth_mentioning(self):
        """Normal hardware values (full battery, idle CPU) are not topics."""
        p = _build()
        assert "日常正常数值不值一提" in p
        assert "只有明显异常" in p

    def test_forbids_inventing_facts(self):
        p = _build()
        assert "不要虚构观察里没有的事实" in p

    def test_context_injected(self):
        p = _build(context="CPU 95%，屏幕：用户在写代码")
        assert "CPU 95%，屏幕：用户在写代码" in p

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

    def test_roast_mode_forbids_silence(self):
        """Roast-now (allow_silence=False) removes every silence escape hatch."""
        p = _build(allow_silence=False)
        assert "不允许沉默" in p
        assert "必须吐槽一句" in p
        assert "保持沉默" not in p
        assert '{"emotion": "neutral", "reply": ""}' not in p
        assert "不能是空字符串" in p

    def test_roast_mode_relaxes_normal_value_rule(self):
        p = _build(allow_silence=False)
        assert "日常正常数值不值一提" not in p
        assert "不必等异常才开口" in p

    def test_silence_mode_unchanged_by_default(self):
        p = _build()
        assert "不允许沉默" not in p
        assert "保持沉默" in p
        assert '{"emotion": "neutral", "reply": ""}' in p
