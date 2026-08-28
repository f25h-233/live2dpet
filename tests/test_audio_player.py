"""Tests for frontend/audio_player.py — device write error handling.

_fetch_pcm is exercised with a duck-typed device stub (no real QAudioSink
or audio device); the write loop must terminate on every return value the
QIODevice contract allows, including -1 (error).
"""

import io
import wave

import pytest
from PySide6.QtMultimedia import QAudio

from frontend.audio_player import AudioPlayer


class StubDevice:
    """Duck-typed QIODevice: write(pcm_bytes) -> bytes written (int)."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def write(self, data):
        self.calls += 1
        return self.responses.pop(0) if self.responses else 0


@pytest.fixture
def player():
    p = AudioPlayer()
    p._device = StubDevice([4])  # single full write of a 4-byte buffer
    return p


def test_write_pcm_full_write_once(player):
    player._write_pcm(b"AAAA")
    assert player._device.calls == 1


def test_write_pcm_partial_writes_loop_until_consumed():
    player = AudioPlayer()
    player._device = StubDevice([2, 2])  # two partial writes
    player._write_pcm(b"AAAA")
    assert player._device.calls == 2


def test_write_pcm_buffer_full_breaks():
    player = AudioPlayer()
    player._device = StubDevice([0])  # ring buffer full → drop remainder
    player._write_pcm(b"AAAA")
    assert player._device.calls == 1


def test_write_pcm_device_error_breaks():
    """write() == -1 must terminate the loop, not spin it (regression:
    offset += -1 once made `while offset < len(pcm)` loop forever)."""
    player = AudioPlayer()
    player._device = StubDevice([-1])
    player._write_pcm(b"AAAA")
    assert player._device.calls == 1


def test_write_pcm_error_after_partial_progress_breaks():
    """Error mid-stream (e.g. device unplugged) after some bytes written."""
    player = AudioPlayer()
    player._device = StubDevice([2, -1])
    player._write_pcm(b"AAAA")
    assert player._device.calls == 2


class FakeSink:
    """Duck-typed QAudioSink: states are real QAudio.State values; start()
    returns a StubDevice so the full enqueue → playback path works."""

    def __init__(self, device=None, fmt=None):
        self._state = QAudio.State.ActiveState
        self.device = device or StubDevice([1000])
        self.started = 0
        self.stopped = 0
        self._signal = _FakeSignal()

    def state(self):
        return self._state

    def start(self):
        self.started += 1
        self._state = QAudio.State.ActiveState
        return self.device

    def stop(self):
        self.stopped += 1
        self._state = QAudio.State.StoppedState

    def setBufferSize(self, n):
        pass

    @property
    def stateChanged(self):
        return self._signal


class _FakeSignal:
    def __init__(self):
        self._conn = None

    def connect(self, cb):
        self._conn = cb

    def disconnect(self, cb):
        self._conn = None


class _FakeQMediaDevices:
    """Real QMediaDevices.defaultAudioOutput() initializes the WASAPI audio
    backend, whose worker thread hangs the interpreter at process exit on
    this machine (test run never terminates). The FakeSink path never uses
    the real device, so stub it out entirely."""

    @staticmethod
    def defaultAudioOutput():
        return None


def _wav_bytes(n_frames: int = 100, sample_rate: int = 24000) -> bytes:
    """Minimal valid mono 16-bit WAV payload (2 bytes/frame)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


def test_play_never_started_keeps_player_open(monkeypatch):
    """AudioEnd can beat every chunk (cross-socket race) — play() must not
    release anything, and the first in-flight chunk must still start
    playback (the old stream-ended guard dropped it → silent utterance)."""
    monkeypatch.setattr("frontend.audio_player.QAudioSink", FakeSink)
    monkeypatch.setattr("frontend.audio_player.QMediaDevices", _FakeQMediaDevices)
    player = AudioPlayer()

    player.play()
    assert player._playing is False
    assert player._stream_ended is True

    player.enqueue(_wav_bytes())
    assert player._playing is True
    assert player._sink is not None


def test_play_idle_sink_restarts_instead_of_cleanup():
    player = AudioPlayer()
    sink = FakeSink()
    sink._state = QAudio.State.IdleState
    player._sink = sink
    player._playing = True
    player._fmt_initialized = True

    player.play()

    assert player._stream_ended is True
    assert sink.started == 1          # restarted, NOT released
    assert player._sink is sink
    assert player._playing is True


def test_chunk_after_sink_release_is_dropped(monkeypatch):
    """Replay protection preserved: a chunk landing after the sink was
    cleaned up must not spawn a fresh sink (double finished signal)."""
    monkeypatch.setattr("frontend.audio_player.QAudioSink", FakeSink)
    monkeypatch.setattr("frontend.audio_player.QMediaDevices", _FakeQMediaDevices)
    player = AudioPlayer()
    player.enqueue(_wav_bytes())                       # starts playback
    player.play()                                      # stream complete
    player._on_state_changed(QAudio.State.IdleState)   # drained → finished + cleanup
    assert player._sink is None
    assert player._released is True

    player.enqueue(_wav_bytes())
    assert player._playing is False
    assert player._sink is None


def test_natural_finish_emits_finished_once(monkeypatch):
    monkeypatch.setattr("frontend.audio_player.QAudioSink", FakeSink)
    monkeypatch.setattr("frontend.audio_player.QMediaDevices", _FakeQMediaDevices)
    player = AudioPlayer()
    events = []
    player.finished.connect(lambda: events.append("finished"))

    player.enqueue(_wav_bytes())
    player.play()
    player._on_state_changed(QAudio.State.IdleState)

    assert events == ["finished"]
    player._on_state_changed(QAudio.State.IdleState)   # no double emit
    assert events == ["finished"]
