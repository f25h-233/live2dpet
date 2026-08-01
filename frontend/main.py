"""Frontend UI process entry point.

Starts the PySide6 application, creates the Live2D desktop window,
system tray icon, and manages backend subprocess lifecycle.

Phase 2: Full Qt UI with Live2D rendering, tray, and process manager.
"""

import faulthandler
import logging
import os
import random
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Optional

# Enable faulthandler to get Python traceback on C-level crashes (e.g. OpenGL segfaults)
faulthandler.enable()

# ── Ensure project root is on sys.path ──
# This allows running the script from any directory:
#   python -m frontend.main    (from project root — recommended)
#   python main.py             (from frontend/ directory)
#   python -m main             (from frontend/ directory)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

import zmq
from PySide6.QtCore import QTimer
from PySide6.QtGui import QSurfaceFormat
from PySide6.QtWidgets import QApplication

from frontend.audio_player import AudioPlayer
from frontend.settings_window import SettingsDialog
from frontend.sleep_logic import (
    decide_sleep,
    pick_idle_group,
    pick_sleep_entry_group,
    pick_wake_group,
    random_sleep_duration,
)
from frontend.tray import PetTray
from frontend.window import PetWindow
from shared.config import load_config, save_config
from shared.logging_config import setup_logging
from shared.windows_utils import get_foreground_window_title, most_frequent_title
from shared.protocol import (
    AudioChunkHeader,
    AudioEnd,
    ChatChunk,
    ChatDone,
    ChatRequest,
    ControlMessage,
    HWStats,
    MessageType,
    ScreenContext,
    TTSRequest,
)
from monitor_backend.roast_vision import (
    ROAST_VISION_MAX_WAIT_S,
    build_vision_context_part,
    collect_roast_vision_shots,
)
from shared.zmq_utils import (
    HealthChecker,
    create_socket,
    get_context,
    recv_json,
    recv_multipart,
    send_json,
)

logger: Optional[logging.Logger] = None

# Dead-backend recovery: if no reply arrives within this window, reset the
# pending state and recreate the REQ socket so the pet isn't stuck forever.
CHAT_REPLY_TIMEOUT_S = 120.0
TTS_REPLY_TIMEOUT_S = 120.0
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
        """Launch a single backend module as a subprocess."""
        try:
            proc = subprocess.Popen(
                [self._python, "-m", f"{module}.main"],
                cwd=str(self._project_root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                # Don't use creationflags for detached console —
                # processes are managed by us, not by the user.
            )
            self._processes[module] = proc
            logger.info(f"Started {module} (PID={proc.pid})")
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
# Main application
# ──────────────────────────────────────────────

def _wait_for_backends(
    config,
    names: Optional[list[str]] = None,
    timeout_s: float = BACKEND_WAIT_S,
) -> None:
    """Wait until the given backends answer PING on their health ports.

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
            try:
                sock = create_socket(
                    zmq.REQ,
                    f"tcp://127.0.0.1:{backends[name]}",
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
                    if reply.type == MessageType.PONG:
                        remaining.remove(name)
                        logger.info(f"Backend '{name}' is up (health PONG)")
                except (zmq.Again, zmq.ZMQError, ValueError):
                    pass  # not up yet — retry next round
                finally:
                    try:
                        sock.close()
                    except Exception:
                        pass
            except Exception:
                pass
        if remaining:
            time.sleep(0.25)
    if remaining:
        logger.warning(
            f"Backends still not answering after {timeout_s:.0f}s: "
            f"{sorted(remaining)} — continuing anyway"
        )


def _find_model(config) -> Optional[str]:
    """Search for a Live2D model file in the configured model directory.

    Supports both Cubism 3+ (*.model3.json) and Cubism 2.x (model.json) formats.

    Looks for:
      1. config.frontend.model_dir / config.frontend.model_name / *.model3.json
      2. config.frontend.model_dir / config.frontend.model_name / model.json
      3. Recursive search for either pattern under model_dir

    Returns:
        Absolute path to the model descriptor JSON, or None if not found.
    """
    model_dir = Path(config.frontend.model_dir)
    model_name = config.frontend.model_name

    # Try named model directory first
    named_dir = model_dir / model_name
    if named_dir.is_dir():
        for pattern in ("*.model3.json", "model.json"):
            candidates = list(named_dir.glob(pattern))
            if candidates:
                logger.info(f"Found model: {candidates[0]}")
                return str(candidates[0])

    # Try any model in the model directory (recursive)
    if model_dir.is_dir():
        for pattern in ("**/*.model3.json", "**/model.json"):
            candidates = list(model_dir.glob(pattern))
            if candidates:
                logger.info(f"Found model: {candidates[0]}")
                return str(candidates[0])

    return None


def main() -> None:
    """Frontend entry point — Qt application with Live2D pet."""
    global logger

    # ── Load config & setup logging ──
    config = load_config()
    logger = setup_logging(
        "frontend",
        log_dir=config.logging.log_dir,
        level=config.logging.level,
        fmt=config.logging.format,
        date_format=config.logging.date_format,
        max_file_size_mb=config.logging.max_file_size_mb,
        backup_count=config.logging.backup_count,
    )
    logger.info("=" * 50)
    logger.info("Frontend process starting (Phase 2/3: Qt UI + LLM Chat)...")
    logger.info(f"Config: ZMQ ports LLM={config.zeromq.llm_port}, "
                f"GSV={config.zeromq.gsv_port}, Monitor={config.zeromq.monitor_port}")

    # ── Qt Application ──
    # Ensure OpenGL surface has alpha channel so QOpenGLWidget can be
    # translucent — this allows chat overlays (ChatBubble, ChatInput)
    # to render on top of the Live2D widget instead of being occluded.
    _gl_fmt = QSurfaceFormat()
    _gl_fmt.setAlphaBufferSize(8)
    QSurfaceFormat.setDefaultFormat(_gl_fmt)

    app = QApplication(sys.argv)
    app.setApplicationName("Live2D Pet")
    app.setQuitOnLastWindowClosed(False)  # tray-managed, don't quit on close

    # ── Process Manager ──
    proc_manager = ProcessManager()
    proc_manager.start_all()

    # Wait for backends to bind their ports (probed via health PING,
    # not a fixed sleep — a REQ send succeeds even before the server binds)
    _wait_for_backends(config)

    # ── ZeroMQ setup ──
    ctx = get_context()

    # REQ socket to LLM backend
    llm_socket = create_socket(
        zmq.REQ,
        f"tcp://127.0.0.1:{config.zeromq.llm_port}",
        bind=False,
    )

    # REQ socket to GSV backend
    gsv_socket = create_socket(
        zmq.REQ,
        f"tcp://127.0.0.1:{config.zeromq.gsv_port}",
        bind=False,
    )

    # SUB socket for GSV audio streaming (PUB from gsv_backend)
    gsv_audio_socket = create_socket(
        zmq.SUB,
        f"tcp://127.0.0.1:{config.zeromq.gsv_pub_port}",
        bind=False,
    )

    # SUB socket from Monitor backend
    monitor_socket = create_socket(
        zmq.SUB,
        f"tcp://127.0.0.1:{config.zeromq.monitor_port}",
        bind=False,
    )

    # SUB socket for LLM streaming chunks (PUB from llm_backend)
    llm_stream_socket = create_socket(
        zmq.SUB,
        f"tcp://127.0.0.1:{config.zeromq.llm_pub_port}",
        bind=False,
    )

    # ── Health Checker ──
    health = HealthChecker(
        "frontend",
        interval_s=config.zeromq.heartbeat_interval_s,
        timeout_s=config.zeromq.heartbeat_timeout_s,
    )
    health.on_dead = lambda name: logger.warning(f"Backend '{name}' is DEAD!")
    health.on_alive = lambda name: logger.info(f"Backend '{name}' is ALIVE")
    # Health checks use dedicated health REP sockets so backends remain
    # responsive even when busy processing long requests (TTS / LLM).
    health.add_target("llm", f"tcp://127.0.0.1:{config.zeromq.llm_health_port}")
    health.add_target("gsv", f"tcp://127.0.0.1:{config.zeromq.gsv_health_port}")
    # Note: monitor has a health REP port (PING/SHUTDOWN) but its liveness
    # is still detected via absence of HWStats broadcasts — it is not added
    # as a HealthChecker target.
    health.start()

    # ── Create window ──
    window = PetWindow(
        width=config.frontend.window_width,
        height=config.frontend.window_height,
        always_on_top=config.frontend.always_on_top,
        click_sound_path=config.frontend.click_sound_path,
        click_sound_cooldown_s=config.frontend.click_sound_cooldown_s,
    )

    # Show window first to initialize the OpenGL context.
    # This must happen before load_model() — live2d-py needs
    # a fully initialized GL context (framebuffer objects, etc.).
    window.show()

    # Try to load a Live2D model
    model_path = _find_model(config)
    if model_path:
        logger.info(f"Loading Live2D model from: {model_path}")
        if not window.load_model(model_path):
            logger.warning("Model load failed, using fallback rendering")
    else:
        logger.info(
            "No Live2D model found. Using fallback placeholder.\n"
            f"  To use a real model, place a Live2D Cubism model in:\n"
            f"    {Path(config.frontend.model_dir).resolve() / config.frontend.model_name}/\n"
            f"  Free sample models are available from:\n"
            f"    https://www.live2d.com/en/download/sample-data/"
        )

    # Apply the saved free-resize scale on top of the model canvas
    if config.frontend.pet_scale != 1.0:
        window.apply_pet_scale(config.frontend.pet_scale)

    # ── Chat interaction: send ChatRequest with user text ──
    _pending_chat_request = False  # tracks REQ socket state (send → must recv)
    _pending_tts_request = False   # tracks GSV REQ socket state for TTS
    _chat_pending_since = 0.0      # monotonic deadline for the in-flight chat/proactive request
    _tts_pending_since = 0.0       # monotonic deadline for the in-flight TTS request
    _tts_audio_id = ""             # id of the current TTS stream (GSV echoes it in chunk headers)

    # ── Proactive ambient comment state (monitor-driven) ──
    _latest_hw: Optional[HWStats] = None
    _latest_screen: Optional[ScreenContext] = None
    _prev_app_name: Optional[str] = None
    # CPU sample ring — sized for a ~16s window regardless of the configured
    # poll interval (the hardcoded 8 assumed the default 2s poll)
    _cpu_samples: deque = deque(
        maxlen=max(8, int(16.0 / max(config.monitor.hw_poll_interval_s, 0.5)))
    )
    _active_reasons: set = set()           # edge-trigger bookkeeping
    _proactive_pending = False             # proactive ChatDone not yet received
    # roast-now collection: after the click the frontend samples the
    # foreground window for a few seconds before asking the LLM, so the
    # roast reflects what the user does AFTER clicking, not the pet window
    _roast_collecting = False
    _roast_timer: Optional[QTimer] = None
    _roast_samples: list = []
    # [DEV] dev_roast_vision: daemon worker running roast_vision.collect_*;
    # results are extended into _roast_vision_results by the worker and read
    # once at finalize (GIL makes the single extend atomic for our reader)
    _roast_vision_thread: Optional[threading.Thread] = None
    _roast_vision_results: list = []
    _roast_vision_waiting = False
    _roast_vision_deadline = 0.0

    # ── Random sleep episode state ──
    # The sleep roll is consumed once per idle session (a failed roll
    # doesn't re-roll every tick — that would drive the effective
    # probability toward 1); any interaction re-arms it via the idle clock.
    _sleep_roll_consumed = False
    _wake_pending = False                  # wake ChatDone not yet received
    _sleep_until = 0.0                     # monotonic deadline for natural wake
    _sleep_timer: Optional[QTimer] = None  # single-shot natural-wake timer
    # Monotonic time before which ambient proactive chatter is suppressed
    # after a wake — see config.monitor.proactive_wake_grace_s.
    _wake_grace_until = 0.0

    # Stable conversation session id: ALL user chat requests reuse it so the
    # LLM backend's HistoryManager can accumulate a real sliding window
    # (max_history_messages / summarization). Previously every request got a
    # fresh random id → each message was its own one-turn session and the
    # whole history/summarization machinery never engaged. Proactive / wake
    # requests intentionally do NOT use this id — they route to the backend's
    # fixed "proactive" session.
    _chat_session_id = uuid.uuid4().hex[:8]

    def _pet_busy() -> bool:
        """True while the pet can't start a new interaction: a chat/proactive
        request is in flight (REQ send→recv alternation), TTS is pending, or
        a roast-now collection window is running.
        """
        return (
            _pending_chat_request
            or _pending_tts_request
            or _proactive_pending
            or _roast_collecting
        )

    def _recreate_llm_socket() -> None:
        """Replace the LLM REQ socket after a timeout/error.

        A REQ socket stuck waiting for a reply can't be reused (strict
        send→recv alternation), so recovering from a dead backend requires
        a fresh socket.
        """
        nonlocal llm_socket
        try:
            llm_socket.setsockopt(zmq.LINGER, 0)
            llm_socket.close()
        except Exception:
            pass
        llm_socket = create_socket(
            zmq.REQ,
            f"tcp://127.0.0.1:{config.zeromq.llm_port}",
            bind=False,
        )
        logger.warning("LLM REQ socket recreated")

    def _recreate_gsv_socket() -> None:
        """Replace the GSV REQ socket — see _recreate_llm_socket."""
        nonlocal gsv_socket
        try:
            gsv_socket.setsockopt(zmq.LINGER, 0)
            gsv_socket.close()
        except Exception:
            pass
        gsv_socket = create_socket(
            zmq.REQ,
            f"tcp://127.0.0.1:{config.zeromq.gsv_port}",
            bind=False,
        )
        logger.warning("GSV REQ socket recreated")

    def send_chat_request(text: str):
        """Send a ChatRequest with user text to the LLM backend.

        Called when the user submits a message via the chat input bar.
        """
        nonlocal _pending_chat_request, _chat_done_received, _chat_pending_since
        if _pending_chat_request:
            logger.debug("Chat already pending, skipping")
            return

        if not text or not text.strip():
            logger.debug("Empty text, skipping ChatRequest")
            return

        text = text.strip()
        _chat_done_received = False  # reset guard for new streaming session

        # Reset audio player from any previous session so old playback
        # finished signals don't affect the new bubble.
        audio_player.reset()

        try:
            # Stable session id (see _chat_session_id) — the backend keeps a
            # sliding-window history per session id
            msg = ChatRequest(
                id=_chat_session_id,
                text=text,
                history=[],
            )
            send_json(llm_socket, msg, flags=zmq.NOBLOCK)
            _pending_chat_request = True
            _chat_pending_since = time.monotonic()
            window.set_input_enabled(False)  # disable input while waiting
            window.chat_bubble.clear()       # clear previous bubble content
            logger.info(f"ChatRequest sent: '{text[:60]}'")
        except Exception as e:
            logger.error(f"Failed to send ChatRequest: {e}")
            window.set_input_enabled(True)

    def poll_chat_response():
        """Poll for ChatDone response from LLM backend (non-blocking).

        Called by a Qt timer every 100ms when a chat request is pending.
        ZMQ REQ sockets enforce send→recv→send→recv alternation, so we
        must recv before sending another request.

        The streaming chunks arrive independently via the SUB socket;
        this poll only handles the final ChatDone completion signal.
        """
        nonlocal _pending_chat_request, _chat_done_received, _proactive_pending
        nonlocal _chat_pending_since, _wake_pending, llm_socket
        if not _pending_chat_request:
            return

        # Dead-backend recovery: no reply within the window → reset pending
        # state and recreate the REQ socket so chat isn't stuck forever.
        if time.monotonic() - _chat_pending_since > CHAT_REPLY_TIMEOUT_S:
            logger.error("Chat reply timed out — recreating LLM socket")
            _pending_chat_request = False
            _proactive_pending = False
            _wake_pending = False
            _chat_pending_since = 0.0
            window.set_input_enabled(True)
            window.chat_bubble.clear()  # drop any "observing" hint
            _recreate_llm_socket()
            return

        try:
            msg = recv_json(llm_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.CHAT_DONE:
                chat_done: ChatDone = msg  # type: ignore
                if _wake_pending:
                    # Startled-wake response: bubble + TTS, but NO emotion
                    # motion — the scripted wake motion (surprised01) is
                    # already playing and shouldn't be overridden.
                    _wake_pending = False
                    if not chat_done.full_text.strip():
                        logger.info("Wake reply was empty — skipping bubble/TTS")
                        window.set_input_enabled(True)
                        window.chat_bubble.clear()
                        _pending_chat_request = False
                        _chat_pending_since = 0.0
                        return
                    window.update_chat_bubble(
                        chat_done.full_text, final=True, emotion=chat_done.emotion
                    )
                    _chat_done_received = True
                    window.set_input_enabled(True)
                    _pending_chat_request = False
                    _chat_pending_since = 0.0
                    start_tts(chat_done.full_text, chat_done.emotion)
                    return
                if _proactive_pending:
                    # Proactive ambient comment — an empty reply means the
                    # pet chose silence: skip bubble / motion / TTS entirely.
                    _proactive_pending = False
                    if not chat_done.full_text.strip():
                        logger.info("Proactive reply was silent — skipping bubble/TTS")
                        window.set_input_enabled(True)
                        window.chat_bubble.clear()  # drop any "observing" hint
                        _pending_chat_request = False
                        _chat_pending_since = 0.0
                        return
                logger.info(
                    f"ChatDone received: emotion={chat_done.emotion}, "
                    f"text='{chat_done.full_text[:80]}...'"
                )
                # Final update to bubble with parsed text + emotion
                window.update_chat_bubble(
                    chat_done.full_text, final=True, emotion=chat_done.emotion
                )
                # Play Live2D motion matching the emotion label
                window.live2d_widget.play_emotion_motion(chat_done.emotion)
                # Block any late-arriving streaming chunks from appending
                # duplicate text after the final reply is already shown
                _chat_done_received = True
                # Re-enable input
                window.set_input_enabled(True)
                _pending_chat_request = False
                _chat_pending_since = 0.0
                # Send to GSV backend for TTS
                start_tts(chat_done.full_text, chat_done.emotion)
            else:
                logger.warning(f"Unexpected response type: {msg.type}")
                _pending_chat_request = False
                _wake_pending = False
                _chat_pending_since = 0.0
                window.set_input_enabled(True)
        except zmq.Again:
            pass  # No response yet, try again next tick
        except Exception as e:
            logger.error(f"Chat response error: {e}")
            _pending_chat_request = False
            _proactive_pending = False
            _wake_pending = False
            _chat_pending_since = 0.0
            window.set_input_enabled(True)
            _recreate_llm_socket()

    # Wire chat input message → LLM request
    window.message_submitted.connect(send_chat_request)

    # Poll for chat responses every 100ms when a request is pending
    chat_poll_timer = QTimer()
    chat_poll_timer.timeout.connect(poll_chat_response)
    chat_poll_timer.start(100)

    def start_tts(text: str, emotion: str) -> None:
        """Send a TTSRequest to the GSV backend for voice synthesis.

        Called after ChatDone is received. Audio chunks arrive via the
        gsv_audio_socket (SUB), and the final AudioEnd arrives via gsv_socket (REQ).
        """
        nonlocal _pending_tts_request, _tts_pending_since, _tts_audio_id
        if _pending_tts_request:
            logger.debug("TTS already pending, skipping")
            return
        # Reset the player between TTS sessions. send_chat_request does this
        # for user chats, but proactive/wake/roast streams bypass it — after
        # the first stream completes, the stale _stream_ended flag makes
        # AudioPlayer.enqueue() drop the first chunk of every subsequent
        # stream (silent playback, "total: 0.00s" in the logs).
        audio_player.reset()
        try:
            msg = TTSRequest(text=text, emotion=emotion)
            # GSV echoes this id in every AudioChunkHeader — used to drop
            # stale chunks from earlier streams (see _drain_audio_chunks)
            _tts_audio_id = msg.id
            send_json(gsv_socket, msg, flags=zmq.NOBLOCK)
            _pending_tts_request = True
            _tts_pending_since = time.monotonic()
            logger.info(
                f"TTSRequest sent: emotion={emotion}, "
                f"text='{text[:60]}{'...' if len(text) > 60 else ''}'"
            )
        except Exception as e:
            logger.error(f"Failed to send TTSRequest: {e}")

    # ── Streaming chunk polling (PUB/SUB) ──
    # Tracks whether we've received the final ChatDone — after that,
    # any late-arriving streaming chunks should be ignored to avoid
    # appending duplicate text on top of the already-finalized reply.
    _chat_done_received = False

    def poll_llm_stream():
        """Poll for streaming ChatChunks from LLM backend via SUB socket.

        Runs at 50ms for low-latency text display. Each chunk appends
        text to the chat bubble in real-time as the LLM generates it.
        Chunks arriving after ChatDone are ignored to prevent duplication.
        """
        nonlocal _chat_done_received
        try:
            msg = recv_json(llm_stream_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.CHAT_CHUNK and not _chat_done_received:
                chunk: ChatChunk = msg  # type: ignore
                window.update_chat_bubble(chunk.text, final=False)
                logger.debug(f"ChatChunk seq={chunk.seq}: '{chunk.text[:30]}'")
        except zmq.Again:
            pass  # No chunk available yet
        except Exception as e:
            logger.debug(f"Stream poll error: {e}")

    stream_poll_timer = QTimer()
    stream_poll_timer.timeout.connect(poll_llm_stream)
    stream_poll_timer.start(50)  # 50ms = low latency for streaming display

    # ── GSV audio polling (PUB/SUB + REQ) ──
    audio_player = AudioPlayer()

    def on_audio_finished():
        """Hide the chat bubble shortly after audio playback completes.

        This overrides the default auto-hide timer so the bubble stays
        visible until the TTS audio has fully played, plus a natural
        reading delay (~1.5s) for human reading comfort.
        """
        window.chat_bubble.dismiss_after_ms(
            window.chat_bubble.POST_AUDIO_HIDE_DELAY_MS
        )

    audio_player.finished.connect(on_audio_finished)

    def _drain_audio_chunks() -> None:
        """Enqueue every pending audio chunk from the GSV PUB socket.

        Drains until EAGAIN (vs one chunk per tick) so a burst of chunks is
        never left behind once AudioEnd stops the polling — otherwise the
        tail of the utterance gets truncated.

        Chunks whose id doesn't match the current TTSRequest are stale
        leftovers from an earlier stream (e.g. a chunk published just before
        AudioEnd but drained only after audio_player.reset()); replaying
        them would spawn a new QAudioSink and re-open the chat bubble.
        """
        try:
            while True:
                header, data_frames = recv_multipart(gsv_audio_socket, flags=zmq.NOBLOCK)
                if header.type == MessageType.AUDIO_CHUNK:
                    chunk_header: AudioChunkHeader = header  # type: ignore
                    if chunk_header.id != _tts_audio_id:
                        logger.debug(
                            f"Dropping stale audio chunk: id={chunk_header.id} "
                            f"(current stream={_tts_audio_id})"
                        )
                        continue
                    audio_bytes = data_frames[0] if data_frames else b""
                    logger.info(
                        f"Audio chunk: id={chunk_header.id}, seq={chunk_header.seq}, "
                        f"{len(audio_bytes)} bytes, duration={chunk_header.duration_ms}ms"
                    )
                    # Play the received audio chunk
                    try:
                        audio_player.enqueue(audio_bytes)
                    except Exception as e:
                        logger.error(f"Failed to play audio chunk: {e}")
                else:
                    logger.debug(f"GSV audio stream: unexpected header {header.type}")
        except zmq.Again:
            pass  # queue drained
        except Exception as e:
            logger.debug(f"GSV audio stream poll error: {e}")

    def poll_gsv_audio():
        """Poll for streaming audio chunks and final AudioEnd from GSV backend.

        Audio chunks arrive via gsv_audio_socket (SUB), AudioEnd arrives via
        gsv_socket (REQ). Both are polled non-blocking every 100ms.
        """
        nonlocal _pending_tts_request, _tts_pending_since, gsv_socket
        if not _pending_tts_request:
            return

        # Dead-backend recovery: no AudioEnd within the window → reset state
        # and recreate the GSV REQ socket so future TTS works.
        if time.monotonic() - _tts_pending_since > TTS_REPLY_TIMEOUT_S:
            logger.error("TTS reply timed out — recreating GSV socket")
            _pending_tts_request = False
            _tts_pending_since = 0.0
            audio_player.reset()
            _recreate_gsv_socket()
            return

        # 1. Drain ALL queued PUB chunks (not just one per tick)
        _drain_audio_chunks()

        # 2. Poll REQ socket for final AudioEnd
        try:
            msg = recv_json(gsv_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.AUDIO_END:
                audio_end: AudioEnd = msg  # type: ignore
                logger.info(
                    f"Audio complete: {audio_end.total_chunks} chunks, "
                    f"{audio_end.total_duration_ms}ms total, "
                    f"format={audio_end.format}, sample_rate={audio_end.sample_rate}"
                )
                # Build combined WAV and start playback
                audio_player.play()
                _pending_tts_request = False
                _tts_pending_since = 0.0
                # Chunks can still be in flight on the PUB channel when
                # AudioEnd arrives — drain once more so nothing is lost.
                _drain_audio_chunks()
            elif msg.type == MessageType.ERROR:
                logger.warning(f"TTS error: {msg.payload}")
                _pending_tts_request = False
                _tts_pending_since = 0.0
                audio_player.reset()
            else:
                logger.warning(f"Unexpected GSV response type: {msg.type}")
                _pending_tts_request = False
                _tts_pending_since = 0.0
        except zmq.Again:
            pass
        except Exception as e:
            logger.error(f"GSV response error: {e}")
            _pending_tts_request = False
            _tts_pending_since = 0.0
            audio_player.reset()
            _recreate_gsv_socket()

    gsv_audio_timer = QTimer()
    gsv_audio_timer.timeout.connect(poll_gsv_audio)
    gsv_audio_timer.start(100)

    # ── System Tray ──
    tray = PetTray(window, app)

    # ── Settings dialog ──
    def show_settings():
        """Open the settings dialog with current config values."""
        # Snapshot backend sections BEFORE the dialog mutates `config` —
        # after save, any section that actually changed is hot-applied by
        # restarting only the affected backend (it re-reads config.yaml
        # on spawn), instead of bouncing the whole app.
        nonlocal _pending_chat_request, _proactive_pending, _wake_pending
        nonlocal _chat_pending_since, _pending_tts_request, _tts_pending_since
        nonlocal _latest_hw, _latest_screen, _prev_app_name
        old_llm = config.llm.model_copy(deep=True)
        old_gsv = config.gsv.model_copy(deep=True)
        old_monitor = config.monitor.model_copy(deep=True)
        dialog = SettingsDialog(
            # Live2D
            model_dir=config.frontend.model_dir,
            model_name=config.frontend.model_name,
            always_on_top=config.frontend.always_on_top,
            # LLM
            llm_engine=config.llm.engine,
            llm_model=config.llm.model,
            llm_base_url=config.llm.base_url,
            llm_api_key=config.llm.api_key,
            llm_character_name=config.llm.character_name,
            llm_personality=config.llm.personality,
            llm_character_description=config.llm.character_description,
            llm_user_identity=config.llm.user_identity,
            llm_max_tokens=config.llm.max_tokens,
            llm_temperature=config.llm.temperature,
            llm_max_history_messages=config.llm.max_history_messages,
            llm_summarization=config.llm.summarization_enabled,
            # TTS / GSV
            tts_engine=config.gsv.engine,
            tts_gptsovits_api_url=config.gsv.gptsovits_api_url,
            tts_gptsovits_gpt_model_path=config.gsv.gptsovits_gpt_model_path,
            tts_gptsovits_sovits_model_path=config.gsv.gptsovits_sovits_model_path,
            tts_cosyvoice_api_url=config.gsv.cosyvoice_api_url,
            tts_ref_audio_dir=config.gsv.ref_audio_dir,
            tts_default_ref_audio=config.gsv.default_ref_audio,
            tts_default_prompt_text=config.gsv.default_prompt_text,
            tts_default_prompt_lang=config.gsv.default_prompt_lang,
            tts_text_lang=config.gsv.text_lang,
            tts_top_k=config.gsv.top_k,
            tts_top_p=config.gsv.top_p,
            tts_temperature=config.gsv.temperature,
            tts_speed_factor=config.gsv.speed_factor,
            tts_text_split_method=config.gsv.text_split_method,
            tts_seed=config.gsv.seed,
            tts_sample_rate=config.gsv.sample_rate,
            tts_streaming=config.gsv.streaming,
            tts_streaming_mode=config.gsv.streaming_mode,
            tts_debug_audio_export=config.gsv.debug_audio_export,
            # Monitor / Vision
            monitor_vision_api=config.monitor.vision_api,
            monitor_vision_model=config.monitor.vision_model,
            monitor_vision_api_key=config.monitor.vision_api_key,
            monitor_vision_api_base_url=config.monitor.vision_api_base_url,
            monitor_screenshot_interval_s=config.monitor.screenshot_interval_s,
            monitor_screenshot_quality=config.monitor.screenshot_quality,
            monitor_screenshot_max_width=config.monitor.screenshot_max_width,
            monitor_hw_poll_interval_s=config.monitor.hw_poll_interval_s,
            monitor_screenshot_enabled=config.monitor.screenshot_enabled,
            monitor_context_suggestion_enabled=config.monitor.context_suggestion_enabled,
            monitor_proactive_enabled=config.monitor.proactive_enabled,
            monitor_proactive_interval_s=config.monitor.proactive_interval_s,
            monitor_proactive_button=config.monitor.dev_proactive_button,
            parent=window,
        )
        # Opening/closing the settings dialog counts as user interaction —
        # otherwise the idle clock keeps running while the user edits settings.
        window.note_interaction()
        if dialog.exec() == SettingsDialog.Accepted:
            logger.info("Settings saved — applying changes...")

            # ── Apply Live2D settings ──
            window.set_always_on_top(dialog.always_on_top())
            config.frontend.always_on_top = dialog.always_on_top()

            new_dir = dialog.model_dir()
            new_name = dialog.model_name()
            if new_dir and new_name:
                resolved = Path(new_dir) / new_name
                # Support both Cubism 3+ (*.model3.json) and Cubism 2.x
                # (model.json) — mirroring _find_model's patterns, otherwise
                # switching to a v2 model could never reload
                candidates = list(resolved.glob("*.model3.json")) or list(resolved.glob("model.json"))
                if candidates:
                    window.load_model(str(candidates[0]))
                    # Keep the saved free-resize scale on the new canvas
                    if config.frontend.pet_scale != 1.0:
                        window.apply_pet_scale(config.frontend.pet_scale)
                else:
                    logger.warning(
                        f"No model descriptor (*.model3.json / model.json) found in {resolved}"
                    )
            # Don't write empty strings when the user cleared the fields —
            # empty model_dir/model_name would break the next _find_model
            if new_dir:
                config.frontend.model_dir = new_dir
            if new_name:
                config.frontend.model_name = new_name

            # ── Apply LLM settings (in-memory, not persisted to file yet) ──
            config.llm.engine = dialog.llm_engine()
            config.llm.model = dialog.llm_model()
            config.llm.base_url = dialog.llm_base_url()
            config.llm.api_key = dialog.llm_api_key()
            config.llm.character_name = dialog.llm_character_name()
            config.llm.personality = dialog.llm_personality()
            config.llm.character_description = dialog.llm_character_description()
            config.llm.user_identity = dialog.llm_user_identity()
            config.llm.max_tokens = dialog.llm_max_tokens()
            config.llm.temperature = dialog.llm_temperature()
            config.llm.max_history_messages = dialog.llm_max_history_messages()
            config.llm.summarization_enabled = dialog.llm_summarization()

            # ── Apply TTS / GSV settings ──
            config.gsv.engine = dialog.tts_engine()
            config.gsv.gptsovits_api_url = dialog.tts_gptsovits_api_url()
            config.gsv.gptsovits_gpt_model_path = dialog.tts_gptsovits_gpt_model_path()
            config.gsv.gptsovits_sovits_model_path = dialog.tts_gptsovits_sovits_model_path()
            config.gsv.cosyvoice_api_url = dialog.tts_cosyvoice_api_url()
            config.gsv.ref_audio_dir = dialog.tts_ref_audio_dir()
            config.gsv.default_ref_audio = dialog.tts_default_ref_audio()
            config.gsv.default_prompt_text = dialog.tts_default_prompt_text()
            config.gsv.default_prompt_lang = dialog.tts_default_prompt_lang()
            config.gsv.text_lang = dialog.tts_text_lang()
            config.gsv.top_k = dialog.tts_top_k()
            config.gsv.top_p = dialog.tts_top_p()
            config.gsv.temperature = dialog.tts_temperature()
            config.gsv.speed_factor = dialog.tts_speed_factor()
            config.gsv.text_split_method = dialog.tts_text_split_method()
            config.gsv.seed = dialog.tts_seed()
            config.gsv.sample_rate = dialog.tts_sample_rate()
            config.gsv.streaming = dialog.tts_streaming()
            config.gsv.streaming_mode = dialog.tts_streaming_mode()
            config.gsv.debug_audio_export = dialog.tts_debug_audio_export()

            # ── Apply Monitor / Vision settings (in-memory) ──
            # These are backend-owned settings: they are hot-applied below
            # by restarting only the backend whose section changed (it
            # re-reads config.yaml at startup) — no full app restart.
            config.monitor.vision_api = dialog.vision_api()
            config.monitor.vision_model = dialog.vision_model()
            config.monitor.vision_api_key = dialog.vision_api_key()
            config.monitor.vision_api_base_url = dialog.vision_api_base_url()
            config.monitor.screenshot_interval_s = dialog.screenshot_interval_s()
            config.monitor.screenshot_quality = dialog.screenshot_quality()
            config.monitor.screenshot_max_width = dialog.screenshot_max_width()
            config.monitor.hw_poll_interval_s = dialog.hw_poll_interval_s()
            config.monitor.screenshot_enabled = dialog.screenshot_enabled()
            config.monitor.context_suggestion_enabled = dialog.context_suggestion_enabled()
            config.monitor.proactive_enabled = dialog.proactive_enabled()
            config.monitor.proactive_interval_s = dialog.proactive_interval_s()
            config.monitor.dev_proactive_button = dialog.proactive_button_enabled()
            # Apply immediately — show/hide the roast-now button without restart
            window.set_proactive_visible(config.monitor.dev_proactive_button)

            logger.info(
                f"LLM config updated: engine={config.llm.engine}, "
                f"model={config.llm.model}, personality={config.llm.personality}, "
                f"temperature={config.llm.temperature}, max_tokens={config.llm.max_tokens}"
            )
            logger.info(
                f"TTS config updated: engine={config.gsv.engine}, "
                f"gpt_model={config.gsv.gptsovits_gpt_model_path}, "
                f"sovits_model={config.gsv.gptsovits_sovits_model_path}, "
                f"text_lang={config.gsv.text_lang}, "
                f"top_k={config.gsv.top_k}, top_p={config.gsv.top_p}, "
                f"temperature={config.gsv.temperature}, "
                f"speed_factor={config.gsv.speed_factor}, "
                f"split_method={config.gsv.text_split_method}, seed={config.gsv.seed}, "
                f"sample_rate={config.gsv.sample_rate}, streaming={config.gsv.streaming}, "
                f"streaming_mode={config.gsv.streaming_mode}"
            )
            logger.info(
                f"Monitor config updated: vision_api={config.monitor.vision_api}, "
                f"screenshot_interval={config.monitor.screenshot_interval_s}, "
                f"screenshot_enabled={config.monitor.screenshot_enabled}, "
                f"proactive_enabled={config.monitor.proactive_enabled}, "
                f"proactive_interval={config.monitor.proactive_interval_s}"
            )

            # Persist all changes to config.yaml so they survive restarts
            save_config(config)
            logger.info("Config written to config.yaml")

            # ── Hot-apply backend settings ──
            # Each backend holds its own copy of config loaded at startup,
            # so a saved change only takes effect once that backend
            # restarts. Restart ONLY the backend whose section changed —
            # it re-reads config.yaml on spawn. Frontend-owned settings
            # above were already applied in-memory.
            external_backends = os.environ.get("LIVE2DPET_EXTERNAL_BACKENDS") == "1"
            changed = {
                "llm": config.llm != old_llm,
                "gsv": config.gsv != old_gsv,
                "monitor": config.monitor != old_monitor,
            }
            for name, dirty in changed.items():
                if not dirty:
                    continue
                if external_backends:
                    logger.warning(
                        f"{name} settings changed — restart the {name} backend "
                        "manually to apply them (external mode)"
                    )
                    continue
                logger.info(f"{name} settings changed — hot-restarting backend")
                if name == "llm":
                    # The backend about to die may hold an in-flight request —
                    # drop the pending state and recreate the REQ socket so
                    # the strict send→recv alternation starts clean. Chat
                    # history lives in the LLM process, so it resets too
                    # (expected — the engine/model itself changed).
                    _pending_chat_request = False
                    _proactive_pending = False
                    _wake_pending = False
                    _chat_pending_since = 0.0
                    window.set_input_enabled(True)
                    window.chat_bubble.clear()
                    _recreate_llm_socket()
                    proc_manager.restart("llm_backend")
                elif name == "gsv":
                    _pending_tts_request = False
                    _tts_pending_since = 0.0
                    audio_player.reset()
                    _recreate_gsv_socket()
                    proc_manager.restart("gsv_backend")
                else:
                    # Cached monitor data describes the pre-restart backend —
                    # clear it so nothing edge-triggers on stale readings.
                    _latest_hw = None
                    _latest_screen = None
                    _cpu_samples.clear()
                    _active_reasons.clear()
                    _prev_app_name = None
                    proc_manager.restart("monitor_backend")
                # Block until the reborn backend answers PONG on its health
                # port (bounded — never hangs the UI forever).
                _wait_for_backends(config, names=[name])

        # ── Free-resize mode: user clicked "自由调整形象大小" ──
        # Settings were already applied/saved above; now the pet goes into
        # adjustment mode (wheel / corner handle, "确定" to confirm).
        if dialog.resize_mode_requested():
            window.enter_resize_mode()

    # Wire settings to both tray and pet context menu
    tray.set_settings_callback(show_settings)
    window.settings_requested.connect(show_settings)

    tray.show()

    # ── Monitor data polling (via Qt timer) ──
    def poll_monitor():
        """Poll for monitor backend broadcasts and cache the latest data.

        HWStats and ScreenContext are cached for the proactive trigger;
        liveness is implied by HWStats arriving at all.
        """
        nonlocal _latest_hw, _latest_screen
        try:
            msg = recv_json(monitor_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.HW_STATS:
                _latest_hw = msg  # type: ignore
                _cpu_samples.append(msg.cpu_percent)
                logger.debug(
                    f"HWStats: cpu={msg.cpu_percent:.0f}%, "
                    f"ram={msg.ram_percent:.0f}%, disk={msg.disk_percent:.0f}%"
                )
            elif msg.type == MessageType.SCREEN_CONTEXT:
                _latest_screen = msg  # type: ignore
                logger.info(
                    f"ScreenContext: app={msg.app_name!r}, "
                    f"summary='{(msg.summary or '')[:30]}', "
                    f"suggestion={msg.suggestion!r}"
                )
            else:
                logger.debug(f"Monitor: {msg.type}")
        except zmq.Again:
            pass  # No data available
        except Exception as e:
            logger.debug(f"Monitor poll error: {e}")

    monitor_timer = QTimer()
    monitor_timer.timeout.connect(poll_monitor)
    monitor_timer.start(1000)  # poll every second

    # ── Proactive ambient comments (pet speaks unprompted) ──
    def _build_proactive_context(hw, screen, app_name=None) -> str:
        """Assemble the observation context string for the LLM.

        app_name is passed explicitly so the roast-now path can supply its
        freshly sampled foreground window (which may differ from the
        cached screen's app_name, or there may be no fresh screen at all).
        """
        parts = []
        if hw:
            parts.append(
                f"CPU {hw.cpu_percent:.0f}%，内存 {hw.ram_percent:.0f}%，磁盘 {hw.disk_percent:.0f}%"
            )
            if hw.battery_percent is not None:
                parts.append(
                    f"电量 {hw.battery_percent:.0f}%"
                    f"{'（充电中）' if hw.battery_plugged else ''}"
                )
        if screen and screen.summary:
            parts.append(f"屏幕：{screen.summary}")
        if app_name:
            parts.append(f"前台应用：{app_name}")
        if screen and screen.suggestion:
            parts.append(f"建议：{screen.suggestion}")
        return "；".join(parts)

    def check_proactive():
        """Periodically evaluate whether the pet should speak unprompted.

        Edge-triggered on _active_reasons so a persistent condition (low
        battery, sustained high CPU) is commented on once, not every tick.
        Gates on pet-busy state so the REQ send→recv alternation is never
        violated.
        """
        # _pending_chat_request / _active_reasons are ASSIGNED below (send
        # path + edge-tracking) — without the nonlocal declarations the
        # reads above raise UnboundLocalError on every tick, silently
        # killing the proactive timer path (the roast-now button worked
        # only because its own closure declares these).
        nonlocal _pending_chat_request, _proactive_pending, _prev_app_name, _chat_pending_since, _active_reasons, _wake_grace_until, _chat_done_received
        if not config.monitor.proactive_enabled:
            return
        if _pet_busy():
            return  # pet busy (chat/TTS in flight, or roast-now collecting)
        if audio_player.is_playing:
            return  # pet is mid-sentence — don't start a new topic over it
        if window.live2d_widget.is_sleeping:
            return  # pet is asleep — no ambient chatter
        if time.monotonic() < _wake_grace_until:
            # Just woke — hold the edges that piled up during sleep until
            # the pet has been visibly awake a beat, or a stale app_switch
            # fires on the first tick and reads as "the sleeping pet roasted".
            # _prev_app_name/_active_reasons are NOT updated here, so the
            # pending edge survives the grace and fires once it expires.
            return
        if _latest_hw is None and _latest_screen is None:
            return  # no monitor data yet

        reasons: list[str] = []
        hw = _latest_hw
        if (
            hw
            and hw.battery_percent is not None
            and not hw.battery_plugged
            and hw.battery_percent < config.monitor.proactive_battery_low_threshold
        ):
            # Stable key — the percentage must NOT be part of the reason:
            # it changes as the battery drains, which would re-trigger the
            # edge detector on every 1% drop.
            reasons.append("battery_low")
        if (
            hw
            and len(_cpu_samples) >= 3
            # deque has no slicing — convert before the [-3:] window
            and sum(list(_cpu_samples)[-3:]) / 3 > config.monitor.proactive_cpu_high_threshold
        ):
            reasons.append("cpu_high")  # sustained (3 samples × 2s avg)
        if _latest_screen and _latest_screen.app_name and _latest_screen.app_name != _prev_app_name:
            reasons.append("app_switch")  # foreground app switched
        if _latest_screen and _latest_screen.suggestion:
            reasons.append("suggestion")

        new = set(reasons) - _active_reasons
        if "app_switch" in reasons:
            # A foreground-app name change is its own fresh edge (the
            # _prev_app_name comparison above) — never dedup it against an
            # older app_switch that was already consumed, or a NEW app
            # switch could never fire again.
            new.add("app_switch")
        _active_reasons = set(reasons)
        _prev_app_name = _latest_screen.app_name if _latest_screen else None
        if not reasons or not new:
            return  # nothing new worth saying

        context = _build_proactive_context(
            _latest_hw, _latest_screen, _latest_screen.app_name if _latest_screen else None
        )
        try:
            # This request will stream chunks — re-arm the guard that was
            # consumed by the previous (user-chat) stream, or these chunks
            # would be silently dropped by poll_llm_stream
            _chat_done_received = False
            msg = ChatRequest(text="", history=[], context=context, proactive=True)
            send_json(llm_socket, msg, flags=zmq.NOBLOCK)
            _pending_chat_request = True
            _chat_pending_since = time.monotonic()
            _proactive_pending = True
            logger.info(f"Proactive ChatRequest sent: reasons={sorted(new)}")
        except Exception as e:
            logger.error(f"Failed to send proactive ChatRequest: {e}")

    def request_proactive_now():
        """Manual "roast now" button → sample the foreground window, then send.

        Unlike check_proactive, the context is NOT built from cached monitor
        data: the user just clicked on the pet, so the cached foreground
        window (and screen summary) most likely describes the pet's own
        window — the LLM would roast "主人在看自己". Instead, sample the
        foreground window once per second for a random window
        (roast_collect_min_s..roast_collect_max_s, default 5–10 s) so a
        mid-window app switch (e.g. back to the editor) is captured, then
        send with the fresh observation. roast_now=True forbids silence —
        a user click must always get a spoken line.
        """
        nonlocal _pending_chat_request, _proactive_pending, _chat_pending_since
        nonlocal _roast_collecting, _roast_timer, _roast_samples
        nonlocal _roast_vision_thread, _roast_vision_results
        nonlocal _roast_vision_waiting, _roast_vision_deadline
        if _pet_busy():
            logger.debug("Pet busy, skipping manual proactive request")
            return
        if window.live2d_widget.is_sleeping:
            # Defensive: the roast button lives inside the chat input, which
            # _enter_sleep hides, so this should be unreachable — but the
            # invariant is safer stated here than assumed by UI plumbing.
            logger.debug("Pet is asleep, skipping manual proactive request")
            return
        if _latest_hw is None and _latest_screen is None:
            logger.debug("No monitor data yet, skipping manual proactive request")
            return

        # Grey out input immediately so re-clicks can't stack collections;
        # the bubble hints that the pet is observing before it speaks.
        window.set_input_enabled(False)
        window.chat_bubble.clear()
        window.chat_bubble.show_text(f"（让我先看看{config.llm.user_identity}接下来要做什么…）")
        _roast_collecting = True
        _roast_samples = []
        start_screen = _latest_screen
        window_s = random.uniform(
            config.monitor.roast_collect_min_s,
            config.monitor.roast_collect_max_s,
        )
        start_time = time.monotonic()

        # [DEV] dev_roast_vision: also take & vision-analyze screenshots
        # during the window, in a daemon worker (reuses monitor_backend
        # modules — no protocol/socket changes). Snapshot the config so a
        # concurrent settings-dialog save can't mutate fields mid-collection.
        _roast_vision_results = []
        _roast_vision_waiting = False
        _roast_vision_deadline = 0.0
        if config.monitor.dev_roast_vision and config.monitor.vision_api_key:
            monitor_cfg = config.monitor.model_copy()

            def _run_roast_vision():
                try:
                    _roast_vision_results.extend(
                        collect_roast_vision_shots(
                            monitor_cfg,
                            window_s,
                            deadline=start_time + window_s + ROAST_VISION_MAX_WAIT_S,
                        )
                    )
                except Exception as e:
                    logger.error(f"Roast vision worker failed: {e}")

            _roast_vision_thread = threading.Thread(
                target=_run_roast_vision, daemon=True, name="roast-vision"
            )
            _roast_vision_thread.start()
            logger.info("[DEV] dev_roast_vision: 3-shot vision collection started")

        def _collect_tick():
            """Sample the foreground window until the collection window ends.

            Two-phase expiry when dev_roast_vision is active: once the window
            elapses, keep ticking (no sampling) until the vision worker
            finishes or ROAST_VISION_MAX_WAIT_S passes, then finalize with
            whatever completed — the Qt main thread is never blocked.
            """
            nonlocal _pending_chat_request, _proactive_pending, _chat_pending_since
            nonlocal _roast_collecting
            nonlocal _roast_vision_waiting, _roast_vision_deadline
            nonlocal _chat_done_received

            if _roast_vision_waiting:
                if (
                    _roast_vision_thread is not None
                    and _roast_vision_thread.is_alive()
                    and time.monotonic() < _roast_vision_deadline
                ):
                    return  # keep waiting; worker results arrive on their own
                if _roast_vision_thread is not None and _roast_vision_thread.is_alive():
                    logger.warning(
                        "Roast vision deadline hit — sending with "
                        f"{len(_roast_vision_results)} completed shot(s)"
                    )
                _roast_vision_waiting = False

            _roast_samples.append(get_foreground_window_title())
            if time.monotonic() - start_time < window_s:
                return

            if (
                _roast_vision_thread is not None
                and _roast_vision_thread.is_alive()
                and config.monitor.dev_roast_vision
            ):
                # Window expired but vision still running — bounded wait.
                _roast_vision_waiting = True
                _roast_vision_deadline = time.monotonic() + ROAST_VISION_MAX_WAIT_S
                return

            _roast_timer.stop()
            # Only data that arrived DURING the window counts — the cached
            # screen describes the pre-click desktop (i.e. the pet window).
            fresh_screen = _latest_screen if _latest_screen is not start_screen else None
            app_name = most_frequent_title(_roast_samples, exclude=window.windowTitle())
            if app_name is None and fresh_screen is not None:
                app_name = fresh_screen.app_name
            context = _build_proactive_context(_latest_hw, fresh_screen, app_name)
            # [DEV] append completed vision summaries (may be zero)
            vision_part = build_vision_context_part(list(_roast_vision_results))
            if vision_part:
                context = context + vision_part
            try:
                # Re-arm the streaming guard — same rationale as check_proactive
                _chat_done_received = False
                msg = ChatRequest(text="", history=[], context=context, proactive=True, roast_now=True)
                send_json(llm_socket, msg, flags=zmq.NOBLOCK)
                _pending_chat_request = True
                _chat_pending_since = time.monotonic()
                _proactive_pending = True
                logger.info(
                    f"Manual proactive sent: window={window_s:.1f}s "
                    f"samples={len(_roast_samples)} app={app_name!r} "
                    f"vision_shots={len(_roast_vision_results)}"
                )
            except Exception as e:
                logger.error(f"Failed to send manual proactive ChatRequest: {e}")
                window.set_input_enabled(True)
                window.chat_bubble.clear()
            finally:
                _roast_collecting = False

        _roast_timer = QTimer()
        _roast_timer.timeout.connect(_collect_tick)
        _roast_timer.start(1000)

    proactive_timer = QTimer()
    proactive_timer.timeout.connect(check_proactive)
    proactive_timer.start(int(config.monitor.proactive_interval_s * 1000))

    # Wire the roast-now button and its initial visibility
    window.proactive_requested.connect(request_proactive_now)
    window.set_proactive_visible(config.monitor.dev_proactive_button)

    # ── Free-resize mode: persist the new size when the user confirms ──
    def on_resize_mode_finished(confirmed: bool) -> None:
        """Save the confirmed pet scale to config.yaml; cancel needs nothing."""
        if confirmed:
            config.frontend.pet_scale = window.get_pet_scale()
            save_config(config)
            logger.info(f"Pet scale saved to config: {config.frontend.pet_scale:.3f}")

    window.resize_mode_finished.connect(on_resize_mode_finished)

    # ── Random sleep episodes ──
    def check_sleep():
        """Periodically decide whether the pet should doze off.

        Once the pet has been untouched for sleep_idle_min_s, this idle
        session gets ONE probability roll (not one per tick — per-tick
        re-rolling would drive the effective probability toward 1). A
        failed roll consumes the roll until the next interaction re-arms
        it via the idle clock.
        """
        nonlocal _sleep_roll_consumed, _sleep_until
        if not config.frontend.sleep_enabled:
            return
        if window.is_resize_mode():
            return  # never doze off mid free-resize adjustment
        if not window.isVisible():
            return  # hidden to tray — wall-clock idle shouldn't count
        if window.live2d_widget.is_sleeping:
            return
        # Busy gate — same discipline as check_proactive, plus the TTS
        # playback phase (a long line must not be cut off mid-sentence).
        if _pet_busy():
            return
        if audio_player.is_playing:
            return

        idle_for = time.monotonic() - window.last_interaction_time()
        if idle_for < config.frontend.sleep_idle_min_s:
            _sleep_roll_consumed = False  # fresh idle session — roll re-armed
            return
        if _sleep_roll_consumed:
            return
        if not decide_sleep(config.frontend.sleep_probability):
            # One roll per idle session — a failed roll consumes it (per-tick
            # re-rolling would drive the effective probability toward 1)
            _sleep_roll_consumed = True
            logger.debug("Sleep roll failed — waiting for next interaction")
            return
        if _enter_sleep():
            # Only consume the roll when sleep actually started: entering
            # with no model loaded returns False, and burning the roll there
            # would mean the pet never sleeps despite rolling a win
            _sleep_roll_consumed = True

    def _enter_sleep() -> bool:
        """Start a sleep episode: closed eyes, doze motion, random duration.

        Returns True when the pet actually fell asleep, False when the model
        layer refused (e.g. no model loaded) — the caller must not consume
        the sleep roll in that case.
        """
        nonlocal _sleep_until, _sleep_timer
        widget = window.live2d_widget
        if not widget.enter_sleep():
            return False
        entry = pick_sleep_entry_group(widget.get_motion_groups())
        if entry:
            widget.play_motion(entry, 0, priority=3)
        # Don't let the pet sleep with an open input bar or lingering bubble
        window.hide_chat_input()
        window.chat_bubble.dismiss_after_ms(0)
        duration = random_sleep_duration(
            config.frontend.sleep_min_s, config.frontend.sleep_max_s
        )
        _sleep_until = time.monotonic() + duration
        if _sleep_timer is not None:
            _sleep_timer.stop()
        _sleep_timer = QTimer()
        _sleep_timer.setSingleShot(True)
        _sleep_timer.timeout.connect(lambda: _wake_pet(startled=False))
        _sleep_timer.start(int(duration * 1000))
        logger.info(f"Pet fell asleep (for {duration:.0f}s)")
        return True

    def _wake_pet(startled: bool):
        """End a sleep episode: restore eyes, play a motion, reset idle clock."""
        nonlocal _sleep_until, _sleep_timer, _wake_grace_until
        widget = window.live2d_widget
        if not widget.is_sleeping:
            return
        if _sleep_timer is not None:
            _sleep_timer.stop()
            _sleep_timer = None
        _sleep_until = 0.0
        widget.wake_up(startled=startled)
        # Silent ambient-chatter window: edges accumulated during sleep must
        # not fire until the pet has been visibly awake a beat (see
        # check_proactive's grace gate).
        _wake_grace_until = time.monotonic() + config.monitor.proactive_wake_grace_s
        if startled:
            wake_motion = pick_wake_group(widget.get_motion_groups())
            if wake_motion:
                widget.play_motion(wake_motion, 0, priority=3)
        # A wake (natural or startled) counts as an interaction so the pet
        # doesn't instantly re-roll and fall back asleep.
        window.note_interaction()

    def handle_sleep_wake():
        """User clicked the sleeping pet: startle it awake + LLM wake line.

        The visual wake is never gated — the click must be answered
        instantly. Only the LLM line follows the busy gate.
        """
        nonlocal _pending_chat_request, _wake_pending, _chat_pending_since, _chat_done_received
        _wake_pet(startled=True)
        if not config.frontend.wake_speech_enabled:
            return
        if _pet_busy():
            logger.debug("Pet busy — wake line skipped")
            return
        try:
            # Re-arm the streaming guard — same rationale as check_proactive
            _chat_done_received = False
            msg = ChatRequest(text="", history=[], proactive=True, event="wake")
            send_json(llm_socket, msg, flags=zmq.NOBLOCK)
            _pending_chat_request = True
            _chat_pending_since = time.monotonic()
            _wake_pending = True
            logger.info("Wake ChatRequest sent (startled)")
        except Exception as e:
            logger.error(f"Failed to send wake ChatRequest: {e}")

    # Always create the timer so on_quit can stop it; check_sleep gates on
    # config.frontend.sleep_enabled itself.
    sleep_timer = QTimer()
    sleep_timer.timeout.connect(check_sleep)
    sleep_timer.start(int(config.frontend.sleep_check_interval_s * 1000))
    window.sleep_wake_requested.connect(handle_sleep_wake)

    # ── Idle motion timer ──
    if config.frontend.idle_motion_interval_s > 0:
        def trigger_idle_motion():
            """Periodically replay a gentle idle motion (awake or asleep).

            The motion group is looked up dynamically (idle* first) — the
            old hardcoded "Idle" group doesn't exist in most models and
            silently never played. While asleep the eyes stay closed via
            the sleep expression/parameter layer, so the sway is safe.
            """
            widget = window.live2d_widget
            if not widget.model_loaded:
                return
            group = pick_idle_group(widget.get_motion_groups())
            if group:
                widget.play_motion(group, 0, priority=1)
                logger.debug(f"Idle motion triggered: {group}")

        idle_timer = QTimer()
        idle_timer.timeout.connect(trigger_idle_motion)
        idle_timer.start(int(config.frontend.idle_motion_interval_s * 1000))

    # ── Shutdown handler ──
    def on_quit():
        """Graceful shutdown: stop all sub-systems."""
        logger.info("Shutting down frontend...")

        monitor_timer.stop()
        chat_poll_timer.stop()
        stream_poll_timer.stop()
        gsv_audio_timer.stop()
        proactive_timer.stop()
        sleep_timer.stop()
        if _sleep_timer is not None:
            _sleep_timer.stop()

        # Stop health checker
        health.stop()

        # Stop audio player
        audio_player.stop()

        # Close ZMQ sockets
        for sock in [llm_socket, gsv_socket, gsv_audio_socket, monitor_socket, llm_stream_socket]:
            try:
                sock.close()
            except Exception:
                pass

        # Terminate context
        try:
            ctx.term()
        except Exception:
            pass

        # Stop backend processes
        proc_manager.stop_all()

        logger.info("Frontend stopped.")

    app.aboutToQuit.connect(on_quit)

    # ── Signal handling (for Ctrl+C in console) ──
    def handle_signal(signum=None, frame=None):
        logger.info(f"Received signal {signum}, quitting...")
        app.quit()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    # ── Qt polling timer to make signal handling work on Windows ──
    # Python signal handlers only run when the interpreter is executing Python
    # code. Qt's event loop runs C++ code, so we need a periodic Python timer
    # to give signal handlers a chance to fire.
    signal_timer = QTimer()
    signal_timer.timeout.connect(lambda: None)  # Python no-op to service signals
    signal_timer.start(500)

    logger.info("Frontend ready. Entering Qt event loop...")

    # ── Run ──
    exit_code = app.exec()

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
