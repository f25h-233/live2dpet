"""Tests for frontend/dive_controller.py — the edge-dive state machine.

Regression pin: the ``_screen_rect`` instance attribute (None cache) once
shadowed the ``_screen_rect()`` method, so every evaluate() raised
``'NoneType' object is not callable`` and the EventManager silently
swallowed it — the dive never started. These tests drive evaluate() with
stub window/config and assert the exit glide actually begins.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from frontend.dive_controller import EdgeDiveController


@pytest.fixture(scope="module")
def qapp():
    """QApplication so the anim QTimer can actually activate."""
    app = QApplication.instance() or QApplication([])
    return app


class FakeFrontendConfig:
    dive_enabled = True
    dive_check_interval_s = 1.0
    dive_interval_min_s = 0.0   # next dive is due immediately
    dive_interval_max_s = 0.0
    dive_move_s = 0.1
    dive_upright_s = 0.1
    dive_offscreen_min_s = 1.0
    dive_offscreen_max_s = 1.0
    dive_idle_min_s = 0.0       # no idle wait in tests


class FakeConfig:
    frontend = FakeFrontendConfig()


class FakeGeo:
    def __init__(self, x, y, w, h):
        self._x, self._y, self._w, self._h = x, y, w, h

    def x(self):
        return self._x

    def y(self):
        return self._y

    def width(self):
        return self._w

    def height(self):
        return self._h


class FakeScreen:
    def availableGeometry(self):
        return FakeGeo(0, 0, 1920, 1080)


class FakeLive2DWidget:
    model_loaded = True
    eye_tracking = True
    rotation = 0.0

    def set_eye_tracking(self, flag):
        self.eye_tracking = flag

    def set_character_rotation(self, degrees):
        self.rotation = degrees


class FakeChatBubble:
    def dismiss_after_ms(self, ms):
        pass


class FakeWindow:
    def __init__(self):
        self.live2d_widget = FakeLive2DWidget()
        self.chat_bubble = FakeChatBubble()
        self.pos = (100, 100)
        self.dims = (400, 500)
        self.moves = []
        self.eye_tracking_off_calls = 0
        self.resize_mode = False
        self.visible = True

    def is_resize_mode(self):
        return self.resize_mode

    def isVisible(self):
        return self.visible

    def last_interaction_time(self):
        return 0.0  # ancient — idle requirements trivially satisfied

    def frameGeometry(self):
        x, y = self.pos
        w, h = self.dims
        return FakeGeo(x, y, w, h)

    def move(self, x, y):
        self.moves.append((x, y))
        self.pos = (x, y)

    def width(self):
        return self.dims[0]

    def height(self):
        return self.dims[1]

    def _resize_keeping_center(self, w, h):
        self.dims = (w, h)

    def hide_chat_input(self):
        pass

    def note_interaction(self):
        pass

    def screen(self):
        return FakeScreen()


def make_controller():
    window = FakeWindow()
    dive = EdgeDiveController(FakeConfig(), window)
    return dive, window


def test_evaluate_starts_exit_glide(qapp):
    """evaluate() must not raise and must move the pet off-screen."""
    dive, window = make_controller()
    try:
        dive.evaluate(None)  # gates are the manager's job — none needed here
        assert dive._state == "exiting", f"expected exiting, got {dive._state!r}"
        assert dive._timer is not None and dive._timer.isActive(), \
            "anim timer not running — the exit glide never began"
        assert window.live2d_widget.eye_tracking is False, \
            "eye tracking must be disabled for the dive"
    finally:
        dive.on_shutdown()  # stop the anim QTimer


def test_evaluate_does_not_raise_after_dive_started(qapp):
    """A second evaluate while mid-dive must not raise (state != idle path)."""
    dive, window = make_controller()
    try:
        dive.evaluate(None)
        dive.evaluate(None)  # non-idle branch: abort checks / offscreen deadline
        assert dive._state == "exiting"
    finally:
        dive.on_shutdown()


def test_query_screen_rect_method_is_not_shadowed():
    """The live-geometry query must remain callable (attribute cache once
    shadowed it, turning every _start_exit into a TypeError)."""
    dive, _ = make_controller()
    rect = dive._query_screen_rect()
    assert rect == (0, 0, 1920, 1080)
