"""Speech bubble widget for displaying LLM responses.

A semi-transparent rounded-rect bubble with a tail pointing toward the pet.
Supports streaming text accumulation and fade-in/fade-out animation.

Painted with QPainter for the bubble shape; uses WA_TranslucentBackground
to integrate with the existing transparent PetWindow.
"""

import logging
from typing import Optional

from PySide6.QtCore import (
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QTimer,
    Qt,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

logger = logging.getLogger(__name__)

# ── Emotion → accent color mapping ──
EMOTION_COLORS = {
    "happy":    QColor(255, 180, 80, 180),
    "sad":      QColor(100, 150, 220, 180),
    "angry":    QColor(240, 80, 80, 180),
    "neutral":  QColor(160, 160, 180, 180),
    "excited":  QColor(255, 140, 60, 200),
    "gentle":   QColor(140, 220, 180, 180),
    "surprised": QColor(255, 210, 80, 200),
    "fearful":  QColor(180, 140, 200, 180),
}


class ChatBubble(QWidget):
    """Speech bubble that displays LLM response text above the pet.

    Features:
    - Rounded rectangle with triangle tail pointing down at the pet
    - Dark semi-transparent background
    - Emotion-based accent border color
    - Fade-in / fade-out animation via QGraphicsOpacityEffect
    - Auto-hide timer (dismisses after N seconds of inactivity)
    - Click to dismiss

    Signals:
        dismissed: emitted when the user clicks the bubble to dismiss it
    """

    dismissed = Signal()

    # ── Style constants ──
    BG_COLOR = QColor(20, 22, 28, 225)
    TEXT_COLOR = QColor(255, 255, 255, 235)
    BORDER_COLOR = QColor(255, 255, 255, 40)
    CORNER_RADIUS = 14.0
    TAIL_WIDTH = 20
    TAIL_HEIGHT = 12
    PADDING_H = 16
    PADDING_V = 12
    MAX_WIDTH = 320
    FONT_SIZE = 12
    AUTO_HIDE_MS = 45000
    ERROR_HIDE_MS = 4000
    FADE_IN_MS = 200
    FADE_OUT_MS = 300
    POST_AUDIO_HIDE_DELAY_MS = 1500  # delay after audio finishes before bubble fades out

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)

        self._text = ""
        self._emotion = "neutral"
        self._is_error = False

        # ── Set up transparency ──
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)

        # ── Opacity effect for fade animations ──
        self._opacity_effect = QGraphicsOpacityEffect(self)
        self._opacity_effect.setOpacity(0.0)
        self.setGraphicsEffect(self._opacity_effect)

        # State tracking for animations
        self._fade_anim: Optional[QPropertyAnimation] = None
        self._visible = False

        # ── Auto-hide timer ──
        self._auto_hide_timer = QTimer(self)
        self._auto_hide_timer.setSingleShot(True)
        self._auto_hide_timer.timeout.connect(self.fade_out)

        # ── Initial size ──
        self.setFixedWidth(self.MAX_WIDTH)
        self._recalc_height()
        self.hide()

    # ──────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────

    def show_text(self, text: str, emotion: str = "neutral") -> None:
        """Display the final parsed text, replacing any streaming content.

        Args:
            text: The fully parsed reply text.
            emotion: Emotion tag for accent color.
        """
        self._text = text
        self._emotion = emotion if emotion in EMOTION_COLORS else "neutral"
        self._is_error = text.startswith("(抱歉") or text.startswith("(嗯")
        self._recalc_height()
        self.update()
        self._show_with_anim()

    def append_text(self, text: str) -> None:
        """Append text during streaming (concatenates chunks).

        Args:
            text: A chunk of streaming text to append.
        """
        self._text += text
        self._is_error = False
        self._recalc_height()
        self.update()
        self._show_with_anim()

    def clear(self) -> None:
        """Clear the bubble text and take it off the screen.

        A cleared bubble must not linger as an invisible click-swallowing
        widget: stop the auto-hide timer, cancel any running fade, reset
        opacity and height, and hide.
        """
        self._auto_hide_timer.stop()
        if self._fade_anim:
            self._fade_anim.stop()
            self._fade_anim = None
        self._visible = False
        self._text = ""
        self._is_error = False
        self._opacity_effect.setOpacity(0.0)
        self._recalc_height()
        self.hide()

    def fade_out(self) -> None:
        """Animate opacity to 0 and hide (hide happens on animation finish)."""
        self._fade_to(0.0, self.FADE_OUT_MS, self._on_fade_out_done)

    def dismiss_after_ms(self, delay_ms: int) -> None:
        """Override the auto-hide timer and dismiss after the given delay.

        If the bubble is currently fading out, cancel the animation and
        show it fully again before starting the new countdown.
        This allows external callers (e.g. audio playback completion) to
        control exactly when the bubble disappears.

        Args:
            delay_ms: Milliseconds to wait before fading out.
        """
        self._auto_hide_timer.stop()

        # Cancel any in-progress fade animation and show full opacity
        if self._fade_anim:
            self._fade_anim.stop()
            self._fade_anim = None
        self._opacity_effect.setOpacity(1.0)
        self._visible = True
        self.show()
        self.raise_()

        # Start new countdown
        self._auto_hide_timer.start(delay_ms)

    # ──────────────────────────────────────────
    # Internal
    # ──────────────────────────────────────────

    def _show_with_anim(self) -> None:
        """Show the widget and fade in if not already fully visible."""
        self._auto_hide_timer.stop()
        self.show()
        self.raise_()

        if not self._visible or self._opacity_effect.opacity() < 1.0:
            self._fade_to(1.0, self.FADE_IN_MS, None)

        # Reset auto-hide: shorter for error messages
        timeout = self.ERROR_HIDE_MS if self._is_error else self.AUTO_HIDE_MS
        self._auto_hide_timer.start(timeout)

    def _fade_to(
        self,
        target: float,
        duration_ms: int,
        on_finish: Optional[callable] = None,
    ) -> None:
        """Animate opacity effect to the target value."""
        if self._fade_anim:
            self._fade_anim.stop()
            self._fade_anim = None

        self._fade_anim = QPropertyAnimation(self._opacity_effect, b"opacity")
        self._fade_anim.setDuration(duration_ms)
        self._fade_anim.setStartValue(self._opacity_effect.opacity())
        self._fade_anim.setEndValue(target)
        self._fade_anim.setEasingCurve(
            QEasingCurve.OutCubic if target > 0.5 else QEasingCurve.InCubic
        )
        if on_finish:
            self._fade_anim.finished.connect(on_finish)
        self._fade_anim.start()

    def _on_fade_out_done(self) -> None:
        """After fade-out completes, hide the widget."""
        self._visible = False
        self.hide()
        self._fade_anim = None

    def _recalc_height(self) -> None:
        """Calculate required height for the current text."""
        if not self._text:
            self.setFixedHeight(0)
            return

        # Available text width
        text_width = self.MAX_WIDTH - 2 * self.PADDING_H

        fm = QFontMetrics(QFont("Microsoft YaHei", self.FONT_SIZE))
        # Get the bounding rect for word-wrapped text
        text_rect = fm.boundingRect(
            QRectF(0, 0, text_width, 2000).toRect(),
            Qt.AlignLeft | Qt.TextWordWrap,
            self._text,
        )
        text_h = text_rect.height()

        # Total height = padding + text + padding + tail
        total_h = self.PADDING_V + text_h + self.PADDING_V + self.TAIL_HEIGHT + 4
        self.setFixedHeight(max(int(total_h), 60))

    # ──────────────────────────────────────────
    # Paint
    # ──────────────────────────────────────────

    def paintEvent(self, event) -> None:
        """Paint the speech bubble with rounded rect, tail, and text."""
        if not self._text:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        body_h = self.height() - self.TAIL_HEIGHT - 2

        # ── 1. Draw rounded rectangle body ──
        body_rect = QRectF(1, 1, w - 2, body_h)
        body_path = QPainterPath()
        body_path.addRoundedRect(body_rect, self.CORNER_RADIUS, self.CORNER_RADIUS)

        # ── 2. Draw tail triangle (pointing down) ──
        tail_cx = w / 2
        tail_top = body_h + 1
        tail_path = QPainterPath()
        tail_path.moveTo(tail_cx - self.TAIL_WIDTH / 2, tail_top)
        tail_path.lineTo(tail_cx, tail_top + self.TAIL_HEIGHT)
        tail_path.lineTo(tail_cx + self.TAIL_WIDTH / 2, tail_top)
        tail_path.closeSubpath()

        # ── 3. Combine and fill ──
        combined = body_path.united(tail_path)
        painter.fillPath(combined, self.BG_COLOR)

        # ── 4. Emotion accent border ──
        accent = EMOTION_COLORS.get(self._emotion, EMOTION_COLORS["neutral"])
        pen = QPen(accent)
        pen.setWidthF(1.5)
        painter.setPen(pen)
        painter.drawPath(body_path)  # border only on body, not tail

        # ── 5. Draw text ──
        painter.setPen(self.TEXT_COLOR)
        font = QFont("Microsoft YaHei", self.FONT_SIZE)
        painter.setFont(font)
        text_rect = QRectF(
            self.PADDING_H,
            self.PADDING_V,
            w - 2 * self.PADDING_H,
            body_h - 2 * self.PADDING_V,
        )
        painter.drawText(text_rect, Qt.AlignLeft | Qt.TextWordWrap, self._text)

        painter.end()

    # ──────────────────────────────────────────
    # Interaction
    # ──────────────────────────────────────────

    def mousePressEvent(self, event) -> None:
        """Click dismisses the bubble."""
        self._auto_hide_timer.stop()
        self.dismissed.emit()
        self.fade_out()
