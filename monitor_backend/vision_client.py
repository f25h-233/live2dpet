"""Multimodal vision client abstraction for screen analysis.

Provides a unified interface for vision-capable LLM providers:
    - openai / qwen — OpenAI-compatible chat completions with
      `data:image/jpeg;base64,...` image_url blocks (qwen via DashScope's
      compatible-mode endpoint)
    - claude — Anthropic Messages API with base64 image content blocks

Mirrors the llm_backend/engine.py pattern (ABC + provider impls + factory)
but uses a SYNC httpx.Client: the vision call runs once per screenshot
interval inside a dedicated worker thread, where asyncio offers no
concurrency benefit and a per-call AsyncClient would lose connection reuse.

Phase 5: real multimodal analysis replaces the Phase-1 stub.
"""

from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

import httpx

from shared.config import MonitorConfig

log = logging.getLogger(__name__)

# Default endpoints per provider (overridable via vision_api_base_url)
DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "qwen": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "claude": "https://api.anthropic.com",
}

DEFAULT_MODELS = {
    "openai": "gpt-4o-mini",
    "qwen": "qwen-vl-plus",
    "claude": "claude-3-5-sonnet-latest",
}

ANTHROPIC_VERSION = "2023-06-01"


# ──────────────────────────────────────────────
# Data types
# ──────────────────────────────────────────────

@dataclass
class VisionResult:
    """Parsed vision API response for one screenshot."""
    summary: str = ""
    suggestion: Optional[str] = None  # proactive comment suggestion


# ──────────────────────────────────────────────
# Response parsing (lenient — mirrors LLMResponse.from_json's layering)
# ──────────────────────────────────────────────

def parse_vision_response(raw_text: str) -> VisionResult:
    """Parse vision model output into a VisionResult.

    The vision prompt asks for {"summary": "...", "suggestion": "..."}, but
    real output varies. Fallback order:
        1. strict JSON
        2. regex extraction of summary/suggestion from a JSON-ish block
        3. whole trimmed text as summary
    Empty suggestion → None; summary defensively capped at 100 chars.
    """
    if not isinstance(raw_text, str):
        # Some OpenAI-compatible endpoints return content as a list of
        # blocks — nothing parseable here. Never let this raise: a single
        # malformed response must not kill the screenshot worker.
        return VisionResult(summary="", suggestion=None)

    text = (raw_text or "").strip()

    # ── Attempt 1: strict JSON ──
    try:
        data = json.loads(text)
        summary = str(data.get("summary") or "").strip()
        suggestion = str(data.get("suggestion") or "").strip() or None
        return VisionResult(summary=summary[:100], suggestion=suggestion)
    except (json.JSONDecodeError, TypeError):
        pass

    # ── Attempt 2: regex extraction from a JSON-ish block ──
    summary_match = re.search(r'"summary"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
    if summary_match:
        summary = re.sub(r'\\(.)', r'\1', summary_match.group(1)).strip()
        suggestion = None
        sug_match = re.search(r'"suggestion"\s*:\s*"((?:[^"\\]|\\.)*)"', text)
        if sug_match:
            suggestion = re.sub(r'\\(.)', r'\1', sug_match.group(1)).strip() or None
        return VisionResult(summary=summary[:100], suggestion=suggestion)

    # ── Fallback: plain text as summary ──
    return VisionResult(summary=text[:100], suggestion=None)


# ──────────────────────────────────────────────
# Prompt building (single source of truth)
# ──────────────────────────────────────────────

def build_vision_prompt(config: MonitorConfig) -> str:
    """Compose the vision prompt from the configured context_analysis_prompt.

    Public — shared by the monitor backend's screenshot worker, the roast-now
    [DEV] feature (frontend worker thread), and scripts/debug_monitor.py. The
    base prompt is kept verbatim and merely extended, so pre-Phase-5 configs
    (summary-only plain text) still parse via the lenient parser.
    """
    return (
        f"{config.context_analysis_prompt}\n"
        "另外，如果画面显示主人遇到了麻烦或值得关心的情况，用一句话给出建议；否则建议留空。\n"
        '请用JSON格式回复：{"summary": "一句话描述", "suggestion": "建议或空字符串"}'
    )


# ──────────────────────────────────────────────
# Base client
# ──────────────────────────────────────────────

class BaseVisionClient(ABC):
    """Abstract base for vision API clients."""

    def __init__(
        self,
        config: MonitorConfig,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.config = config
        self._client: Optional[httpx.Client] = None
        self._transport = transport  # injectable for tests

    def _get_client(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                timeout=httpx.Timeout(30.0),
                transport=self._transport,
            )
        return self._client

    @abstractmethod
    def analyze(self, image_b64: str, prompt: str) -> VisionResult:
        """Send the screenshot for analysis and return the parsed result."""
        ...

    def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            self._client.close()
            self._client = None


# ──────────────────────────────────────────────
# OpenAI-compatible client (openai / qwen / any compatible endpoint)
# ──────────────────────────────────────────────

class OpenAICompatibleVisionClient(BaseVisionClient):
    """Vision client for the OpenAI chat completions API.

    Works with OpenAI, Qwen-VL (DashScope compatible-mode), and any other
    OpenAI-compatible vision endpoint. Uses `image_url` content blocks with
    a `data:image/jpeg;base64,...` data URI.
    """

    def __init__(
        self,
        config: MonitorConfig,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        super().__init__(config, transport)
        self.base_url = (config.vision_api_base_url or DEFAULT_BASE_URLS[config.vision_api]).rstrip("/")
        self._chat_url = f"{self.base_url}/chat/completions"

    def analyze(self, image_b64: str, prompt: str) -> VisionResult:
        payload = {
            "model": self.config.vision_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
                        },
                    ],
                }
            ],
            "max_tokens": 256,
        }
        headers = {"Content-Type": "application/json"}
        if self.config.vision_api_key:
            headers["Authorization"] = f"Bearer {self.config.vision_api_key}"

        try:
            resp = self._get_client().post(self._chat_url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
            return parse_vision_response(content)
        except (httpx.HTTPStatusError, httpx.RequestError, httpx.TimeoutException) as e:
            log.warning(f"Vision API error: {e}")
            return VisionResult(summary="", suggestion=None)
        except Exception as e:
            # Any other failure (empty choices → IndexError, non-JSON body →
            # ValueError, ...) must degrade to an empty result, never kill
            # the caller's worker thread.
            log.warning(f"Vision API unexpected error: {e}")
            return VisionResult(summary="", suggestion=None)


# ──────────────────────────────────────────────
# Anthropic client (claude)
# ──────────────────────────────────────────────

class AnthropicVisionClient(BaseVisionClient):
    """Vision client for the Anthropic Messages API.

    Uses base64 image content blocks:
        {"type": "image", "source": {"type": "base64",
         "media_type": "image/jpeg", "data": "<b64>"}}
    """

    def __init__(
        self,
        config: MonitorConfig,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        super().__init__(config, transport)
        self.base_url = (config.vision_api_base_url or DEFAULT_BASE_URLS["claude"]).rstrip("/")
        self._messages_url = f"{self.base_url}/v1/messages"

    def analyze(self, image_b64: str, prompt: str) -> VisionResult:
        payload = {
            "model": self.config.vision_model or DEFAULT_MODELS["claude"],
            "max_tokens": 256,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": "image/jpeg",
                                "data": image_b64,
                            },
                        },
                    ],
                }
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.config.vision_api_key,
            "anthropic-version": ANTHROPIC_VERSION,
        }

        try:
            resp = self._get_client().post(self._messages_url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            content = "".join(
                block.get("text", "")
                for block in data.get("content", [])
                if block.get("type") == "text"
            )
            return parse_vision_response(content)
        except (httpx.HTTPStatusError, httpx.RequestError, httpx.TimeoutException) as e:
            log.warning(f"Vision API error: {e}")
            return VisionResult(summary="", suggestion=None)
        except Exception as e:
            # Degrade gracefully on any unexpected failure — see OpenAI client.
            log.warning(f"Vision API unexpected error: {e}")
            return VisionResult(summary="", suggestion=None)


# ──────────────────────────────────────────────
# Factory
# ──────────────────────────────────────────────

def get_vision_client(
    config: MonitorConfig,
    transport: Optional[httpx.BaseTransport] = None,
) -> Optional[BaseVisionClient]:
    """Create a vision client from configuration.

    Args:
        config: MonitorConfig from the application config.
        transport: Optional httpx transport (tests).

    Returns:
        A vision client instance, or None when no API key is configured
        (caller degrades to app_name-only ScreenContext).

    Raises:
        ValueError: If vision_api is unknown.
    """
    if not config.vision_api_key:
        log.warning(
            "Vision disabled (no API key). Set LIVE2DPET_VISION_API_KEY "
            "env var or monitor.vision_api_key in config.yaml. "
            "ScreenContext will carry app_name only."
        )
        return None

    api = config.vision_api.lower()

    # MonitorConfig.vision_model defaults to the OpenAI model ("gpt-4o-mini"),
    # which is wrong for the other providers — sending it to the Anthropic
    # API yields a 400. Treat the OpenAI default as "not set" and substitute
    # the provider's own default model instead (without mutating config).
    if (
        api in DEFAULT_MODELS
        and api != "openai"
        and config.vision_model == DEFAULT_MODELS["openai"]
    ):
        config = config.model_copy(update={"vision_model": DEFAULT_MODELS[api]})

    if api in ("openai", "qwen"):
        return OpenAICompatibleVisionClient(config, transport)
    if api == "claude":
        return AnthropicVisionClient(config, transport)
    raise ValueError(f"Unknown vision API: '{config.vision_api}'. Supported: openai, claude, qwen")
