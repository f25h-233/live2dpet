"""Pure, Qt-free helpers for the random sleep feature.

Kept free of PySide6 / live2d imports so the decision logic can be unit
tested without an OpenGL context or the renderer. All randomized functions
accept an explicit ``rng`` (``random.Random``) for deterministic tests.
"""

import random
from typing import Optional

DEFAULT_RNG = random.Random()

# Eye-open parameter id families, in preference order. Cubism 3 (and
# editor-converted v3 exports) use the official camelCase ids; Cubism 2
# uses all-caps. Matching is case-insensitive per family so oddball
# exporter casing still lands on a pair.
EYE_PARAM_FAMILIES = (
    ("ParamEyeLOpen", "ParamEyeROpen"),  # Cubism 3 official
    ("PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN"),  # Cubism 2 official
)

# Expression ids probed for the closed-eyes look, in preference order.
# Most models ship a "sleep01"; some use "sleep" / "sleeping".
SLEEP_EXPRESSION_CANDIDATES = ("sleep01", "sleep", "sleeping")


def find_eye_param_ids(params: list) -> list:
    """Locate the model's eye-open parameter ids across naming conventions.

    Probes each family case-insensitively. A complete [left, right] pair
    wins over a single shared param (some simplified models drive both
    eyes from one id), and [] means no known eye param exists (caller
    falls back to motion-only).
    """
    lowered = {p.lower(): p for p in params}
    best: list = []
    for left, right in EYE_PARAM_FAMILIES:
        found = [
            lowered[name.lower()] for name in (left, right) if name.lower() in lowered
        ]
        if len(found) == 2:
            return found  # complete pair — best possible
        if found and not best:
            best = found  # remember first partial (shared-param model)
    return best


def pick_sleep_expression(expression_ids: list) -> Optional[str]:
    """First sleep-ish expression the model registers, else None.

    Case-insensitive so a "Sleep" entry on a converted model still counts.
    """
    lowered = [e.lower() for e in expression_ids]
    for name in SLEEP_EXPRESSION_CANDIDATES:
        if name in lowered:
            return expression_ids[lowered.index(name)]
    return None


def decide_sleep(probability: float, rng: Optional[random.Random] = None) -> bool:
    """Roll whether the pet falls asleep this idle session."""
    r = rng or DEFAULT_RNG
    return r.random() < max(0.0, min(1.0, probability))


def random_sleep_duration(min_s: float, max_s: float, rng: Optional[random.Random] = None) -> float:
    """Random sleep duration in [min, max]; tolerant of swapped bounds."""
    r = rng or DEFAULT_RNG
    low, high = min(min_s, max_s), max(min_s, max_s)
    return r.uniform(low, high)


def pick_group(groups: dict, candidates: list) -> Optional[str]:
    """First candidate that exists in ``groups``, else None."""
    for name in candidates:
        if name in groups:
            return name
    return None


def pick_idle_group(groups: dict) -> Optional[str]:
    """Gentle group for replayed idle motions (awake or asleep).

    Prefers names containing "idle", then any group.
    """
    idle = [g for g in groups if "idle" in g.lower()]
    if idle:
        return idle[0]
    return next(iter(groups), None)


def pick_sleep_entry_group(groups: dict) -> Optional[str]:
    """Motion played when the pet dozes off.

    The "nf*" prefix is this model family's nodding-off motion; fall back to
    an idle-ish group, then any group.
    """
    nf = [g for g in groups if g.lower().startswith("nf")]
    if nf:
        return nf[0]
    idle = [g for g in groups if "idle" in g.lower()]
    if idle:
        return idle[0]
    return next(iter(groups), None)


def pick_wake_group(groups: dict) -> Optional[str]:
    """Startled motion played when the pet is woken by a click.

    Prefers ``surprised01``, then wink/kandou/smile candidates, then any group.
    """
    for name in ("surprised01", "wink01", "kandou01", "smile01"):
        if name in groups:
            return name
    return next(iter(groups), None)


def pick_expression(expression_ids: list, name: str) -> Optional[str]:
    """Return ``name`` if registered in the model's expressions, else None."""
    return name if name in expression_ids else None
