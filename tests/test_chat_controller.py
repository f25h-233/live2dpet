"""Tests for frontend/chat_controller.py — the Chat/TTS protocol state machine.

Uses real ZeroMQ PAIR sockets over inproc (PAIR has no REQ/REP strict
alternation, so the test peer can feed canned ChatDone / AudioEnd / ERROR
frames and inspect every request the controller sends). No Qt event loop
runs — poll_* methods are driven directly.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
import zmq

from frontend.chat_controller import ChatController
from shared.protocol import (
    AudioChunkHeader,
    AudioEnd,
    ChatDone,
    ControlMessage,
    MessageType,
)
from shared.zmq_utils import recv_json, send_json, send_multipart


class FakeZMQPorts:
    llm_port = 15555
    gsv_port = 16666


class FakeConfig:
    zeromq = FakeZMQPorts()


class FakeBubble:
    def clear(self):
        pass


class FakeWidget:
    def play_emotion_motion(self, emotion):
        pass


class FakeWindow:
    def __init__(self):
        self.chat_bubble = FakeBubble()
        self.live2d_widget = FakeWidget()
        self.input_enabled = True
        self.last_bubble = None

    def set_input_enabled(self, enabled):
        self.input_enabled = enabled

    def update_chat_bubble(self, text, final=False, emotion=None):
        self.last_bubble = (text, final, emotion)


class FakeFinished:
    def __init__(self):
        self.callbacks = []

    def connect(self, cb):
        self.callbacks.append(cb)


class FakeAudioPlayer:
    """Records the audio lifecycle — call ORDER matters for the drain/play race."""

    def __init__(self):
        self.finished = FakeFinished()
        self.events = []

    def reset(self):
        self.events.append("reset")

    def play(self):
        self.events.append("play")

    def enqueue(self, data: bytes):
        self.events.append(f"enqueue:{len(data)}")


_counter = {"n": 0}


def _pair(ctx, name):
    _counter["n"] += 1
    endpoint = f"inproc://chat-controller-{name}-{_counter['n']}"
    a = ctx.socket(zmq.PAIR)
    b = ctx.socket(zmq.PAIR)
    a.bind(endpoint)
    b.connect(endpoint)
    return a, b


class Peers:
    """The test side of each of the controller's four sockets."""

    def __init__(self, llm, gsv, audio, stream):
        self.llm = llm
        self.gsv = gsv
        self.audio = audio
        self.stream = stream


@pytest.fixture
def make_stack():
    ctx = zmq.Context()
    sockets = []

    def _make():
        pairs = [
            _pair(ctx, "llm"),
            _pair(ctx, "gsv"),
            _pair(ctx, "audio"),
            _pair(ctx, "stream"),
        ]
        peers = Peers(*[p[0] for p in pairs])
        llm_sock, gsv_sock, audio_sock, stream_sock = [p[1] for p in pairs]
        sockets.extend([s for pair in pairs for s in pair])
        window = FakeWindow()
        player = FakeAudioPlayer()
        controller = ChatController(
            FakeConfig(), window, llm_sock, gsv_sock, audio_sock, stream_sock, player
        )
        return controller, peers, window, player

    yield _make
    for s in sockets:
        try:
            s.close(0)
        except zmq.ZMQError:
            pass
    ctx.term()


def _chat_done_round(make_stack, text):
    """One full user-chat round: send → ChatDone → return (controller, peers, window, player, tts_request)."""
    controller, peers, window, player = make_stack()
    controller.send_user_chat(text)
    req = recv_json(peers.llm, flags=zmq.NOBLOCK)
    assert req.type == MessageType.CHAT_REQUEST
    send_json(
        peers.llm,
        ChatDone(id=req.id, full_text=f"{text}的回复", emotion="happy"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()
    tts = recv_json(peers.gsv, flags=zmq.NOBLOCK)
    assert tts.type == MessageType.TTS_REQUEST
    return controller, peers, window, player, tts


def test_tts_line_during_pending_tts_is_queued_then_sent(make_stack):
    """Regression: a ChatDone while the previous TTS is still pending used
    to be silently dropped by start_tts — the new sentence never spoke."""
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    # Second message arrives while TTS(A) is still pending (input is
    # re-enabled at ChatDone) → queued, not dropped.
    controller.send_user_chat("第二句")
    req2 = recv_json(peers.llm, flags=zmq.NOBLOCK)
    send_json(
        peers.llm,
        ChatDone(id=req2.id, full_text="第二句的回复", emotion="sad"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()
    assert controller._queued_tts == ("第二句的回复", "sad")
    with pytest.raises(zmq.Again):
        recv_json(peers.gsv, flags=zmq.NOBLOCK)  # REQ still busy with A

    # A's AudioEnd frees the REQ socket → queued line goes out immediately.
    send_json(
        peers.gsv,
        AudioEnd(id=tts_a.id, total_chunks=1, total_duration_ms=100),
        flags=zmq.NOBLOCK,
    )
    controller.poll_gsv()
    tts_b = recv_json(peers.gsv, flags=zmq.NOBLOCK)
    assert tts_b.type == MessageType.TTS_REQUEST
    assert tts_b.text == "第二句的回复"
    assert controller._queued_tts is None


def test_tts_queue_latest_wins(make_stack):
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    controller.send_user_chat("第二句")
    req2 = recv_json(peers.llm, flags=zmq.NOBLOCK)
    send_json(
        peers.llm,
        ChatDone(id=req2.id, full_text="第二句的回复", emotion="sad"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()

    controller.send_user_chat("第三句")
    req3 = recv_json(peers.llm, flags=zmq.NOBLOCK)
    send_json(
        peers.llm,
        ChatDone(id=req3.id, full_text="第三句的回复", emotion="angry"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()

    assert controller._queued_tts == ("第三句的回复", "angry")

    send_json(peers.gsv, AudioEnd(id=tts_a.id), flags=zmq.NOBLOCK)
    controller.poll_gsv()
    tts = recv_json(peers.gsv, flags=zmq.NOBLOCK)
    assert tts.text == "第三句的回复"


def test_tts_queue_flushed_on_error(make_stack):
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    controller.send_user_chat("第二句")
    req2 = recv_json(peers.llm, flags=zmq.NOBLOCK)
    send_json(
        peers.llm,
        ChatDone(id=req2.id, full_text="第二句的回复", emotion="sad"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()
    assert controller._queued_tts == ("第二句的回复", "sad")

    send_json(
        peers.gsv,
        ControlMessage(type=MessageType.ERROR, sender="gsv", payload={"message": "boom"}),
        flags=zmq.NOBLOCK,
    )
    controller.poll_gsv()
    tts = recv_json(peers.gsv, flags=zmq.NOBLOCK)
    assert tts.text == "第二句的回复"


def test_tts_queue_flushed_on_timeout(make_stack, monkeypatch):
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    controller.send_user_chat("第二句")
    req2 = recv_json(peers.llm, flags=zmq.NOBLOCK)
    send_json(
        peers.llm,
        ChatDone(id=req2.id, full_text="第二句的回复", emotion="sad"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()
    assert controller._queued_tts == ("第二句的回复", "sad")

    controller.recreate_gsv_socket = lambda: None  # keep the inproc peer alive
    monkeypatch.setattr("frontend.chat_controller.time.monotonic", lambda: 1_000_000.0)
    controller.poll_gsv()  # reply timeout → socket recreated → queue flushed
    tts = recv_json(peers.gsv, flags=zmq.NOBLOCK)
    assert tts.text == "第二句的回复"


def test_tts_queue_cleared_on_gsv_restart(make_stack):
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    controller.send_user_chat("第二句")
    req2 = recv_json(peers.llm, flags=zmq.NOBLOCK)
    send_json(
        peers.llm,
        ChatDone(id=req2.id, full_text="第二句的回复", emotion="sad"),
        flags=zmq.NOBLOCK,
    )
    controller.poll_chat()
    assert controller._queued_tts == ("第二句的回复", "sad")

    controller.reset_for_restart("gsv")  # backend died — stale queue dropped
    assert controller._queued_tts is None


class DelayedAudioSocket:
    """Replaces the controller's audio SUB socket for the race test:
    poll_gsv's FIRST drain (the header drain at the top of the tick) sees
    nothing — the chunks are still in flight on their own TCP connection —
    and the frames surface on the SECOND drain, i.e. exactly when AudioEnd
    processing re-drains. Simulates the cross-socket delivery race
    deterministically (inproc delivers synchronously, so the real race
    window must be reproduced by injection timing)."""

    def __init__(self, controller_end, peer_end, frames):
        self._recv = controller_end
        self._peer = peer_end
        self._frames = list(frames)
        self._calls = 0

    def recv_multipart(self, flags=0):
        self._calls += 1
        if self._calls == 2 and self._frames:
            for header, data in self._frames:
                send_multipart(self._peer, header, data, flags=flags)
        return self._recv.recv_multipart(flags=flags)


def test_audio_end_drains_inflight_chunks_before_play(make_stack):
    """Cross-socket race: chunks still in flight when AudioEnd arrives are
    invisible to poll_gsv's header drain; they must reach the player BEFORE
    play() marks the stream complete. The old code called play() first —
    with a never-started/idle sink the stream-ended guard dropped the whole
    tail → 语尾截断 / silent utterance."""
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    frames = [
        (AudioChunkHeader(id=tts_a.id, seq=0, duration_ms=50), b"wav0"),
        (AudioChunkHeader(id=tts_a.id, seq=1, duration_ms=50), b"wav1"),
    ]
    controller._gsv_audio_socket = DelayedAudioSocket(
        controller._gsv_audio_socket, peers.audio, frames
    )

    send_json(
        peers.gsv,
        AudioEnd(id=tts_a.id, total_chunks=2, total_duration_ms=100),
        flags=zmq.NOBLOCK,
    )
    controller.poll_gsv()

    flow = [e for e in player.events if not e.startswith("reset")]
    assert flow == ["enqueue:4", "enqueue:4", "play"]
    assert not controller._pending_tts_request


def test_stale_audio_chunks_are_dropped(make_stack):
    controller, peers, window, player, tts_a = _chat_done_round(make_stack, "第一句")

    send_multipart(
        peers.audio, AudioChunkHeader(id="stale-id", seq=0, duration_ms=50), b"old",
        flags=zmq.NOBLOCK,
    )
    controller.poll_gsv()

    # Two resets: one from send_user_chat, one from _send_tts (both reset
    # the player for the next session). No enqueue/play events → the stale
    # chunk never reached the player.
    assert player.events == ["reset", "reset"]
    assert controller._pending_tts_request  # still awaiting AudioEnd
