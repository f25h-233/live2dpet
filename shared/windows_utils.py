"""Windows desktop helpers shared across processes.

get_foreground_window_title() lives here (not in monitor_backend) so the
frontend can sample the foreground window without importing mss/Pillow
into the Qt process. Pure ctypes — no pywin32 dependency.

Also hosts the roast-now aggregation helper most_frequent_title(), which
turns a handful of window-title samples into the single "前台应用" the LLM
should be told about.
"""

from __future__ import annotations

import ctypes
import logging
import sys
from typing import Iterable, Optional

log = logging.getLogger(__name__)


def get_foreground_window_title() -> Optional[str]:
    """Return the foreground window title (Windows-only, via ctypes).

    Returns None on non-Windows platforms or any failure — no pywin32
    dependency needed.
    """
    if sys.platform != "win32":
        return None

    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return buf.value or None
    except Exception as e:
        log.debug(f"Foreground window read failed: {e}")
        return None


def most_frequent_title(
    samples: Iterable[Optional[str]], exclude: Optional[str] = None
) -> Optional[str]:
    """Pick the most representative foreground-window title from samples.

    Majority vote; ties break toward the most recent occurrence. Empty /
    None samples and the pet's own window (``exclude``) are dropped, so a
    click-then-switch sequence (pet window → editor) still lands on the
    editor instead of "Live2D Pet".

    Args:
        samples: Window-title samples collected over time.
        exclude: Title to ignore (the pet's own window title).

    Returns:
        The winning title, or None when there is nothing to report.
    """
    valid = [s for s in samples if s and (exclude is None or s != exclude)]
    if not valid:
        return None
    counts: dict[str, int] = {}
    last_index: dict[str, int] = {}
    for i, title in enumerate(valid):
        counts[title] = counts.get(title, 0) + 1
        last_index[title] = i
    return max(valid, key=lambda t: (counts[t], last_index[t]))
