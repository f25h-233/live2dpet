"""Tests for frontend/window.py + live2d_widget.py mouse interaction.

Right-clicks open the pet's context menu and must NOT also trigger the
widget's click reaction (the event filter previously let the press fall
through to mousePressEvent, which emitted clicked for ANY button). Uses
the offscreen QPA platform — no real display needed.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from frontend.window import PetWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def _press_event(button):
    pos = QPointF(5.0, 5.0)
    global_pos = QPointF(15.0, 15.0)
    return QMouseEvent(
        QEvent.MouseButtonPress, pos, global_pos, button, button, Qt.NoModifier
    )


def test_right_press_is_consumed_and_opens_menu(qapp, monkeypatch):
    window = PetWindow(400, 400)
    opened = []
    monkeypatch.setattr(window, "_on_right_click", lambda global_pos: opened.append(global_pos))

    consumed = window.eventFilter(window.live2d_widget, _press_event(Qt.RightButton))

    assert consumed is True          # event must not fall through to the widget
    assert len(opened) == 1          # menu still opened
    assert window._dragging_window is False


def test_left_press_is_not_consumed(qapp):
    window = PetWindow(400, 400)

    consumed = window.eventFilter(window.live2d_widget, _press_event(Qt.LeftButton))

    assert consumed is not True      # left press reaches the widget (model interaction)


def test_resize_mode_right_press_consumed(qapp, monkeypatch):
    window = PetWindow(400, 400)
    window._resize_mode = True
    exited = []
    monkeypatch.setattr(window, "exit_resize_mode", lambda confirmed: exited.append(confirmed))

    consumed = window.eventFilter(window.live2d_widget, _press_event(Qt.RightButton))

    assert consumed is True
    assert exited == [False]


def test_widget_click_only_fires_for_left_button(qapp):
    from frontend.live2d_widget import Live2DWidget

    widget = Live2DWidget()
    clicks = []
    widget.clicked.connect(lambda x, y: clicks.append((x, y)))

    widget.mousePressEvent(_press_event(Qt.RightButton))
    assert clicks == []

    widget.mousePressEvent(_press_event(Qt.LeftButton))
    assert len(clicks) == 1


# ──────────────────────────────────────────
# Mini-window chat input width adaptation
# ──────────────────────────────────────────


def test_chat_input_fits_mini_window(qapp):
    """A mini window must shrink the input bar to fit, not clip it."""
    window = PetWindow(160, 200)
    window._position_overlays()
    window.chat_input.show()
    window._position_overlays()

    bar = window.chat_input
    # The window is intentionally never shown in tests (OpenGL), so
    # isVisible() is always False — isHidden() reflects the bar's own state.
    assert not bar.isHidden()
    assert bar.width() <= window.width()
    assert bar.x() >= 0
    assert bar.geometry().right() <= window.width()


def test_chat_input_hidden_below_usable_floor(qapp):
    """Near-MIN_PET_SIZE windows cannot fit a usable bar — it stays hidden."""
    window = PetWindow(100, 140)
    window.chat_input.show()
    window._position_overlays()

    assert window.chat_input.isHidden()


def test_chat_input_restores_natural_width_after_growth(qapp):
    """Growing the window back must restore the natural bar width."""
    window = PetWindow(160, 200)
    window._position_overlays()
    window.chat_input.show()
    window._position_overlays()
    assert window.chat_input.width() < 240

    window.resize(400, 300)
    window._position_overlays()
    assert window.chat_input.width() == 240


def test_chat_input_fit_floor_boundary(qapp):
    """Direct fit_to_width boundary: floor at 128px, natural at >=240."""
    from frontend.chat_input import ChatInput

    bar = ChatInput()
    assert bar.fit_to_width(127) is False
    assert bar.fit_to_width(128) is True
    assert bar.width() == 120
    assert bar.fit_to_width(400) is True
    assert bar.width() == 240


def test_show_chat_input_shows_on_normal_window(qapp):
    """Clicking the pet must actually show the input bar (regression: the
    isVisible() gate was always False because the bar starts hidden)."""
    window = PetWindow(400, 400)
    window.show_chat_input()

    assert not window.chat_input.isHidden()


def test_show_chat_input_stays_hidden_on_tiny_window(qapp):
    """A ~100px pet cannot fit a usable bar — show_chat_input must not."""
    window = PetWindow(100, 140)
    window.show_chat_input()

    assert window.chat_input.isHidden()
