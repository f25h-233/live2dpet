"""[DEV] Roast-now multimodal sampling — screenshots + vision analysis.

Runs inside the FRONTEND process (daemon worker thread) during the roast-now
collection window. Reuses the monitor backend's screen capture + vision
client directly — no protocol changes, no new ZMQ sockets. This is a [dev]
test feature demonstrating the multimodal path end-to-end.

Thread-safety contract (single worker thread):
    - the vision client is created AND closed on this same thread (httpx
      Client is not thread-safe across threads; we never share it)
    - capture_screen_b64 opens a fresh scoped mss() instance per call
    - never touches Qt objects, ZMQ sockets, or monitor cache state

Deliberately imports nothing from monitor_backend.main — that module drags
zmq/psutil into the Qt process.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

from shared.config import MonitorConfig

from monitor_backend.screen_capture import capture_screen_b64
from monitor_backend.vision_client import (
    VisionResult,
    build_vision_prompt,
    get_vision_client,
)

log = logging.getLogger(__name__)

# Bound the frontend's wait for the worker after the collection window ends
# (vision calls can take 1-4 s each on SiliconFlow; worst case is hung calls
# capped by the client's 30 s httpx timeout). The daemon thread is simply
# abandoned if the deadline hits — its results are ignored.
ROAST_VISION_MAX_WAIT_S = 12.0

# Shot timestamps as fractions of the collection window (spread evenly).
DEFAULT_SHOT_FRACTIONS = (0.15, 0.5, 0.85)


def collect_roast_vision_shots(
    monitor_config: MonitorConfig,
    window_s: float,
    n_shots: int = 3,
    shot_fractions: tuple[float, ...] = DEFAULT_SHOT_FRACTIONS,
    deadline: Optional[float] = None,
) -> list[VisionResult]:
    """Capture and vision-analyze ``n_shots`` screenshots over the window.

    Args:
        monitor_config: MonitorConfig snapshot taken at click time.
        window_s: roast collection window length (seconds).
        n_shots: number of screenshots (default 3).
        shot_fractions: when in the window each shot fires (fractions of
            window_s; must be sorted ascending).
        deadline: optional absolute time.monotonic() bound — no NEW shot is
            scheduled past it (an in-flight analyze() is not interruptible).

    Returns:
        VisionResults with non-empty summaries only, in shot order. Empty on
        any total failure (no key, bad vision_api, all captures failed).

    Every failure degrades: a bad capture or analysis logs and moves on;
    the client is closed in a finally.
    """
    try:
        client = get_vision_client(monitor_config)  # None → vision skipped
    except Exception as e:
        log.error(f"Roast vision client init failed ({e}) — vision skipped")
        return []
    if client is None:
        log.debug("Roast vision skipped (no vision_api_key)")
        return []

    prompt = build_vision_prompt(monitor_config)
    results: list[VisionResult] = []
    start = time.monotonic()
    try:
        for i, frac in enumerate(shot_fractions[:n_shots], start=1):
            if deadline is not None and time.monotonic() >= deadline:
                log.warning(
                    f"Roast vision deadline hit — stopping after {len(results)} shots"
                )
                break
            target = start + frac * window_s
            if deadline is not None and target >= deadline:
                log.warning(
                    f"Roast vision deadline hit — stopping after {len(results)} shots"
                )
                break
            time.sleep(max(0.0, target - time.monotonic()))
            image_b64 = capture_screen_b64(monitor_config)
            if image_b64 is None:
                log.debug(f"Roast vision shot {i}/{n_shots}: capture failed, skipped")
                continue
            try:
                result = client.analyze(image_b64, prompt)
            except Exception as e:
                # Clients already degrade, but never let a provider bug kill us
                log.warning(f"Roast vision shot {i}/{n_shots}: analyze error: {e}")
                continue
            if result.summary:
                results.append(result)
                log.info(f"Roast vision shot {i}/{n_shots}: ok summary={result.summary!r}")
            else:
                log.info(f"Roast vision shot {i}/{n_shots}: empty summary, dropped")
    finally:
        try:
            client.close()
        except Exception as e:
            log.warning(f"Roast vision client close failed: {e}")

    log.info(f"Roast vision done: {len(results)}/{min(n_shots, len(shot_fractions))} shots")
    return results


def build_vision_context_part(results: list[VisionResult]) -> str:
    """Format vision summaries for the ChatRequest context string.

    Returns a leading-「；」 block like "；屏幕观察1：X；屏幕观察2：Y" ready to
    append to _build_proactive_context()'s output, or "" when nothing is
    usable. Empty summaries are dropped and the rest renumbered contiguously.
    """
    parts = [
        f"屏幕观察{i}：{r.summary}"
        for i, r in enumerate((r for r in results if r.summary), start=1)
    ]
    return ("；" + "；".join(parts)) if parts else ""
