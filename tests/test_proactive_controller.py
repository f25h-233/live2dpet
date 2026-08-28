"""Tests for frontend/proactive.py — monitor-driven ambient speech.

poll_monitor / evaluate / request_roast_now are driven directly with a fake
monitor socket; the roast-now finalize path is triggered by emitting the
collection timer's timeout signal manually (no Qt event loop runs).
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import random

import pytest
import zmq
from PySide6.QtCore import QTimer

from frontend.proactive import ProactiveController
from monitor_backend.vision_client import VisionResult
from shared.protocol import HWStats, MessageType, ScreenContext


# ── Fakes ──


class FakeMonitorConfig:
    proactive_enabled = True
    proactive_interval_s = 300.0
    proactive_cpu_high_threshold = 80.0
    proactive_battery_low_threshold = 20.0
    hw_poll_interval_s = 2.0
    roast_collect_min_s = 5.0
    roast_collect_max_s = 10.0
    dev_roast_vision = False
    vision_api_key = ""

    def model_copy(self, *, deep=False):
        import copy

        return copy.copy(self)  # stand-in for pydantic model_copy()


class FakeLLMConfig:
    user_identity = "主人"


class FakeConfig:
    monitor = FakeMonitorConfig()
    llm = FakeLLMConfig()


class FakeMonitorSocket:
    """Returns pre-set JSON frames; empty → zmq.Again (like NOBLOCK)."""

    def __init__(self, messages=None):
        self.messages = list(messages or [])

    def recv(self, flags=0):
        if not self.messages:
            raise zmq.Again
        return self.messages.pop(0)


def hw_frame(**overrides) -> bytes:
    return HWStats(**overrides).model_dump_json().encode("utf-8")


def screen_frame(**overrides) -> bytes:
    return ScreenContext(**overrides).model_dump_json().encode("utf-8")


class StubWidget:
    is_sleeping = False


class StubBubble:
    def __init__(self):
        self.shown = None

    def clear(self):
        pass

    def show_text(self, text):
        self.shown = text


class StubWindow:
    def __init__(self):
        self.live2d_widget = StubWidget()
        self.chat_bubble = StubBubble()
        self.input_enabled = True

    def set_input_enabled(self, enabled):
        self.input_enabled = enabled

    def windowTitle(self):
        return "Live2D Pet"


class StubChat:
    def __init__(self):
        self.busy = False
        self.sent = []

    def is_busy(self):
        return self.busy

    def send_proactive(self, context, roast_now=False):
        self.sent.append((context, roast_now))


class StubAudio:
    def is_playing(self):
        return False


class FakeThread:
    """Controllable stand-in for threading.Thread — the test drives the
    target manually and flips is_alive() to simulate worker completion."""

    def __init__(self, target, daemon=False, name=""):
        self.target = target
        self.daemon = daemon
        self.alive = False

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive


def make_controller(socket_messages=None, window=None, chat=None):
    return ProactiveController(
        FakeConfig(),
        window or StubWindow(),
        chat or StubChat(),
        StubAudio(),
        FakeMonitorSocket(socket_messages),
    )


# ── poll_monitor ──


def test_poll_monitor_caches_hw_stats():
    controller = make_controller([hw_frame(cpu_percent=70.0, ram_percent=50.0, disk_percent=40.0)])

    controller.poll_monitor()

    assert controller._latest_hw is not None
    assert controller._latest_hw.cpu_percent == 70.0
    assert list(controller._cpu_samples) == [70.0]  # deque — list() for equality


def test_poll_monitor_caches_screen_context():
    controller = make_controller([screen_frame(summary="写代码", app_name="Code")])

    controller.poll_monitor()

    assert controller._latest_screen is not None
    assert controller._latest_screen.app_name == "Code"


def test_poll_monitor_empty_socket_passes():
    controller = make_controller()
    controller.poll_monitor()  # must not raise
    assert controller._latest_hw is None


# ── evaluate: edge-triggered reasons ──


def test_evaluate_no_data_no_send():
    controller = make_controller()
    chat = controller._chat

    controller.evaluate(None)

    assert chat.sent == []


def test_battery_low_edges_once():
    controller = make_controller([hw_frame(battery_percent=10.0, battery_plugged=False)])
    chat = controller._chat
    controller.poll_monitor()

    controller.evaluate(None)
    assert len(chat.sent) == 1
    assert "电量 10%" in chat.sent[0][0]

    controller.evaluate(None)  # persistent condition — no re-fire
    assert len(chat.sent) == 1

    # Battery recovers, then drops again → fresh edge fires.
    controller._latest_hw = HWStats(battery_percent=50.0, battery_plugged=False)
    controller.evaluate(None)
    assert len(chat.sent) == 1  # no edge on recovery

    controller._latest_hw = HWStats(battery_percent=10.0, battery_plugged=False)
    controller.evaluate(None)
    assert len(chat.sent) == 2  # re-edge fires again


def test_cpu_high_needs_three_samples():
    controller = make_controller()
    chat = controller._chat
    controller._latest_hw = HWStats(cpu_percent=90.0, ram_percent=10.0, disk_percent=10.0)

    controller._cpu_samples.extend([90.0, 90.0])  # only 2 samples
    controller.evaluate(None)
    assert chat.sent == []

    controller._cpu_samples.append(90.0)  # 3 samples ≥ threshold
    controller.evaluate(None)
    assert len(chat.sent) == 1
    assert "CPU 90%" in chat.sent[0][0]


def test_app_switch_edges():
    controller = make_controller([screen_frame(app_name="Editor")])
    chat = controller._chat
    controller.poll_monitor()

    controller.evaluate(None)  # first sight of the app
    assert len(chat.sent) == 1
    assert "前台应用：Editor" in chat.sent[0][0]

    controller.evaluate(None)  # same app — no edge
    assert len(chat.sent) == 1

    controller._latest_screen = ScreenContext(app_name="Browser")
    controller.evaluate(None)  # switched — fresh edge even though app_switch
    assert len(chat.sent) == 2


def test_suggestion_edges():
    controller = make_controller([screen_frame(summary="游戏", suggestion="休息一下")])
    chat = controller._chat
    controller.poll_monitor()

    controller.evaluate(None)
    assert len(chat.sent) == 1
    assert "建议：休息一下" in chat.sent[0][0]

    controller.evaluate(None)
    assert len(chat.sent) == 1  # dedup


def test_build_context_format():
    controller = make_controller()
    hw = HWStats(cpu_percent=10.0, ram_percent=20.0, disk_percent=30.0,
                 battery_percent=50.0, battery_plugged=False)
    screen = ScreenContext(summary="写代码", app_name="Editor", suggestion="休息")

    context = controller._build_context(hw, screen, "Editor")

    assert "CPU 10%" in context
    assert "内存 20%" in context
    assert "磁盘 30%" in context
    assert "电量 50%" in context
    assert "屏幕：写代码" in context
    assert "前台应用：Editor" in context
    assert "建议：休息" in context
    assert context.count("；") == 4  # 5 parts joined with "；" (hw, battery, screen, app, suggestion)


# ── request_roast_now ──


def test_roast_now_skips_when_busy():
    controller = make_controller([hw_frame(cpu_percent=10.0)])
    chat = controller._chat
    chat.busy = True

    controller.request_roast_now()

    assert chat.sent == []
    assert not controller.is_roast_collecting()


def test_roast_now_skips_when_asleep():
    controller = make_controller([hw_frame(cpu_percent=10.0)])
    chat = controller._chat
    controller._window.live2d_widget.is_sleeping = True

    controller.request_roast_now()

    assert chat.sent == []


def test_roast_now_skips_without_data():
    controller = make_controller()
    chat = controller._chat

    controller.request_roast_now()

    assert chat.sent == []


def test_roast_now_finalize_sends_fresh_context(monkeypatch):
    controller = make_controller(
        [hw_frame(cpu_percent=30.0, ram_percent=40.0, disk_percent=50.0)]
    )
    chat = controller._chat
    controller.poll_monitor()
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)  # zero-length window
    monkeypatch.setattr(
        "frontend.proactive.get_foreground_window_title", lambda: "Code Editor"
    )

    controller.request_roast_now()
    assert controller.is_roast_collecting()
    assert controller._window.input_enabled is False

    # Drive one collection tick synchronously (no Qt event loop runs).
    controller._roast_timer.timeout.emit()

    assert len(chat.sent) == 1
    context, roast_now = chat.sent[0]
    assert roast_now is True
    assert "前台应用：Code Editor" in context
    assert "CPU 30%" in context
    assert not controller.is_roast_collecting()
    assert controller._window.input_enabled is False  # re-enabled on send completion, not here


def test_roast_vision_late_worker_does_not_leak_into_next_round(monkeypatch):
    """[DEV] dev_roast_vision regression: a daemon worker that outlives its
    collection window used to extend a shared instance list — a quick second
    roast picked up the previous round's late summaries. Results must be
    per-round (closure-local), so late writes are invisible to the next
    round's context."""
    controller = make_controller(
        [hw_frame(cpu_percent=30.0, ram_percent=40.0, disk_percent=50.0)]
    )
    controller._config.monitor.dev_roast_vision = True
    controller._config.monitor.vision_api_key = "sk-test"
    chat = controller._chat
    controller.poll_monitor()
    monkeypatch.setattr(
        "frontend.proactive.get_foreground_window_title", lambda: "Code Editor"
    )
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)  # zero-length window

    threads = []

    def fake_thread(target=None, daemon=False, name=""):
        t = FakeThread(target, daemon=daemon, name=name)
        threads.append(t)
        return t

    monkeypatch.setattr("frontend.proactive.threading.Thread", fake_thread)

    calls = {"n": 0}

    def fake_collect(monitor_cfg, window_s, deadline=None):
        calls["n"] += 1
        return [VisionResult(summary=f"轮{calls['n']}")]

    monkeypatch.setattr("frontend.proactive.collect_roast_vision_shots", fake_collect)

    # Round 1: window expires while the worker is still alive → bounded wait.
    controller.request_roast_now()
    assert len(threads) == 1
    worker1 = threads[0]
    assert worker1.alive is True
    controller._roast_timer.timeout.emit()
    assert controller._roast_vision_waiting is True

    # Worker completes → finalize round 1 with its summaries.
    worker1.target()
    worker1.alive = False
    controller._roast_timer.timeout.emit()
    assert len(chat.sent) == 1
    assert "屏幕观察1：轮1" in chat.sent[0][0]

    # Round 2 starts while round 1's daemon may still be lingering —
    # its late write must NOT appear in round 2's context.
    controller.request_roast_now()
    assert len(threads) == 2
    worker2 = threads[1]
    worker1.target()      # round-1 worker finishes late (→ 轮2, into round-1 list)
    worker2.target()      # round-2 worker completes (→ 轮3, into round-2 list)
    worker2.alive = False
    controller._roast_timer.timeout.emit()

    assert len(chat.sent) == 2
    context2 = chat.sent[1][0]
    assert "屏幕观察1：轮2" not in context2  # round-1 straggler must not leak
    assert "屏幕观察1：轮3" in context2


def test_roast_vision_deadline_sends_partial_results(monkeypatch):
    """[DEV] dev_roast_vision: when the deadline passes with the worker still
    alive, finalize sends whatever completed — never blocks the Qt thread."""
    controller = make_controller(
        [hw_frame(cpu_percent=30.0, ram_percent=40.0, disk_percent=50.0)]
    )
    controller._config.monitor.dev_roast_vision = True
    controller._config.monitor.vision_api_key = "sk-test"
    chat = controller._chat
    controller.poll_monitor()
    monkeypatch.setattr(
        "frontend.proactive.get_foreground_window_title", lambda: "Code Editor"
    )
    monkeypatch.setattr(random, "uniform", lambda a, b: 0.0)

    threads = []

    def fake_thread(target=None, daemon=False, name=""):
        t = FakeThread(target, daemon=daemon, name=name)
        threads.append(t)
        return t

    monkeypatch.setattr("frontend.proactive.threading.Thread", fake_thread)
    monkeypatch.setattr(
        "frontend.proactive.collect_roast_vision_shots",
        lambda monitor_cfg, window_s, deadline=None: [VisionResult(summary="仅此一张")],
    )

    controller.request_roast_now()
    worker = threads[0]
    controller._roast_timer.timeout.emit()  # window expired, worker alive → waiting
    assert controller._roast_vision_waiting is True

    # Deadline passes with the worker STILL alive → send the partial set.
    worker.target()  # worker completed 1 shot before hanging on the rest
    controller._roast_vision_deadline = 0.0  # deadline already passed
    controller._roast_timer.timeout.emit()

    assert len(chat.sent) == 1
    assert "屏幕观察1：仅此一张" in chat.sent[0][0]
