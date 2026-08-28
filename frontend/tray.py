"""System tray icon with context menu for the Live2D Desktop Pet.

Provides a QSystemTrayIcon with a programmatically-generated icon,
show/hide toggle, and exit action.
"""

import logging
from typing import Optional

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QAction, QIcon, QPainter, QPixmap, QColor, QBrush, QPen
from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QApplication

logger = logging.getLogger(__name__)


def _generate_tray_icon(size: int = 32) -> QIcon:
    """Generate a simple pet-themed icon programmatically.

    Draws a cute round face with eyes and a smile — no external asset needed.
    """
    pixmap = QPixmap(QSize(size, size))
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)

    cx = size / 2
    cy = size / 2
    r = size * 0.42

    # Body circle (light blue)
    painter.setBrush(QBrush(QColor(80, 160, 240)))
    painter.setPen(QPen(QColor(40, 100, 180), 1))
    painter.drawEllipse(int(cx - r), int(cy - r), int(r * 2), int(r * 2))

    # Eyes
    eye_r = r * 0.22
    eye_offset_x = r * 0.35
    eye_offset_y = r * 0.12

    # White of eyes
    painter.setBrush(QBrush(QColor(255, 255, 255)))
    painter.setPen(Qt.NoPen)
    for ex in (cx - eye_offset_x, cx + eye_offset_x):
        painter.drawEllipse(int(ex - eye_r), int(cy - eye_offset_y - eye_r),
                           int(eye_r * 2), int(eye_r * 2))

    # Pupils
    pupil_r = eye_r * 0.5
    painter.setBrush(QBrush(QColor(30, 30, 60)))
    for ex in (cx - eye_offset_x, cx + eye_offset_x):
        painter.drawEllipse(int(ex - pupil_r), int(cy - eye_offset_y - pupil_r),
                           int(pupil_r * 2), int(pupil_r * 2))

    # Smile
    smile_y = cy + r * 0.15
    smile_w = r * 0.3
    painter.setPen(QPen(QColor(255, 255, 255), 1.0))
    painter.setBrush(Qt.NoBrush)
    for i in range(20):
        t = i / 19.0
        mx = cx - smile_w + t * smile_w * 2
        my = smile_y - (1.0 - (2.0 * t - 1.0) ** 2) * r * 0.12
        if i == 0:
            path = [(mx, my)]
        else:
            painter.drawLine(int(px), int(py), int(mx), int(my))
        px, py = mx, my

    painter.end()
    return QIcon(pixmap)


class PetTray:
    """Manages the system tray icon and its context menu.

    Usage:
        tray = PetTray(window)
        tray.show()

        # In your app shutdown:
        tray.hide()
    """

    def __init__(self, window, app: Optional[QApplication] = None):
        """
        Args:
            window: The PetWindow instance to show/hide.
            app: QApplication instance (uses QApplication.instance() if None).
        """
        self._window = window
        self._app = app or QApplication.instance()
        self._tray_icon: Optional[QSystemTrayIcon] = None
        self._menu: Optional[QMenu] = None
        self._show_action: Optional[QAction] = None
        self._settings_callback: Optional[callable] = None

    def set_settings_callback(self, callback: callable) -> None:
        """Set a callback to be invoked when Settings is clicked."""
        self._settings_callback = callback

    def show(self) -> None:
        """Create and display the tray icon."""
        if self._tray_icon is not None:
            return

        self._tray_icon = QSystemTrayIcon(self._window)

        # Generate icon
        icon = _generate_tray_icon(32)
        self._tray_icon.setIcon(icon)

        # Tooltip
        self._tray_icon.setToolTip("Live2D Pet")

        # Context menu. Parented to the window and kept on self: a bare
        # local QMenu would be garbage-collected when show() returns while
        # the tray icon still points at it (setContextMenu takes no
        # ownership) — hide/show cycles then leave a dangling menu.
        self._menu = QMenu(self._window)

        self._show_action = QAction(
            "Hide" if self._window.isVisible() else "Show", self._menu
        )
        self._show_action.triggered.connect(self._toggle_window)
        self._menu.addAction(self._show_action)

        settings_action = QAction("⚙ 设置 (Settings)", self._menu)
        settings_action.triggered.connect(self._on_settings)
        self._menu.addAction(settings_action)

        self._menu.addSeparator()

        exit_action = QAction("Exit", self._menu)
        exit_action.triggered.connect(self._quit_app)
        self._menu.addAction(exit_action)

        self._tray_icon.setContextMenu(self._menu)

        # Click to toggle
        self._tray_icon.activated.connect(self._on_activated)

        self._tray_icon.show()
        logger.info("System tray icon shown")

    def hide(self) -> None:
        """Remove the tray icon."""
        if self._tray_icon is not None:
            self._tray_icon.hide()
            self._tray_icon = None
        if self._menu is not None:
            self._menu.deleteLater()
            self._menu = None
        self._show_action = None
        logger.info("System tray icon hidden")

    def update_show_action(self) -> None:
        """Update the Show/Hide menu text based on window visibility."""
        if self._show_action is not None:
            self._show_action.setText("Hide" if self._window.isVisible() else "Show")

    # ──────────────────────────────────────────
    # Internal handlers
    # ──────────────────────────────────────────

    def _toggle_window(self) -> None:
        """Toggle the pet window visibility."""
        if self._window.isVisible():
            self._window.hide()
        else:
            self._window.show()
        self.update_show_action()
        logger.debug(f"Window visibility toggled: visible={self._window.isVisible()}")

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        """Handle tray icon activation (click/double-click)."""
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            # Left click — toggle visibility
            self._toggle_window()
        elif reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            # Double click — show and raise
            self._window.show()
            self._window.raise_()
            self._window.activateWindow()
            self.update_show_action()

    def _on_settings(self) -> None:
        """Handle Settings menu action."""
        if self._settings_callback is not None:
            self._settings_callback()

    def _quit_app(self) -> None:
        """Gracefully quit the application."""
        logger.info("Exit requested from tray menu")
        self.hide()
        if self._app is not None:
            self._app.quit()
