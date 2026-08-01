"""LLM engine abstraction layer.

Provides a unified interface for different LLM providers (Ollama, OpenAI, OpenRouter)
via OpenAI-compatible chat completions API. Supports both streaming and non-streaming
modes with automatic emotion extraction from structured LLM output.

Architecture:
    BaseLLMEngine          — abstract base with emotion parsing
    OpenAICompatibleEngine — httpx-based client for any OpenAI-compatible API
    get_engine(config)     — factory function
"""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional

import httpx

from shared.config import LLMConfig

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Data types
# ──────────────────────────────────────────────

@dataclass
class LLMResponse:
    """Parsed LLM response with emotion and reply text."""
    emotion: str = "neutral"
    reply: str = ""
    raw: str = ""  # raw LLM output before parsing

    # Valid emotion values from the protocol
    VALID_EMOTIONS = {
        "happy", "sad", "angry", "neutral",
        "excited", "gentle", "surprised", "fearful",
    }

    @classmethod
    def from_json(cls, raw_text: str) -> "LLMResponse":
        """Parse LLM output, expecting JSON with 'emotion' and 'reply' fields.

        The LLM is prompted to output a JSON object:
            {"emotion": "happy", "reply": "你好呀！今天过得怎么样？"}

        If JSON parsing fails, falls back to plain-text heuristics:
        - [EMOTION:xxx] prefix marker
        - Plain text with neutral emotion
        """
        text = raw_text.strip()

        # ── Attempt 1: pure JSON ──
        try:
            data = json.loads(text)
            emotion = data.get("emotion", "neutral")
            reply = data.get("reply", "")
            if emotion not in cls.VALID_EMOTIONS:
                emotion = "neutral"
            return cls(emotion=emotion, reply=reply.strip(), raw=raw_text)
        except (json.JSONDecodeError, TypeError):
            pass

        # ── Attempt 2: JSON embedded in markdown code block ──
        json_match = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', text, re.DOTALL)
        if json_match:
            try:
                data = json.loads(json_match.group(1))
                emotion = data.get("emotion", "neutral")
                reply = data.get("reply", "")
                if emotion not in cls.VALID_EMOTIONS:
                    emotion = "neutral"
                return cls(emotion=emotion, reply=reply.strip(), raw=raw_text)
            except (json.JSONDecodeError, TypeError):
                pass

        # ── Attempt 3: Find JSON object with regex (tolerates minor malformations) ──
        # LLMs sometimes produce slightly malformed JSON or embed it in other text.
        # Try to find any {...} block containing "reply" and extract fields with regex.
        json_block_match = re.search(r'\{[^{}]*"reply"\s*:\s*"[^"]*"[^{}]*\}', text, re.DOTALL)
        if json_block_match:
            block = json_block_match.group(0)
            # Try parsing the matched block as JSON first
            try:
                data = json.loads(block)
                emotion = data.get("emotion", "neutral")
                reply = data.get("reply", "")
                if emotion not in cls.VALID_EMOTIONS:
                    emotion = "neutral"
                return cls(emotion=emotion, reply=reply.strip(), raw=raw_text)
            except (json.JSONDecodeError, TypeError):
                pass

            # If JSON parse still fails, extract fields with regex
            reply_match = re.search(r'"reply"\s*:\s*"((?:[^"\\]|\\.)*)"', block)
            emotion_match = re.search(r'"emotion"\s*:\s*"(\w+)"', block)
            if reply_match:
                reply = re.sub(r'\\(.)', r'\1', reply_match.group(1))  # unescape
                emotion = emotion_match.group(1) if emotion_match else "neutral"
                if emotion not in cls.VALID_EMOTIONS:
                    emotion = "neutral"
                logger.debug("Extracted reply via regex from malformed JSON block")
                return cls(emotion=emotion, reply=reply.strip(), raw=raw_text)

        # ── Attempt 4: Loose regex extraction from the entire text ──
        # Last resort: even if we can't find a clean JSON block, try to find
        # the "reply" field value anywhere in the text.
        reply_match = re.search(r'"reply"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        if reply_match:
            reply = re.sub(r'\\(.)', r'\1', reply_match.group(1))
            emotion_match = re.search(r'"emotion"\s*:\s*"(\w+)"', text)
            emotion = emotion_match.group(1) if emotion_match else "neutral"
            if emotion not in cls.VALID_EMOTIONS:
                emotion = "neutral"
            logger.debug("Extracted reply via loose regex (no valid JSON block found)")
            return cls(emotion=emotion, reply=reply.strip(), raw=raw_text)

        # ── Attempt 5: [EMOTION:xxx] prefix marker ──
        emotion_match = re.match(r'\[EMOTION:\s*(\w+)\]\s*(.*)', text, re.DOTALL | re.IGNORECASE)
        if emotion_match:
            emotion = emotion_match.group(1).lower()
            reply = emotion_match.group(2).strip()
            if emotion not in cls.VALID_EMOTIONS:
                emotion = "neutral"
            return cls(emotion=emotion, reply=reply, raw=raw_text)

        # ── Fallback: plain text with neutral emotion ──
        logger.debug("Could not parse structured output from LLM, using plain text as reply")
        return cls(emotion="neutral", reply=text, raw=raw_text)


@dataclass
class StreamChunk:
    """A single chunk from a streaming LLM response."""
    text: str = ""
    finish_reason: Optional[str] = None  # "stop", "length", etc.


# ──────────────────────────────────────────────
# Base engine
# ──────────────────────────────────────────────

class BaseLLMEngine(ABC):
    """Abstract base for LLM engine implementations."""

    @abstractmethod
    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.8,
        max_tokens: int = 512,
    ) -> LLMResponse:
        """Send a chat completion request and return the parsed response.

        Args:
            messages: List of {"role": "...", "content": "..."} dicts.
            temperature: Sampling temperature.
            max_tokens: Maximum tokens in the response.

        Returns:
            Parsed LLMResponse with emotion and reply text.
        """
        ...

    @abstractmethod
    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.8,
        max_tokens: int = 512,
    ) -> AsyncIterator[StreamChunk]:
        """Stream chat completion chunks.

        Args:
            messages: List of {"role": "...", "content": "..."} dicts.
            temperature: Sampling temperature.
            max_tokens: Maximum tokens in the response.

        Yields:
            StreamChunk objects with incremental text.
        """
        ...


# ──────────────────────────────────────────────
# OpenAI-compatible engine (Ollama / OpenAI / OpenRouter)
# ──────────────────────────────────────────────

class OpenAICompatibleEngine(BaseLLMEngine):
    """LLM engine that speaks the OpenAI chat completions API.

    Works with:
    - Ollama (http://localhost:11434/v1)
    - OpenAI (https://api.openai.com/v1)
    - OpenRouter (https://openrouter.ai/api/v1)
    - Any other OpenAI-compatible endpoint
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout_s: float = 120.0,
    ):
        """Initialize the engine.

        Args:
            base_url: API base URL (e.g. "http://localhost:11434/v1").
            model: Model identifier (e.g. "qwen2.5:7b").
            api_key: API key (empty for local Ollama).
            timeout_s: HTTP request timeout in seconds.
        """
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s

        # Build headers
        self._headers = {"Content-Type": "application/json"}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"

        # Determine the chat endpoint — always <base_url>/chat/completions,
        # which works whether base_url already ends with /v1 or is the full
        # path (Ollama / OpenAI / OpenRouter all speak this shape).
        self._chat_url = f"{self.base_url}/chat/completions"

        logger.info(
            f"OpenAICompatibleEngine initialized: model={model}, base_url={base_url}"
        )

    def _new_client(self) -> httpx.AsyncClient:
        """Create a fresh httpx async client for ONE request.

        IMPORTANT: never cache this client across requests. The backend
        calls this engine via ``asyncio.run()`` per request
        (llm_backend/main.py), which creates and CLOSES a brand-new event
        loop each time. A cached AsyncClient keeps its connection pool bound
        to the (now dead) loop that created it — the next request then blows
        up with "RuntimeError: Event loop is closed" when httpcore tries to
        close the stale keep-alive connection. Per-request clients are cheap
        here, and keep-alive is meaningless across loops anyway.
        """
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.timeout_s),
            headers=self._headers,
        )

    async def close(self) -> None:
        """No-op — clients are created and closed per request (see _new_client)."""

    # ── Non-streaming chat ──

    async def chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.8,
        max_tokens: int = 512,
    ) -> LLMResponse:
        """Send a non-streaming chat completion and parse the response."""
        client = self._new_client()

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }

        logger.debug(f"Sending chat request to {self._chat_url} (model={self.model})")
        logger.debug(f"Messages count: {len(messages)}, temp={temperature}, max_tokens={max_tokens}")

        try:
            response = await client.post(self._chat_url, json=payload)
            response.raise_for_status()
            data = response.json()

            # Extract content from OpenAI-format response
            choice = data.get("choices", [{}])[0]
            content = choice.get("message", {}).get("content", "")

            logger.debug(f"LLM raw response ({len(content)} chars): {content[:200]}...")
            return LLMResponse.from_json(content)

        except httpx.HTTPStatusError as e:
            logger.error(f"LLM API HTTP error: {e.response.status_code} — {e.response.text[:500]}")
            return LLMResponse(
                emotion="neutral",
                reply="(抱歉，我现在有点迷糊，请稍后再试...)",
                raw=str(e),
            )
        except httpx.RequestError as e:
            logger.error(f"LLM API request error: {e}")
            return LLMResponse(
                emotion="neutral",
                reply="(抱歉，连接出现问题，请检查网络...)",
                raw=str(e),
            )
        finally:
            try:
                await client.aclose()
            except Exception:
                logger.debug("Failed to close per-request HTTP client", exc_info=True)

    # ── Streaming chat ──

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.8,
        max_tokens: int = 512,
    ) -> AsyncIterator[StreamChunk]:
        """Stream chat completion chunks via SSE."""
        client = self._new_client()

        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }

        logger.debug(f"Starting streaming chat to {self._chat_url}")

        try:
            async with client.stream("POST", self._chat_url, json=payload) as response:
                response.raise_for_status()

                async for line in response.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue

                    data_str = line[6:]  # strip "data: " prefix

                    if data_str.strip() == "[DONE]":
                        yield StreamChunk(finish_reason="stop")
                        return

                    try:
                        data = json.loads(data_str)
                        choice = data.get("choices", [{}])[0]

                        finish_reason = choice.get("finish_reason")
                        delta = choice.get("delta", {})
                        content = delta.get("content", "")

                        if content:
                            yield StreamChunk(text=content)

                        if finish_reason:
                            yield StreamChunk(finish_reason=finish_reason)
                            return

                    except json.JSONDecodeError:
                        logger.debug(f"SSE parse error on line: {data_str[:100]}")
                        continue

        except httpx.HTTPStatusError as e:
            logger.error(f"LLM streaming HTTP error: {e.response.status_code}")
            yield StreamChunk(finish_reason="error")
        except httpx.RequestError as e:
            logger.error(f"LLM streaming request error: {e}")
            yield StreamChunk(finish_reason="error")
        finally:
            # Runs when the generator is exhausted OR closed early by the
            # consumer — the client must never outlive its event loop.
            try:
                await client.aclose()
            except Exception:
                logger.debug("Failed to close per-request HTTP client", exc_info=True)


# ──────────────────────────────────────────────
# Factory
# ──────────────────────────────────────────────

def get_engine(config: LLMConfig) -> BaseLLMEngine:
    """Create an LLM engine instance from configuration.

    Args:
        config: LLMConfig from the application config.

    Returns:
        A BaseLLMEngine instance configured for the specified provider.

    Raises:
        ValueError: If the engine type is unknown.
    """
    engine_type = config.engine.lower()
    api_key = config.api_key

    if engine_type == "ollama":
        return OpenAICompatibleEngine(
            base_url=config.base_url,
            model=config.model,
            api_key=api_key,
        )
    elif engine_type == "openai":
        if not api_key:
            logger.warning(
                "OpenAI engine selected but no API key set. "
                "Set LIVE2DPET_LLM_API_KEY environment variable."
            )
        return OpenAICompatibleEngine(
            base_url=config.base_url or "https://api.openai.com/v1",
            model=config.model or "gpt-4o-mini",
            api_key=api_key,
        )
    elif engine_type == "openrouter":
        if not api_key:
            logger.warning(
                "OpenRouter engine selected but no API key set. "
                "Set LIVE2DPET_LLM_API_KEY environment variable."
            )
        return OpenAICompatibleEngine(
            base_url=config.base_url or "https://openrouter.ai/api/v1",
            model=config.model,
            api_key=api_key,
        )
    else:
        raise ValueError(
            f"Unknown LLM engine: '{engine_type}'. "
            f"Supported: ollama, openai, openrouter"
        )
