"""Frontend UI process entry point.

Starts the PySide6 application, creates the Live2D desktop window,
system tray icon, and manages backend subprocess lifecycle.

This module is a thin wiring skeleton — the domain logic lives in
domain modules:
  - frontend/process_manager.py   backend subprocess lifecycle + readiness
  - frontend/model_utils.py       Live2D model file discovery
  - frontend/chat_controller.py   chat/TTS protocol state machine
  - frontend/event_manager.py     one tick driving all autonomous events
  - frontend/proactive.py         monitor polling + proactive + roast-now
  - frontend/sleep_controller.py  random sleep / wake episodes
  - frontend/settings_handler.py  settings dialog + hot-apply
"""

import faulthandler
import logging
import signal
import sys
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
from frontend.chat_controller import ChatController
from frontend.dive_controller import EdgeDiveController
from frontend.event_manager import EventManager
from frontend.model_utils import find_model
from frontend.process_manager import ProcessManager, wait_for_backends
from frontend.proactive import ProactiveController
from frontend.settings_handler import SettingsHandler
from frontend.sleep_controller import SleepController, trigger_idle_motion
from frontend.tray import PetTray
from frontend.window import PetWindow
from shared.config import load_config, save_config
from shared.logging_config import setup_logging
from shared.zmq_utils import HealthChecker, create_socket, get_context

logger = logging.getLogger(__name__)


def shutdown_frontend(
    event_manager,
    timers,
    health,
    audio_player,
    sockets,
    ctx,
    proc_manager,
) -> None:
    """Graceful shutdown — stop every timer, checker, socket, and subprocess.

    Module-level so the exact teardown order is unit-testable without
    launching a Qt event loop; main() wires the real objects in.

    Args:
        event_manager: EventManager — stops the autonomous-behavior tick.
        timers: Iterable of QTimer to stop (None entries tolerated — the
                idle timer is conditional on config).
        health: HealthChecker.
        audio_player: AudioPlayer.
        sockets: Iterable of zmq sockets to close.
        ctx: zmq Context to terminate.
        proc_manager: ProcessManager — stops all backend subprocesses.
    """
    logger.info("Shutting down frontend...")

    event_manager.stop()
    for timer in timers:
        if timer is not None:
            timer.stop()

    # Stop health checker
    health.stop()

    # Stop audio player
    audio_player.stop()

    # Close ZMQ sockets
    for sock in sockets:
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
    wait_for_backends(config)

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
    model_path = find_model(config)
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

    # ── Controllers ──
    audio_player = AudioPlayer()

    chat = ChatController(
        config,
        window,
        llm_socket,
        gsv_socket,
        gsv_audio_socket,
        llm_stream_socket,
        audio_player,
    )

    sleep = SleepController(config, window, chat)

    proactive = ProactiveController(
        config, window, chat, audio_player, monitor_socket
    )

    dive = EdgeDiveController(config, window)

    # One event loop drives every autonomous behavior (sleep, proactive,
    # dive, and future events). Shared gates — busy / asleep / mid-sentence /
    # roast / wake-grace / diving — are owned by the manager, so events never
    # reference each other; adding a new behavior is one PetEvent subclass +
    # register(). The diving gate blocks sleep/proactive while the pet is
    # off-screen (sleep/proactive list it in blocked_when).
    event_manager = EventManager(config, window, chat, audio_player)
    event_manager.add_gate_provider("roasting", proactive.is_roast_collecting)
    event_manager.add_gate_provider("diving", dive.is_diving)
    # Post-wake grace window (see event_manager.wake_grace_active): without
    # this registration the sleeping gate's edge tracking runs but nothing
    # ever consults it — edges accumulated during sleep would fire instantly.
    event_manager.add_gate_provider(
        "wake_grace", event_manager.wake_grace_active
    )
    event_manager.register(sleep)
    event_manager.register(proactive)
    event_manager.register(dive)
    event_manager.add_tick_callback(proactive.poll_monitor)
    event_manager.start()

    settings = SettingsHandler(
        window, config, chat, proactive, proc_manager, wait_for_backends
    )

    # ── System Tray ──
    tray = PetTray(window, app)

    # Wire settings to both tray and pet context menu
    tray.set_settings_callback(settings.show)
    window.settings_requested.connect(settings.show)

    tray.show()

    # ── Free-resize mode: save the confirmed scale ──
    def on_resize_mode_finished(confirmed: bool) -> None:
        """Save the confirmed pet scale to config.yaml; cancel needs nothing."""
        if confirmed:
            config.frontend.pet_scale = window.get_pet_scale()
            save_config(config)
            logger.info(f"Pet scale saved to config: {config.frontend.pet_scale:.3f}")

    # ── Signal wiring ──
    # Chat input message → LLM request
    window.message_submitted.connect(chat.send_user_chat)
    # Roast-now button + its initial visibility
    window.proactive_requested.connect(proactive.request_roast_now)
    window.set_proactive_visible(config.monitor.dev_proactive_button)
    # Click on the sleeping pet → startle wake (+ LLM wake line)
    window.sleep_wake_requested.connect(sleep.handle_sleep_wake)
    # Free-resize mode: persist the new size when the user confirms
    window.resize_mode_finished.connect(on_resize_mode_finished)

    # ── Polling timers ──
    # Chat responses every 100ms when a request is pending
    chat_poll_timer = QTimer()
    chat_poll_timer.timeout.connect(chat.poll_chat)
    chat_poll_timer.start(100)

    # Streaming chunks at 50ms for low-latency text display
    stream_poll_timer = QTimer()
    stream_poll_timer.timeout.connect(chat.poll_stream)
    stream_poll_timer.start(50)

    # GSV audio chunks + AudioEnd every 100ms
    gsv_audio_timer = QTimer()
    gsv_audio_timer.timeout.connect(chat.poll_gsv)
    gsv_audio_timer.start(100)

    # Autonomous behaviors (sleep / proactive / future events) all run on
    # the single EventManager tick started above.

    # ── Idle motion timer ──
    idle_timer = None
    if config.frontend.idle_motion_interval_s > 0:
        idle_timer = QTimer()
        idle_timer.timeout.connect(
            # No idle sway mid-dive — the character is rotated sideways
            # while sliding off/on screen, an upright idle bob looks wrong.
            lambda: None
            if dive.is_diving()
            else trigger_idle_motion(window, config)
        )
        idle_timer.start(int(config.frontend.idle_motion_interval_s * 1000))

    # ── Shutdown handler ──
    def on_quit():
        """Graceful shutdown: stop all sub-systems."""
        shutdown_frontend(
            event_manager,
            timers=[
                chat_poll_timer,
                stream_poll_timer,
                gsv_audio_timer,
                idle_timer,
                signal_timer,
            ],
            health=health,
            audio_player=audio_player,
            sockets=[
                llm_socket,
                gsv_socket,
                gsv_audio_socket,
                monitor_socket,
                llm_stream_socket,
            ],
            ctx=ctx,
            proc_manager=proc_manager,
        )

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
