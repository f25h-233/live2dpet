"""Tests for frontend/process_manager.py — backend subprocess lifecycle.

All subprocess interaction is mocked (FakeProc): nothing is really spawned.
wait_for_backends runs against fake sockets with an injected clock so the
timeout path completes in milliseconds, not 15s.
"""

import subprocess
import threading
from types import SimpleNamespace

import pytest
import zmq

from frontend import process_manager as pm
from frontend.process_manager import wait_for_backends
from shared.protocol import ControlMessage, MessageType


# ── Fakes ──


class FakeProc:
    """Minimal subprocess.Popen stand-in with an escalate ladder."""

    def __init__(self, pid=1234):
        self.pid = pid
        self.calls = []
        self._exit_code = None  # None = still running (poll returns None)

    def poll(self):
        return self._exit_code

    def terminate(self):
        self.calls.append("terminate")
        self._exit_code = 0  # graceful exit after SIGTERM

    def kill(self):
        self.calls.append("kill")

    def wait(self, timeout=None):
        self.calls.append(f"wait:{timeout}")
        return self._exit_code


class StuckProc(FakeProc):
    """Never exits on the first wait() — forces the terminate→kill ladder."""

    def __init__(self, pid=1234):
        super().__init__(pid)
        self._waits = 0

    def wait(self, timeout=None):
        self._waits += 1
        if self._waits == 1:
            raise subprocess.TimeoutExpired("stuck", timeout)
        return self._exit_code


class FakeSocket:
    def __init__(self, send_fails=False):
        self.send_fails = send_fails
        self.sent = []

    def send(self, payload: bytes, flags: int = 0):
        if self.send_fails:
            raise zmq.Again
        self.sent.append(payload)

    def close(self):
        self.closed = True


class FakeTime:
    """Injectable monotonic clock + sleep for wait_for_backends."""

    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds

    def time(self):
        # wait_for_backends stamps ControlMessages with time.time(); a fixed
        # value is enough (the PINGs are never actually received in tests).
        return 1.0


def make_config():
    return SimpleNamespace(
        zeromq=SimpleNamespace(
            llm_health_port=15561,
            gsv_health_port=15560,
            monitor_health_port=15562,
        )
    )


def make_manager(popen_factory=None):
    mgr = pm.ProcessManager(python_exe="python")
    if popen_factory:
        mgr._processes = {"llm_backend": popen_factory()}
    return mgr


# ── start_all / stop_all ──


def test_start_all_skipped_in_external_mode(monkeypatch):
    monkeypatch.setenv("LIVE2DPET_EXTERNAL_BACKENDS", "1")
    spawned = []

    def fake_popen(*args, **kwargs):
        spawned.append(args)
        return FakeProc()

    monkeypatch.setattr(pm.subprocess, "Popen", fake_popen)
    mgr = make_manager()

    mgr.start_all()

    assert spawned == []


def test_start_all_spawns_three_modules(monkeypatch):
    spawned = []

    def fake_popen(*args, **kwargs):
        spawned.append(args[0])
        return FakeProc()

    monkeypatch.setattr(pm.subprocess, "Popen", fake_popen)
    mgr = make_manager()

    mgr.start_all()

    assert [cmd[1:] for cmd in spawned] == [
        ["-m", "llm_backend.main"],
        ["-m", "gsv_backend.main"],
        ["-m", "monitor_backend.main"],
    ]
    assert len(mgr.get_running_backends()) == 3
    assert mgr.is_running("llm_backend")
    assert not mgr.is_running("nope")


def test_stop_all_graceful(monkeypatch):
    procs = {"llm_backend": FakeProc(), "gsv_backend": FakeProc()}
    mgr = pm.ProcessManager(python_exe="python")
    mgr._processes = procs
    monkeypatch.setattr(mgr, "_send_shutdown_signals", lambda: None)

    mgr.stop_all()

    for name, proc in procs.items():
        assert "terminate" in proc.calls, name
        assert any(c.startswith("wait:") for c in proc.calls), name
    assert mgr._processes == {}


def test_stop_all_escalates_to_kill(monkeypatch):
    stuck = StuckProc()
    mgr = pm.ProcessManager(python_exe="python")
    mgr._processes = {"llm_backend": stuck}
    monkeypatch.setattr(mgr, "_send_shutdown_signals", lambda: None)

    mgr.stop_all()

    assert "terminate" in stuck.calls
    assert "kill" in stuck.calls


# ── restart ──


def test_restart_graceful(monkeypatch):
    proc = FakeProc()
    mgr = make_manager(lambda: proc)
    restarted = []
    monkeypatch.setattr(mgr, "_send_shutdown", lambda module: None)
    monkeypatch.setattr(mgr, "_start_one", lambda module: restarted.append(module))

    mgr.restart("llm_backend")

    assert any(c.startswith("wait:8.0") for c in proc.calls)
    assert restarted == ["llm_backend"]


def test_restart_skips_in_external_mode(monkeypatch):
    monkeypatch.setenv("LIVE2DPET_EXTERNAL_BACKENDS", "1")
    mgr = make_manager(FakeProc)
    restarted = []
    monkeypatch.setattr(mgr, "_start_one", lambda module: restarted.append(module))

    mgr.restart("llm_backend")

    assert restarted == []


def test_restart_skips_not_running(monkeypatch):
    mgr = pm.ProcessManager(python_exe="python")  # no processes at all
    restarted = []
    monkeypatch.setattr(mgr, "_start_one", lambda module: restarted.append(module))

    mgr.restart("llm_backend")

    assert restarted == []


# ── wait_for_backends ──


def test_wait_for_backends_all_up(monkeypatch):
    sockets = []

    def fake_create_socket(*args, **kwargs):
        sock = FakeSocket()
        sockets.append(sock)
        return sock

    monkeypatch.setattr(pm, "create_socket", fake_create_socket)
    monkeypatch.setattr(
        pm,
        "recv_json",
        lambda sock: ControlMessage(type=MessageType.PONG, sender="backend"),
    )

    wait_for_backends(make_config())

    # One probe per backend, all succeeded — nothing left to warn about.
    assert len(sockets) == 3


def test_wait_for_backends_timeout_warns(monkeypatch, caplog):
    def fake_create_socket(*args, **kwargs):
        return FakeSocket(send_fails=True)  # recv path never reached

    monkeypatch.setattr(pm, "create_socket", fake_create_socket)
    monkeypatch.setattr(
        pm,
        "recv_json",
        lambda sock: pytest.fail("recv_json must not be called when send fails"),
    )
    fake_time = FakeTime()
    monkeypatch.setattr(pm, "time", fake_time)

    wait_for_backends(make_config(), timeout_s=1.0)

    assert "still not answering" in caplog.text
    assert "llm" in caplog.text  # warning lists sorted(remaining) names


# ── probe_backend_health ──


class HealthReplier:
    """Real REP socket answering PING->PONG on a tcp port (daemon thread)."""

    def __init__(self, ctx):
        self.sock = ctx.socket(zmq.REP)
        self.sock.bind("tcp://127.0.0.1:*")
        endpoint = self.sock.getsockopt(zmq.LAST_ENDPOINT).decode()
        self.port = int(endpoint.rsplit(":", 1)[1])
        self._t = threading.Thread(target=self._serve, daemon=True)
        self._t.start()

    def _serve(self):
        try:
            while True:
                pm.recv_json(self.sock)
                pm.send_json(
                    self.sock,
                    ControlMessage(type=MessageType.PONG, sender="test", timestamp=0.0),
                )
        except zmq.ZMQError:
            pass

    def close(self):
        try:
            self.sock.close()
        except zmq.ZMQError:
            pass


def test_probe_backend_health_pong():
    """A live health REP must answer True; a dead port must answer False."""
    ctx = zmq.Context()
    replier = HealthReplier(ctx)
    # Grab a port that is definitely not listening: bind then close.
    dead = ctx.socket(zmq.REP)
    dead.bind("tcp://127.0.0.1:*")
    dead_port = int(
        dead.getsockopt(zmq.LAST_ENDPOINT).decode().rsplit(":", 1)[1]
    )
    dead.close()
    config = SimpleNamespace(
        zeromq=SimpleNamespace(
            llm_health_port=replier.port,
            gsv_health_port=dead_port,  # nothing listens here -> must fail
            monitor_health_port=0,
        )
    )
    try:
        assert pm.probe_backend_health(config, "llm") is True
        assert pm.probe_backend_health(config, "gsv") is False
        assert pm.probe_backend_health(config, "nope") is False  # unknown name
    finally:
        replier.close()
        ctx.term()


def test_start_one_writes_backend_log_file(tmp_path, monkeypatch):
    """Backend stdout/stderr must land in logs/backend_<module>.log
    (merged), not DEVNULL — an import-time crash leaves a diagnosable trace."""
    manager = pm.ProcessManager()
    monkeypatch.setattr(manager, "_project_root", tmp_path)
    captured = {}

    class FakePopen:
        def __init__(self, *args, **kwargs):
            self.pid = 1234  # real Popen exposes pid; _start_one logs it
            captured["args"] = args
            captured["kwargs"] = kwargs

        def poll(self):
            return None

    monkeypatch.setattr(pm.subprocess, "Popen", FakePopen)
    manager._start_one("llm_backend")
    kwargs = captured["kwargs"]
    assert kwargs["stderr"] == pm.subprocess.STDOUT, \
        "stderr must merge into the same log file"
    out = kwargs["stdout"]
    log_path = tmp_path / "logs" / "backend_llm_backend.log"
    assert out.name == str(log_path)
    out.write("boot trace line\n")  # text mode — encoding already set at open
    out.flush()
    out.close()
    assert log_path.read_text(encoding="utf-8") == "boot trace line\n"
