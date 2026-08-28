"""Tests for frontend/sleep_controller.py — the random-sleep state machine.

Qt-free: evaluate() is driven directly with a fake monotonic clock and the
random helpers (decide_sleep / random_sleep_duration / pick_wake_group) are
injected via monkeypatch. The QTimer inside _enter_sleep is created but
never started for real (no event loop runs).
"""

import pytest

import frontend.sleep_controller as sc
from frontend.event_manager import EventManager


# ── Fakes ──


class FakeClock:
    def __init__(self, t=0.0):
        self.t = t

    def monotonic(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class FakeFrontendConfig:
    sleep_enabled = True
    sleep_check_interval_s = 1.0
    sleep_idle_min_s = 120.0
    sleep_probability = 0.5
    sleep_min_s = 15.0
    sleep_max_s = 180.0
    wake_speech_enabled = True


class FakeConfig:
    frontend = FakeFrontendConfig()


class StubWidget:
    def __init__(self):
        self.is_sleeping = False
        self.sleep_entered = False
        self.wake_calls = []
        self.motions = []

    def enter_sleep(self):
        self.sleep_entered = True
        return True

    def wake_up(self, startled):
        self.wake_calls.append(startled)

    def get_motion_groups(self):
        return {}

    def play_motion(self, group, index, priority):
        self.motions.append((group, priority))


class StubBubble:
    def __init__(self):
        self.dismissed = None

    def dismiss_after_ms(self, ms):
        self.dismissed = ms


class StubWindow:
    def __init__(self):
        self.live2d_widget = StubWidget()
        self.chat_bubble = StubBubble()
        self._last_interaction = 0.0
        self.visible = True
        self.hide_calls = 0
        self.interactions = 0

    def is_resize_mode(self):
        return False

    def isVisible(self):
        return self.visible

    def last_interaction_time(self):
        return self._last_interaction

    def note_interaction(self):
        self.interactions += 1

    def hide_chat_input(self):
        self.hide_calls += 1


class StubChat:
    def __init__(self):
        self.busy = False
        self.wakes = 0

    def is_busy(self):
        return self.busy

    def send_wake(self):
        self.wakes += 1


class StubAudio:
    def __init__(self):
        self.playing = False

    def is_playing(self):
        return self.playing


def make_ctx(window, chat, audio, clock):
    return EventManager(
        FakeConfig(), window, chat, audio, tick_interval_s=1.0, now_fn=clock
    )


def make_controller(clock, window=None, chat=None):
    controller = sc.SleepController(FakeConfig(), window or StubWindow(), chat or StubChat())
    return controller


def roll_win(monkeypatch):
    monkeypatch.setattr(sc, "decide_sleep", lambda probability: True)
    monkeypatch.setattr(sc, "random_sleep_duration", lambda min_s, max_s: 30.0)
    monkeypatch.setattr(sc, "pick_sleep_entry_group", lambda groups: None)


def install_clock(monkeypatch, clock):
    """Replace the module's time binding with the fake clock.

    evaluate() reads time.monotonic() through the module-level ``time``
    import, so the real clock must be swapped out or idle_for is the
    wall-clock uptime and the < sleep_idle_min_s re-arm branch never runs.
    """
    monkeypatch.setattr(sc, "time", clock)


# ── Tests ──


def test_idle_below_min_rearms_roll(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    controller = make_controller(clock, window=window)
    ctx = make_ctx(window, StubChat(), StubAudio(), clock)

    controller._sleep_roll_consumed = True  # leftover from a previous session
    controller.evaluate(ctx)  # idle = 0 < 120

    assert controller._sleep_roll_consumed is False  # fresh idle session re-arms
    assert window.live2d_widget.sleep_entered is False


def test_roll_win_enters_sleep(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    chat = StubChat()
    controller = make_controller(clock, window=window, chat=chat)
    ctx = make_ctx(window, chat, StubAudio(), clock)
    roll_win(monkeypatch)

    clock.advance(130.0)  # idle 130 ≥ 120
    controller.evaluate(ctx)

    assert window.live2d_widget.sleep_entered is True
    assert window.hide_calls == 1
    assert window.chat_bubble.dismissed == 0
    assert controller._sleep_roll_consumed is True
    assert controller._sleep_until == clock.t + 30.0
    assert controller._sleep_timer is not None


def test_roll_fail_consumed_once_per_idle_session(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    controller = make_controller(clock, window=window)
    ctx = make_ctx(window, StubChat(), StubAudio(), clock)
    monkeypatch.setattr(sc, "decide_sleep", lambda probability: False)

    clock.advance(130.0)
    controller.evaluate(ctx)
    assert controller._sleep_roll_consumed is True
    assert window.live2d_widget.sleep_entered is False

    clock.advance(10.0)
    controller.evaluate(ctx)  # still idle, roll already consumed
    assert window.live2d_widget.sleep_entered is False


def test_interaction_rearms_roll(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    controller = make_controller(clock, window=window)
    ctx = make_ctx(window, StubChat(), StubAudio(), clock)
    monkeypatch.setattr(sc, "decide_sleep", lambda probability: False)

    clock.advance(130.0)
    controller.evaluate(ctx)  # roll fails and is consumed
    assert controller._sleep_roll_consumed is True

    window._last_interaction = clock.t  # user interacts → idle clock resets
    controller.evaluate(ctx)  # idle = 0 → re-arms
    assert controller._sleep_roll_consumed is False


def test_enter_sleep_refused_keeps_roll(monkeypatch):
    class NoModelWidget(StubWidget):
        def enter_sleep(self):
            return False  # no model loaded

    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    window.live2d_widget = NoModelWidget()
    controller = make_controller(clock, window=window)
    ctx = make_ctx(window, StubChat(), StubAudio(), clock)
    roll_win(monkeypatch)

    clock.advance(130.0)
    controller.evaluate(ctx)

    assert controller._sleep_roll_consumed is False  # roll NOT burned
    assert controller._sleep_until == 0.0


def test_busy_gate_blocks_sleep(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    chat = StubChat()
    chat.busy = True
    controller = make_controller(clock, window=window, chat=chat)
    ctx = make_ctx(window, chat, StubAudio(), clock)
    roll_win(monkeypatch)

    clock.advance(130.0)
    controller.evaluate(ctx)

    assert window.live2d_widget.sleep_entered is False


def test_audio_gate_blocks_sleep(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    audio = StubAudio()
    audio.playing = True
    chat = StubChat()
    controller = make_controller(clock, window=window, chat=chat)
    ctx = make_ctx(window, chat, audio, clock)
    roll_win(monkeypatch)

    clock.advance(130.0)
    controller.evaluate(ctx)

    assert window.live2d_widget.sleep_entered is False


def test_hidden_window_skips_sleep(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    window.visible = False
    controller = make_controller(clock, window=window)
    ctx = make_ctx(window, StubChat(), StubAudio(), clock)
    roll_win(monkeypatch)

    clock.advance(130.0)
    controller.evaluate(ctx)

    assert window.live2d_widget.sleep_entered is False


def test_already_sleeping_early_returns(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    window.live2d_widget.is_sleeping = True
    controller = make_controller(clock, window=window)
    ctx = make_ctx(window, StubChat(), StubAudio(), clock)
    roll_win(monkeypatch)

    clock.advance(130.0)
    controller.evaluate(ctx)

    assert window.live2d_widget.sleep_entered is False


def test_wake_pet_restores_and_resets(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    controller = make_controller(clock, window=window)
    window.live2d_widget.is_sleeping = True
    controller._sleep_until = 999.0

    controller.wake_pet(startled=False)

    assert window.live2d_widget.wake_calls == [False]
    assert controller._sleep_until == 0.0
    assert window.interactions == 1


def test_startled_wake_plays_motion(monkeypatch):
    monkeypatch.setattr(sc, "pick_wake_group", lambda groups: "Wake")
    window = StubWindow()
    controller = make_controller(FakeClock(), window=window)
    window.live2d_widget.is_sleeping = True

    controller.wake_pet(startled=True)

    assert window.live2d_widget.wake_calls == [True]
    assert window.live2d_widget.motions == [("Wake", 3)]


def test_handle_sleep_wake_sends_line(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    chat = StubChat()
    controller = make_controller(clock, window=window, chat=chat)
    window.live2d_widget.is_sleeping = True

    controller.handle_sleep_wake()

    assert window.live2d_widget.wake_calls == [True]
    assert chat.wakes == 1


def test_handle_sleep_wake_skips_line_when_busy(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    chat = StubChat()
    chat.busy = True
    controller = make_controller(clock, window=window, chat=chat)
    ctx = make_ctx(window, chat, StubAudio(), clock)
    ctx.register(controller)  # wire the manager so the busy gate applies
    window.live2d_widget.is_sleeping = True

    controller.handle_sleep_wake()

    assert chat.wakes == 0  # visual wake still happened, LLM line gated


def test_handle_sleep_wake_skips_line_when_disabled(monkeypatch):
    clock = FakeClock()
    install_clock(monkeypatch, clock)
    window = StubWindow()
    chat = StubChat()
    controller = make_controller(clock, window=window, chat=chat)
    controller._config.frontend.wake_speech_enabled = False
    window.live2d_widget.is_sleeping = True

    controller.handle_sleep_wake()

    assert chat.wakes == 0


def test_on_shutdown_stops_timer(monkeypatch):
    class FakeTimer:
        def __init__(self):
            self.stopped = False

        def stop(self):
            self.stopped = True

    timer = FakeTimer()
    controller = make_controller(FakeClock())
    controller._sleep_timer = timer

    controller.on_shutdown()

    assert timer.stopped is True
