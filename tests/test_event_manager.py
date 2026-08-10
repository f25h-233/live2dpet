"""Tests for frontend/event_manager.py — the unified event loop.

The manager's logic (gates / throttle / priority / wake-grace edge) is
tested Qt-free: the QTimer is only created by start(), which these tests
never call — they drive _tick() directly with an injected fake clock.
"""

import pytest

from frontend.event_manager import EventManager, PetEvent


# ── Fakes ──


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class FakeMonitorConfig:
    proactive_wake_grace_s = 10.0


class FakeConfig:
    monitor = FakeMonitorConfig()


class StubWidget:
    is_sleeping = False


class StubWindow:
    def __init__(self):
        self.live2d_widget = StubWidget()


class StubChat:
    def __init__(self, busy=False):
        self._busy = busy

    def is_busy(self):
        return self._busy

    def set_busy(self, busy):
        self._busy = busy


class StubAudio:
    def __init__(self, playing=False):
        self._playing = playing

    def is_playing(self):
        return self._playing


class RecordingEvent(PetEvent):
    """Spy event — records each evaluate() call and its ctx."""

    def __init__(self, enabled=True, interval_s=1.0, blocked_when=frozenset(),
                 priority=100):
        super().__init__()
        self.calls = []
        self._enabled = enabled
        self.interval_s = interval_s
        self.blocked_when = blocked_when
        self.priority = priority
        self.registered_with = None
        self.shutdown_count = 0

    def enabled(self):
        return self._enabled

    def on_register(self, manager):
        self.registered_with = manager

    def on_shutdown(self):
        self.shutdown_count += 1

    def evaluate(self, ctx):
        self.calls.append(ctx)


def make_manager(clock, window=None, chat=None, audio=None):
    return EventManager(
        FakeConfig(),
        window or StubWindow(),
        chat or StubChat(),
        audio or StubAudio(),
        now_fn=clock,
    )


# ── Tests ──


def test_tick_runs_enabled_events():
    clock = FakeClock()
    mgr = make_manager(clock)
    ev = RecordingEvent()
    mgr.register(ev)
    mgr._tick()
    assert len(ev.calls) == 1


def test_disabled_event_skipped():
    mgr = make_manager(FakeClock())
    ev = RecordingEvent(enabled=False)
    mgr.register(ev)
    mgr._tick()
    assert ev.calls == []


def test_busy_gate_blocks():
    chat = StubChat(busy=True)
    mgr = make_manager(FakeClock(), chat=chat)
    ev = RecordingEvent(blocked_when=frozenset({"busy"}))
    mgr.register(ev)
    mgr._tick()
    assert ev.calls == []
    # busy releases → next tick runs
    chat.set_busy(False)
    mgr._tick()
    assert len(ev.calls) == 1


def test_unregistered_gate_is_open():
    """blocked_when naming a gate nobody registered must not block."""
    mgr = make_manager(FakeClock())
    ev = RecordingEvent(blocked_when=frozenset({"roasting"}))
    mgr.register(ev)
    mgr._tick()
    assert len(ev.calls) == 1


def test_registered_gate_provider_blocks():
    mgr = make_manager(FakeClock())
    roasting = {"active": False}
    mgr.add_gate_provider("roasting", lambda: roasting["active"])
    ev = RecordingEvent(blocked_when=frozenset({"roasting"}))
    mgr.register(ev)
    mgr._tick()
    assert len(ev.calls) == 1
    roasting["active"] = True
    mgr._tick()
    assert len(ev.calls) == 1  # blocked — no new call


def test_interval_throttle():
    clock = FakeClock()
    mgr = make_manager(clock)
    ev = RecordingEvent(interval_s=5.0)
    mgr.register(ev)
    mgr._tick()                     # t=0 → runs
    clock.advance(4.0)
    mgr._tick()                     # t=4 → throttled
    assert len(ev.calls) == 1
    clock.advance(1.0)
    mgr._tick()                     # t=5 → runs again
    assert len(ev.calls) == 2


def test_priority_order():
    mgr = make_manager(FakeClock())
    low = RecordingEvent(priority=100)
    high = RecordingEvent(priority=10)
    mgr.register(low)
    mgr.register(high)
    mgr._tick()
    assert mgr._events == [high, low]  # sorted at registration


def test_wake_grace_edge_and_expiry():
    """Sleep ending opens the grace window; it closes after the grace_s."""
    clock = FakeClock()
    window = StubWindow()
    mgr = make_manager(clock, window=window)
    assert not mgr.wake_grace_active()

    window.live2d_widget.is_sleeping = True   # falls asleep
    mgr._tick()
    assert not mgr.wake_grace_active()

    window.live2d_widget.is_sleeping = False  # wakes up → edge detected
    mgr._tick()
    assert mgr.wake_grace_active()

    clock.advance(FakeConfig.monitor.proactive_wake_grace_s + 0.1)
    assert not mgr.wake_grace_active()        # grace expired


def test_wake_grace_only_on_end_edge():
    """Sleeping again (without waking) must NOT refresh the grace window."""
    clock = FakeClock()
    window = StubWindow()
    mgr = make_manager(clock, window=window)
    window.live2d_widget.is_sleeping = True
    mgr._tick()
    window.live2d_widget.is_sleeping = False
    mgr._tick()
    assert mgr.wake_grace_active()

    clock.advance(5.0)
    window.live2d_widget.is_sleeping = True   # second episode
    mgr._tick()
    clock.advance(5.0)                        # t=10 — original window expires
    assert not mgr.wake_grace_active()        # expired despite the re-sleep

    window.live2d_widget.is_sleeping = False  # second wake → window refreshed
    mgr._tick()
    assert mgr.wake_grace_active()


def test_wake_grace_registered_gate_blocks_proactive():
    """The registration chain main.py performs must actually suppress events:
    a wake edge opens the window → blocked_when={"wake_grace"} events are
    held; after the grace expires they run again."""
    clock = FakeClock()
    window = StubWindow()
    mgr = make_manager(clock, window=window)
    # The exact wiring from frontend/main.py — nothing more. The event
    # mirrors ProactiveController's gate set: sleeping blocks while asleep,
    # wake_grace suppresses the accumulated edge on the first post-wake tick.
    mgr.add_gate_provider("wake_grace", mgr.wake_grace_active)
    ev = RecordingEvent(blocked_when=frozenset({"sleeping", "wake_grace"}))
    mgr.register(ev)

    # Edges accumulate while asleep (blocked by sleeping), then the wake
    # edge opens the grace window (blocked by wake_grace).
    window.live2d_widget.is_sleeping = True
    mgr._tick()
    assert ev.calls == []                     # asleep: blocked by sleeping
    window.live2d_widget.is_sleeping = False
    mgr._tick()
    assert ev.calls == []                     # wake tick: blocked by grace

    clock.advance(FakeConfig.monitor.proactive_wake_grace_s + 0.1)
    mgr._tick()
    assert len(ev.calls) == 1                 # grace expired → runs


def test_tick_callbacks_run():
    mgr = make_manager(FakeClock())
    seen = []
    mgr.add_tick_callback(lambda: seen.append("cb"))
    mgr._tick()
    assert seen == ["cb"]


def test_failing_event_isolated():
    mgr = make_manager(FakeClock())

    class Boom(PetEvent):
        name = "boom"

        def enabled(self):
            return True

        def evaluate(self, ctx):
            raise RuntimeError("boom")

    ok = RecordingEvent()
    mgr.register(Boom())
    mgr.register(ok)
    mgr._tick()                     # must not raise
    assert len(ok.calls) == 1


def test_on_register_and_on_shutdown():
    mgr = make_manager(FakeClock())
    ev = RecordingEvent()
    mgr.register(ev)
    assert ev.registered_with is mgr
    mgr.stop()                      # no timer started — still fires shutdown
    assert ev.shutdown_count == 1
