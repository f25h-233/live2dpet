"""Off-screen edge dive behavior.

At irregular random intervals the pet runs off its *nearest* screen edge
with a smooth eased glide, waits off-screen for a random spell, then crawls
back in through a *random* edge (character rotated so its head always aims
at the screen center — from the left it lies sideways head-right, from the
top it is upside down, etc.), and as the final step rotates back upright.

The controller is a PetEvent like SleepController: the EventManager applies
the shared gates (busy / roasting / audio / sleeping) plus the ``diving``
gate this controller provides — registered in main.py and listed in the
other events' ``blocked_when``, so nothing else happens while the pet is
off-screen. The decision/geometry math lives in frontend/dive_logic.py
(Qt-free, unit-tested); this module owns the state machine and the window
animation. Smooth movement is driven by its own ~60 FPS QTimer that
interpolates position + rotation per frame (the 1 s event tick only makes
state decisions).
"""

import logging
import time
from typing import Optional, Tuple

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtGui import QGuiApplication

from frontend.dive_logic import (
    ease_in_out,
    edge_rotation,
    entry_geometry,
    exit_position,
    lerp,
    pick_exit_edge,
    pick_reentry_edge,
    random_dive_delay,
    random_offscreen_duration,
)
from frontend.event_manager import EventManager, PetEvent

logger = logging.getLogger(__name__)

FRAME_MS = 16  # ~60 FPS window animation


class EdgeDiveController(PetEvent):
    """Random off-screen dive state machine — one instance per frontend process.

    Args:
        config: Shared AppConfig (mutated in place by the settings dialog).
        window: The PetWindow — the widget's character rotation, the window
                position/size, and the interaction idle clock live here.
    """

    # PetEvent declaration — the manager applies these gates and throttle.
    name = "dive"
    blocked_when = frozenset({"busy", "roasting", "audio", "sleeping"})
    # After sleep (10): a same-tick doze start gates the dive. Before
    # proactive (20): starting a dive gates it in the same tick.
    priority = 15

    def __init__(self, config, window):
        super().__init__()
        self.interval_s = config.frontend.dive_check_interval_s
        self._config = config
        self._window = window

        # State machine: idle | exiting | offscreen | entering | upright.
        self._state = "idle"
        self._next_dive_at = time.monotonic() + random_dive_delay(
            config.frontend.dive_interval_min_s,
            config.frontend.dive_interval_max_s,
        )
        self._reentry_at = 0.0  # monotonic deadline for the off-screen wait

        # Per-frame glide state (active only while the anim timer runs).
        self._timer: Optional[QTimer] = None
        self._anim_started_at = 0.0
        self._anim_duration = 1.0
        self._anim_from_pos = QPoint(0, 0)
        self._anim_to_pos = QPoint(0, 0)
        self._anim_from_angle = 0.0
        self._anim_to_angle = 0.0

        self._screen_rect: Optional[Tuple[float, float, float, float]] = None
        self._entry_edge = "left"
        self._dims_swapped = False  # window w/h swapped for a sideways pose

    # ── PetEvent lifecycle ──

    def on_shutdown(self) -> None:
        if self._timer is not None:
            self._timer.stop()
            self._timer = None

    def enabled(self) -> bool:
        return self._config.frontend.dive_enabled

    def is_diving(self) -> bool:
        """Gate provider for the ``diving`` gate: True while the pet is
        off-screen or mid-glide, so sleep/proactive stay blocked."""
        return self._state != "idle"

    # ── PetEvent evaluation (wired by main via EventManager) ──

    def evaluate(self, ctx: EventManager) -> None:
        """Advance the state machine; glide frames run on the anim timer.

        Non-idle states are timer-driven, so this only (a) aborts a dive
        when the window got hidden to tray, (b) ends the off-screen spell,
        and (c) starts new dives from idle when the deadline has passed.
        """
        if self._state != "idle":
            if not self._window.isVisible():
                self._abort_dive()
            elif self._state == "offscreen" and time.monotonic() >= self._reentry_at:
                self._start_enter()
            return

        if self._window.is_resize_mode():
            return  # never run off mid free-resize adjustment
        if not self._window.isVisible():
            return  # hidden to tray
        if not self._window.live2d_widget.model_loaded:
            return  # rotation is model-side; a placeholder blob shouldn't dive
        if (
            time.monotonic() - self._window.last_interaction_time()
            < self._config.frontend.dive_idle_min_s
        ):
            return  # don't run off while the user is touching the pet
        if time.monotonic() < self._next_dive_at:
            return
        self._start_exit()

    # ── Phase transitions ──

    def _start_exit(self) -> None:
        """Pick the nearest edge and glide out of the screen, rotating so
        the head aims at the screen center as the body crosses the edge."""
        screen_rect = self._query_screen_rect()
        if screen_rect is None:
            return
        self._screen_rect = screen_rect
        win = self._window.frameGeometry()
        window_rect = (win.x(), win.y(), win.width(), win.height())
        edge = pick_exit_edge(window_rect, screen_rect)
        angle = edge_rotation(edge)
        target = exit_position(window_rect, screen_rect, edge)

        widget = self._window.live2d_widget
        self._apply_rotation_dims(angle)
        # `_apply_rotation_dims` swaps the window w/h center-anchored,
        # which MOVES the top-left corner on non-square canvases. Re-read
        # the geometry AFTER the swap so the glide starts from the real
        # position — the pre-swap corner would make frame 1 visibly jump
        # back by (w−h)/2.
        win_after = self._window.frameGeometry()
        # Don't let the pet run off with an open input bar or lingering bubble
        self._window.hide_chat_input()
        self._window.chat_bubble.dismiss_after_ms(0)
        widget.set_eye_tracking(False)  # Drag pose resets to neutral
        self._begin_anim(
            from_pos=(win_after.x(), win_after.y()),
            to_pos=target,
            from_angle=0.0,
            to_angle=angle,
            duration=self._config.frontend.dive_move_s,
            phase="exiting",
        )
        logger.info(f"Dive: running off the {edge} edge -> {target} (head {angle}°)")

    def _start_offscreen(self) -> None:
        """Off-screen spell: pick the re-entry edge and snap the invisible
        pet into the re-entry pose (rotation + swapped window dims)."""
        self._state = "offscreen"
        self._entry_edge = pick_reentry_edge()
        entry_angle = edge_rotation(self._entry_edge)
        self._apply_rotation_dims(entry_angle)
        self._window.live2d_widget.set_character_rotation(entry_angle)
        duration = random_offscreen_duration(
            self._config.frontend.dive_offscreen_min_s,
            self._config.frontend.dive_offscreen_max_s,
        )
        self._reentry_at = time.monotonic() + duration
        logger.info(
            f"Dive: off-screen for {duration:.0f}s, will re-enter via the "
            f"{self._entry_edge} edge"
        )

    def _start_enter(self) -> None:
        """Glide back in perpendicular to a random edge, head toward the
        screen center the whole way (rotation held at the entry pose)."""
        if self._screen_rect is None:
            self._abort_dive()
            return
        win = self._window.frameGeometry()
        window_rect = (win.x(), win.y(), win.width(), win.height())
        start, target = entry_geometry(window_rect, self._screen_rect, self._entry_edge)
        angle = edge_rotation(self._entry_edge)
        # If the re-entry edge differs from the exit edge, jump straight to
        # the entry start — both spots are fully off-screen, so invisible.
        self._window.move(int(start[0]), int(start[1]))
        self._begin_anim(
            from_pos=start,
            to_pos=target,
            from_angle=angle,
            to_angle=angle,
            duration=self._config.frontend.dive_move_s,
            phase="entering",
        )
        logger.info(f"Dive: re-entering via the {self._entry_edge} edge -> {target}")

    def _start_upright(self) -> None:
        """Final step: rotate the character back upright (head up, body
        down) in place with the same smooth easing."""
        angle = edge_rotation(self._entry_edge)
        pos = self._window.frameGeometry()
        self._begin_anim(
            from_pos=(pos.x(), pos.y()),
            to_pos=(pos.x(), pos.y()),
            from_angle=angle,
            to_angle=0.0,
            duration=self._config.frontend.dive_upright_s,
            phase="upright",
        )
        logger.info("Dive: rotating back upright")

    def _finish_dive(self) -> None:
        """Restore the upright pose, re-enable tracking, schedule the next dive."""
        self._apply_rotation_dims(0.0)
        self._window.live2d_widget.set_character_rotation(0.0)
        self._window.live2d_widget.set_eye_tracking(True)
        # Returning counts as an interaction so the pet doesn't instantly
        # re-roll into sleep or another dive on the off-screen idle time.
        self._window.note_interaction()
        self._state = "idle"
        self._next_dive_at = time.monotonic() + random_dive_delay(
            self._config.frontend.dive_interval_min_s,
            self._config.frontend.dive_interval_max_s,
        )
        logger.info("Dive finished — pet back on screen")

    def _abort_dive(self) -> None:
        """Abort (window hidden to tray mid-dive): restore pose, reschedule."""
        if self._timer is not None:
            self._timer.stop()
        self._apply_rotation_dims(0.0)
        widget = self._window.live2d_widget
        widget.set_character_rotation(0.0)
        widget.set_eye_tracking(True)
        self._state = "idle"
        self._next_dive_at = time.monotonic() + random_dive_delay(
            self._config.frontend.dive_interval_min_s,
            self._config.frontend.dive_interval_max_s,
        )
        logger.info("Dive aborted (window hidden)")

    # ── Animation loop (per-frame, only while a glide is active) ──

    def _begin_anim(
        self,
        from_pos: Tuple[float, float],
        to_pos: Tuple[float, float],
        from_angle: float,
        to_angle: float,
        duration: float,
        phase: str,
    ) -> None:
        """Start a smooth eased glide: window position + character rotation."""
        self._state = phase
        self._anim_from_pos = QPoint(int(from_pos[0]), int(from_pos[1]))
        self._anim_to_pos = QPoint(int(to_pos[0]), int(to_pos[1]))
        self._anim_from_angle = from_angle
        self._anim_to_angle = to_angle
        self._anim_duration = max(0.05, duration)
        self._anim_started_at = time.monotonic()
        if self._timer is None:
            self._timer = QTimer()
            self._timer.timeout.connect(self._tick_anim)
        self._timer.start(FRAME_MS)

    def _tick_anim(self) -> None:
        """One glide frame: ease t → interpolate position + rotation → advance."""
        now = time.monotonic()
        t = min(1.0, (now - self._anim_started_at) / self._anim_duration)
        eased = ease_in_out(t)
        self._window.move(
            self._anim_from_pos.x()
            + round((self._anim_to_pos.x() - self._anim_from_pos.x()) * eased),
            self._anim_from_pos.y()
            + round((self._anim_to_pos.y() - self._anim_from_pos.y()) * eased),
        )
        self._window.live2d_widget.set_character_rotation(
            lerp(self._anim_from_angle, self._anim_to_angle, eased)
        )
        if t >= 1.0:
            self._timer.stop()
            if self._state == "exiting":
                self._start_offscreen()
            elif self._state == "entering":
                self._start_upright()
            elif self._state == "upright":
                self._finish_dive()

    # ── Helpers ──

    def _query_screen_rect(self) -> Optional[Tuple[float, float, float, float]]:
        """Available geometry of the screen the pet currently sits on.

        Named `_query_*` because `_screen_rect` is already taken by the
        instance attribute that caches the exit-time screen rect — a
        shadowing collision here made ``self._screen_rect()`` resolve to
        the None attribute and every dive evaluation raised
        ``'NoneType' object is not callable`` (silently swallowed by the
        EventManager, so the dive never started).
        """
        screen = self._window.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return None
        avail = screen.availableGeometry()
        return (avail.x(), avail.y(), avail.width(), avail.height())

    def _apply_rotation_dims(self, angle: float) -> None:
        """Swap window w/h (keeping the center) while the character is drawn
        sideways (±90°) so the rotated body isn't clipped, restore after.

        Uses the window's current size (canvas × pet_scale). Square
        canvases make the swap a no-op.
        """
        swap = abs(angle % 360.0) in (90.0, 270.0)
        if swap == self._dims_swapped:
            return
        self._dims_swapped = swap
        w, h = self._window.width(), self._window.height()
        # "keep center" idiom from the free-resize wheel anchor
        self._window._resize_keeping_center(h, w)
        logger.debug(f"Dive: window dims {'swapped' if swap else 'restored'} ({w}x{h})")
