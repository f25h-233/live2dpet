"""Tests for llm_backend.history — conversation history manager."""

import pytest

from llm_backend.history import ConversationHistory, HistoryManager
from shared.config import LLMConfig


# ──────────────────────────────────────────────
# ConversationHistory
# ──────────────────────────────────────────────

class TestConversationHistory:
    """Test per-session conversation history."""

    def test_add_user_message(self):
        """Adding a user message should append to messages list."""
        history = ConversationHistory(session_id="test", max_messages=10)
        history.add_user_message("你好")
        assert len(history.messages) == 1
        assert history.messages[0]["role"] == "user"
        assert history.messages[0]["content"] == "你好"

    def test_add_assistant_message(self):
        """Adding an assistant message should append to messages list."""
        history = ConversationHistory(session_id="test", max_messages=10)
        history.add_assistant_message("你好呀！")
        assert len(history.messages) == 1
        assert history.messages[0]["role"] == "assistant"
        assert history.messages[0]["content"] == "你好呀！"

    def test_last_activity_updated(self):
        """last_activity should be updated on each message."""
        import time
        history = ConversationHistory(session_id="test", max_messages=10)
        t0 = history.last_activity
        time.sleep(0.01)
        history.add_user_message("hi")
        assert history.last_activity > t0

    def test_trim_when_over_max(self):
        """Messages beyond max_messages should be trimmed."""
        history = ConversationHistory(
            session_id="test",
            max_messages=4,
            summarization_enabled=False,
        )
        for i in range(6):
            history.add_user_message(f"msg{i}")

        # Should keep only the last 4 messages
        assert len(history.messages) == 4
        assert history.messages[0]["content"] == "msg2"
        assert history.messages[-1]["content"] == "msg5"

    def test_summarization_on_trim(self):
        """When summarization is enabled, trimmed messages generate a summary."""
        history = ConversationHistory(
            session_id="test",
            max_messages=4,
            summarization_enabled=True,
        )
        history.add_user_message("今天天气真好")
        history.add_assistant_message("是的主人，阳光明媚~")
        history.add_user_message("我想去公园散步")
        history.add_assistant_message("好主意！呼吸新鲜空气对身体有好处")
        # These two will be trimmed
        history.add_user_message("你觉得穿什么衣服合适")
        history.add_assistant_message("穿轻薄的外套就比较合适~")

        assert len(history.messages) == 4
        assert history.summary != ""
        assert "今天天气真好" in history.summary or "阳光明媚" in history.summary

    def test_to_messages_includes_system_prompt(self):
        """to_messages should include system prompt as first message."""
        history = ConversationHistory(session_id="test", max_messages=10)
        history.add_user_message("你好")
        messages = history.to_messages("你是一只可爱的宠物")
        assert messages[0]["role"] == "system"
        assert messages[0]["content"] == "你是一只可爱的宠物"
        assert messages[1]["role"] == "user"
        assert messages[1]["content"] == "你好"

    def test_to_messages_includes_summary(self):
        """When summary exists, it should be included as a system message."""
        history = ConversationHistory(
            session_id="test",
            max_messages=4,
            summarization_enabled=True,
        )
        # Fill beyond max to trigger summarization
        for i in range(6):
            history.add_user_message(f"message number {i}")
            history.add_assistant_message(f"reply number {i}")

        messages = history.to_messages("system prompt")
        # Should have: system prompt, summary context, + recent messages
        assert len(messages) >= 1 + 4  # system + summary + window
        assert any("摘要" in m["content"] for m in messages if m["role"] == "system")

    def test_history_updates_on_every_message(self):
        """Verify that messages are correctly ordered."""
        history = ConversationHistory(session_id="test", max_messages=20)
        history.add_user_message("Q1")
        history.add_assistant_message("A1")
        history.add_user_message("Q2")
        history.add_assistant_message("A2")

        messages = history.to_messages("system")
        roles = [m["role"] for m in messages]
        content = [m["content"] for m in messages]
        assert roles == ["system", "user", "assistant", "user", "assistant"]
        assert content[1:] == ["Q1", "A1", "Q2", "A2"]


# ──────────────────────────────────────────────
# HistoryManager
# ──────────────────────────────────────────────

class TestHistoryManager:
    """Test multi-session history manager."""

    def test_get_session_creates_new(self):
        """get_session should create a new session if not found."""
        manager = HistoryManager(max_messages=20)
        session = manager.get_session("session-1")
        assert session.session_id == "session-1"
        assert manager.session_count == 1

    def test_get_session_returns_existing(self):
        """get_session should return existing session for same ID."""
        manager = HistoryManager(max_messages=20)
        s1 = manager.get_session("session-1")
        s1.add_user_message("test")
        s2 = manager.get_session("session-1")
        assert s1 is s2
        assert len(s2.messages) == 1

    def test_delete_session(self):
        """Deleting a session should remove it."""
        manager = HistoryManager(max_messages=20)
        manager.get_session("session-1")
        assert manager.session_count == 1
        assert manager.delete_session("session-1") is True
        assert manager.session_count == 0

    def test_delete_nonexistent_session(self):
        """Deleting nonexistent session returns False."""
        manager = HistoryManager(max_messages=20)
        assert manager.delete_session("nonexistent") is False

    def test_from_config(self):
        """HistoryManager.from_config should read settings from LLMConfig."""
        config = LLMConfig(
            max_history_messages=15,
            summarization_enabled=False,
        )
        manager = HistoryManager.from_config(config)
        assert manager.max_messages == 15
        assert manager.summarization_enabled is False

    def test_session_eviction_at_capacity(self):
        """Oldest session should be evicted when at max capacity."""
        manager = HistoryManager(max_messages=20, max_sessions=3)
        manager.get_session("s1")
        manager.get_session("s2")
        manager.get_session("s3")
        # This should evict s1
        manager.get_session("s4")
        assert manager.session_count == 3
        # s1 should be gone
        assert manager.get_session("s1").messages == []  # new session, not the old one

    def test_multiple_sessions_independent(self):
        """Different sessions should have independent histories."""
        manager = HistoryManager(max_messages=20)
        s1 = manager.get_session("s1")
        s2 = manager.get_session("s2")

        s1.add_user_message("hello from s1")
        s2.add_user_message("hello from s2")

        assert len(s1.messages) == 1
        assert len(s2.messages) == 1
        assert s1.messages[0]["content"] != s2.messages[0]["content"]
