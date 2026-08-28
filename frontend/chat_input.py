"""Chat input bar widget for typing messages to the LLM backend.

A dark semi-transparent floating text input with rounded corners.
Enter sends the message; Shift+Enter inserts a newline.
"""

import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeyEvent, QPainter, QPainterPath
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger(__name__)


def _input_stylesheet(enabled: bool) -> str:
    """QLineEdit stylesheet for the enabled/disabled text field."""
    color = "rgba(255, 255, 255, 230)" if enabled else "rgba(255, 255, 255, 120)"
    return (
        f"""
        QLineEdit {{
            background: transparent;
            border: none;
            color: {color};
            padding: 2px 4px;
        }}
        """
    )


class ChatInput(QWidget):
    """Dark semi-transparent floating text input bar.

    Layout:
        [QLineEdit (transparent)] [Send button ➤]
        [立即吐槽 button]            ← visible when set_proactive_visible(True)
        [确定 button]               ← visible when set_resize_confirm_visible(True)

    Enter key → emits message_submitted(text) and clears input.
    (Single-line QLineEdit — no Shift+Enter newline support.)

    Signals:
        message_submitted(text: str): emitted when user sends a message.
        proactive_requested(): emitted when the "roast now" button is clicked.
        resize_confirmed(): emitted when the free-resize "确定" button is clicked.
    """

    message_submitted = Signal(str)
    proactive_requested = Signal()
    resize_confirmed = Signal()

    # ── Style constants ──
    BG_COLOR = QColor(20, 22, 28, 210)
    BORDER_COLOR = QColor(255, 255, 255, 30)
    INPUT_COLOR = QColor(255, 255, 255, 235)
    PLACEHOLDER_COLOR = QColor(180, 180, 190, 120)
    BTN_BG = QColor(255, 255, 255, 25)
    BTN_HOVER_BG = QColor(255, 255, 255, 50)
    BTN_TEXT = QColor(255, 255, 255, 200)
    CORNER_RADIUS = 12.0
    BASE_HEIGHT = 42       # single row: input + send button
    EXPANDED_HEIGHT = 72   # two rows: + "roast now" button
    ROW_HEIGHT = 30        # height added per visible secondary row
    NATURAL_WIDTH = 240    # natural bar width (min of the [240, 380] range)
    MAX_WIDTH = 380
    MIN_FIT_WIDTH = 120    # shrunk bar below this is unusable — hidden
    FIT_MARGIN = 8         # side margins of a shrunk bar in a mini window

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)

        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFixedHeight(self.BASE_HEIGHT)
        self.setMinimumWidth(self.NATURAL_WIDTH)
        self.setMaximumWidth(self.MAX_WIDTH)

        self._build_ui()
        self.hide()

    # ──────────────────────────────────────────
    # UI construction
    # ──────────────────────────────────────────

    def _build_ui(self) -> None:
        """Create layout: input + send button on top, roast button below."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 5, 6, 5)
        layout.setSpacing(4)

        # ── Row 1: text input + send button ──
        row = QHBoxLayout()
        row.setSpacing(6)

        # ── Text input ──
        self._input = QLineEdit(self)
        self._input.setPlaceholderText("输入消息...")
        self._input.setFont(QFont("Microsoft YaHei", 11))
        self._input.setStyleSheet(
            f"""
            QLineEdit {{
                background: transparent;
                border: none;
                color: rgba(255, 255, 255, 230);
                padding: 2px 4px;
                selection-background-color: rgba(100, 140, 255, 80);
            }}
            QLineEdit::placeholder {{
                color: rgba(180, 180, 190, 100);
            }}
            """
        )
        self._input.returnPressed.connect(self._on_send)
        row.addWidget(self._input)

        # ── Send button ──
        self._send_btn = QPushButton("➤", self)
        self._send_btn.setFixedSize(30, 30)
        self._send_btn.setCursor(Qt.PointingHandCursor)
        self._send_btn.setFont(QFont("Segoe UI Symbol", 14))
        self._send_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: rgba(255, 255, 255, 25);
                border: none;
                border-radius: 15px;
                color: rgba(255, 255, 255, 180);
                padding: 0;
            }}
            QPushButton:hover {{
                background: rgba(255, 255, 255, 50);
                color: rgba(255, 255, 255, 240);
            }}
            QPushButton:pressed {{
                background: rgba(255, 255, 255, 35);
            }}
            """
        )
        self._send_btn.clicked.connect(self._on_send)
        row.addWidget(self._send_btn)

        layout.addLayout(row)

        # ── Row 2: "roast now" button (hidden until enabled via settings) ──
        self._proactive_btn = QPushButton("立即吐槽", self)
        self._proactive_btn.setCursor(Qt.PointingHandCursor)
        self._proactive_btn.setToolTip("让 AI 立刻针对当前屏幕/状态吐槽一句")
        self._proactive_btn.setFont(QFont("Microsoft YaHei", 9))
        self._proactive_btn.setFixedHeight(24)
        self._proactive_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: rgba(255, 255, 255, 25);
                border: none;
                border-radius: 12px;
                color: rgba(255, 255, 255, 180);
                padding: 0;
            }}
            QPushButton:hover {{
                background: rgba(255, 255, 255, 50);
                color: rgba(255, 255, 255, 240);
            }}
            QPushButton:pressed {{
                background: rgba(255, 255, 255, 35);
            }}
            """
        )
        self._proactive_btn.clicked.connect(self._on_proactive_clicked)
        layout.addWidget(self._proactive_btn)
        self._proactive_btn.hide()  # opt-in via set_proactive_visible

        # ── Row 3: "确定" resize-confirm button (free-resize mode only) ──
        confirm_row = QHBoxLayout()
        confirm_row.setSpacing(6)
        confirm_row.addStretch()
        self._confirm_resize_btn = QPushButton("确定", self)
        self._confirm_resize_btn.setCursor(Qt.PointingHandCursor)
        self._confirm_resize_btn.setToolTip("确认当前大小并退出调节模式")
        self._confirm_resize_btn.setFont(QFont("Microsoft YaHei", 9))
        self._confirm_resize_btn.setFixedHeight(24)
        self._confirm_resize_btn.setFixedWidth(64)
        self._confirm_resize_btn.setStyleSheet(
            f"""
            QPushButton {{
                background: rgba(255, 255, 255, 25);
                border: none;
                border-radius: 12px;
                color: rgba(255, 255, 255, 180);
                padding: 0;
            }}
            QPushButton:hover {{
                background: rgba(255, 255, 255, 50);
                color: rgba(255, 255, 255, 240);
            }}
            QPushButton:pressed {{
                background: rgba(255, 255, 255, 35);
            }}
            """
        )
        self._confirm_resize_btn.clicked.connect(self._on_resize_confirmed)
        confirm_row.addWidget(self._confirm_resize_btn)
        layout.addLayout(confirm_row)
        self._confirm_resize_btn.hide()  # opt-in via set_resize_confirm_visible

        # Visibility flags — isVisible() lies while the bar itself is hidden,
        # so the fixed height uses these instead.
        self._proactive_visible = False
        self._confirm_visible = False

    # ──────────────────────────────────────────
    # Event handling
    # ──────────────────────────────────────────

    def _on_send(self) -> None:
        """Emit message_submitted and clear input."""
        text = self._input.text().strip()
        if text:
            self.message_submitted.emit(text)
            self._input.clear()

    def _on_proactive_clicked(self) -> None:
        """Emit proactive_requested — main.py sends an immediate proactive request."""
        self.proactive_requested.emit()

    def _on_resize_confirmed(self) -> None:
        """Emit resize_confirmed — PetWindow exits free-resize mode and saves."""
        self.resize_confirmed.emit()

    # ──────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────

    def focus_input(self) -> None:
        """Set keyboard focus to the text input field."""
        self._input.setFocus()
        self._input.selectAll()

    def set_proactive_visible(self, visible: bool) -> None:
        """Show/hide the "roast now" button and resize the bar accordingly."""
        self._proactive_visible = visible
        self._proactive_btn.setVisible(visible)
        self._update_height()

    def set_resize_confirm_visible(self, visible: bool) -> None:
        """Show/hide the "确定" free-resize confirm button (mode only)."""
        self._confirm_visible = visible
        self._confirm_resize_btn.setVisible(visible)
        self._update_height()

    def set_input_field_enabled(self, enabled: bool) -> None:
        """Enable/disable only the text field.

        Free-resize mode turns the bar into a pure confirm-button container —
        typing must do nothing, while the confirm button stays clickable.
        """
        self._input.setEnabled(enabled)
        self._input.setStyleSheet(_input_stylesheet(enabled))

    def _update_height(self) -> None:
        """Bar height = base row + one row per visible secondary button."""
        rows = int(self._proactive_visible) + int(self._confirm_visible)
        self.setFixedHeight(self.BASE_HEIGHT + rows * self.ROW_HEIGHT)

    def set_enabled(self, enabled: bool) -> None:
        """Enable or disable input (e.g., while a request is pending)."""
        self._input.setEnabled(enabled)
        self._send_btn.setEnabled(enabled)
        self._proactive_btn.setEnabled(enabled)
        self._confirm_resize_btn.setEnabled(enabled)
        self._input.setStyleSheet(_input_stylesheet(enabled))

    def fit_to_width(self, max_width: int) -> bool:
        """Clamp the bar width so it fits inside a window of max_width.

        Windows narrower than the natural bar width get a shrunk bar
        (floor MIN_FIT_WIDTH) so the bar is not clipped by its parent;
        below the floor no usable text field remains, so the bar must
        stay hidden. Growing back to NATURAL_WIDTH or wider restores the
        natural width. Returns True if the bar should be visible.

        Args:
            max_width: Window width the bar must fit inside.
        """
        if max_width >= self.NATURAL_WIDTH:
            self.setMinimumWidth(self.NATURAL_WIDTH)
            self.setMaximumWidth(self.MAX_WIDTH)
            self.resize(self.NATURAL_WIDTH, self.height())
            return True
        fit_w = max_width - self.FIT_MARGIN
        if fit_w < self.MIN_FIT_WIDTH:
            return False
        self.setFixedWidth(fit_w)
        return True

    # ──────────────────────────────────────────
    # Paint
    # ──────────────────────────────────────────

    def paintEvent(self, event) -> None:
        """Paint rounded rectangle background."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        path = QPainterPath()
        path.addRoundedRect(self.rect(), self.CORNER_RADIUS, self.CORNER_RADIUS)

        # Fill background
        painter.fillPath(path, self.BG_COLOR)

        # Subtle border
        painter.setPen(self.BORDER_COLOR)
        painter.drawPath(path)

        painter.end()
