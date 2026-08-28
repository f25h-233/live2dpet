"""Tests for shared/zmq_utils.py recv_json — the malformed-frame surface
the backend main loops guard against.

Invariant: every failure mode below must raise an exception the main-loop
guard catches ((ValueError, TypeError, AttributeError)). Any other escape
type (or a silent hang) would kill the backend process or break the REP
state machine.
"""

import json
import threading
import time

import pytest
import zmq

from shared.protocol import ControlMessage, MessageType
from shared.zmq_utils import HealthChecker, get_context, recv_json, send_json


class FakeSocket:
    def __init__(self, payload: bytes):
        self.payload = payload

    def recv(self, flags: int = 0) -> bytes:
        return self.payload


def _recv(payload: bytes):
    return recv_json(FakeSocket(payload))


def test_valid_control_message_parses():
    msg = _recv(json.dumps({"type": "ping", "sender": "frontend"}).encode("utf-8"))
    assert isinstance(msg, ControlMessage)
    assert msg.type == "ping"


@pytest.mark.parametrize(
    "payload, expected",
    [
        (b"{not valid json", ValueError),           # JSONDecodeError ⊂ ValueError
        (b"[1, 2, 3]", AttributeError),             # list has no .get
        (b'"just a string"', AttributeError),       # str has no .get
        (b"{}", ValueError),                        # missing type field
        (b'{"type": "bogus"}', ValueError),         # unknown type
        (b'{"type": "chat_request"}', ValueError),  # missing required field
    ],
    ids=["bad-json", "non-object-array", "non-object-string",
         "missing-type", "unknown-type", "validation"],
)
def test_malformed_frames_raise_guardable_errors(payload, expected):
    with pytest.raises(expected):
        _recv(payload)


# ──────────────────────────────────────────────
# HealthChecker — REQ timeout → socket recreation, dead/alive transitions
# ──────────────────────────────────────────────


def _fast_sockets(monkeypatch) -> None:
    """Shrink socket timeouts so a dead-target round completes in ~0.2s
    instead of the 5s create_socket default."""
    import shared.zmq_utils as z

    real_create = z.create_socket

    def fast_create(*args, **kwargs):
        sock = real_create(*args, **kwargs)
        sock.setsockopt(zmq.RCVTIMEO, 200)
        sock.setsockopt(zmq.SNDTIMEO, 200)
        return sock

    monkeypatch.setattr(z, "create_socket", fast_create)


def _run_loop(hc: HealthChecker) -> threading.Thread:
    # HealthChecker.__init__ leaves _running False; only start() flips it.
    # We drive the loop on our own thread so we can join it, so set it here.
    hc._running = True
    thread = threading.Thread(target=hc._client_loop, daemon=True)
    thread.start()
    return thread


def _wait_until(cond, timeout_s=3.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if cond():
            return True
        time.sleep(0.02)
    return False


def _serve_pong(hc: HealthChecker, rep: zmq.Socket, keep: list[bool]) -> None:
    """Answer PING with PONG on a REP socket until the test kills it."""
    while hc._running and keep[0]:
        try:
            req = recv_json(rep)
        except zmq.ZMQError:
            continue
        if req.type == MessageType.PING:
            send_json(rep, ControlMessage(type=MessageType.PONG, sender="svc"))


def test_add_target_starts_unknown(monkeypatch):
    _fast_sockets(monkeypatch)
    hc = HealthChecker("test")
    hc.add_target("svc", "inproc://hc-unknown")
    try:
        assert not hc.is_alive("svc")
        assert hc._targets["svc"]["endpoint"] == "inproc://hc-unknown"
    finally:
        hc.stop()


def test_pong_marks_alive_and_fires_on_alive(monkeypatch):
    _fast_sockets(monkeypatch)
    hc = HealthChecker("test", interval_s=0.01, timeout_s=0.5)
    state = {"alive": [], "pongs": 0}
    hc.on_alive = lambda name: state["alive"].append(name)

    rep = get_context().socket(zmq.REP)
    rep.setsockopt(zmq.RCVTIMEO, 200)  # serve loop polls & exits cleanly on teardown
    rep.bind("inproc://hc-alive")
    try:
        hc.add_target("svc", "inproc://hc-alive")

        def serve():
            while hc._running and state["pongs"] < 5:
                try:
                    req = recv_json(rep)
                except zmq.ZMQError:
                    continue
                if req.type == MessageType.PING:
                    send_json(rep, ControlMessage(type=MessageType.PONG, sender="svc"))
                    state["pongs"] += 1

        loop = _run_loop(hc)
        # Start serving after _run_loop so hc._running is already True —
        # the serve loop gates on it and would otherwise exit immediately.
        server = threading.Thread(target=serve, daemon=True)
        server.start()
        try:
            assert _wait_until(lambda: state["pongs"] >= 3), "REP never got 3 pings"
        finally:
            hc._running = False
            loop.join(timeout=1.0)
            server.join(timeout=1.0)
    finally:
        hc.stop()
        rep.close()

    assert state["alive"] == ["svc"]  # first pong: alive False→True fires on_alive
    assert hc.is_alive("svc")


def test_dead_target_times_out_and_recreates_socket(monkeypatch):
    """A target that answered before but stops answering must be detected dead.

    Deviation from the brief: on_dead only fires for targets that were alive
    first (the timeout branch guards on target['alive'] — targets start as
    "unknown"/False and are marked alive by the first PONG). A never-answered
    ghost therefore never fires on_dead, so this test warms the target up
    (REP answers) before killing it.
    """
    _fast_sockets(monkeypatch)
    hc = HealthChecker("test", interval_s=0.01, timeout_s=0.3)
    state = {"dead": 0, "alive": 0}
    hc.on_dead = lambda name: state.update(dead=state["dead"] + 1)
    hc.on_alive = lambda name: state.update(alive=state["alive"] + 1)
    hc.add_target("svc", "inproc://hc-dead")

    rep = get_context().socket(zmq.REP)
    rep.setsockopt(zmq.RCVTIMEO, 200)  # serve loop polls & exits cleanly on teardown
    rep.bind("inproc://hc-dead")
    keep = [True]

    loop = _run_loop(hc)
    # Start serving after _run_loop so hc._running is already True.
    server = threading.Thread(target=_serve_pong, args=(hc, rep, keep), daemon=True)
    server.start()
    try:
        # Phase 1: REP answers → target marked alive.
        assert _wait_until(lambda: state["alive"] >= 1), "on_alive never fired"
        # Phase 2: backend dies — close the REP so PINGs time out.
        keep[0] = False
        server.join(timeout=1.0)
        rep.close()
        original_socket = hc._targets["svc"]["socket"]
        assert _wait_until(lambda: state["dead"] >= 1), "on_dead never fired"
        # A timed-out REQ is EFSM-broken — the loop must have rebuilt the socket.
        assert _wait_until(
            lambda: hc._targets["svc"]["socket"] is not original_socket,
            timeout_s=5.0,
        ), "REQ socket was never recreated after timeout"
    finally:
        hc._running = False
        loop.join(timeout=1.0)
        hc.stop()

    assert not hc.is_alive("svc")


def test_recovery_after_restart_fires_on_alive(monkeypatch):
    """Full dead/alive chain: alive → on_dead after REP stops → on_alive
    again once the backend comes back.

    Deviation from the brief: same alive-first requirement as
    test_dead_target_times_out_and_recreates_socket — a backend that is dead
    from the start stays "unknown" and never fires on_dead, so the target is
    warmed up before the death phase.
    """
    _fast_sockets(monkeypatch)
    hc = HealthChecker("test", interval_s=0.01, timeout_s=0.3)
    state = {"dead": 0, "alive": 0}
    hc.on_dead = lambda name: state.update(dead=state["dead"] + 1)
    hc.on_alive = lambda name: state.update(alive=state["alive"] + 1)
    hc.add_target("svc", "inproc://hc-recover")

    rep = get_context().socket(zmq.REP)
    rep.setsockopt(zmq.RCVTIMEO, 200)  # serve loop polls & exits cleanly on teardown
    rep.bind("inproc://hc-recover")
    keep = [True]

    loop = _run_loop(hc)
    # Start serving after _run_loop so hc._running is already True.
    server = threading.Thread(target=_serve_pong, args=(hc, rep, keep), daemon=True)
    server.start()
    try:
        # Phase 1: target alive (on_alive fires on the first pong).
        assert _wait_until(lambda: state["alive"] >= 1), "on_alive never fired"
        # Phase 2: backend dies → on_dead.
        keep[0] = False
        server.join(timeout=1.0)
        rep.close()
        assert _wait_until(lambda: state["dead"] >= 1), "on_dead never fired"
        # Phase 3: backend "restarts" — a fresh REP answers again → on_alive re-fires.
        keep[0] = True
        rep2 = get_context().socket(zmq.REP)
        rep2.bind("inproc://hc-recover")
        server2 = threading.Thread(target=_serve_pong, args=(hc, rep2, keep), daemon=True)
        server2.start()
        try:
            assert _wait_until(lambda: state["alive"] >= 2), \
                "on_alive never re-fired after restart"
        finally:
            keep[0] = False
            server2.join(timeout=1.0)
            rep2.close()
    finally:
        hc._running = False
        loop.join(timeout=1.0)
        hc.stop()

    assert state["alive"] >= 2
    assert state["dead"] >= 1
    assert hc.is_alive("svc")
