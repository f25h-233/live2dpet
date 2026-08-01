"""Random sleep / wake episodes for the pet.

Rolls the sleep dice once per idle session, enters a timed sleep episode
(window hides, eyes close, doze motion), and handles both natural wake
(timer) and startled wake (user clicks the sleeping pet → LLM wake line).

The decision helpers live in frontend/sleep_logic.py (Qt-free); this
controller owns the episode state machine and the UI wiring.

Extracted verbatim from frontend/main.py when the monolithic entry point was
split into domain modules; the nested closures became methods and the
``nonlocal`` state became instance attributes.
"""

import logging
import time
from typing import Callable, Optional

from PySide6.QtCore import QTimer

from frontend.sleep_logic import (
    decide_sleep,
    pick_idle_group,
    pick_sleep_entry_group,
    pick_wake_group,
    random_sleep_duration,
)

logger = logging.getLogger(__name__)


class SleepController:
    """Random sleep episode state machine — one instance per frontend process.

    Args:
        config: Shared AppConfig (mutated in place by the settings dialog).
        window: The PetWindow — live2d widget sleep state and interaction
                clock live here.
        chat: ChatController — the busy gate and the wake-line send path.
        audio_player: Frontend AudioPlayer — a long line must not be cut off
                      mid-sentence by the pet dozing off.
    """

    def __init__(self, config, window, chat, audio_player):
        self._config = config
        self._window = window
        self._chat = chat
        self._audio_player = audio_player

        # The sleep roll is consumed once per idle session (a failed roll
        # doesn't re-roll every tick — that would drive the effective
        # probability toward 1); any interaction re-arms it via the idle clock.
        self._sleep_roll_consumed = False
        self._sleep_until = 0.0                     # monotonic deadline for natural wake
        self._sleep_timer: Optional[QTimer] = None  # single-shot natural-wake timer
        # Monotonic time before which ambient proactive chatter is suppressed
        # after a wake — see config.monitor.proactive_wake_grace_s.
        self._wake_grace_until = 0.0

        # Roast-now collection gate — wired by main after construction
        # (ProactiveController needs this controller in its own constructor,
        # so the reference can't be passed in directly). Defaults to never.
        self._is_roast_collecting: Callable[[], bool] = lambda: False

    def set_roast_active_check(self, fn: Callable[[], bool]) -> None:
        """Wire the roast-now collection gate (bound late, see __init__)."""
        self._is_roast_collecting = fn

    @property
    def wake_grace_until(self) -> float:
        """Monotonic deadline before which proactive chatter is suppressed."""
        return self._wake_grace_until

    def stop_sleep_timer(self) -> None:
        """Stop the pending natural-wake timer (shutdown path)."""
        if self._sleep_timer is not None:
            self._sleep_timer.stop()

    # ── Qt timer / signal callbacks (wired by main) ──

    def check_sleep(self):
        """Periodically decide whether the pet should doze off.

        Once the pet has been untouched for sleep_idle_min_s, this idle
        session gets ONE probability roll (not one per tick — per-tick
        re-rolling would drive the effective probability toward 1). A
        failed roll consumes the roll until the next interaction re-arms
        it via the idle clock.
        """
        if not self._config.frontend.sleep_enabled:
            return
        if self._window.is_resize_mode():
            return  # never doze off mid free-resize adjustment
        if not self._window.isVisible():
            return  # hidden to tray — wall-clock idle shouldn't count
        if self._window.live2d_widget.is_sleeping:
            return
        # Busy gate — same discipline as ProactiveController.check, plus
        # the TTS playback phase (a long line must not be cut off mid-sentence).
        if self._chat.is_busy() or self._is_roast_collecting():
            return
        if self._audio_player.is_playing:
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
        if self._chat.is_busy() or self._is_roast_collecting():
            logger.debug("Pet busy — wake line skipped")
            return
        self._chat.send_wake()

    def wake_pet(self, startled: bool):
        """End a sleep episode: restore eyes, play a motion, reset idle clock."""
        widget = self._window.live2d_widget
        if not widget.is_sleeping:
            return
        if self._sleep_timer is not None:
            self._sleep_timer.stop()
            self._sleep_timer = None
        self._sleep_until = 0.0
        widget.wake_up(startled=startled)
        # Silent ambient-chatter window: edges accumulated during sleep must
        # not fire until the pet has been visibly awake a beat (see
        # ProactiveController.check's grace gate).
        self._wake_grace_until = time.monotonic() + self._config.monitor.proactive_wake_grace_s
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
