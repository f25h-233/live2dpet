"""Tests for the shared protocol — ChatRequest.proactive round-trips."""

import json

from shared.protocol import ChatRequest, parse_message


class TestChatRequestProactive:
    def test_defaults_false(self):
        req = ChatRequest(text="你好")
        assert req.proactive is False

    def test_explicit_true_roundtrip(self):
        req = ChatRequest(text="", context="CPU 95%", proactive=True)
        raw = req.model_dump_json()
        parsed = parse_message(req.model_dump())
        assert isinstance(parsed, ChatRequest)
        assert parsed.proactive is True
        assert parsed.context == "CPU 95%"
        # JSON string round-trips too
        parsed2 = parse_message(json.loads(raw))
        assert parsed2.proactive is True

    def test_absent_field_parses_false(self):
        parsed = parse_message({"type": "chat_request", "text": "hi", "id": "x"})
        assert isinstance(parsed, ChatRequest)
        assert parsed.proactive is False


class TestChatRequestEvent:
    def test_defaults_none(self):
        req = ChatRequest(text="你好")
        assert req.event is None

    def test_wake_event_roundtrip(self):
        req = ChatRequest(text="", proactive=True, event="wake")
        assert req.event == "wake"
        parsed = parse_message(req.model_dump())
        assert isinstance(parsed, ChatRequest)
        assert parsed.proactive is True
        assert parsed.event == "wake"
        # JSON string round-trips too
        parsed2 = parse_message(json.loads(req.model_dump_json()))
        assert parsed2.event == "wake"

    def test_absent_field_parses_none(self):
        parsed = parse_message({"type": "chat_request", "text": "hi", "id": "x"})
        assert isinstance(parsed, ChatRequest)
        assert parsed.event is None
