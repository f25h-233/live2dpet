"""Tests for monitor_backend/main.py broadcast loop fault isolation.

Invariant: one bad iteration (e.g. a psutil/HW collection failure) must
NOT kill the PUB loop — the backend logs and keeps broadcasting. The
loop is driven via mocked sockets/modules; KeyboardInterrupt (a
BaseException, so it escapes the iteration guard) ends it through the
real shutdown path, exercising the finally cleanup.
"""

from types import SimpleNamespace

import pytest

import monitor_backend.main as monitor_main


class FakeLogger:
    def __getattr__(self, name):
        return lambda *a, **k: None


class FakeCtx:
    def __init__(self):
        self.term_calls = 0

    def term(self):
        self.term_calls += 1


class FakeSocket:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


class FakeTime:
    """Monotone clock: each time() advances 1s (hw_poll_interval_s=1.0),
    so every iteration triggers a HW broadcast."""

    def __init__(self):
        self.t = 1000.0

    def time(self):
        self.t += 1.0
        return self.t

    def sleep(self, seconds):
        pass


class FakeStats:
    cpu_percent = 42.0
    ram_percent = 50.0
    disk_percent = 60.0


def _make_config():
    return SimpleNamespace(
        logging=SimpleNamespace(
            log_dir=".",
            level="INFO",
            format="%(message)s",
            date_format="%Y-%m-%d %H:%M:%S",
            max_file_size_mb=1,
            backup_count=1,
        ),
        monitor=SimpleNamespace(
            hw_poll_interval_s=1.0,
            screenshot_interval_s=9999.0,
            screenshot_enabled=False,
            context_suggestion_enabled=False,
            vision_api="none",
            vision_model="none",
        ),
        zeromq=SimpleNamespace(monitor_port=1, monitor_health_port=2),
    )


def test_broadcast_loop_survives_hw_failure(monkeypatch):
    stats_calls = {"n": 0}
    sent = []
    ctx = FakeCtx()
    sockets = [FakeSocket(), FakeSocket()]
    socket_index = {"n": 0}

    def fake_collect_hw_stats(last_net):
        stats_calls["n"] += 1
        if stats_calls["n"] == 2:
            raise RuntimeError("psutil boom")  # one bad iteration
        return FakeStats(), {"last_net": 1}

    def fake_send_json(socket, data, flags=0):
        sent.append(data)
        if len(sent) == 2:
            # Exit via the real Ctrl+C path (KeyboardInterrupt is a
            # BaseException, escaping the iteration guard).
            raise KeyboardInterrupt

    def fake_create_socket(*args, **kwargs):
        s = sockets[socket_index["n"]]
        socket_index["n"] += 1
        return s

    monkeypatch.setattr("monitor_backend.main.load_config", lambda: _make_config())
    monkeypatch.setattr(
        "monitor_backend.main.setup_logging", lambda *a, **kw: FakeLogger()
    )
    monkeypatch.setattr("monitor_backend.main.signal.signal", lambda *a, **k: None)
    monkeypatch.setattr("monitor_backend.main.seed_cpu_counters", lambda: None)
    monkeypatch.setattr("monitor_backend.main.get_context", lambda: ctx)
    monkeypatch.setattr("monitor_backend.main.create_socket", fake_create_socket)
    monkeypatch.setattr(monitor_main, "health_server_loop", lambda *a, **k: None)
    monkeypatch.setattr(monitor_main, "_screenshot_worker", lambda *a, **k: None)
    monkeypatch.setattr(monitor_main, "time", FakeTime())
    monkeypatch.setattr(monitor_main, "collect_hw_stats", fake_collect_hw_stats)
    monkeypatch.setattr(monitor_main, "send_json", fake_send_json)

    monitor_main.main()

    # 1 normal broadcast → 1 failed iteration (caught, loop continued) →
    # 1 normal broadcast → exit via KeyboardInterrupt.
    assert stats_calls["n"] == 3
    assert len(sent) == 2          # both successful broadcasts sent
    assert ctx.term_calls == 1     # finally cleanup ran
    assert sockets[0].closed == 1
    assert sockets[1].closed == 1


def test_broadcast_loop_single_failure_does_not_hang(monkeypatch):
    """First iteration fails → second succeeds → loop keeps running until
    the exit signal. Guards against an exception being swallowed WITHOUT
    the loop advancing (a silent stall would look like a dead backend)."""
    stats_calls = {"n": 0}
    sent = []
    ctx = FakeCtx()
    sockets = [FakeSocket(), FakeSocket()]
    socket_index = {"n": 0}

    def fake_collect_hw_stats(last_net):
        stats_calls["n"] += 1
        if stats_calls["n"] == 1:
            raise RuntimeError("first iteration boom")
        return FakeStats(), {"last_net": 1}

    def fake_send_json(socket, data, flags=0):
        sent.append(data)
        if len(sent) == 1:
            raise KeyboardInterrupt

    def fake_create_socket(*args, **kwargs):
        s = sockets[socket_index["n"]]
        socket_index["n"] += 1
        return s

    monkeypatch.setattr("monitor_backend.main.load_config", lambda: _make_config())
    monkeypatch.setattr(
        "monitor_backend.main.setup_logging", lambda *a, **kw: FakeLogger()
    )
    monkeypatch.setattr("monitor_backend.main.signal.signal", lambda *a, **k: None)
    monkeypatch.setattr("monitor_backend.main.seed_cpu_counters", lambda: None)
    monkeypatch.setattr("monitor_backend.main.get_context", lambda: ctx)
    monkeypatch.setattr("monitor_backend.main.create_socket", fake_create_socket)
    monkeypatch.setattr(monitor_main, "health_server_loop", lambda *a, **k: None)
    monkeypatch.setattr(monitor_main, "_screenshot_worker", lambda *a, **k: None)
    monkeypatch.setattr(monitor_main, "time", FakeTime())
    monkeypatch.setattr(monitor_main, "collect_hw_stats", fake_collect_hw_stats)
    monkeypatch.setattr(monitor_main, "send_json", fake_send_json)

    monitor_main.main()

    assert stats_calls["n"] == 2    # failed → recovered → exited
    assert len(sent) == 1
    assert ctx.term_calls == 1
