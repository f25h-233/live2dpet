"""Screen capture for vision analysis.

Grabs the primary monitor with mss, downscales to the configured max
width, JPEG-encodes at the configured quality, and returns base64. The
image lives in memory only — never written to disk.

Privacy design:
    - primary monitor only (monitors[1]; monitors[0] is the huge virtual
      union of all monitors and is explicitly avoided)
    - every failure degrades to None → the caller publishes an
      app_name-only ScreenContext instead
    - if Pillow is missing at runtime, capture is disabled but hardware
      stats keep working
"""

from __future__ import annotations

import base64
import io
import logging
from typing import Optional

import mss

from shared.config import MonitorConfig
from shared.windows_utils import get_foreground_window_title  # noqa: F401 — re-exported

log = logging.getLogger(__name__)

# Pillow may be absent in minimal installs — degrade gracefully instead of
# crashing the whole backend on import.
try:
    from PIL import Image

    PIL_AVAILABLE = True
except ImportError:  # pragma: no cover - guarded at call sites
    PIL_AVAILABLE = False
    log.warning("Pillow not installed — screen capture disabled")


def capture_screen_b64(config: MonitorConfig) -> Optional[str]:
    """Capture the primary monitor and return a base64 JPEG string.

    Args:
        config: Monitor config with screenshot_quality / screenshot_max_width.

    Returns:
        base64-encoded JPEG, or None on any error (locked screen, remote
        session disconnect, missing mss/Pillow, etc.).
    """
    if not PIL_AVAILABLE:
        return None

    try:
        # A fresh mss() handle per capture so RDP reconnects or display
        # topology changes never leave a stale handle.
        with mss.mss() as sct:
            # monitors[1] = primary monitor; monitors[0] = virtual union
            shot = sct.grab(sct.monitors[1])

        img = Image.frombytes("RGB", shot.size, shot.rgb)

        # Downscale to max width, keeping aspect ratio
        if img.width > config.screenshot_max_width:
            new_height = round(img.height * config.screenshot_max_width / img.width)
            img = img.resize((config.screenshot_max_width, new_height), Image.LANCZOS)

        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=config.screenshot_quality)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as e:
        log.debug(f"Screen capture failed (locked screen / no display?): {e}")
        return None
