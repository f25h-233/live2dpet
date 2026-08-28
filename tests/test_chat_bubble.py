"""Tests for frontend/chat_bubble.py — fade-out and clear behavior.

- fade_out() used to call self.hide() synchronously right after starting
  the opacity animation — the fade played while the widget was hidden,
  i.e. the fade was invisible (audit: chat_bubble.py:148-151).
- clear() used to only empty the text: the widget stayed visible
  (transparent, nothing painted) and kept swallowing mouse presses in
  its area; the 45s auto-hide timer kept running (audit: 142-146).

Uses the offscreen QPA platform — no real display needed. The real
QPropertyAnimation is driven by pumping the event loop.
"""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop
from PySide6.QtWidgets import QApplication

from frontend.chat_bubble import ChatBubble


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def _wait_until(predicate, timeout_ms=2000):
    """Pump the event loop until the predicate holds (or timeout)."""
    deadline = time.monotonic() + timeout_ms / 1000.0
    while time.monotonic() < deadline:
        QApplication.processEvents(QEventLoop.AllEvents, 50)
        if predicate():
            return True
    return predicate()


def test_fade_out_animates_visible_then_hides(qapp):
    bubble = ChatBubble()
    bubble.show_text("hello", emotion="happy")
    assert bubble.isVisible()

    bubble.fade_out()

    # The fade must be visible: still shown right after the call, with a
    # fade-out animation running toward 0 (the old code hid synchronously).
    assert bubble.isVisible()
    assert bubble._fade_anim is not None
    assert float(bubble._fade_anim.endValue()) == 0.0

    # ...and hidden only once the animation completes.
    assert _wait_until(lambda: bubble._fade_anim is None)
    assert not bubble.isVisible()
    assert bubble._opacity_effect.opacity() == 0.0
    assert bubble._visible is False
