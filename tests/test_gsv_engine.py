"""Tests for gsv_backend.engine — WAV chunking, emotion styles, factory.

No live GPT-SoVITS server: synthesize() is exercised with a fake httpx
client that replays pre-built WAV bytes.
"""

import io
import wave

import pytest

from gsv_backend.engine import (
    CosyVoiceEngine,
    GPTSoVITSEngine,
    _extract_wav_chunks,
    _wav_duration_ms,
    create_engine,
)
from shared.config import GSVConfig


# ──────────────────────────────────────────────
# Helpers
# ──────────────────────────────────────────────

def make_wav(duration_ms=100, rate=16000, sample_width=2, channels=1):
    """Build a real mono 16-bit WAV with silence of the given duration."""
    n_frames = int(rate * duration_ms / 1000)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(sample_width)
        wf.setframerate(rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def make_engine(monkeypatch=None, **overrides):
    """GPTSoVITSEngine with no model paths (no network at init)."""
    config = GSVConfig(engine="gptsovits", **overrides)
    return GPTSoVITSEngine(config)


# ──────────────────────────────────────────────
# _extract_wav_chunks
# ──────────────────────────────────────────────

class TestExtractWavChunks:
    def test_single_complete_wav(self):
        wav = make_wav()
        chunks, remaining = _extract_wav_chunks(wav)
        assert chunks == [wav]
        assert remaining == b""

    def test_two_concatenated_wavs(self):
        w1, w2 = make_wav(50), make_wav(120)
        chunks, remaining = _extract_wav_chunks(w1 + w2)
        assert chunks == [w1, w2]
        assert remaining == b""

    def test_truncated_wav_kept_as_remaining(self):
        wav = make_wav(100)
        partial = wav[: len(wav) - 10]
        chunks, remaining = _extract_wav_chunks(partial)
        assert chunks == []
        assert remaining == partial

    def test_garbage_prefix_skipped(self):
        wav = make_wav()
        chunks, remaining = _extract_wav_chunks(b"\x00\xffgarbage!" + wav)
        assert chunks == [wav]
        assert remaining == b""

    def test_complete_then_truncated_wav(self):
        w1, w2 = make_wav(50), make_wav(80)
        partial = w2[: len(w2) - 5]
        chunks, remaining = _extract_wav_chunks(w1 + partial)
        # A truncated WAV is always the last one in an ordered stream
        assert chunks == [w1]
        assert remaining == partial


# ──────────────────────────────────────────────
# _wav_duration_ms
# ──────────────────────────────────────────────

class TestWavDurationMs:
    def test_known_wav_duration(self):
        assert _wav_duration_ms(make_wav(duration_ms=100, rate=16000)) == 100

    def test_invalid_bytes_returns_zero(self):
        assert _wav_duration_ms(b"not a wav at all") == 0

    def test_empty_bytes_returns_zero(self):
        assert _wav_duration_ms(b"") == 0


# ──────────────────────────────────────────────
# Emotion style lookup (BaseTTSEngine)
# ──────────────────────────────────────────────

class TestEmotionStyle:
    def test_known_emotion_returns_style(self):
        engine = make_engine()
        style = engine._get_emotion_style("happy")
        assert style == engine._emotion_styles["happy"]
        assert style["speed"] > 1.0  # happy speaks slightly faster

    def test_unknown_emotion_falls_back_to_neutral(self):
        engine = make_engine()
        style = engine._get_emotion_style("furious")
        assert style == engine._emotion_styles["neutral"]

    def test_missing_neutral_style_gets_sane_default(self):
        engine = make_engine()
        engine._emotion_styles = {}  # empty styles dict
        style = engine._get_emotion_style("anything")
        assert style == {"speed": 1.0, "prompt": ""}


# ──────────────────────────────────────────────
# Factory
# ──────────────────────────────────────────────

class TestCreateEngine:
    def test_gptsovits_engine(self):
        engine = create_engine(GSVConfig(engine="gptsovits"))
        assert isinstance(engine, GPTSoVITSEngine)
        assert engine.api_url == "http://localhost:9880"  # trailing / stripped

    def test_cosyvoice_stub(self):
        engine = create_engine(GSVConfig(engine="cosyvoice"))
        assert isinstance(engine, CosyVoiceEngine)
        with pytest.raises(NotImplementedError):
            list(engine.synthesize("你好"))

    def test_unknown_engine_raises(self):
        config = GSVConfig.model_construct(engine="unknown_engine")
        with pytest.raises(ValueError, match="Unknown TTS engine"):
            create_engine(config)

    def test_api_url_trailing_slash_stripped(self):
        engine = create_engine(
            GSVConfig(engine="gptsovits", gptsovits_api_url="http://localhost:9880/")
        )
        assert engine.api_url == "http://localhost:9880"


# ──────────────────────────────────────────────
# synthesize() with a fake httpx client
# ──────────────────────────────────────────────

class FakeStreamResponse:
    is_error = False

    def __init__(self, chunks):
        self._chunks = chunks

    def iter_bytes(self):
        yield from self._chunks


class FakeStreamCM:
    def __init__(self, chunks):
        self._chunks = chunks

    def __enter__(self):
        return FakeStreamResponse(self._chunks)

    def __exit__(self, *args):
        return False


class FakeClient:
    """Stand-in for httpx.Client — captures the payload, replays WAV chunks."""

    def __init__(self, chunks):
        self._chunks = chunks
        self.last_json = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, method, url, json=None):
        self.last_json = json
        return FakeStreamCM(self._chunks)


class TestSynthesize:
    def _run(self, monkeypatch, chunks, **engine_overrides):
        engine = make_engine(**engine_overrides)
        fake = FakeClient(chunks)
        monkeypatch.setattr(
            "gsv_backend.engine.httpx.Client", lambda *a, **k: fake
        )
        return engine, fake

    def test_chunks_yielded_in_order(self, monkeypatch):
        w1, w2 = make_wav(50), make_wav(80)
        engine, _ = self._run(monkeypatch, [w1, w2])
        results = list(engine.synthesize("你好呀", emotion="happy"))
        assert [seq for seq, _, _ in results] == [0, 1]
        assert [wav for _, wav, _ in results] == [w1, w2]
        assert [dur for _, _, dur in results] == [50, 80]

    def test_chunk_split_across_http_boundaries(self, monkeypatch):
        w1, w2 = make_wav(50), make_wav(80)
        # First HTTP chunk ends mid-WAV; second completes it
        cut = len(w1) - 7
        engine, _ = self._run(monkeypatch, [w1[:cut], w1[cut:] + w2])
        results = list(engine.synthesize("你好呀"))
        assert len(results) == 2
        assert results[0][1] == w1
        assert results[1][1] == w2

    def test_speed_calc_emotion_style_times_speed_factor(self, monkeypatch):
        engine, fake = self._run(monkeypatch, [make_wav()])
        list(engine.synthesize("hi", emotion="happy"))
        # happy style speed 1.1 × speed_factor 1.0
        assert fake.last_json["speed_factor"] == 1.1

    def test_request_speed_overrides_emotion_style(self, monkeypatch):
        engine, fake = self._run(monkeypatch, [make_wav()])
        list(engine.synthesize("hi", emotion="happy", speed=2.0))
        assert fake.last_json["speed_factor"] == 2.0

    def test_speed_factor_multiplies_request_speed(self, monkeypatch):
        engine, fake = self._run(monkeypatch, [make_wav()], speed_factor=0.8)
        list(engine.synthesize("hi", emotion="happy", speed=2.0))
        assert fake.last_json["speed_factor"] == round(2.0 * 0.8, 3)

    def test_payload_fields(self, monkeypatch):
        engine, fake = self._run(monkeypatch, [make_wav()])
        list(engine.synthesize("测试文本", emotion="sad"))
        payload = fake.last_json
        assert payload["text"] == "测试文本"  # emotion prompt NOT prepended
        assert payload["streaming_mode"] == 1
        assert payload["text_lang"] == "auto"
        assert payload["speed_factor"] == 0.9  # sad style speed

    def test_ref_audio_resolved_against_dir(self, monkeypatch):
        engine, fake = self._run(monkeypatch, [make_wav()])
        list(engine.synthesize("hi", ref_audio="custom.wav"))
        assert fake.last_json["ref_audio_path"].endswith("custom.wav")

    def test_http_error_raises_runtime_error(self, monkeypatch):
        engine = make_engine()
        chunks = [make_wav()]

        class ErrorStreamResponse(FakeStreamResponse):
            is_error = True
            status_code = 500

            def read(self):
                return b"boom"

        class ErrorStreamCM(FakeStreamCM):
            def __enter__(self):
                return ErrorStreamResponse(self._chunks)

        class ErrorClient(FakeClient):
            def stream(self, method, url, json=None):
                return ErrorStreamCM(self._chunks)

        monkeypatch.setattr(
            "gsv_backend.engine.httpx.Client", lambda *a, **k: ErrorClient(chunks)
        )
        with pytest.raises(RuntimeError, match="GPT-SoVITS API returned 500"):
            list(engine.synthesize("hi"))
