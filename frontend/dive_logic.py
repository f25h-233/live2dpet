"""Qt-free decision helpers for the edge-dive behavior.

The pet periodically runs off its nearest screen edge, waits off-screen for
a random spell, then crawls back in through a random edge with the
character rotated so its head aims at the screen center, and finally
rotates back upright. All geometry/decision math lives here so it can be
unit tested without a Qt / OpenGL context — the same pattern as
frontend/sleep_logic.py and frontend/resize_logic.py.

Rects are plain 4-tuples ``(x, y, w, h)`` of the window's frame geometry
and the screen's available geometry (screen minus taskbar etc.). All
randomized functions accept an explicit ``rng`` (``random.Random``) for
deterministic tests.
"""

import math
import random
from typing import Optional, Tuple

DEFAULT_RNG = random.Random()

EDGES = ("left", "right", "top", "bottom")

# Clockwise rotation (degrees) that aims the character's head at the screen
# center while its body crosses that edge (0 = upright, head up):
#   left edge  → +90°  (head right)
#   right edge → -90°  (head left)
#   top edge   → 180°  (head down)
#   bottom edge→   0°  (head up — already upright)
# Positive = clockwise on screen (v2 MatrixManager.rotate convention).
EDGE_ROTATION: dict[str, float] = {
    "left": 90.0,
    "right": -90.0,
    "top": 180.0,
    "bottom": 0.0,
}

# Pixels the window travels past "fully outside the screen" so the dive
# reads as a run-off / crawl-in instead of stopping flush at the border.
OFFSCREEN_MARGIN = 40.0


def _rng(rng: Optional[random.Random]) -> random.Random:
    return rng or DEFAULT_RNG


# ── Randomization ──

def random_dive_delay(min_s: float, max_s: float, rng: Optional[random.Random] = None) -> float:
    """Random gap until the next dive attempt, uniform in [min_s, max_s]."""
    low, high = min(min_s, max_s), max(min_s, max_s)
    return _rng(rng).uniform(low, high)


def random_offscreen_duration(min_s: float, max_s: float, rng: Optional[random.Random] = None) -> float:
    """Random off-screen spell length, uniform in [min_s, max_s]."""
    low, high = min(min_s, max_s), max(min_s, max_s)
    return _rng(rng).uniform(low, high)


def pick_reentry_edge(rng: Optional[random.Random] = None) -> str:
    """Uniform pick among all four screen edges (may equal the exit edge)."""
    return _rng(rng).choice(EDGES)


def pick_exit_edge(
    window_rect: Tuple[float, float, float, float],
    screen_rect: Tuple[float, float, float, float],
    rng: Optional[random.Random] = None,
) -> str:
    """The screen edge nearest the window center — shortest run-off path.

    Distances are clamped at 0 so a window already straddling/outside a
    border picks that side; ties (e.g. window dead center) break at random.
    """
    wx, wy, ww, wh = window_rect
    sx, sy, sw, sh = screen_rect
    cx, cy = wx + ww / 2.0, wy + wh / 2.0
    distances = {
        "left": max(0.0, cx - sx),
        "right": max(0.0, sx + sw - cx),
        "top": max(0.0, cy - sy),
        "bottom": max(0.0, sy + sh - cy),
    }
    nearest = min(distances.values())
    candidates = [edge for edge, d in distances.items() if d == nearest]
    if len(candidates) > 1:
        return _rng(rng).choice(candidates)
    return candidates[0]


# ── Geometry ──

def edge_rotation(edge: str) -> float:
    """Rotation (deg, clockwise) that aims the head at the screen center."""
    return EDGE_ROTATION[edge]


def exit_position(
    window_rect: Tuple[float, float, float, float],
    screen_rect: Tuple[float, float, float, float],
    edge: str,
) -> Tuple[float, float]:
    """Top-left position with the window fully outside `edge` (+ margin).

    The cross-edge coordinate is preserved so the pet runs straight out.
    """
    wx, wy, ww, wh = window_rect
    sx, sy, sw, sh = screen_rect
    if edge == "left":
        return sx - ww - OFFSCREEN_MARGIN, wy
    if edge == "right":
        return sx + sw + OFFSCREEN_MARGIN, wy
    if edge == "top":
        return wx, sy - wh - OFFSCREEN_MARGIN
    return wx, sy + sh + OFFSCREEN_MARGIN  # bottom


def entry_geometry(
    window_rect: Tuple[float, float, float, float],
    screen_rect: Tuple[float, float, float, float],
    edge: str,
    rng: Optional[random.Random] = None,
) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """(start, target) top-left positions for the re-entry glide.

    start: fully outside `edge`, aligned with target on the edge's axis —
    the glide is straight, perpendicular to the edge (the pet crawls in
    head-first toward the screen center).
    target: a random spot inside the screen along that edge, at a random
    depth of up to 40% of the screen span — the pet settles where it stops.
    """
    wx, wy, ww, wh = window_rect
    sx, sy, sw, sh = screen_rect
    r = _rng(rng)
    span_x = max(0.0, sw - ww)  # window must stay fully inside the screen
    span_y = max(0.0, sh - wh)
    depth_x = span_x * r.uniform(0.0, 0.4)
    depth_y = span_y * r.uniform(0.0, 0.4)
    if edge == "left":
        target = (sx + depth_x, sy + r.uniform(0.0, span_y))
        start = (sx - ww - OFFSCREEN_MARGIN, target[1])
    elif edge == "right":
        target = (sx + sw - ww - depth_x, sy + r.uniform(0.0, span_y))
        start = (sx + sw + OFFSCREEN_MARGIN, target[1])
    elif edge == "top":
        target = (sx + r.uniform(0.0, span_x), sy + depth_y)
        start = (target[0], sy - wh - OFFSCREEN_MARGIN)
    else:  # bottom
        target = (sx + r.uniform(0.0, span_x), sy + sh - wh - depth_y)
        start = (target[0], sy + sh + OFFSCREEN_MARGIN)
    return start, target


# ── Interpolation ──

def lerp(a: float, b: float, t: float) -> float:
    """Linear interpolation between a and b."""
    return a + (b - a) * t


def ease_in_out(t: float) -> float:
    """Smoothstep — zero velocity at both ends (gentle start/stop)."""
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)
