"""Tests for llm_backend.engine — LLMResponse parsing and engine factory."""

import pytest

from llm_backend.engine import LLMResponse, OpenAICompatibleEngine, get_engine
from shared.config import LLMConfig


# ──────────────────────────────────────────────
# LLMResponse.from_json — emotion extraction
# ──────────────────────────────────────────────

class TestLLMResponseParsing:
    """Test the LLMResponse.from_json parser with various LLM output formats."""

    def test_pure_json(self):
        """Parse clean JSON output with emotion and reply fields."""
        raw = '{"emotion": "happy", "reply": "你好呀！今天过得怎么样？"}'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "happy"
        assert result.reply == "你好呀！今天过得怎么样？"

    def test_json_in_markdown_code_block(self):
        """Parse JSON wrapped in ```json code block."""
        raw = '''好的，我来回复~
```json
{"emotion": "gentle", "reply": "工作辛苦了，记得休息哦~"}
```'''
        result = LLMResponse.from_json(raw)
        assert result.emotion == "gentle"
        assert result.reply == "工作辛苦了，记得休息哦~"

    def test_emotion_prefix_marker(self):
        """Parse [EMOTION:xxx] prefix format."""
        raw = "[EMOTION: sad] 今天好像不太顺利呢..."
        result = LLMResponse.from_json(raw)
        assert result.emotion == "sad"
        assert result.reply == "今天好像不太顺利呢..."

    def test_plain_text_fallback(self):
        """Fall back to neutral emotion for plain text."""
        raw = "你好，我是你的桌面宠物！"
        result = LLMResponse.from_json(raw)
        assert result.emotion == "neutral"
        assert result.reply == raw

    def test_empty_string(self):
        """Handle empty input gracefully."""
        result = LLMResponse.from_json("")
        assert result.emotion == "neutral"
        assert result.reply == ""

    def test_invalid_json_but_valid_prefix(self):
        """When JSON is malformed but emotion prefix exists, use prefix."""
        raw = '[EMOTION: excited] {"broken json'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "excited"
        assert result.reply == '{"broken json'

    def test_invalid_emotion_falls_back_to_neutral(self):
        """Unknown emotion values default to neutral."""
        raw = '{"emotion": "sleepy", "reply": "zzz..."}'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "neutral"
        assert result.reply == "zzz..."

    def test_all_valid_emotions(self):
        """All 8 protocol emotions should be recognized."""
        for emotion in LLMResponse.VALID_EMOTIONS:
            raw = f'{{"emotion": "{emotion}", "reply": "test"}}'
            result = LLMResponse.from_json(raw)
            assert result.emotion == emotion

    def test_multiline_reply(self):
        """Reply text can contain newlines."""
        raw = '{"emotion": "happy", "reply": "第一行\\n第二行\\n第三行"}'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "happy"
        assert "第一行" in result.reply
        assert "第三行" in result.reply

    def test_raw_field_preserved(self):
        """raw field preserves the exact input."""
        raw = '{"emotion": "neutral", "reply": "hi"}'
        result = LLMResponse.from_json(raw)
        assert result.raw == raw

    def test_regex_block_with_trailing_comma(self):
        """Malformed JSON block (trailing comma) extracted via regex."""
        raw = '前面的话 {"emotion": "happy", "reply": "你好",} 后面的字'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "happy"
        assert result.reply == "你好"

    def test_regex_block_unescapes_quotes(self):
        """Regex extraction unescapes \\" when json.loads fails."""
        raw = '{"emotion": "happy", "reply": "他说 \\"你好\\"",}'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "happy"
        assert result.reply == '他说 "你好"'

    def test_regex_block_strips_backslashes(self):
        """Backslash sequences are stripped, not interpreted, on the regex path."""
        raw = '{"emotion": "happy", "reply": "line1\\nline2",}'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "happy"
        assert result.reply == "line1nline2"  # \\n → n (backslash dropped verbatim)

    def test_loose_regex_no_json_block(self):
        """No {..} block at all — loose regex finds the reply field."""
        raw = '闲聊 "reply": "没事的" 结尾没有括号'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "neutral"
        assert result.reply == "没事的"

    def test_loose_regex_with_emotion_and_escape(self):
        """Loose regex picks up a nearby emotion field and strips backslashes."""
        raw = 'text "reply": "a\\tb" then "emotion": "excited" text'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "excited"
        assert result.reply == "atb"  # \\t → t (backslash dropped verbatim)

    def test_regex_invalid_emotion_falls_back_to_neutral(self):
        """Emotion outside the whitelist is neutral even on regex paths."""
        raw = 'x {"emotion": "sleepy", "reply": "zzz",} x'
        result = LLMResponse.from_json(raw)
        assert result.emotion == "neutral"
        assert result.reply == "zzz"


# ──────────────────────────────────────────────
# Engine factory
# ──────────────────────────────────────────────

class TestEngineFactory:
    """Test the get_engine factory function."""

    def test_ollama_engine(self):
        """Default Ollama engine with localhost."""
        config = LLMConfig(
            engine="ollama",
            model="qwen2.5:7b",
            base_url="http://localhost:11434/v1",
        )
        engine = get_engine(config)
        assert isinstance(engine, OpenAICompatibleEngine)
        assert engine.model == "qwen2.5:7b"
        assert engine.base_url == "http://localhost:11434/v1"
        assert engine.api_key == ""

    def test_openai_engine(self):
        """OpenAI engine with API key."""
        config = LLMConfig(
            engine="openai",
            model="gpt-4o-mini",
            base_url="https://api.openai.com/v1",
            api_key="sk-test123",
        )
        engine = get_engine(config)
        assert isinstance(engine, OpenAICompatibleEngine)
        assert engine.model == "gpt-4o-mini"
        assert "Authorization" in engine._headers
        assert engine._headers["Authorization"] == "Bearer sk-test123"

    def test_openrouter_engine(self):
        """OpenRouter engine with custom model."""
        config = LLMConfig(
            engine="openrouter",
            model="anthropic/claude-3-haiku",
            base_url="https://openrouter.ai/api/v1",
            api_key="sk-or-test",
        )
        engine = get_engine(config)
        assert isinstance(engine, OpenAICompatibleEngine)
        assert engine.model == "anthropic/claude-3-haiku"

    def test_unknown_engine_raises(self):
        """Unknown engine type should raise ValueError.

        Use model_construct to bypass Pydantic Literal validation so we
        can test the engine factory's own error handling.
        """
        config = LLMConfig.model_construct(engine="unknown_engine")
        with pytest.raises(ValueError, match="Unknown LLM engine"):
            get_engine(config)

    def test_engine_case_insensitive(self):
        """Engine type in get_engine is case-insensitive.

        Note: LLMConfig Literal validates lowercase only; get_engine
        lowercases input, so 'OLLAMA' in config would fail validation.
        We test get_engine's case handling via model_construct.
        """
        config = LLMConfig.model_construct(
            engine="OLLAMA",
            model="llama3",
            base_url="http://localhost:11434/v1",
            api_key="",
            personality="friendly",
            character_name="Pet",
            max_history_messages=20,
            summarization_enabled=True,
            max_tokens=512,
            temperature=0.8,
        )
        engine = get_engine(config)
        assert isinstance(engine, OpenAICompatibleEngine)


# ──────────────────────────────────────────────
# OpenAICompatibleEngine URL construction
# ──────────────────────────────────────────────

class TestEngineURLConstruction:
    """Test chat URL construction for different base_url formats."""

    def test_url_with_v1_suffix(self):
        """Base URL ending with /v1 → append /chat/completions."""
        engine = OpenAICompatibleEngine(
            base_url="http://localhost:11434/v1",
            model="test",
        )
        assert engine._chat_url == "http://localhost:11434/v1/chat/completions"

    def test_url_without_v1_suffix(self):
        """Base URL without /v1 → append /chat/completions the same way."""
        engine = OpenAICompatibleEngine(
            base_url="https://api.openai.com",
            model="test",
        )
        assert engine._chat_url == "https://api.openai.com/chat/completions"

    def test_url_trailing_slash_stripped(self):
        """Trailing slash is stripped from base_url."""
        engine = OpenAICompatibleEngine(
            base_url="http://localhost:11434/v1/",
            model="test",
        )
        assert engine._chat_url == "http://localhost:11434/v1/chat/completions"
