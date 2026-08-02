"""Random sleep / wake episodes for the pet.

Rolls the sleep dice once per idle session, enters a timed sleep episode
(window hides, eyes close, doze motion), and handles both natural wake
(timer) and startled wake (user clicks the sleeping pet → LLM wake line).

The decision helpers live in frontend/sleep_logic.py (Qt-free); this
controller owns the episode state machine and the UI wiring. It is a
PetEvent: the EventManager drives evaluate() on its tick and applies the
shared gates (busy / roasting / audio) — the wake-grace window that used
to live here is now edge-detected by the manager, and the roast gate that
used to be wired in via set_roast_active_check is a manager gate too, so
this controller no longer references ProactiveController at all.
"""

import logging
import time
from typing import Optional

from PySide6.QtCore import QTimer

from frontend.event_manager import EventManager, PetEvent
from frontend.sleep_logic import (
    decide_sleep,
    pick_idle_group,
    pick_sleep_entry_group,
    pick_wake_group,
    random_sleep_duration,
)

logger = logging.getLogger(__name__)


class SleepController(PetEvent):
    """Random sleep episode state machine — one instance per frontend process.

    Args:
        config: Shared AppConfig (mutated in place by the settings dialog).
        window: The PetWindow — live2d widget sleep state and interaction
                clock live here.
        chat: ChatController — the wake-line send path (busy/roast/audio
              gates come from the EventManager instead).
    """

    # PetEvent declaration — the manager applies these gates and throttle.
    name = "sleep"
    blocked_when = frozenset({"busy", "roasting", "audio", "diving"})
    priority = 10  # runs before proactive: falling asleep gates it same-tick

    def __init__(self, config, window, chat):
        super().__init__()
        self.interval_s = config.frontend.sleep_check_interval_s
        self._config = config
        self._window = window
        self._chat = chat
        self._manager: Optional[EventManager] = None  # set by on_register

        # The sleep roll is consumed once per idle session (a failed roll
        # doesn't re-roll every tick — that would drive the effective
        # probability toward 1); any interaction re-arms it via the idle clock.
        self._sleep_roll_consumed = False
        self._sleep_until = 0.0                     # monotonic deadline for natural wake
        self._sleep_timer: Optional[QTimer] = None  # single-shot natural-wake timer

    def on_register(self, manager: EventManager) -> None:
        """Stash the manager — signal-driven paths need its shared gates."""
        self._manager = manager

    def on_shutdown(self) -> None:
        self.stop_sleep_timer()

    def enabled(self) -> bool:
        return self._config.frontend.sleep_enabled

    def stop_sleep_timer(self) -> None:
        """Stop the pending natural-wake timer (shutdown path)."""
        if self._sleep_timer is not None:
            self._sleep_timer.stop()

    # ── PetEvent evaluation (wired by main via EventManager) ──

    def evaluate(self, ctx: EventManager) -> None:
        """Decide whether the pet should doze off (manager gates apply).

        Once the pet has been untouched for sleep_idle_min_s, this idle
        session gets ONE probability roll (not one per tick — per-tick
        re-rolling would drive the effective probability toward 1). A
        failed roll consumes the roll until the next interaction re-arms
        it via the idle clock.
        """
        if self._window.is_resize_mode():
            return  # never doze off mid free-resize adjustment
        if not self._window.isVisible():
            return  # hidden to tray — wall-clock idle shouldn't count
        if ctx.is_sleeping():
            return
        # Busy gate — same discipline as ProactiveController.evaluate, plus
        # the TTS playback phase (a long line must not be cut off mid-sentence).
        if ctx.is_busy() or ctx.is_roasting():
            return
        if ctx.is_audio_playing():
            return

        idle_for = time.monotonic() - self._window.last_interaction_time()
        if idle_for < self._config.frontend.sleep_idle_min_s:
            self._sleep_roll_consumed = False  # fresh idle session — roll re-armed
            return
        if self._sleep_roll_consumed:
            return
        if not decide_sleep(self._config.frontend.sleep_probability):
            # One roll per idle session — a failed roll consumes it (per-tick
            # re-rolling would drive the effective probability toward 1)
            self._sleep_roll_consumed = True
            logger.debug("Sleep roll failed — waiting for next interaction")
            return
        if self._enter_sleep():
            # Only consume the roll when sleep actually started: entering
            # with no model loaded returns False, and burning the roll there
            # would mean the pet never sleeps despite rolling a win
            self._sleep_roll_consumed = True

    def handle_sleep_wake(self):
        """User clicked the sleeping pet: startle it awake + LLM wake line.

        The visual wake is never gated — the click must be answered
        instantly. Only the LLM line follows the busy gate.
        """
        self.wake_pet(startled=True)
        if not self._config.frontend.wake_speech_enabled:
            return
        if self._manager is not None and (
            self._manager.is_busy() or self._manager.is_roasting()
        ):
            logger.debug("Pet busy — wake line skipped")
            return
        self._chat.send_wake()

    def wake_pet(self, startled: bool):
        """End a sleep episode: restore eyes, play a motion, reset idle clock.

        The wake-grace window is opened by the EventManager's edge
        detection on the sleeping gate — no cross-controller call here.
        """
        widget = self._window.live2d_widget
        if not widget.is_sleeping:
            return
        if self._sleep_timer is not None:
            self._sleep_timer.stop()
            self._sleep_timer = None
        self._sleep_until = 0.0
        widget.wake_up(startled=startled)
        if startled:
            wake_motion = pick_wake_group(widget.get_motion_groups())
            if wake_motion:
                widget.play_motion(wake_motion, 0, priority=3)
        # A wake (natural or startled) counts as an interaction so the pet
        # doesn't instantly re-roll and fall back asleep.
        self._window.note_interaction()

    # ── Internals ──

    def _enter_sleep(self) -> bool:
        """Start a sleep episode: closed eyes, doze motion, random duration.

        Returns True when the pet actually fell asleep, False when the model
        layer refused (e.g. no model loaded) — the caller must not consume
        the sleep roll in that case.
        """
        widget = self._window.live2d_widget
        if not widget.enter_sleep():
            return False
        entry = pick_sleep_entry_group(widget.get_motion_groups())
        if entry:
            widget.play_motion(entry, 0, priority=3)
        # Don't let the pet sleep with an open input bar or lingering bubble
        self._window.hide_chat_input()
        self._window.chat_bubble.dismiss_after_ms(0)
        duration = random_sleep_duration(
            self._config.frontend.sleep_min_s, self._config.frontend.sleep_max_s
        )
        self._sleep_until = time.monotonic() + duration
        if self._sleep_timer is not None:
            self._sleep_timer.stop()
        self._sleep_timer = QTimer()
        self._sleep_timer.setSingleShot(True)
        self._sleep_timer.timeout.connect(lambda: self.wake_pet(startled=False))
        self._sleep_timer.start(int(duration * 1000))
        logger.info(f"Pet fell asleep (for {duration:.0f}s)")
        return True


def trigger_idle_motion(window, config) -> None:
    """Periodically replay a gentle idle motion (awake or asleep).

    The motion group is looked up dynamically (idle* first) — the old
    hardcoded "Idle" group doesn't exist in most models and silently never
    played. While asleep the eyes stay closed via the sleep
    expression/parameter layer, so the sway is safe. Kept as a module
    function — it holds no state of its own.
    """
    widget = window.live2d_widget
    if not widget.model_loaded:
        return
    group = pick_idle_group(widget.get_motion_groups())
    if group:
        widget.play_motion(group, 0, priority=1)
        logger.debug(f"Idle motion triggered: {group}")
