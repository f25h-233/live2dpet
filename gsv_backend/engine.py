"""TTS engine abstraction for GPT-SoVITS and CosyVoice.

Provides a unified interface for different TTS engines with emotion-aware
voice synthesis and streaming audio output.

Architecture:
    BaseTTSEngine       -- abstract base with emotion style lookup
    GPTSoVITSEngine     -- httpx-based client for GPT-SoVITS API v2
    CosyVoiceEngine     -- stub for future CosyVoice integration
    create_engine(config) -- factory function
"""

from __future__ import annotations

import io
import logging
import struct
import wave
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Generator, Optional

import httpx

from shared.config import GSVConfig

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Base engine
# ──────────────────────────────────────────────

class BaseTTSEngine(ABC):
    """Abstract base for TTS engine implementations."""

    def __init__(self, config: GSVConfig):
        self.config = config
        self._emotion_styles = config.emotion_styles

    def _get_emotion_style(self, emotion: str) -> dict:
        """Look up the voice style for an emotion.

        Returns speed and the (now unused) prompt text for reference.
        Note: `prompt` is NOT prepended to the synthesis text anymore;
        voice style is controlled by reference audio + speed factor alone.

        Falls back to "neutral" if the emotion is unknown.

        Args:
            emotion: Emotion tag from the LLM (e.g. "happy", "sad").

        Returns:
            Dict with "speed" (float) and "prompt" (str) keys.
        """
        style = self._emotion_styles.get(emotion)
        if style is None:
            logger.warning(
                f"Unknown emotion '{emotion}', falling back to 'neutral'"
            )
            style = self._emotion_styles.get("neutral", {"speed": 1.0, "prompt": ""})
        return style

    @abstractmethod
    def synthesize(
        self,
        text: str,
        emotion: str = "neutral",
        speed: Optional[float] = None,
        ref_audio: Optional[str] = None,
    ) -> Generator[tuple[int, bytes, int], None, None]:
        """Synthesize speech from text, yielding audio chunks.

        Args:
            text: The text to synthesize.
            emotion: Emotion tag for voice style selection.
            speed: Optional speed override (uses emotion style if None).
            ref_audio: Optional reference audio path override.

        Yields:
            Tuples of (seq: int, wav_bytes: bytes, duration_ms: int).
            Each chunk is a complete WAV file (RIFF header + PCM data).
        """
        ...

    def close(self) -> None:
        """Release any resources held by the engine."""
        pass


# ──────────────────────────────────────────────
# GPT-SoVITS engine
# ──────────────────────────────────────────────

# RIFF/WAV header constants
_RIFF_MAGIC = b"RIFF"
_WAVE_MAGIC = b"WAVE"
_RIFF_HEADER_SIZE = 12  # "RIFF" (4) + file_size (4) + "WAVE" (4)


def _extract_wav_chunks(buffer: bytes) -> tuple[list[bytes], bytes]:
    """Extract complete WAV files from a byte buffer.

    GPT-SoVITS streaming mode returns concatenated WAV files. This function
    splits them on RIFF boundaries so each chunk is a self-contained WAV.

    Args:
        buffer: Accumulated bytes from HTTP stream.

    Returns:
        Tuple of (list_of_complete_wav_bytes, remaining_partial_bytes).
        Remaining bytes are an incomplete WAV header or a partial chunk
        that straddles an HTTP boundary.
    """
    chunks: list[bytes] = []
    offset = 0
    buf_len = len(buffer)

    while offset + _RIFF_HEADER_SIZE <= buf_len:
        # Look for RIFF magic at current offset
        if buffer[offset:offset + 4] != _RIFF_MAGIC:
            offset += 1
            continue

        # Read the RIFF chunk size (4 bytes, little-endian)
        riff_size = struct.unpack_from("<I", buffer, offset + 4)[0]
        # Total WAV file size = RIFF header (8) + chunk data
        total_size = 8 + riff_size

        if offset + total_size > buf_len:
            # Incomplete WAV — not enough data yet, stop here
            break

        # Extract the complete WAV
        wav_bytes = buffer[offset:offset + total_size]
        chunks.append(wav_bytes)

        offset += total_size

    return chunks, buffer[offset:]


def _wav_duration_ms(wav_bytes: bytes) -> int:
    """Estimate the duration of a WAV file in milliseconds.

    Uses the RIFF chunk size and standard WAV format assumptions.
    Returns 0 if parsing fails.
    """
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            n_frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return int(n_frames / rate * 1000)
    except Exception:
        pass
    return 0


class GPTSoVITSEngine(BaseTTSEngine):
    """TTS engine using the GPT-SoVITS API v2.

    Calls the /tts endpoint with streaming enabled. Each HTTP chunk is
    accumulated and split into complete WAV files on RIFF boundaries.

    API reference (GPT-SoVITS v2, api_v2.py):
        GET  {api_url}/set_gpt_weights?weights_path=...    (pre-load GPT model)
        GET  {api_url}/set_sovits_weights?weights_path=... (pre-load SoVITS model)
        POST {api_url}/tts
        Body: {text, text_lang, ref_audio_path, prompt_text, prompt_lang,
               top_k, top_p, temperature, speed_factor,
               text_split_method, seed, streaming_mode, ...}
        Response: audio stream (single WAV, or concatenated WAVs when the
                  server runs with streaming enabled)
    """

    def __init__(self, config: GSVConfig):
        super().__init__(config)

        self.api_url = config.gptsovits_api_url.rstrip("/")
        self.ref_audio_dir = Path(config.ref_audio_dir)
        self.default_ref_audio = config.default_ref_audio
        self.default_prompt_text = config.default_prompt_text
        self.default_prompt_lang = config.default_prompt_lang
        self.sample_rate = config.sample_rate
        self.streaming_mode = config.streaming_mode
        self.gpt_model_path = config.gptsovits_gpt_model_path
        self.sovits_model_path = config.gptsovits_sovits_model_path
        # Granular timeouts: connect fast, but read can take long for TTS
        self._timeout = httpx.Timeout(
            connect=10.0,   # quick connection check
            read=120.0,     # TTS can take a while for long text
            write=30.0,     # uploading payload should be fast
            pool=10.0,
        )

        logger.info(
            f"GPTSoVITSEngine initialized: api_url={self.api_url}, "
            f"ref_audio_dir={self.ref_audio_dir}, "
            f"sample_rate={self.sample_rate}, streaming_mode={self.streaming_mode}"
        )
        if self.gpt_model_path:
            logger.info(f"  GPT model: {self.gpt_model_path}")
        if self.sovits_model_path:
            logger.info(f"  SoVITS model: {self.sovits_model_path}")

        # Pre-load model weights on the GPT-SoVITS server once at startup.
        # Previously this was called from every synthesize() call, adding
        # unnecessary latency to each TTS request.
        self._ensure_models_loaded()

    def _ensure_models_loaded(self) -> None:
        """Pre-load GPT and SoVITS model weights on the server.

        GPT-SoVITS v2 loads models via separate API calls before /tts.
        If the models aren't loaded when /tts is called, the server may
        crash or close the connection abruptly. These calls are best-effort:
        if the server already has the right models loaded (e.g. from the
        web UI), they're harmless; if the endpoints don't exist (older
        API version), the errors are logged but not fatal.
        """
        if not self.gpt_model_path and not self.sovits_model_path:
            return  # nothing to load

        try:
            with httpx.Client(
                timeout=httpx.Timeout(connect=5.0, read=10.0, write=5.0, pool=5.0),
                http2=False,
            ) as client:
                # ── Load GPT weights ──
                if self.gpt_model_path:
                    gpt_url = f"{self.api_url}/set_gpt_weights"
                    logger.info(
                        f"Loading GPT weights: {self.gpt_model_path}"
                    )
                    try:
                        resp = client.get(
                            gpt_url,
                            params={"weights_path": self.gpt_model_path},
                        )
                        if resp.is_error:
                            logger.warning(
                                f"set_gpt_weights returned {resp.status_code}: "
                                f"{resp.text[:300]}"
                            )
                        else:
                            logger.info("GPT weights loaded successfully")
                    except httpx.RequestError as e:
                        logger.warning(
                            f"Could not load GPT weights (server may already "
                            f"have them loaded or endpoint may not exist): {e}"
                        )

                # ── Load SoVITS weights ──
                if self.sovits_model_path:
                    sovits_url = f"{self.api_url}/set_sovits_weights"
                    logger.info(
                        f"Loading SoVITS weights: {self.sovits_model_path}"
                    )
                    try:
                        resp = client.get(
                            sovits_url,
                            params={"weights_path": self.sovits_model_path},
                        )
                        if resp.is_error:
                            logger.warning(
                                f"set_sovits_weights returned {resp.status_code}: "
                                f"{resp.text[:300]}"
                            )
                        else:
                            logger.info("SoVITS weights loaded successfully")
                    except httpx.RequestError as e:
                        logger.warning(
                            f"Could not load SoVITS weights (server may already "
                            f"have them loaded or endpoint may not exist): {e}"
                        )
        except Exception as e:
            logger.warning(
                f"Model pre-loading failed (will still attempt TTS): {e}"
            )

    def _resolve_ref_audio(self, ref_audio: Optional[str]) -> str:
        """Resolve a reference audio path to an absolute path.

        Args:
            ref_audio: Request-level override, or None to use default.

        Returns:
            Absolute path to the reference audio file.
        """
        filename = ref_audio or self.default_ref_audio
        path = Path(filename)
        if not path.is_absolute():
            path = self.ref_audio_dir / filename
        return str(path.resolve())

    def synthesize(
        self,
        text: str,
        emotion: str = "neutral",
        speed: Optional[float] = None,
        ref_audio: Optional[str] = None,
    ) -> Generator[tuple[int, bytes, int], None, None]:
        """Synthesize speech via GPT-SoVITS API with streaming.

        Prepends the emotion prompt to the text for voice style guidance,
        then streams the API response, splitting into complete WAV chunks.
        """
        # ── Emotion style lookup ──
        style = self._get_emotion_style(emotion)
        # Request-level speed (TTSRequest.speed) overrides the emotion style
        # speed; the global config speed_factor multiplies either way.
        base_speed = speed if speed is not None else style.get("speed", 1.0)
        effective_speed = round(base_speed * self.config.speed_factor, 3)

        # Use the original text directly — do NOT prepend emotion prompt text
        # (e.g. "用开心愉快的语气说") to avoid the TTS model speaking it.
        # Voice style is controlled by reference audio + speed factor alone.
        full_text = text

        # ── Resolve reference audio ──
        ref_audio_path = self._resolve_ref_audio(ref_audio)

        # ── Build API payload (api_v2 /tts contract) ──
        # NOTE: gpt/sovits weights are NOT sent here — api_v2's /tts has no
        # such fields (they'd be silently ignored) and the models are
        # pre-loaded once via /set_gpt_weights + /set_sovits_weights.
        payload = {
            "text": full_text,
            "text_lang": self.config.text_lang,
            "ref_audio_path": ref_audio_path,
            "prompt_text": self.default_prompt_text,
            "prompt_lang": self.default_prompt_lang,
            "top_k": self.config.top_k,
            "top_p": self.config.top_p,
            "temperature": self.config.temperature,
            "speed_factor": effective_speed,
            "text_split_method": self.config.text_split_method,
            "seed": self.config.seed,
            "streaming_mode": self.streaming_mode,
        }

        logger.info(
            f"Synthesizing: emotion={emotion} (speed={effective_speed}), "
            f"text='{full_text[:80]}...', ref_audio={ref_audio_path}"
        )
        logger.debug(f"API payload: {payload}")

        # ── Stream from API ──
        tts_url = f"{self.api_url}/tts"

        try:
            # NOTE: Model weights are pre-loaded once in __init__().
            # http2=False: GPT-SoVITS is a local Python server (usually
            # Uvicorn/FastAPI) that doesn't support HTTP/2 negotiation.
            # Forcing HTTP/1.1 avoids "peer closed connection" errors.
            with httpx.Client(
                timeout=self._timeout,
                http2=False,
            ) as client:
                with client.stream("POST", tts_url, json=payload) as response:
                    # NOTE: Don't use raise_for_status() on streaming responses.
                    # httpx tries to read .text for the error message, but the
                    # stream hasn't been read() yet, which raises:
                    # "Attempted to access streaming response content, without
                    # having called `read()`" — masking the real HTTP error.
                    if response.is_error:
                        body = response.read()
                        logger.error(
                            f"GPT-SoVITS API HTTP error {response.status_code}: "
                            f"{body[:500]}"
                        )
                        raise RuntimeError(
                            f"GPT-SoVITS API returned {response.status_code}: "
                            f"{body[:200]}"
                        )

                    buffer = b""
                    seq = 0

                    for http_chunk in response.iter_bytes():
                        buffer += http_chunk

                        # Extract complete WAV files
                        wavs, buffer = _extract_wav_chunks(buffer)

                        for wav_bytes in wavs:
                            duration_ms = _wav_duration_ms(wav_bytes)
                            logger.debug(
                                f"Audio chunk seq={seq}: {len(wav_bytes)} bytes, "
                                f"duration={duration_ms}ms"
                            )
                            yield (seq, wav_bytes, duration_ms)
                            seq += 1

                # ── Flush remaining buffer ──
                if buffer:
                    # Try parsing as a final complete WAV
                    wavs, remaining = _extract_wav_chunks(buffer)
                    for wav_bytes in wavs:
                        duration_ms = _wav_duration_ms(wav_bytes)
                        logger.debug(
                            f"Audio chunk seq={seq} (final): {len(wav_bytes)} bytes, "
                            f"duration={duration_ms}ms"
                        )
                        yield (seq, wav_bytes, duration_ms)
                        seq += 1

                    if remaining:
                        logger.warning(
                            f"Discarding {len(remaining)} unparseable bytes "
                            f"at end of TTS stream"
                        )

                logger.info(f"Synthesis complete: {seq} chunks total")

        except httpx.HTTPStatusError as e:
            logger.error(
                f"GPT-SoVITS API HTTP error {e.response.status_code}: "
                f"{e.response.text[:500]}"
            )
            raise RuntimeError(
                f"GPT-SoVITS API returned {e.response.status_code}: "
                f"{e.response.text[:200]}"
            ) from e

        except httpx.RequestError as e:
            logger.error(f"GPT-SoVITS API request failed: {e}")
            raise RuntimeError(
                f"Failed to connect to GPT-SoVITS API at {self.api_url}: {e}"
            ) from e


# ──────────────────────────────────────────────
# CosyVoice engine (stub)
# ──────────────────────────────────────────────

class CosyVoiceEngine(BaseTTSEngine):
    """Stub engine for CosyVoice — not yet implemented.

    CosyVoice is an alternative TTS engine. This stub exists so the
    application can start with engine="cosyvoice" in config and report
    a clear error rather than crashing.
    """

    def __init__(self, config: GSVConfig):
        super().__init__(config)
        logger.info("CosyVoiceEngine initialized (stub — not yet implemented)")

    def synthesize(
        self,
        text: str,
        emotion: str = "neutral",
        speed: Optional[float] = None,
        ref_audio: Optional[str] = None,
    ) -> Generator[tuple[int, bytes, int], None, None]:
        raise NotImplementedError(
            "CosyVoice engine is not yet implemented. "
            "Set gsv.engine to 'gptsovits' in config.yaml to use GPT-SoVITS."
        )


# ──────────────────────────────────────────────
# Factory
# ──────────────────────────────────────────────

def create_engine(config: GSVConfig) -> BaseTTSEngine:
    """Create a TTS engine instance from configuration.

    Args:
        config: GSVConfig from the application config.

    Returns:
        A BaseTTSEngine instance for the configured engine type.

    Raises:
        ValueError: If the engine type is unknown.
    """
    engine_type = config.engine.lower()

    if engine_type == "gptsovits":
        return GPTSoVITSEngine(config)
    elif engine_type == "cosyvoice":
        return CosyVoiceEngine(config)
    else:
        raise ValueError(
            f"Unknown TTS engine: '{engine_type}'. "
            f"Supported: gptsovits, cosyvoice"
        )
