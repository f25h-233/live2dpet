"""Backend subprocess lifecycle management.

Spawns llm_backend / gsv_backend / monitor_backend as independent Python
subprocesses, hot-restarts them to apply config changes, and gracefully
terminates them on shutdown. Also probes backends for readiness via their
dedicated health REP ports (wait_for_backends).

Extracted verbatim from frontend/main.py when the monolithic entry point was
split into domain modules.
"""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import zmq

from shared.config import load_config
from shared.protocol import ControlMessage, MessageType
from shared.zmq_utils import create_socket, get_context, recv_json, send_json

logger = logging.getLogger(__name__)

# Startup: give freshly spawned backends this long to bind their ports
# (probed via the dedicated health REP sockets, not a fixed sleep).
BACKEND_WAIT_S = 15.0


# ──────────────────────────────────────────────
# Process Manager
# ──────────────────────────────────────────────

class ProcessManager:
    """Launches and manages backend subprocesses.

    Spawns llm_backend, gsv_backend, and monitor_backend as independent
    Python subprocesses. Handles graceful termination on shutdown.
    """

    BACKEND_MODULES = ["llm_backend", "gsv_backend", "monitor_backend"]

    def __init__(self, python_exe: Optional[str] = None):
        self._python = python_exe or sys.executable
        self._processes: dict[str, subprocess.Popen] = {}
        self._project_root = self._find_project_root()

    @staticmethod
    def _find_project_root() -> Path:
        """Find project root (where config.yaml lives)."""
        current = Path.cwd()
        for ancestor in [current, *current.parents]:
            if (ancestor / "config.yaml").exists():
                return ancestor
        return current

    def start_all(self) -> None:
        """Launch all three backend processes.

        Skips spawning if LIVE2DPET_EXTERNAL_BACKENDS=1 (set by start_pet.bat
        when backends are launched in their own console windows).
        """
        if os.environ.get("LIVE2DPET_EXTERNAL_BACKENDS") == "1":
            logger.info(
                "LIVE2DPET_EXTERNAL_BACKENDS=1 — skipping backend spawn "
                "(assuming they are launched externally)"
            )
            return

        logger.info("Starting backend processes...")
        for module in self.BACKEND_MODULES:
            self._start_one(module)

    def _start_one(self, module: str) -> None:
        """Launch a single backend module as a subprocess.

        Backend stdout/stderr are appended to ``logs/backend_<module>.log``
        (merged via stderr=STDOUT) instead of DEVNULL — a backend that dies
        at import time leaves a diagnosable trace instead of failing silent.
        """
        try:
            log_path = self._project_root / "logs" / f"backend_{module}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            proc = subprocess.Popen(
                [self._python, "-m", f"{module}.main"],
                cwd=str(self._project_root),
                # Popen closes the file object in the parent after spawning;
                # the child keeps its own handle and appends until exit.
                stdout=open(log_path, "a", encoding="utf-8", errors="replace"),
                stderr=subprocess.STDOUT,
            )
            self._processes[module] = proc
            logger.info(f"Started {module} (PID={proc.pid}, log={log_path})")
        except Exception as e:
            logger.error(f"Failed to start {module}: {e}")

    def restart(self, module: str) -> None:
        """Hot-restart one backend so it re-reads config.yaml.

        Graceful ZMQ SHUTDOWN → wait for the process to exit → spawn a
        fresh one. Used by the settings dialog to hot-apply backend settings
        without restarting the whole app. Skipped (with a warning) in
        external-backends mode, where the user manages backend processes
        themselves.
        """
        if os.environ.get("LIVE2DPET_EXTERNAL_BACKENDS") == "1":
            logger.warning(
                f"LIVE2DPET_EXTERNAL_BACKENDS=1 — cannot auto-restart {module}; "
                "restart it manually to apply the new config"
            )
            return

        proc = self._processes.get(module)
        if proc is None or proc.poll() is not None:
            logger.warning(f"{module} not running — skipping restart")
            return

        logger.info(f"Restarting {module} (PID={proc.pid}) to apply config changes...")
        self._send_shutdown(module)
        try:
            proc.wait(timeout=8.0)
            logger.info(f"{module} exited cleanly")
        except subprocess.TimeoutExpired:
            # SHUTDOWN normally ends the process; fall back to the same
            # escalate-terminate-kill ladder stop_all() uses.
            logger.warning(f"{module} did not exit after SHUTDOWN — terminating")
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                logger.warning(f"{module} did not exit, force killing...")
                proc.kill()
                proc.wait()
        self._start_one(module)
        logger.info(f"{module} restarted")

    def stop_all(self) -> None:
        """Gracefully terminate all backend processes."""
        logger.info("Stopping backend processes...")

        # First, try sending shutdown via ZMQ for clean exit
        self._send_shutdown_signals()

        # Then terminate processes
        for name, proc in list(self._processes.items()):
            if proc.poll() is None:  # still running
                logger.info(f"Terminating {name} (PID={proc.pid})...")
                proc.terminate()
                try:
                    proc.wait(timeout=5.0)
                    logger.info(f"{name} terminated gracefully")
                except subprocess.TimeoutExpired:
                    logger.warning(f"{name} did not exit, force killing...")
                    proc.kill()
                    proc.wait()
                    logger.info(f"{name} killed")

        self._processes.clear()
        logger.info("All backend processes stopped")

    def _send_shutdown_signals(self) -> None:
        """Attempt to send SHUTDOWN messages to each backend via ZMQ."""
        for module in self.BACKEND_MODULES:
            self._send_shutdown(module)

    def _send_shutdown(self, module: str) -> None:
        """Send a SHUTDOWN message to a single backend via ZMQ.

        llm/gsv receive it on the main REP port; monitor's main port is
        PUB-only, so its control messages go to the dedicated health REP
        port instead. The health thread answers PONG and flips the shared
        ``running`` flag, ending the main loop (see health_server_loop).
        """
        try:
            config = load_config()

            ports = {
                "llm_backend": config.zeromq.llm_port,
                "gsv_backend": config.zeromq.gsv_port,
                "monitor_backend": config.zeromq.monitor_health_port,
            }

            ctx = get_context()
            sock = create_socket(
                zmq.REQ,
                f"tcp://127.0.0.1:{ports[module]}",
                bind=False,
                send_timeout_ms=2000,
                linger_ms=500,
            )
            send_json(
                sock,
                ControlMessage(
                    type=MessageType.SHUTDOWN,
                    sender="frontend",
                    timestamp=time.time(),
                ),
            )
            sock.close()
            logger.debug(f"Shutdown signal sent to {module}")
        except Exception as e:
            logger.debug(f"Could not send ZMQ shutdown signal to {module}: {e}")

    def is_running(self, name: str) -> bool:
        """Check if a specific backend is still running."""
        proc = self._processes.get(name)
        return proc is not None and proc.poll() is None

    def get_running_backends(self) -> list[str]:
        """Return list of currently running backend names."""
        return [n for n in self._processes if self.is_running(n)]


# ──────────────────────────────────────────────
# Backend readiness probing
# ──────────────────────────────────────────────

def probe_backend_health(config, name: str) -> bool:
    """Single-shot health probe: True iff ``name`` answers PONG once.

    Bounded by the socket RCVTIMEO (500 ms) — no polling loop here. The
    settings hot-apply path polls this on a QTimer so the UI never freezes
    while a reborn backend comes up (the old synchronous wait_for_backends
    blocked the Qt main thread up to 15 s per backend).
    """
    ports = {
        "llm": config.zeromq.llm_health_port,
        "gsv": config.zeromq.gsv_health_port,
        "monitor": config.zeromq.monitor_health_port,
    }
    port = ports.get(name)
    if port is None:
        return False
    try:
        sock = create_socket(
            zmq.REQ,
            f"tcp://127.0.0.1:{port}",
            bind=False,
            send_timeout_ms=500,
            recv_timeout_ms=500,
            linger_ms=200,
        )
        try:
            send_json(
                sock,
                ControlMessage(
                    type=MessageType.PING,
                    sender="frontend",
                    timestamp=time.time(),
                ),
            )
            reply = recv_json(sock)
            return reply.type == MessageType.PONG
        finally:
            try:
                sock.close()
            except Exception:
                pass
    except Exception:
        return False


def wait_for_backends(
    config,
    names: Optional[list[str]] = None,
    timeout_s: float = BACKEND_WAIT_S,
) -> None:
    """Wait until the given backends answer PONG on their health ports.

    Replaces the old fixed ``time.sleep(1.0)``: ZMQ REQ send succeeds even
    before the server binds, so a too-short sleep meant the first chat
    request could sit in the socket until the backend finished starting.
    Probes each health port with a short-lived REQ socket; the shared
    health_server_loop answers PONG as soon as the backend is up. Bounded
    by timeout_s — never blocks startup forever on a dead backend.

    Args:
        names: Subset of {"llm", "gsv", "monitor"} to wait for. Defaults to
               all three (startup); the settings hot-reload path passes a
               single name to wait for a freshly restarted backend.
    """
    backends = {
        "llm": config.zeromq.llm_health_port,
        "gsv": config.zeromq.gsv_health_port,
        "monitor": config.zeromq.monitor_health_port,
    }
    if names is not None:
        backends = {name: port for name, port in backends.items() if name in names}
    deadline = time.monotonic() + timeout_s
    remaining = set(backends)
    while remaining and time.monotonic() < deadline:
        for name in list(remaining):
            if probe_backend_health(config, name):
                remaining.remove(name)
                logger.info(f"Backend '{name}' is up (health PONG)")
        if remaining:
            time.sleep(0.25)
    if remaining:
        logger.warning(
            f"Backends still not answering after {timeout_s:.0f}s: "
            f"{sorted(remaining)} — continuing anyway"
        )
