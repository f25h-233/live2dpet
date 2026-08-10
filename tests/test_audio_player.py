"""Tests for frontend/audio_player.py — device write error handling.

_fetch_pcm is exercised with a duck-typed device stub (no real QAudioSink
or audio device); the write loop must terminate on every return value the
QIODevice contract allows, including -1 (error).
"""

import pytest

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
