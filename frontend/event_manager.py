"""Unified scheduler for autonomous pet behaviors (sleep, proactive chat, …).

Every recurring behavior the pet performs on its own is an *event*: a
PetEvent subclass declaring its own enable flag, check interval, and the
set of "pet states" that block it (busy chatting, asleep, TTS mid-sentence,
roast-now sampling, wake grace). One EventManager owns the single QTimer,
the shared gate state, and the wake-grace window — so adding a new behavior
is one PetEvent subclass plus one register() call, with no new timers and
no copying the gate boilerplate that used to be repeated per controller.

Before this module, the orchestration lived inline in frontend/main.py and
the two behaviors referenced each other directly (SleepController ← roast
gate, ProactiveController → wake-grace deadline). Both cross-references are
now owned by the manager: gates are registered providers, and the
wake-grace window is edge-detected from the sleeping state, so events stay
independent.
"""

import logging
import time
from abc import ABC, abstractmethod
from typing import Callable, List

from PySide6.QtCore import QTimer

logger = logging.getLogger(__name__)


class PetEvent(ABC):
    """One autonomous pet behavior, evaluated on the manager's tick.

    Attributes:
        name: Stable identifier for logs.
        interval_s: Minimum seconds between evaluate() attempts (throttle).
        blocked_when: Gate names that suppress evaluate() while true.
                      Built-in gates: ``busy`` (chat REQ in flight / TTS
                      phase), ``audio`` (mid-sentence), ``sleeping``.
                      Others (e.g. ``roasting``) are registered via
                      EventManager.add_gate_provider.
        priority: Evaluation order within a tick — lower runs first, so a
                  behavior that changes pet state (sleep) gates the others
                  (proactive) in the same tick.
    """

    name: str = ""
    interval_s: float = 1.0
    blocked_when: frozenset = frozenset()
    priority: int = 100

    def on_register(self, manager: "EventManager") -> None:
        """Called once at registration — stash the manager reference here
        for signal-driven paths that need the shared gates."""

    def on_shutdown(self) -> None:
        """Called once on manager.stop() — stop own timers/threads."""

    @abstractmethod
    def enabled(self) -> bool:
        """Whether the behavior is switched on (usually reads config)."""

    @abstractmethod
    def evaluate(self, ctx: "EventManager") -> None:
        """One check/attempt. ctx is the EventManager and exposes the
        shared gates: is_busy() / is_roasting() / is_audio_playing() /
        is_sleeping() / wake_grace_active(). Trigger an action only when
        the pet is actually ready."""


class EventManager:
    """Single tick driving all autonomous pet events.

    Args:
        config: Shared AppConfig (mutated in place by the settings dialog);
                the wake-grace window is read from monitor.proactive_wake_grace_s.
        window: PetWindow — sleeping state is read through the ``sleeping``
                gate.
        chat: ChatController — the ``busy`` gate.
        audio_player: Frontend AudioPlayer — the ``audio`` gate.
        tick_interval_s: Event loop period; gates re-checked every tick.
        now_fn: Injectable monotonic clock (tests use a fake).
    """

    def __init__(
        self,
        config,
        window,
        chat,
        audio_player,
        tick_interval_s: float = 1.0,
        now_fn=time.monotonic,
    ):
        self._config = config
        self._now = now_fn
        self._tick_interval_s = tick_interval_s

        self._events: List[PetEvent] = []
        self._last_attempt: dict = {}
        self._tick_callbacks: List[Callable[[], None]] = []
        self._timer: QTimer | None = None

        self._gates: dict = {
            "busy": chat.is_busy,
            "audio": audio_player.is_playing,
            "sleeping": lambda: window.live2d_widget.is_sleeping,
        }
        # Wake-grace edge tracking: the moment the pet stops sleeping, an
        # ambient-chatter suppression window starts (see config
        # monitor.proactive_wake_grace_s). Detected here rather than inside
        # SleepController so events never reference each other — a wake
        # (natural or startled) simply flips the sleeping gate.
        self._prev_sleeping = self._gate("sleeping")
        self._grace_until = 0.0

    # ── Setup ──

    def add_gate_provider(self, name: str, fn: Callable[[], bool]) -> None:
        """Register (or override) a gate that events can list in blocked_when."""
        self._gates[name] = fn

    def register(self, event: PetEvent) -> None:
        """Add an event; events run in ascending priority order."""
        event.on_register(self)
        self._events.append(event)
        self._events.sort(key=lambda ev: ev.priority)

    def add_tick_callback(self, fn: Callable[[], None]) -> None:
        """Register a non-event per-tick callback (e.g. monitor data polling)."""
        self._tick_callbacks.append(fn)

    def start(self) -> None:
        """Start the event loop QTimer (created here, so logic-only tests
        never touch Qt)."""
        if self._timer is None:
            self._timer = QTimer()
            self._timer.timeout.connect(self._tick)
            self._timer.start(int(self._tick_interval_s * 1000))
            logger.info(f"EventManager started: {len(self._events)} events, "
                        f"tick={self._tick_interval_s:.2f}s")

    def stop(self) -> None:
        """Stop the loop and give every event a chance to clean up."""
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        for event in self._events:
            event.on_shutdown()

    # ── Shared gates (the ctx passed to evaluate) ──

    def is_busy(self) -> bool:
        return self._gate("busy")

    def is_roasting(self) -> bool:
        return self._gate("roasting")

    def is_audio_playing(self) -> bool:
        return self._gate("audio")

    def is_sleeping(self) -> bool:
        return self._gate("sleeping")

    def wake_grace_active(self) -> bool:
        """True inside the post-wake window where ambient chatter is
        suppressed (config monitor.proactive_wake_grace_s)."""
        return self._now() < self._grace_until

    # ── Internals ──

    def _gate(self, name: str) -> bool:
        fn = self._gates.get(name)
        if fn is None:
            return False  # unregistered gate (e.g. no roast feature) → open
        try:
            return bool(fn())
        except Exception as e:
            logger.debug(f"Gate '{name}' check failed: {e}")
            return False

    def _tick(self) -> None:
        """One event loop pass: grace edge → data callbacks → events."""
        now = self._now()

        # Wake-grace edge: a sleep episode ending opens the suppression
        # window (edges accumulated during sleep must not fire instantly).
        sleeping = self._gate("sleeping")
        if self._prev_sleeping and not sleeping:
            self._grace_until = now + self._config.monitor.proactive_wake_grace_s
        self._prev_sleeping = sleeping

        for cb in self._tick_callbacks:
            try:
                cb()
            except Exception as e:
                logger.debug(f"Tick callback error: {e}")

        for event in self._events:
            try:
                if not event.enabled():
                    continue
                if any(self._gate(g) for g in event.blocked_when):
                    continue
                # First attempt must always run (a 0.0 default would throttle
                # the very first tick at t=0).
                if now - self._last_attempt.get(event, float("-inf")) < event.interval_s:
                    continue
                self._last_attempt[event] = now
                event.evaluate(self)
            except Exception as e:
                # One failing event must not take down the loop; the
                # attempt is still throttled so a broken event can't spin.
                logger.warning(f"Event '{event.name}' failed: {e}")
