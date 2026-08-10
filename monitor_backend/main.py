"""Monitor Backend process entry point.

Periodically collects hardware stats via psutil and broadcasts them via
ZeroMQ PUB. Also captures screenshots (mss) and calls a multimodal vision
API for screen content analysis, broadcasting the result as ScreenContext.

Phase 5: real psutil data + mss capture + vision analysis + rule-based
proactive suggestions.

Architecture:
    main.py              — PUB broadcast loop + worker-thread orchestration
    hw_collector.py      — psutil → HWStats (per-field fault isolation)
    screen_capture.py    — mss grab → downscale → JPEG → base64 (in-memory only)
    vision_client.py     — multimodal vision clients (openai/qwen/claude)
    suggestions.py       — rule-based proactive comment suggestions

The vision call runs in a dedicated daemon worker thread feeding a queue;
ZMQ is only ever touched from the main thread, so the PUB loop stays
responsive during a slow vision call (frontend detects liveness via the
absence of HWStats broadcasts, so stalls would look like a dead backend).
"""

from __future__ import annotations

import logging
import queue
import signal
import threading
import time
from typing import Optional

import zmq

from shared.config import AppConfig, MonitorConfig, load_config
from shared.logging_config import setup_logging
from shared.protocol import ControlMessage, MessageType, ScreenContext
from shared.zmq_utils import create_socket, get_context, health_server_loop, recv_json, send_json

from monitor_backend.hw_collector import collect_hw_stats, seed_cpu_counters
from monitor_backend.screen_capture import capture_screen_b64, get_foreground_window_title
from monitor_backend.suggestions import build_rule_suggestion
from monitor_backend.vision_client import VisionResult, build_vision_prompt, get_vision_client

log: Optional[logging.Logger] = None


# ──────────────────────────────────────────────
# Health / shutdown thread
# ──────────────────────────────────────────────

# The main monitor_port is PUB-only, so it can never receive control
# messages — the dedicated health REP socket (health_server_loop) is how
# the frontend's graceful-shutdown path reaches us (mirrors LLM/GSV).


# ──────────────────────────────────────────────
# Screenshot worker thread
# ──────────────────────────────────────────────

def _screenshot_worker(
    running: list[bool],
    config: AppConfig,
    request_event: threading.Event,
    result_queue: "queue.Queue[ScreenContext]",
) -> None:
    """Daemon thread: capture → vision analysis → ScreenContext on the queue.

    Never touches ZMQ. Every failure degrades to an app_name-only
    ScreenContext so the pipeline always produces something.
    """
    # A bad vision_api value (or any init failure) must not kill the worker
    # thread before the loop even starts — degrade to app_name-only instead.
    try:
        vision_client = get_vision_client(config.monitor)  # None → vision skipped
    except Exception as e:
        log.error(f"Vision client init failed ({e}) — screen analysis disabled")
        vision_client = None

    try:
        while running[0]:
            # Block until the main loop signals a screenshot is due.
            # wait() returns True only when the event was set — on timeout
            # (or spurious wakeup) just keep waiting.
            if not request_event.wait(timeout=1.0):
                continue
            if not running[0]:
                break
            request_event.clear()

            # Per-iteration guard: one bad capture/analysis must never take
            # down the whole worker (and with it the entire screen pipeline).
            try:
                ctx = ScreenContext(
                    timestamp=time.time(),
                    summary="",
                    app_name=get_foreground_window_title(),
                )

                image_b64 = capture_screen_b64(config.monitor)
                if image_b64 is None:
                    log.debug("Capture failed — ScreenContext carries app_name only")
                elif vision_client is None:
                    log.debug("Vision skipped (no API key) — app_name only")
                else:
                    result: VisionResult = vision_client.analyze(
                        image_b64, build_vision_prompt(config.monitor)
                    )
                    ctx.summary = result.summary
                    ctx.suggestion = result.suggestion
                    log.debug(
                        f"Vision analysis: summary='{ctx.summary[:40]}', "
                        f"suggestion={ctx.suggestion!r}"
                    )

                result_queue.put(ctx)
            except Exception as e:
                log.error(f"Screenshot iteration error: {e}", exc_info=True)
                continue
    except Exception as e:
        log.error(f"Screenshot worker error: {e}", exc_info=True)
    finally:
        if vision_client is not None:
            vision_client.close()
        log.debug("Screenshot worker exiting")


# ──────────────────────────────────────────────
# Main entry point
# ──────────────────────────────────────────────

def main() -> None:
    """Monitor Backend entry point."""
    global log

    # ── Load config & setup logging ──
    config = load_config()
    log = setup_logging(
        "monitor",
        log_dir=config.logging.log_dir,
        level=config.logging.level,
        fmt=config.logging.format,
        date_format=config.logging.date_format,
        max_file_size_mb=config.logging.max_file_size_mb,
        backup_count=config.logging.backup_count,
    )
    log.info("Monitor Backend process starting (Phase 5: real monitoring)...")
    log.info(f"HW poll interval: {config.monitor.hw_poll_interval_s}s")
    log.info(f"Screenshot interval: {config.monitor.screenshot_interval_s}s "
             f"(enabled={config.monitor.screenshot_enabled})")
    log.info(f"Vision API: {config.monitor.vision_api} / {config.monitor.vision_model}")

    # ── Shared running flag (list so the worker thread can read it) ──
    running: list[bool] = [True]

    def shutdown(signum=None, frame=None):
        log.info(f"Received signal {signum}, shutting down...")
        running[0] = False

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # ── Prime CPU counters so the first broadcast is a real delta ──
    seed_cpu_counters()

    # ── ZeroMQ setup ──
    ctx = get_context()
    pub_socket = create_socket(
        zmq.PUB,
        f"tcp://127.0.0.1:{config.zeromq.monitor_port}",
        bind=True,
    )
    log.info(f"Monitor Backend bound to tcp://127.0.0.1:{config.zeromq.monitor_port}")

    # Health REP socket — dedicated to PING/SHUTDOWN (the PUB port can't
    # receive control messages).
    health_socket = create_socket(
        zmq.REP,
        f"tcp://127.0.0.1:{config.zeromq.monitor_health_port}",
        bind=True,
    )
    log.info(f"Monitor Health REP bound to tcp://127.0.0.1:{config.zeromq.monitor_health_port}")

    # Allow subscribers to connect before we start publishing
    time.sleep(0.5)

    # ── Screenshot worker (vision runs here, never on the PUB thread) ──
    request_event = threading.Event()
    result_queue: queue.Queue[ScreenContext] = queue.Queue()
    worker = threading.Thread(
        target=_screenshot_worker,
        args=(running, config, request_event, result_queue),
        daemon=True,
        name="monitor-screenshot",
    )
    worker.start()

    # ── Health / shutdown thread ──
    health_thread = threading.Thread(
        target=health_server_loop,
        args=(health_socket, "monitor", running, log),
        daemon=True,
        name="monitor-health",
    )
    health_thread.start()

    log.info("Monitor Backend ready. Broadcasting...")

    # ── Broadcast loop ──
    last_hw_time = 0
    last_screenshot_time = 0
    last_net: Optional[dict[str, int]] = None
    last_stats = None

    try:
        while running[0]:
            try:
                now = time.time()

                # Periodic hardware stats broadcast
                if now - last_hw_time >= config.monitor.hw_poll_interval_s:
                    stats, last_net = collect_hw_stats(last_net)
                    last_stats = stats
                    send_json(pub_socket, stats)
                    log.debug(
                        f"Broadcast HW stats: cpu={stats.cpu_percent:.0f}%, "
                        f"ram={stats.ram_percent:.0f}%, disk={stats.disk_percent:.0f}%"
                    )
                    last_hw_time = now

                # Periodic screenshot + analysis
                if now - last_screenshot_time >= config.monitor.screenshot_interval_s:
                    if config.monitor.screenshot_enabled:
                        request_event.set()
                    else:
                        log.debug("Screenshot interval reached — disabled by config")
                    last_screenshot_time = now

                # Drain worker results and broadcast ScreenContext
                while True:
                    try:
                        ctx = result_queue.get_nowait()
                    except queue.Empty:
                        break

                    # Rule suggestion as fallback when vision produced none
                    if (
                        config.monitor.context_suggestion_enabled
                        and ctx.suggestion is None
                        and last_stats is not None
                    ):
                        ctx.suggestion = build_rule_suggestion(
                            config.monitor, last_stats
                        )

                    send_json(pub_socket, ctx)
                    log.info(
                        f"Broadcast ScreenContext: app={ctx.app_name!r}, "
                        f"summary='{ctx.summary[:40]}', suggestion={ctx.suggestion!r}"
                    )

                time.sleep(0.5)
            except Exception as e:
                # One bad iteration (HW collection, broadcast, ...) must not
                # kill the PUB loop — log and continue; the frontend treats
                # a broadcast gap as a liveness signal anyway.
                log.error(f"Broadcast iteration failed: {e}", exc_info=True)
                time.sleep(0.5)

    except KeyboardInterrupt:
        log.info("Keyboard interrupt received")
    finally:
        log.info("Shutting down monitor backend...")
        running[0] = False

        # Wait for the health thread to finish
        if health_thread.is_alive():
            health_thread.join(timeout=3.0)

        pub_socket.close()
        health_socket.close()
        ctx.term()
        log.info("Monitor Backend stopped.")


if __name__ == "__main__":
    main()
