"""Tests for frontend/tray.py — menu/action lifetime.

The tray context menu used to be a local QMenu with no parent and no
stored reference: PySide6 garbage-collected it when show() returned,
while QSystemTrayIcon still pointed at it (setContextMenu takes no
ownership). After a hide/show cycle the old menu was gone and
update_show_action could raise RuntimeError on the dangling action.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from frontend.tray import PetTray
from frontend.window import PetWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_menu_and_actions_survive_show(qapp):
    """The menu must be stored and parented — show() must not drop it."""
    window = PetWindow(400, 400)
    tray = PetTray(window)
    tray.show()

    assert tray._menu is not None
    assert tray._menu.parent() is window
    assert tray._show_action is not None
    assert tray._show_action.parent() is tray._menu


def test_hide_drops_references_and_reshow_recreates(qapp):
    """A hide/show cycle must leave no dangling menu or action."""
    window = PetWindow(400, 400)
    tray = PetTray(window)
    tray.show()
    old_menu = tray._menu
    tray.hide()

    assert tray._menu is None
    assert tray._show_action is None

    tray.show()
    assert tray._menu is not None
    assert tray._menu is not old_menu
    # update_show_action used to raise RuntimeError on the dangling action.
    tray.update_show_action()
    assert tray._show_action.text() in ("Show", "Hide")


def test_hide_without_show_is_safe(qapp):
    window = PetWindow(400, 400)
    tray = PetTray(window)
    tray.hide()
    assert tray._menu is None
