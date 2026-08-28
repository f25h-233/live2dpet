"""Tests for frontend/main.py::shutdown_frontend — graceful teardown must
stop EVERY timer (incl. the idle/signal timers that used to be skipped),
close every socket, terminate the zmq context, and stop the backend
processes. Unit-testable without a Qt event loop."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import zmq

from frontend.main import shutdown_frontend


class FakeTimer:
    def __init__(self, name):
        self.name = name
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeStoppable:
    def __init__(self, name):
        self.name = name
        self.stopped = False

    def stop(self):
        self.stopped = True


class FakeSocket:
    def __init__(self, name):
        self.name = name
        self.closed = False

    def close(self):
        self.closed = True


class FakeCtx:
    def __init__(self):
        self.terminated = False

    def term(self):
        self.terminated = True


class FakeProcManager:
    def __init__(self):
        self.stopped = False

    def stop_all(self):
        self.stopped = True


def make_parts():
    timers = [FakeTimer(f"t{i}") for i in range(5)]
    timers.insert(2, None)  # conditional idle timer may not exist
    return (
        FakeStoppable("event_manager"),
        timers,
        FakeStoppable("health"),
        FakeStoppable("audio_player"),
        [FakeSocket(f"s{i}") for i in range(5)],
        FakeCtx(),
        FakeProcManager(),
    )


def test_shutdown_stops_everything():
    em, timers, health, audio, sockets, ctx, pm = make_parts()
    shutdown_frontend(em, timers, health, audio, sockets, ctx, pm)
    assert all(t.stopped for t in timers if t is not None), \
        "every non-None timer must be stopped (incl. idle + signal)"
    assert em.stopped and health.stopped and audio.stopped
    assert all(s.closed for s in sockets)
    assert ctx.terminated and pm.stopped


def test_shutdown_tolerates_socket_errors():
    em, timers, health, audio, sockets, ctx, pm = make_parts()

    def _boom():
        raise RuntimeError("socket already closed")

    sockets[1].close = _boom
    shutdown_frontend(em, timers, health, audio, sockets, ctx, pm)  # no raise
    assert sockets[0].closed and sockets[2].closed


def test_shutdown_tolerates_ctx_term_error():
    em, timers, health, audio, sockets, ctx, pm = make_parts()

    def _boom():
        raise zmq.ZMQError()

    ctx.term = _boom
    shutdown_frontend(em, timers, health, audio, sockets, ctx, pm)  # no raise
    assert pm.stopped
