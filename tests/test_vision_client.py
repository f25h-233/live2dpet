"""Tests for monitor_backend.vision_client — providers, parsing, factory."""

import json

import httpx
import pytest

from monitor_backend.vision_client import (
    AnthropicVisionClient,
    OpenAICompatibleVisionClient,
    VisionResult,
    get_vision_client,
    parse_vision_response,
)
from shared.config import MonitorConfig

IMAGE_B64 = "QUJD"  # "ABC" — content doesn't matter for request-shape tests


def _openai_handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content)
    content = body["messages"][0]["content"]
    assert any(
        isinstance(part, dict)
        and part.get("type") == "image_url"
        and part["image_url"]["url"].startswith("data:image/jpeg;base64,")
        for part in content
    )
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": '{"summary": "用户在写代码"}'}}]},
    )


def _claude_handler(request: httpx.Request) -> httpx.Response:
    assert request.headers["x-api-key"] == "sk-test"
    assert request.headers["anthropic-version"] == "2023-06-01"
    body = json.loads(request.content)
    content = body["messages"][0]["content"]
    assert any(
        isinstance(part, dict)
        and part.get("type") == "image"
        and part["source"]["type"] == "base64"
        and part["source"]["media_type"] == "image/jpeg"
        for part in content
    )
    return httpx.Response(
        200,
        json={
            "content": [
                {"type": "text", "text": '{"summary": "看视频中", "suggestion": "休息一下吧"}'}
            ]
        },
    )


class TestOpenAICompatibleClient:
    def test_openai_request_shape(self):
        cfg = MonitorConfig(vision_api="openai", vision_api_key="sk-x")
        client = OpenAICompatibleVisionClient(
            cfg, transport=httpx.MockTransport(_openai_handler)
        )
        result = client.analyze(IMAGE_B64, "描述屏幕")
        client.close()
        assert result.summary == "用户在写代码"

    def test_qwen_default_base_url(self):
        cfg = MonitorConfig(vision_api="qwen", vision_api_key="sk-x")
        client = OpenAICompatibleVisionClient(cfg)
        assert client._chat_url.startswith("https://dashscope.aliyuncs.com/compatible-mode")
        client.close()

    def test_openai_default_base_url(self):
        cfg = MonitorConfig(vision_api="openai", vision_api_key="sk-x")
        client = OpenAICompatibleVisionClient(cfg)
        assert client._chat_url.startswith("https://api.openai.com/v1")
        client.close()


class TestAnthropicClient:
    def test_claude_request_shape_and_parse(self):
        cfg = MonitorConfig(vision_api="claude", vision_api_key="sk-test")
        client = AnthropicVisionClient(
            cfg, transport=httpx.MockTransport(_claude_handler)
        )
        result = client.analyze(IMAGE_B64, "描述屏幕")
        client.close()
        assert result.summary == "看视频中"
        assert result.suggestion == "休息一下吧"


class TestParseVisionResponse:
    def test_strict_json(self):
        r = parse_vision_response('{"summary": "A", "suggestion": "B"}')
        assert r == VisionResult(summary="A", suggestion="B")

    def test_missing_suggestion_becomes_none(self):
        r = parse_vision_response('{"summary": "A"}')
        assert r.suggestion is None

    def test_regex_fallback(self):
        r = parse_vision_response('以下是结果：{"summary": "打字中", "suggestion": ""}')
        assert r.summary == "打字中"
        assert r.suggestion is None

    def test_plain_text_fallback(self):
        r = parse_vision_response("用户在浏览网页")
        assert r.summary == "用户在浏览网页"
        assert r.suggestion is None

    def test_empty_input(self):
        r = parse_vision_response("")
        assert r.summary == ""
        assert r.suggestion is None

    def test_summary_capped_at_100_chars(self):
        r = parse_vision_response(f'{{"summary": "{"x" * 300}"}}')
        assert len(r.summary) == 100

    def test_non_string_input_degrades(self):
        """Content-as-list (some OpenAI-compatible endpoints) must not raise."""
        r = parse_vision_response([{"type": "text", "text": "hi"}])
        assert r == VisionResult(summary="", suggestion=None)


class TestFactory:
    def test_no_key_returns_none(self):
        assert get_vision_client(MonitorConfig(vision_api_key="")) is None

    def test_unknown_api_raises(self):
        cfg = MonitorConfig(vision_api_key="sk-x")
        # Literal field rejects invalid values at construction; force it
        cfg = cfg.model_copy(update={"vision_api": "unknown"})  # type: ignore[arg-type]
        with pytest.raises(ValueError):
            get_vision_client(cfg)

    def test_openai_factory(self):
        client = get_vision_client(MonitorConfig(vision_api="openai", vision_api_key="k"))
        assert isinstance(client, OpenAICompatibleVisionClient)
        client.close()

    def test_claude_factory(self):
        client = get_vision_client(MonitorConfig(vision_api="claude", vision_api_key="k"))
        assert isinstance(client, AnthropicVisionClient)
        client.close()


class TestErrorHandling:
    def test_http_401_returns_empty_not_raises(self):
        def _unauthorized(request):
            return httpx.Response(401, json={"error": "bad key"})

        cfg = MonitorConfig(vision_api="openai", vision_api_key="bad")
        client = OpenAICompatibleVisionClient(
            cfg, transport=httpx.MockTransport(_unauthorized)
        )
        result = client.analyze(IMAGE_B64, "描述屏幕")
        client.close()
        assert result == VisionResult(summary="", suggestion=None)

    def test_network_error_returns_empty_not_raises(self):
        def _boom(request):
            raise httpx.ConnectError("connection refused")

        cfg = MonitorConfig(vision_api="openai", vision_api_key="k")
        client = OpenAICompatibleVisionClient(
            cfg, transport=httpx.MockTransport(_boom)
        )
        result = client.analyze(IMAGE_B64, "描述屏幕")
        client.close()
        assert result.summary == ""
