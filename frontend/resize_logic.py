"""Qt-free size math for the pet free-resize mode.

Pure functions (no Qt imports) so they can be unit-tested without a GUI
context — mirroring frontend/sleep_logic.py. The pet window's aspect ratio
always tracks the Live2D model canvas, otherwise ``model.Resize`` would
letterbox the model inside the viewport.
"""

from typing import Tuple


def clamped_dimensions(
    w: float, h: float, min_size: float, max_w: float, max_h: float
) -> Tuple[int, int]:
    """Clamp (w, h) into [min_size, max] while preserving the aspect ratio.

    Both axes are scaled by the same factor so ``h / w`` is unchanged.
    Callers guarantee ``max_w >= min_size`` and ``max_h >= min_size``.
    """
    if w <= 0 or h <= 0:
        return (int(w), int(h))

    # Derive the allowed width range directly from both axes, then clamp the
    # width — the height follows via the aspect ratio, so both axes land in
    # [min_size, max] with a single clamp.
    aspect = h / w
    w_low = max(min_size, min_size / aspect)   # both axes >= min_size
    w_high = min(max_w, max_h / aspect)        # both axes <= max
    w2 = min(max(w, w_low), w_high)
    return (round(w2), round(w2 * aspect))


def scale_dimensions(
    w: float, h: float, factor: float, min_size: float, max_w: float, max_h: float
) -> Tuple[int, int]:
    """Scale (w, h) by ``factor`` (wheel input), then clamp to bounds."""
    return clamped_dimensions(w * factor, h * factor, min_size, max_w, max_h)


def handle_dimensions(
    w: float, h: float, new_w: float, min_size: float, max_w: float, max_h: float
) -> Tuple[int, int]:
    """Derive a size from a dragged width (corner handle), clamping bounds.

    The height follows the current aspect ratio; the top-left corner is
    assumed to stay anchored (the caller keeps the window position fixed).
    """
    aspect = h / w if w > 0 else 1.0
    return clamped_dimensions(new_w, new_w * aspect, min_size, max_w, max_h)
