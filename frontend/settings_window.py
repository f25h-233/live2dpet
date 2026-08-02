"""Settings dialog with frosted-glass (毛玻璃) effect.

Provides a tabbed settings UI with:
- Live2D model path picker (functional)
- LLM settings (functional — Phase 3)
- GSV/TTS settings (functional)
- Monitor/Vision settings (functional — Phase 5)

The frosted glass effect is achieved by capturing a screenshot of the
desktop behind the dialog, blurring it, and using it as the background.
"""

import logging
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QRect, QSize, QTimer
from PySide6.QtGui import QPainter, QPixmap, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QApplication,
)

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Styling constants
# ──────────────────────────────────────────────

STYLE = """
/* ── Dialog ── */
QDialog#SettingsDialog {
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.15);
    border-radius: 12px;
}

/* ── Tab widget ── */
QTabWidget::pane {
    background: transparent;
    border: none;
    padding: 8px 0px 0px 0px;
}

QTabBar::tab {
    background: rgba(255, 255, 255, 0.06);
    color: rgba(255, 255, 255, 0.55);
    padding: 8px 18px;
    margin-right: 2px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-size: 13px;
}

QTabBar::tab:selected {
    background: rgba(255, 255, 255, 0.12);
    color: rgba(255, 255, 255, 0.95);
}

QTabBar::tab:hover:!selected {
    background: rgba(255, 255, 255, 0.08);
    color: rgba(255, 255, 255, 0.75);
}

/* ── Group boxes ── */
QGroupBox {
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    margin-top: 12px;
    padding: 16px 14px 14px 14px;
    color: rgba(255, 255, 255, 0.85);
    font-size: 13px;
    font-weight: bold;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
}

/* ── Labels ── */
QLabel {
    color: rgba(255, 255, 255, 0.75);
    font-size: 12px;
}

QLabel#StubLabel {
    color: rgba(255, 255, 255, 0.35);
    font-size: 12px;
    padding: 8px 0px;
}

QLabel#TitleLabel {
    color: rgba(255, 255, 255, 0.9);
    font-size: 14px;
    font-weight: bold;
}

QLabel#HintLabel {
    color: rgba(255, 255, 255, 0.35);
    font-size: 11px;
    padding: 2px 0px;
}

/* ── Line edits ── */
QLineEdit {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 4px;
    padding: 6px 10px;
    color: rgba(255, 255, 255, 0.9);
    font-size: 12px;
    selection-background-color: rgba(100, 180, 255, 0.3);
}

QLineEdit:focus {
    border: 1px solid rgba(100, 180, 255, 0.5);
    background: rgba(255, 255, 255, 0.08);
}

QLineEdit:disabled {
    color: rgba(255, 255, 255, 0.3);
    background: rgba(255, 255, 255, 0.02);
}

/* ── Combo boxes ── */
QComboBox {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 4px;
    padding: 6px 10px;
    color: rgba(255, 255, 255, 0.9);
    font-size: 12px;
    min-width: 120px;
}

QComboBox:hover {
    border: 1px solid rgba(255, 255, 255, 0.2);
}

QComboBox:focus {
    border: 1px solid rgba(100, 180, 255, 0.5);
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox::down-arrow {
    image: none;
    border: none;
}

QComboBox QAbstractItemView {
    background: rgba(30, 32, 38, 0.95);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 4px;
    color: rgba(255, 255, 255, 0.85);
    selection-background-color: rgba(80, 160, 240, 0.25);
    outline: none;
    padding: 4px;
}

/* ── Spin boxes ── */
QSpinBox, QDoubleSpinBox {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 4px;
    padding: 6px 8px;
    color: rgba(255, 255, 255, 0.9);
    font-size: 12px;
}

QSpinBox:focus, QDoubleSpinBox:focus {
    border: 1px solid rgba(100, 180, 255, 0.5);
}

/* ── Buttons ── */
QPushButton {
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 4px;
    padding: 6px 16px;
    color: rgba(255, 255, 255, 0.85);
    font-size: 12px;
}

QPushButton:hover {
    background: rgba(255, 255, 255, 0.14);
    border: 1px solid rgba(255, 255, 255, 0.2);
}

QPushButton:pressed {
    background: rgba(255, 255, 255, 0.06);
}

QPushButton#PrimaryButton {
    background: rgba(80, 160, 240, 0.25);
    border: 1px solid rgba(80, 160, 240, 0.4);
    color: rgba(255, 255, 255, 0.95);
}

QPushButton#PrimaryButton:hover {
    background: rgba(80, 160, 240, 0.35);
}

QPushButton#BrowseButton {
    padding: 6px 12px;
    min-width: 60px;
}

/* ── Checkboxes ── */
QCheckBox {
    color: rgba(255, 255, 255, 0.75);
    font-size: 12px;
    spacing: 8px;
    padding: 4px 0px;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid rgba(255, 255, 255, 0.2);
    border-radius: 3px;
    background: rgba(255, 255, 255, 0.06);
}

QCheckBox::indicator:checked {
    background: rgba(80, 160, 240, 0.35);
    border: 1px solid rgba(80, 160, 240, 0.5);
}

QCheckBox::indicator:hover {
    border: 1px solid rgba(255, 255, 255, 0.35);
    background: rgba(255, 255, 255, 0.1);
}

QCheckBox::indicator:checked:hover {
    background: rgba(80, 160, 240, 0.45);
}

/* ── Scroll area ── */
QScrollArea {
    background: transparent;
    border: none;
}

QScrollBar:vertical {
    background: rgba(255, 255, 255, 0.03);
    width: 6px;
    border-radius: 3px;
}

QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.15);
    border-radius: 3px;
    min-height: 30px;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""

# ──────────────────────────────────────────────
# Data for combo boxes
# ──────────────────────────────────────────────

ENGINE_OPTIONS = [
    ("ollama", "Ollama (本地免费)"),
    ("openai", "OpenAI (云端)"),
    ("openrouter", "OpenRouter (多模型聚合)"),
]

PERSONALITY_OPTIONS = [
    ("friendly", "活泼友好 (Friendly)"),
    ("tsundere", "傲娇 (Tsundere)"),
    ("calm", "沉稳知性 (Calm & Wise)"),
    ("mischievous", "调皮捣蛋 (Mischievous)"),
    ("shy", "害羞胆小 (Shy & Timid)"),
]

TTS_ENGINE_OPTIONS = [
    ("gptsovits", "GPT-SoVITS (推荐)"),
    ("cosyvoice", "CosyVoice (开发中)"),
]

# Must match the languages api_v2.py accepts (v2/v2Pro/v3/v4).
# v1 servers only support a subset (auto/en/zh/ja/all_zh/all_ja).
TTS_LANG_OPTIONS = [
    ("auto", "多语种混合 (auto)"),
    ("zh", "中文 (zh)"),
    ("en", "英文 (en)"),
    ("ja", "日文 (ja)"),
    ("ko", "韩文 (ko)"),
    ("yue", "粤语 (yue)"),
    ("all_zh", "中文为主 (all_zh)"),
    ("all_ja", "日文为主 (all_ja)"),
    ("all_ko", "韩文为主 (all_ko)"),
    ("all_yue", "粤语为主 (all_yue)"),
    ("auto_yue", "多语种混合·粤语 (auto_yue)"),
]

# Must match the methods registered in the server's
# GPT_SoVITS/TTS_infer_pack/text_segmentation_method.py
TTS_SPLIT_METHOD_OPTIONS = [
    ("cut0", "cut0 (不切)"),
    ("cut1", "cut1 (凑四句一切)"),
    ("cut2", "cut2 (凑50字一切)"),
    ("cut3", "cut3 (按中文句号切)"),
    ("cut4", "cut4 (按英文句号切)"),
    ("cut5", "cut5 (按标点切, 推荐)"),
]

TTS_STREAMING_MODE_OPTIONS = [
    (1, "最佳质量 (Best Quality)"),
    (2, "普通 (Normal)"),
    (3, "快速 (Fast)"),
    (0, "关闭流式 (Off)"),
]

TTS_SAMPLE_RATE_OPTIONS = [
    (24000, "24000 Hz (推荐)"),
    (16000, "16000 Hz"),
    (22050, "22050 Hz"),
    (44100, "44100 Hz"),
    (48000, "48000 Hz"),
]

VISION_API_OPTIONS = [
    ("openai", "OpenAI (GPT-4V)"),
    ("claude", "Claude (Anthropic)"),
    ("qwen", "Qwen-VL (阿里云百炼)"),
]


# ──────────────────────────────────────────────
# Frosted glass helper
# ──────────────────────────────────────────────

def _capture_desktop_blur(rect: QRect, blur_radius: int = 20) -> QPixmap:
    """Capture a blurred screenshot of the desktop behind the given rectangle."""
    try:
        screen = QApplication.primaryScreen()
        if screen is None:
            return _fallback_background(rect.size())

        full = screen.grabWindow(0, rect.x(), rect.y(), rect.width(), rect.height())

        scale_factor = max(1, blur_radius)
        small_w = max(1, rect.width() // scale_factor)
        small_h = max(1, rect.height() // scale_factor)

        small = full.scaled(
            small_w, small_h,
            Qt.IgnoreAspectRatio,
            Qt.SmoothTransformation,
        )

        blurred = small.scaled(
            rect.width(), rect.height(),
            Qt.IgnoreAspectRatio,
            Qt.SmoothTransformation,
        )

        painter = QPainter(blurred)
        painter.fillRect(0, 0, blurred.width(), blurred.height(),
                         QColor(20, 22, 28, 160))
        painter.end()

        return blurred

    except Exception as e:
        logger.warning(f"Failed to capture desktop for blur: {e}")
        return _fallback_background(rect.size())


def _fallback_background(size: QSize) -> QPixmap:
    """Create a solid dark background as fallback when screenshot fails."""
    pixmap = QPixmap(size)
    pixmap.fill(QColor(25, 27, 32))
    return pixmap


# ──────────────────────────────────────────────
# Form row helper
# ──────────────────────────────────────────────

def _make_form_row(label_text: str, widget: QWidget, hint: str = "") -> QHBoxLayout:
    """Create a standard form row with label, widget, and optional hint.

    Returns a QHBoxLayout containing the arranged widgets.
    """
    row = QHBoxLayout()
    lbl = QLabel(label_text)
    lbl.setStyleSheet("color: rgba(255,255,255,0.7); font-size: 12px; min-width: 120px;")
    lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    row.addWidget(lbl)
    row.addWidget(widget, 1)
    if hint:
        hint_lbl = QLabel(hint)
        hint_lbl.setObjectName("HintLabel")
        hint_lbl.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        row.addWidget(hint_lbl)
    return row


# ──────────────────────────────────────────────
# Collapsible group box
# ──────────────────────────────────────────────

class CollapsibleGroupBox(QGroupBox):
    """QGroupBox whose title strip toggles the body collapsed/expanded.

    Click the title to toggle; the title carries a ▶ (collapsed) / ▼
    (expanded) marker. Long [DEV] groups (random sleep, edge dive) start
    collapsed by default so the dialog stays within screen height.
    """

    def __init__(self, title: str, parent=None):
        super().__init__(title, parent)
        self._base_title = title
        self._collapsed = False
        self._update_title()

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def collapse(self) -> None:
        """Collapse now — call AFTER the body layout has been built (hidden
        children don't exist before then, so nothing would be hidden)."""
        if not self._collapsed:
            self.toggle()

    def toggle(self) -> None:
        self._collapsed = not self._collapsed
        for child in self.findChildren(QWidget):
            child.setVisible(not self._collapsed)
        self._update_title()

    def mousePressEvent(self, event) -> None:
        # Only the title strip toggles — the body keeps normal behavior
        if event.button() == Qt.LeftButton and event.position().y() <= self._title_height():
            self.toggle()
            return
        super().mousePressEvent(event)

    def _title_height(self) -> float:
        return self.fontMetrics().height() + 12.0

    def _update_title(self) -> None:
        self.setTitle(f"{'▶' if self._collapsed else '▼'} {self._base_title}")


# ──────────────────────────────────────────────
# Settings dialog
# ──────────────────────────────────────────────

class SettingsDialog(QDialog):
    """Frosted-glass settings dialog with tabbed pages.

    Usage:
        dialog = SettingsDialog(
            model_dir="frontend/models",  # relative to project root
            parent=pet_window,
        )
        if dialog.exec() == QDialog.Accepted:
            new_model_dir = dialog.model_dir()
    """

    def __init__(
        self,
        # Live2D settings
        model_dir: str = "",
        model_name: str = "default",
        always_on_top: bool = True,
        # LLM settings
        llm_engine: str = "ollama",
        llm_model: str = "qwen2.5:7b",
        llm_base_url: str = "http://localhost:11434/v1",
        llm_api_key: str = "",
        llm_character_name: str = "Pet",
        llm_personality: str = "friendly",
        llm_character_description: str = "",
        llm_user_identity: str = "主人",
        llm_max_tokens: int = 512,
        llm_temperature: float = 0.8,
        llm_max_history_messages: int = 20,
        llm_summarization: bool = True,
        # TTS/GSV settings
        tts_engine: str = "gptsovits",
        tts_gptsovits_api_url: str = "http://localhost:9880",
        tts_gptsovits_gpt_model_path: str = "",
        tts_gptsovits_sovits_model_path: str = "",
        tts_cosyvoice_api_url: str = "http://localhost:50000",
        tts_ref_audio_dir: str = "",
        tts_default_ref_audio: str = "default_reference.wav",
        tts_default_prompt_text: str = "",
        tts_default_prompt_lang: str = "zh",
        tts_text_lang: str = "auto",
        tts_top_k: int = 15,
        tts_top_p: float = 1.0,
        tts_temperature: float = 1.0,
        tts_speed_factor: float = 1.0,
        tts_text_split_method: str = "cut5",
        tts_seed: int = -1,
        tts_sample_rate: int = 24000,
        tts_streaming: bool = True,
        tts_streaming_mode: int = 1,
        tts_debug_audio_export: bool = False,
        # Monitor/Vision settings
        monitor_vision_api: str = "openai",
        monitor_vision_model: str = "gpt-4o-mini",
        monitor_vision_api_key: str = "",
        monitor_vision_api_base_url: str = "",
        monitor_screenshot_interval_s: float = 30.0,
        monitor_screenshot_quality: int = 80,
        monitor_screenshot_max_width: int = 1920,
        monitor_hw_poll_interval_s: float = 2.0,
        monitor_screenshot_enabled: bool = True,
        monitor_context_suggestion_enabled: bool = True,
        monitor_proactive_enabled: bool = True,
        monitor_proactive_interval_s: float = 300.0,
        monitor_proactive_button: bool = False,
        # Sleep settings ([DEV] — 调试/日常调节用)
        sleep_enabled: bool = True,
        sleep_check_interval_s: float = 1.0,
        sleep_idle_min_s: float = 120.0,
        sleep_probability: float = 0.5,
        sleep_min_s: float = 15.0,
        sleep_max_s: float = 180.0,
        wake_speech_enabled: bool = True,
        # Edge dive settings ([DEV] — 调试/日常调节用)
        dive_enabled: bool = True,
        dive_check_interval_s: float = 1.0,
        dive_interval_min_s: float = 300.0,
        dive_interval_max_s: float = 1200.0,
        dive_move_s: float = 2.5,
        dive_upright_s: float = 0.8,
        dive_offscreen_min_s: float = 15.0,
        dive_offscreen_max_s: float = 60.0,
        dive_idle_min_s: float = 15.0,
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)

        # ── Store settings ──
        self._model_dir = model_dir
        self._model_name = model_name
        self._always_on_top = always_on_top

        self._llm_engine = llm_engine
        self._llm_model = llm_model
        self._llm_base_url = llm_base_url
        self._llm_api_key = llm_api_key
        self._llm_character_name = llm_character_name
        self._llm_personality = llm_personality
        self._llm_character_description = llm_character_description
        self._llm_user_identity = llm_user_identity
        self._llm_max_tokens = llm_max_tokens
        self._llm_temperature = llm_temperature
        self._llm_max_history = llm_max_history_messages
        self._llm_summarization = llm_summarization

        self._tts_engine = tts_engine
        self._tts_gptsovits_api_url = tts_gptsovits_api_url
        self._tts_gptsovits_gpt_model_path = tts_gptsovits_gpt_model_path
        self._tts_gptsovits_sovits_model_path = tts_gptsovits_sovits_model_path
        self._tts_cosyvoice_api_url = tts_cosyvoice_api_url
        self._tts_ref_audio_dir = tts_ref_audio_dir
        self._tts_default_ref_audio = tts_default_ref_audio
        self._tts_default_prompt_text = tts_default_prompt_text
        self._tts_default_prompt_lang = tts_default_prompt_lang
        self._tts_text_lang = tts_text_lang
        self._tts_top_k = tts_top_k
        self._tts_top_p = tts_top_p
        self._tts_temperature = tts_temperature
        self._tts_speed_factor = tts_speed_factor
        self._tts_text_split_method = tts_text_split_method
        self._tts_seed = tts_seed
        self._tts_sample_rate = tts_sample_rate
        self._tts_streaming = tts_streaming
        self._tts_streaming_mode = tts_streaming_mode
        self._tts_debug_audio_export = tts_debug_audio_export

        self._monitor_vision_api = monitor_vision_api
        self._monitor_vision_model = monitor_vision_model
        self._monitor_vision_api_key = monitor_vision_api_key
        self._monitor_vision_api_base_url = monitor_vision_api_base_url
        self._monitor_screenshot_interval_s = monitor_screenshot_interval_s
        self._monitor_screenshot_quality = monitor_screenshot_quality
        self._monitor_screenshot_max_width = monitor_screenshot_max_width
        self._monitor_hw_poll_interval_s = monitor_hw_poll_interval_s
        self._monitor_screenshot_enabled = monitor_screenshot_enabled
        self._monitor_context_suggestion_enabled = monitor_context_suggestion_enabled
        self._monitor_proactive_enabled = monitor_proactive_enabled
        self._monitor_proactive_interval_s = monitor_proactive_interval_s
        self._monitor_proactive_button = monitor_proactive_button

        self._sleep_enabled = sleep_enabled
        self._sleep_check_interval_s = sleep_check_interval_s
        self._sleep_idle_min_s = sleep_idle_min_s
        self._sleep_probability = sleep_probability
        self._sleep_min_s = sleep_min_s
        self._sleep_max_s = sleep_max_s
        self._wake_speech_enabled = wake_speech_enabled

        self._dive_enabled = dive_enabled
        self._dive_check_interval_s = dive_check_interval_s
        self._dive_interval_min_s = dive_interval_min_s
        self._dive_interval_max_s = dive_interval_max_s
        self._dive_move_s = dive_move_s
        self._dive_upright_s = dive_upright_s
        self._dive_offscreen_min_s = dive_offscreen_min_s
        self._dive_offscreen_max_s = dive_offscreen_max_s
        self._dive_idle_min_s = dive_idle_min_s

        self._blurred_bg: Optional[QPixmap] = None

        # ── Window setup ──
        self.setWindowTitle("Live2D Pet — 设置 (Settings)")
        self.setObjectName("SettingsDialog")
        self.setFixedSize(540, 600)
        self.setWindowFlags(
            Qt.Dialog
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(STYLE)

        # ── Build UI ──
        self._build_ui()

        # ── Background capture state ──
        self._bg_captured = False

    # ──────────────────────────────────────────
    # Public API — Live2D
    # ──────────────────────────────────────────

    def model_dir(self) -> str:
        """Return the currently entered model directory path."""
        return self._model_dir_input.text().strip()

    def model_name(self) -> str:
        """Return the currently entered model name."""
        return self._model_name_input.text().strip()

    def always_on_top(self) -> bool:
        """Return the current always-on-top checkbox state."""
        return self._always_on_top_cb.isChecked()

    def resize_mode_requested(self) -> bool:
        """True if the user clicked "自由调整形象大小" (save & adjust)."""
        return self._resize_requested

    # ──────────────────────────────────────────
    # Public API — LLM
    # ──────────────────────────────────────────

    def llm_engine(self) -> str:
        return self._llm_engine_combo.currentData()

    def llm_model(self) -> str:
        return self._llm_model_input.text().strip()

    def llm_base_url(self) -> str:
        return self._llm_base_url_input.text().strip()

    def llm_api_key(self) -> str:
        return self._llm_api_key_input.text().strip()

    def llm_character_name(self) -> str:
        return self._llm_character_input.text().strip()

    def llm_personality(self) -> str:
        return self._llm_personality_combo.currentData()

    def llm_character_description(self) -> str:
        return self._llm_character_desc_edit.toPlainText().strip()

    def llm_user_identity(self) -> str:
        return self._llm_user_identity_input.text().strip()

    def llm_max_tokens(self) -> int:
        return self._llm_max_tokens_spin.value()

    def llm_temperature(self) -> float:
        return self._llm_temperature_spin.value()

    def llm_max_history_messages(self) -> int:
        return self._llm_max_history_spin.value()

    def llm_summarization(self) -> bool:
        return self._llm_summarization_cb.isChecked()

    # ──────────────────────────────────────────
    # Public API — TTS / GSV
    # ──────────────────────────────────────────

    def tts_engine(self) -> str:
        return self._tts_engine_combo.currentData()

    def tts_gptsovits_api_url(self) -> str:
        return self._tts_gptsovits_url_input.text().strip()

    def tts_gptsovits_gpt_model_path(self) -> str:
        return self._tts_gptsovits_gpt_model_input.text().strip()

    def tts_gptsovits_sovits_model_path(self) -> str:
        return self._tts_gptsovits_sovits_model_input.text().strip()

    def tts_cosyvoice_api_url(self) -> str:
        return self._tts_cosyvoice_url_input.text().strip()

    def tts_ref_audio_dir(self) -> str:
        return self._tts_ref_audio_dir_input.text().strip()

    def tts_default_ref_audio(self) -> str:
        return self._tts_default_ref_audio_input.text().strip()

    def tts_default_prompt_text(self) -> str:
        return self._tts_prompt_text_input.text().strip()

    def tts_default_prompt_lang(self) -> str:
        return self._tts_prompt_lang_combo.currentData()

    def tts_text_lang(self) -> str:
        return self._tts_text_lang_combo.currentData()

    def tts_top_k(self) -> int:
        return self._tts_top_k_spin.value()

    def tts_top_p(self) -> float:
        return self._tts_top_p_spin.value()

    def tts_temperature(self) -> float:
        return self._tts_temperature_spin.value()

    def tts_speed_factor(self) -> float:
        return self._tts_speed_factor_spin.value()

    def tts_text_split_method(self) -> str:
        return self._tts_text_split_method_combo.currentData()

    def tts_seed(self) -> int:
        return self._tts_seed_spin.value()

    def tts_sample_rate(self) -> int:
        return self._tts_sample_rate_combo.currentData()

    def tts_streaming(self) -> bool:
        return self._tts_streaming_cb.isChecked()

    def tts_streaming_mode(self) -> int:
        return self._tts_streaming_mode_combo.currentData()

    def tts_debug_audio_export(self) -> bool:
        return self._tts_debug_audio_cb.isChecked()

    # ──────────────────────────────────────────
    # Public API — Monitor / Vision
    # ──────────────────────────────────────────

    def vision_api(self) -> str:
        return self._monitor_vision_api_combo.currentData()

    def vision_model(self) -> str:
        return self._monitor_vision_model_input.text().strip()

    def vision_api_key(self) -> str:
        return self._monitor_vision_api_key_input.text().strip()

    def vision_api_base_url(self) -> str:
        return self._monitor_vision_base_url_input.text().strip()

    def screenshot_interval_s(self) -> float:
        return self._monitor_screenshot_interval_spin.value()

    def screenshot_quality(self) -> int:
        return self._monitor_screenshot_quality_spin.value()

    def screenshot_max_width(self) -> int:
        return self._monitor_screenshot_max_width_spin.value()

    def hw_poll_interval_s(self) -> float:
        return self._monitor_hw_poll_interval_spin.value()

    def screenshot_enabled(self) -> bool:
        return self._monitor_screenshot_enabled_cb.isChecked()

    def context_suggestion_enabled(self) -> bool:
        return self._monitor_context_suggestion_cb.isChecked()

    def proactive_enabled(self) -> bool:
        return self._monitor_proactive_enabled_cb.isChecked()

    def proactive_interval_s(self) -> float:
        return self._monitor_proactive_interval_spin.value()

    def proactive_button_enabled(self) -> bool:
        return self._monitor_proactive_button_cb.isChecked()

    def sleep_enabled(self) -> bool:
        return self._sleep_enabled_cb.isChecked()

    def sleep_check_interval_s(self) -> float:
        return self._sleep_check_interval_spin.value()

    def sleep_idle_min_s(self) -> float:
        return self._sleep_idle_min_spin.value()

    def sleep_probability(self) -> float:
        return self._sleep_probability_spin.value()

    def sleep_min_s(self) -> float:
        return self._sleep_min_spin.value()

    def sleep_max_s(self) -> float:
        return self._sleep_max_spin.value()

    def wake_speech_enabled(self) -> bool:
        return self._wake_speech_enabled_cb.isChecked()

    def dive_enabled(self) -> bool:
        return self._dive_enabled_cb.isChecked()

    def dive_check_interval_s(self) -> float:
        return self._dive_check_interval_spin.value()

    def dive_interval_min_s(self) -> float:
        return self._dive_interval_min_spin.value()

    def dive_interval_max_s(self) -> float:
        return self._dive_interval_max_spin.value()

    def dive_move_s(self) -> float:
        return self._dive_move_spin.value()

    def dive_upright_s(self) -> float:
        return self._dive_upright_spin.value()

    def dive_offscreen_min_s(self) -> float:
        return self._dive_offscreen_min_spin.value()

    def dive_offscreen_max_s(self) -> float:
        return self._dive_offscreen_max_spin.value()

    def dive_idle_min_s(self) -> float:
        return self._dive_idle_min_spin.value()

    # ──────────────────────────────────────────
    # Background blur
    # ──────────────────────────────────────────

    def showEvent(self, event) -> None:
        """Capture desktop blur when dialog is first shown."""
        super().showEvent(event)
        if not self._bg_captured:
            QTimer.singleShot(0, self._capture_background)

    def moveEvent(self, event) -> None:
        """Re-capture background if window is moved."""
        super().moveEvent(event)
        if self._bg_captured:
            QTimer.singleShot(0, self._capture_background)

    def _capture_background(self) -> None:
        """Capture and store the blurred desktop background."""
        geo = self.frameGeometry()
        blur_rect = QRect(geo.x() - 20, geo.y() - 20,
                          geo.width() + 40, geo.height() + 40)
        self._blurred_bg = _capture_desktop_blur(blur_rect, blur_radius=16)
        self._bg_captured = True
        self.update()

    def paintEvent(self, event) -> None:
        """Paint the blurred background and rounded border."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        rect = self.rect()

        if self._blurred_bg and not self._blurred_bg.isNull():
            src_rect = QRect(20, 20, rect.width(), rect.height())
            painter.drawPixmap(rect, self._blurred_bg, src_rect)
        else:
            painter.fillRect(rect, QColor(25, 27, 32, 220))

        # Slight inner highlight at top
        highlight = QColor(255, 255, 255, 12)
        painter.setPen(Qt.NoPen)
        painter.setBrush(highlight)
        painter.drawRoundedRect(0, 0, rect.width(), 1, 6, 6)

        painter.end()

    # ──────────────────────────────────────────
    # UI construction
    # ──────────────────────────────────────────

    def _build_ui(self) -> None:
        """Build the full tabbed settings UI."""
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(0)

        # ── Title bar ──
        title_bar = QHBoxLayout()
        title = QLabel("Live2D Pet 设置")
        title.setObjectName("TitleLabel")
        title_bar.addWidget(title)
        title_bar.addStretch()

        close_btn = QPushButton("\u2715")
        close_btn.setFixedSize(28, 28)
        close_btn.setStyleSheet("""
            QPushButton {
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 6px;
                color: rgba(255, 255, 255, 0.6);
                font-size: 14px;
                padding: 0px;
            }
            QPushButton:hover {
                background: rgba(220, 60, 60, 0.3);
                border: 1px solid rgba(220, 60, 60, 0.5);
                color: rgba(255, 255, 255, 0.9);
            }
        """)
        close_btn.clicked.connect(self.reject)
        title_bar.addWidget(close_btn)

        root.addLayout(title_bar)
        root.addSpacing(12)

        # ── Tab widget ──
        tabs = QTabWidget()

        tabs.addTab(self._build_live2d_tab(), "\U0001f3ad Live2D")
        tabs.addTab(self._build_llm_tab(), "\U0001f916 LLM")
        tabs.addTab(self._build_gsv_tab(), "\U0001f50a 语音 (TTS)")
        tabs.addTab(self._build_monitor_tab(), "\U0001f4f7 识图 (Vision)")

        root.addWidget(tabs)

        # ── Bottom buttons ──
        root.addSpacing(16)
        btn_row = QHBoxLayout()
        btn_row.addStretch()

        cancel_btn = QPushButton("取消 (Cancel)")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(cancel_btn)

        save_btn = QPushButton("保存 (Save)")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._on_save)
        btn_row.addWidget(save_btn)

        root.addLayout(btn_row)

    # ──────────────────────────────────────────
    # Live2D tab (functional)
    # ──────────────────────────────────────────

    def _build_live2d_tab(self) -> QWidget:
        """Build the Live2D settings tab with model path picker.

        Content sits in a QScrollArea (like the other tabs): the fixed
        540x600 dialog cannot fit every group at once — the [DEV]
        collapsible groups expand to ~300-430px each — so overflow must
        scroll instead of letting QBoxLayout crush the expanded groups
        (a crushed group renders as a blank box).
        """
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(12)

        # ── Model path ──
        model_group = QGroupBox("模型路径 (Model Path)")
        model_form = QFormLayout()
        model_form.setSpacing(10)

        dir_row = QHBoxLayout()
        self._model_dir_input = QLineEdit(self._model_dir)
        self._model_dir_input.setPlaceholderText("选择 Live2D 模型目录...")
        dir_row.addWidget(self._model_dir_input)

        browse_btn = QPushButton("浏览...")
        browse_btn.setObjectName("BrowseButton")
        browse_btn.clicked.connect(self._browse_model_dir)
        dir_row.addWidget(browse_btn)

        model_form.addRow("模型目录:", dir_row)

        self._model_name_input = QLineEdit(self._model_name)
        self._model_name_input.setPlaceholderText("default")
        model_form.addRow("模型名称:", self._model_name_input)

        model_group.setLayout(model_form)
        layout.addWidget(model_group)

        # ── Window behavior ──
        behavior_group = QGroupBox("窗口行为 (Window Behavior)")
        behavior_form = QFormLayout()
        behavior_form.setSpacing(10)

        self._always_on_top_cb = QCheckBox("始终置顶 (Always on Top)")
        self._always_on_top_cb.setChecked(self._always_on_top)
        behavior_form.addRow(self._always_on_top_cb)

        behavior_group.setLayout(behavior_form)
        layout.addWidget(behavior_group)

        # ── Random sleep ([DEV]) — collapsed by default ──
        sleep_group = CollapsibleGroupBox("随机睡眠 (Random Sleep) [DEV]")
        sleep_form = QFormLayout()
        sleep_form.setSpacing(10)

        self._sleep_enabled_cb = QCheckBox("启用随机睡眠")
        self._sleep_enabled_cb.setChecked(self._sleep_enabled)
        sleep_form.addRow(self._sleep_enabled_cb)

        self._sleep_check_interval_spin = QDoubleSpinBox()
        self._sleep_check_interval_spin.setRange(0.2, 30.0)
        self._sleep_check_interval_spin.setSingleStep(0.1)
        self._sleep_check_interval_spin.setDecimals(1)
        self._sleep_check_interval_spin.setValue(self._sleep_check_interval_s)
        sleep_form.addRow("检查间隔 (s):", self._sleep_check_interval_spin)

        self._sleep_idle_min_spin = QDoubleSpinBox()
        self._sleep_idle_min_spin.setRange(1.0, 3600.0)
        self._sleep_idle_min_spin.setSingleStep(5.0)
        self._sleep_idle_min_spin.setDecimals(1)
        self._sleep_idle_min_spin.setValue(self._sleep_idle_min_s)
        sleep_form.addRow("闲置多久入睡 (s):", self._sleep_idle_min_spin)

        self._sleep_probability_spin = QDoubleSpinBox()
        self._sleep_probability_spin.setRange(0.0, 1.0)
        self._sleep_probability_spin.setSingleStep(0.05)
        self._sleep_probability_spin.setDecimals(2)
        self._sleep_probability_spin.setValue(self._sleep_probability)
        sleep_form.addRow("入睡概率 (0-1):", self._sleep_probability_spin)

        self._sleep_min_spin = QDoubleSpinBox()
        self._sleep_min_spin.setRange(1.0, 3600.0)
        self._sleep_min_spin.setSingleStep(5.0)
        self._sleep_min_spin.setDecimals(0)
        self._sleep_min_spin.setValue(self._sleep_min_s)
        sleep_form.addRow("最短睡眠 (s):", self._sleep_min_spin)

        self._sleep_max_spin = QDoubleSpinBox()
        self._sleep_max_spin.setRange(1.0, 3600.0)
        self._sleep_max_spin.setSingleStep(5.0)
        self._sleep_max_spin.setDecimals(0)
        self._sleep_max_spin.setValue(self._sleep_max_s)
        sleep_form.addRow("最长睡眠 (s):", self._sleep_max_spin)

        self._wake_speech_enabled_cb = QCheckBox("惊醒时说话 (LLM 起床台词)")
        self._wake_speech_enabled_cb.setChecked(self._wake_speech_enabled)
        sleep_form.addRow(self._wake_speech_enabled_cb)

        sleep_group.setLayout(sleep_form)
        sleep_group.collapse()
        layout.addWidget(sleep_group)

        # ── Edge dive ([DEV]) — collapsed by default ──
        dive_group = CollapsibleGroupBox("边缘潜行 (Edge Dive) [DEV]")
        dive_form = QFormLayout()
        dive_form.setSpacing(10)

        self._dive_enabled_cb = QCheckBox("启用边缘潜行（跑出屏幕，稍后从随机边缘钻回）")
        self._dive_enabled_cb.setChecked(self._dive_enabled)
        dive_form.addRow(self._dive_enabled_cb)

        self._dive_check_interval_spin = QDoubleSpinBox()
        self._dive_check_interval_spin.setRange(0.2, 30.0)
        self._dive_check_interval_spin.setSingleStep(0.1)
        self._dive_check_interval_spin.setDecimals(1)
        self._dive_check_interval_spin.setValue(self._dive_check_interval_s)
        dive_form.addRow("检查间隔 (s):", self._dive_check_interval_spin)

        self._dive_interval_min_spin = QDoubleSpinBox()
        self._dive_interval_min_spin.setRange(10.0, 86400.0)
        self._dive_interval_min_spin.setSingleStep(60.0)
        self._dive_interval_min_spin.setDecimals(0)
        self._dive_interval_min_spin.setValue(self._dive_interval_min_s)
        dive_form.addRow("两次潜行最短间隔 (s):", self._dive_interval_min_spin)

        self._dive_interval_max_spin = QDoubleSpinBox()
        self._dive_interval_max_spin.setRange(10.0, 86400.0)
        self._dive_interval_max_spin.setSingleStep(60.0)
        self._dive_interval_max_spin.setDecimals(0)
        self._dive_interval_max_spin.setValue(self._dive_interval_max_s)
        dive_form.addRow("两次潜行最长间隔 (s):", self._dive_interval_max_spin)

        self._dive_move_spin = QDoubleSpinBox()
        self._dive_move_spin.setRange(0.2, 30.0)
        self._dive_move_spin.setSingleStep(0.1)
        self._dive_move_spin.setDecimals(1)
        self._dive_move_spin.setValue(self._dive_move_s)
        dive_form.addRow("跑出/钻回时长 (s):", self._dive_move_spin)

        self._dive_upright_spin = QDoubleSpinBox()
        self._dive_upright_spin.setRange(0.2, 30.0)
        self._dive_upright_spin.setSingleStep(0.1)
        self._dive_upright_spin.setDecimals(1)
        self._dive_upright_spin.setValue(self._dive_upright_s)
        dive_form.addRow("回正时长 (s):", self._dive_upright_spin)

        self._dive_offscreen_min_spin = QDoubleSpinBox()
        self._dive_offscreen_min_spin.setRange(1.0, 3600.0)
        self._dive_offscreen_min_spin.setSingleStep(5.0)
        self._dive_offscreen_min_spin.setDecimals(0)
        self._dive_offscreen_min_spin.setValue(self._dive_offscreen_min_s)
        dive_form.addRow("离屏最短 (s):", self._dive_offscreen_min_spin)

        self._dive_offscreen_max_spin = QDoubleSpinBox()
        self._dive_offscreen_max_spin.setRange(1.0, 3600.0)
        self._dive_offscreen_max_spin.setSingleStep(5.0)
        self._dive_offscreen_max_spin.setDecimals(0)
        self._dive_offscreen_max_spin.setValue(self._dive_offscreen_max_s)
        dive_form.addRow("离屏最长 (s):", self._dive_offscreen_max_spin)

        self._dive_idle_min_spin = QDoubleSpinBox()
        self._dive_idle_min_spin.setRange(0.0, 3600.0)
        self._dive_idle_min_spin.setSingleStep(5.0)
        self._dive_idle_min_spin.setDecimals(1)
        self._dive_idle_min_spin.setValue(self._dive_idle_min_s)
        dive_form.addRow("闲置多久才潜行 (s):", self._dive_idle_min_spin)

        dive_group.setLayout(dive_form)
        dive_group.collapse()
        layout.addWidget(dive_group)

        # ── Free-resize mode ──
        self._resize_requested = False  # set when the resize button is clicked
        resize_group = QGroupBox("形象大小 (Pet Size)")
        resize_form = QVBoxLayout()
        resize_form.setSpacing(8)

        resize_hint = QLabel(
            "点击后宠物窗口进入调节模式：在形象上滚动滚轮或拖拽右下角手柄"
            "调整大小，输入框上的“确定”按钮确认保存，Esc / 右键取消。"
        )
        resize_hint.setWordWrap(True)
        resize_hint.setStyleSheet("color: rgba(255, 255, 255, 160);")
        resize_form.addWidget(resize_hint)

        resize_btn = QPushButton("✂ 自由调整形象大小")
        resize_btn.setObjectName("PrimaryButton")
        resize_btn.clicked.connect(self._on_resize_mode_requested)
        resize_form.addWidget(resize_btn)

        resize_group.setLayout(resize_form)
        layout.addWidget(resize_group)

        layout.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page

    # ──────────────────────────────────────────
    # LLM tab (fully functional — Phase 3)
    # ──────────────────────────────────────────

    def _build_llm_tab(self) -> QWidget:
        """Build the LLM settings tab with all config fields enabled."""
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Scroll area for when content overflows
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(12)

        # ── 1. Provider settings ──
        provider_group = QGroupBox("LLM 提供商 (Provider)")
        provider_layout = QVBoxLayout()
        provider_layout.setSpacing(8)

        # Engine selector
        self._llm_engine_combo = QComboBox()
        for value, label in ENGINE_OPTIONS:
            self._llm_engine_combo.addItem(label, value)
        idx = self._llm_engine_combo.findData(self._llm_engine)
        if idx >= 0:
            self._llm_engine_combo.setCurrentIndex(idx)
        self._llm_engine_combo.currentIndexChanged.connect(self._on_engine_changed)
        provider_layout.addLayout(_make_form_row("引擎 (Engine):", self._llm_engine_combo))

        # Model
        self._llm_model_input = QLineEdit(self._llm_model)
        self._llm_model_input.setPlaceholderText("qwen2.5:7b")
        provider_layout.addLayout(_make_form_row("模型 (Model):", self._llm_model_input,
                                                  "如 qwen2.5:7b / gpt-4o-mini"))

        # Base URL
        self._llm_base_url_input = QLineEdit(self._llm_base_url)
        self._llm_base_url_input.setPlaceholderText("http://localhost:11434/v1")
        provider_layout.addLayout(_make_form_row("API 地址 (URL):", self._llm_base_url_input))

        # API Key
        self._llm_api_key_input = QLineEdit(self._llm_api_key)
        self._llm_api_key_input.setPlaceholderText("Ollama 本地无需填写")
        self._llm_api_key_input.setEchoMode(QLineEdit.Password)
        provider_layout.addLayout(_make_form_row("API Key:", self._llm_api_key_input,
                                                  "或设置环境变量 LIVE2DPET_LLM_API_KEY"))

        provider_group.setLayout(provider_layout)
        layout.addWidget(provider_group)

        # ── 2. Character & personality ──
        char_group = QGroupBox("角色设定 (Character)")
        char_layout = QVBoxLayout()
        char_layout.setSpacing(8)

        # Character name
        self._llm_character_input = QLineEdit(self._llm_character_name)
        self._llm_character_input.setPlaceholderText("Pet")
        char_layout.addLayout(_make_form_row("角色名称:", self._llm_character_input))

        # Personality selector
        self._llm_personality_combo = QComboBox()
        for value, label in PERSONALITY_OPTIONS:
            self._llm_personality_combo.addItem(label, value)
        idx = self._llm_personality_combo.findData(self._llm_personality)
        if idx >= 0:
            self._llm_personality_combo.setCurrentIndex(idx)
        char_layout.addLayout(_make_form_row("性格 (Personality):", self._llm_personality_combo))

        # Custom character description (overrides personality tone if non-empty)
        char_layout.addWidget(QLabel("人物设定 (Character Description):"))
        self._llm_character_desc_edit = QPlainTextEdit()
        self._llm_character_desc_edit.setPlaceholderText(
            "自定义角色描述，留空则使用上方性格模板。\n"
            "例：你是一只来自异世界的猫娘，穿越到现代..."
        )
        self._llm_character_desc_edit.setPlainText(self._llm_character_description)
        self._llm_character_desc_edit.setMaximumHeight(100)
        self._llm_character_desc_edit.setStyleSheet("""
            QPlainTextEdit {
                background: rgba(255, 255, 255, 0.06);
                border: 1px solid rgba(255, 255, 255, 0.12);
                border-radius: 4px;
                padding: 6px 10px;
                color: rgba(255, 255, 255, 0.9);
                font-size: 12px;
                selection-background-color: rgba(100, 180, 255, 0.3);
            }
            QPlainTextEdit:focus {
                border: 1px solid rgba(100, 180, 255, 0.5);
                background: rgba(255, 255, 255, 0.08);
            }
        """)
        char_layout.addWidget(self._llm_character_desc_edit)

        # User identity — how the LLM sees the person talking to it
        self._llm_user_identity_input = QLineEdit(self._llm_user_identity)
        self._llm_user_identity_input.setPlaceholderText("主人")
        char_layout.addLayout(_make_form_row("用户身份 (User Identity):",
                                             self._llm_user_identity_input,
                                             "如：主人 / 前辈 / 搭档"))

        char_group.setLayout(char_layout)
        layout.addWidget(char_group)

        # ── 3. Generation parameters ──
        gen_group = QGroupBox("生成参数 (Generation)")
        gen_layout = QVBoxLayout()
        gen_layout.setSpacing(8)

        # Temperature
        self._llm_temperature_spin = QDoubleSpinBox()
        self._llm_temperature_spin.setRange(0.0, 2.0)
        self._llm_temperature_spin.setSingleStep(0.05)
        self._llm_temperature_spin.setDecimals(2)
        self._llm_temperature_spin.setValue(self._llm_temperature)
        gen_layout.addLayout(_make_form_row("Temperature:", self._llm_temperature_spin,
                                             "越高越随机 (0~2)"))

        # Max tokens
        self._llm_max_tokens_spin = QSpinBox()
        self._llm_max_tokens_spin.setRange(64, 4096)
        self._llm_max_tokens_spin.setSingleStep(64)
        self._llm_max_tokens_spin.setValue(self._llm_max_tokens)
        gen_layout.addLayout(_make_form_row("Max Tokens:", self._llm_max_tokens_spin,
                                             "回复最大长度"))

        gen_group.setLayout(gen_layout)
        layout.addWidget(gen_group)

        # ── 4. Conversation history ──
        conv_group = QGroupBox("对话记忆 (Conversation)")
        conv_layout = QVBoxLayout()
        conv_layout.setSpacing(8)

        # Max history
        self._llm_max_history_spin = QSpinBox()
        self._llm_max_history_spin.setRange(4, 100)
        self._llm_max_history_spin.setSingleStep(2)
        self._llm_max_history_spin.setValue(self._llm_max_history)
        conv_layout.addLayout(_make_form_row("保留消息数:", self._llm_max_history_spin,
                                              "滑动窗口大小"))

        # Summarization toggle
        self._llm_summarization_cb = QCheckBox("自动摘要较早的对话 (避免上下文溢出)")
        self._llm_summarization_cb.setChecked(self._llm_summarization)
        conv_layout.addWidget(self._llm_summarization_cb)

        conv_group.setLayout(conv_layout)
        layout.addWidget(conv_group)

        layout.addStretch()

        # Put inner widget in scroll area
        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page

    # ──────────────────────────────────────────
    # TTS / GSV tab (fully functional)
    # ──────────────────────────────────────────

    def _build_gsv_tab(self) -> QWidget:
        """Build the TTS/Voice settings tab with engine-specific dynamic fields.

        - GPT-SoVITS: full settings (API URL, reference audio, audio output).
        - CosyVoice: API URL + "开发中" placeholder (engine is a stub).
        """
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(12)

        # ── 1. TTS Engine selector (always visible) ──
        engine_group = QGroupBox("语音引擎 (TTS Engine)")
        engine_layout = QVBoxLayout()
        engine_layout.setSpacing(8)

        self._tts_engine_combo = QComboBox()
        for value, label in TTS_ENGINE_OPTIONS:
            self._tts_engine_combo.addItem(label, value)
        idx = self._tts_engine_combo.findData(self._tts_engine)
        if idx >= 0:
            self._tts_engine_combo.setCurrentIndex(idx)
        self._tts_engine_combo.currentIndexChanged.connect(self._on_tts_engine_changed)
        engine_layout.addLayout(_make_form_row("引擎 (Engine):", self._tts_engine_combo))

        engine_group.setLayout(engine_layout)
        layout.addWidget(engine_group)

        # ── 2. GPT-SoVITS settings (visible when engine == "gptsovits") ──
        self._tts_gptsovits_widget = QWidget()
        gptsovits_layout = QVBoxLayout(self._tts_gptsovits_widget)
        gptsovits_layout.setContentsMargins(0, 0, 0, 0)
        gptsovits_layout.setSpacing(12)

        # GPT-SoVITS API URL
        gs_conn_group = QGroupBox("GPT-SoVITS 连接 (Connection)")
        gs_conn_layout = QVBoxLayout()
        gs_conn_layout.setSpacing(8)

        self._tts_gptsovits_url_input = QLineEdit(self._tts_gptsovits_api_url)
        self._tts_gptsovits_url_input.setPlaceholderText("http://localhost:9880")
        gs_conn_layout.addLayout(_make_form_row("API 地址:", self._tts_gptsovits_url_input,
                                                "GPT-SoVITS v2 服务地址"))

        # ── GPT model weights path ──
        gpt_model_label = QLabel("GPT 模型:")
        gpt_model_label.setStyleSheet("color: rgba(255,255,255,0.7); font-size: 12px; min-width: 120px;")
        gpt_model_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        gpt_model_row = QHBoxLayout()
        gpt_model_row.addWidget(gpt_model_label)
        self._tts_gptsovits_gpt_model_input = QLineEdit(self._tts_gptsovits_gpt_model_path)
        self._tts_gptsovits_gpt_model_input.setPlaceholderText("GPT_weights_v2/e15.ckpt")
        gpt_model_row.addWidget(self._tts_gptsovits_gpt_model_input, 1)
        gpt_browse_btn = QPushButton("浏览...")
        gpt_browse_btn.setObjectName("BrowseButton")
        gpt_browse_btn.clicked.connect(self._browse_gpt_model)
        gpt_model_row.addWidget(gpt_browse_btn)
        gpt_model_hint = QLabel("GPT 权重文件路径")
        gpt_model_hint.setObjectName("HintLabel")
        gpt_model_row.addWidget(gpt_model_hint)
        gs_conn_layout.addLayout(gpt_model_row)

        # ── SoVITS model weights path ──
        sovits_model_label = QLabel("SoVITS 模型:")
        sovits_model_label.setStyleSheet("color: rgba(255,255,255,0.7); font-size: 12px; min-width: 120px;")
        sovits_model_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        sovits_model_row = QHBoxLayout()
        sovits_model_row.addWidget(sovits_model_label)
        self._tts_gptsovits_sovits_model_input = QLineEdit(self._tts_gptsovits_sovits_model_path)
        self._tts_gptsovits_sovits_model_input.setPlaceholderText("SoVITS_weights_v2/e28s.pth")
        sovits_model_row.addWidget(self._tts_gptsovits_sovits_model_input, 1)
        sovits_browse_btn = QPushButton("浏览...")
        sovits_browse_btn.setObjectName("BrowseButton")
        sovits_browse_btn.clicked.connect(self._browse_sovits_model)
        sovits_model_row.addWidget(sovits_browse_btn)
        sovits_model_hint = QLabel("SoVITS 权重文件路径")
        sovits_model_hint.setObjectName("HintLabel")
        sovits_model_row.addWidget(sovits_model_hint)
        gs_conn_layout.addLayout(sovits_model_row)

        gs_conn_group.setLayout(gs_conn_layout)
        gptsovits_layout.addWidget(gs_conn_group)

        # Reference audio
        ref_group = QGroupBox("参考音频 (Reference Audio)")
        ref_layout = QVBoxLayout()
        ref_layout.setSpacing(8)

        ref_layout.addWidget(QLabel("音频目录 (Reference Audio Directory):"))

        dir_row = QHBoxLayout()
        self._tts_ref_audio_dir_input = QLineEdit(self._tts_ref_audio_dir)
        self._tts_ref_audio_dir_input.setPlaceholderText("gsv_backend/voices")
        dir_row.addWidget(self._tts_ref_audio_dir_input)

        self._tts_browse_ref_btn = QPushButton("浏览...")
        self._tts_browse_ref_btn.setObjectName("BrowseButton")
        self._tts_browse_ref_btn.clicked.connect(self._browse_ref_audio_dir)
        dir_row.addWidget(self._tts_browse_ref_btn)
        ref_layout.addLayout(dir_row)

        self._tts_default_ref_audio_input = QLineEdit(self._tts_default_ref_audio)
        self._tts_default_ref_audio_input.setPlaceholderText("default_reference.wav")
        ref_layout.addLayout(_make_form_row("默认参考音频:", self._tts_default_ref_audio_input,
                                             "目录下的文件名"))

        self._tts_prompt_text_input = QLineEdit(self._tts_default_prompt_text)
        self._tts_prompt_text_input.setPlaceholderText("参考音频对应的文本内容")
        ref_layout.addLayout(_make_form_row("参考文本:", self._tts_prompt_text_input,
                                              "参考音频说的内容"))

        self._tts_prompt_lang_combo = QComboBox()
        for value, label in TTS_LANG_OPTIONS:
            self._tts_prompt_lang_combo.addItem(label, value)
        idx = self._tts_prompt_lang_combo.findData(self._tts_default_prompt_lang)
        if idx >= 0:
            self._tts_prompt_lang_combo.setCurrentIndex(idx)
        ref_layout.addLayout(_make_form_row("参考语言:", self._tts_prompt_lang_combo,
                                             "参考音频中说的话属于什么语言"))

        self._tts_text_lang_combo = QComboBox()
        for value, label in TTS_LANG_OPTIONS:
            self._tts_text_lang_combo.addItem(label, value)
        idx = self._tts_text_lang_combo.findData(self._tts_text_lang)
        if idx >= 0:
            self._tts_text_lang_combo.setCurrentIndex(idx)
        ref_layout.addLayout(_make_form_row("目标语言:", self._tts_text_lang_combo,
                                             "要合成的文本语言, auto=让服务器自动识别"))

        ref_group.setLayout(ref_layout)
        gptsovits_layout.addWidget(ref_group)

        # Synthesis parameters (passed through to api_v2 /tts)
        synth_group = QGroupBox("合成参数 (Synthesis Parameters)")
        synth_layout = QVBoxLayout()
        synth_layout.setSpacing(8)

        self._tts_top_k_spin = QSpinBox()
        self._tts_top_k_spin.setRange(1, 100)
        self._tts_top_k_spin.setValue(self._tts_top_k)
        synth_layout.addLayout(_make_form_row("Top-k:", self._tts_top_k_spin,
                                               "采样候选数, 越小越稳定"))

        self._tts_top_p_spin = QDoubleSpinBox()
        self._tts_top_p_spin.setRange(0.0, 1.0)
        self._tts_top_p_spin.setDecimals(2)
        self._tts_top_p_spin.setSingleStep(0.05)
        self._tts_top_p_spin.setValue(self._tts_top_p)
        synth_layout.addLayout(_make_form_row("Top-p:", self._tts_top_p_spin,
                                               "核采样阈值, 越小越保守"))

        self._tts_temperature_spin = QDoubleSpinBox()
        self._tts_temperature_spin.setRange(0.1, 2.0)
        self._tts_temperature_spin.setDecimals(2)
        self._tts_temperature_spin.setSingleStep(0.05)
        self._tts_temperature_spin.setValue(self._tts_temperature)
        synth_layout.addLayout(_make_form_row("Temperature:", self._tts_temperature_spin,
                                               "采样温度, 越低越稳定"))

        self._tts_speed_factor_spin = QDoubleSpinBox()
        self._tts_speed_factor_spin.setRange(0.5, 2.0)
        self._tts_speed_factor_spin.setDecimals(2)
        self._tts_speed_factor_spin.setSingleStep(0.05)
        self._tts_speed_factor_spin.setValue(self._tts_speed_factor)
        synth_layout.addLayout(_make_form_row("全局语速:", self._tts_speed_factor_spin,
                                               "在情绪风格语速之上再乘的倍率"))

        self._tts_text_split_method_combo = QComboBox()
        for value, label in TTS_SPLIT_METHOD_OPTIONS:
            self._tts_text_split_method_combo.addItem(label, value)
        idx = self._tts_text_split_method_combo.findData(self._tts_text_split_method)
        if idx >= 0:
            self._tts_text_split_method_combo.setCurrentIndex(idx)
        synth_layout.addLayout(_make_form_row("切分方式:", self._tts_text_split_method_combo))

        self._tts_seed_spin = QSpinBox()
        self._tts_seed_spin.setRange(-1, 2147483647)
        self._tts_seed_spin.setValue(self._tts_seed)
        synth_layout.addLayout(_make_form_row("随机种子:", self._tts_seed_spin,
                                               "-1=每次随机, 固定值可复现结果"))

        synth_group.setLayout(synth_layout)
        gptsovits_layout.addWidget(synth_group)

        # Audio output
        audio_group = QGroupBox("音频输出 (Audio Output)")
        audio_layout = QVBoxLayout()
        audio_layout.setSpacing(8)

        self._tts_sample_rate_combo = QComboBox()
        for value, label in TTS_SAMPLE_RATE_OPTIONS:
            self._tts_sample_rate_combo.addItem(label, value)
        idx = self._tts_sample_rate_combo.findData(self._tts_sample_rate)
        if idx >= 0:
            self._tts_sample_rate_combo.setCurrentIndex(idx)
        audio_layout.addLayout(_make_form_row("采样率 (Sample Rate):", self._tts_sample_rate_combo))

        self._tts_streaming_cb = QCheckBox("启用流式传输 (Streaming)")
        self._tts_streaming_cb.setChecked(self._tts_streaming)
        audio_layout.addWidget(self._tts_streaming_cb)

        self._tts_streaming_mode_combo = QComboBox()
        for value, label in TTS_STREAMING_MODE_OPTIONS:
            self._tts_streaming_mode_combo.addItem(label, value)
        idx = self._tts_streaming_mode_combo.findData(self._tts_streaming_mode)
        if idx >= 0:
            self._tts_streaming_mode_combo.setCurrentIndex(idx)
        audio_layout.addLayout(_make_form_row("流式模式:", self._tts_streaming_mode_combo,
                                               "0=关闭, 1=最佳, 2=普通, 3=快速"))

        # Debug audio export
        self._tts_debug_audio_cb = QCheckBox("[dev] 每次输出后导出音频至 debug_audio 文件夹")
        self._tts_debug_audio_cb.setChecked(self._tts_debug_audio_export)
        audio_layout.addWidget(self._tts_debug_audio_cb)

        audio_group.setLayout(audio_layout)
        gptsovits_layout.addWidget(audio_group)

        gptsovits_layout.addStretch()
        layout.addWidget(self._tts_gptsovits_widget)

        # ── 3. CosyVoice placeholder (visible when engine == "cosyvoice") ──
        self._tts_cosyvoice_widget = QWidget()
        cosyvoice_layout = QVBoxLayout(self._tts_cosyvoice_widget)
        cosyvoice_layout.setContentsMargins(0, 0, 0, 0)
        cosyvoice_layout.setSpacing(12)

        cosy_conn_group = QGroupBox("CosyVoice 连接 (Connection)")
        cosy_conn_layout = QVBoxLayout()
        cosy_conn_layout.setSpacing(8)

        self._tts_cosyvoice_url_input = QLineEdit(self._tts_cosyvoice_api_url)
        self._tts_cosyvoice_url_input.setPlaceholderText("http://localhost:50000")
        cosy_conn_layout.addLayout(_make_form_row("API 地址:", self._tts_cosyvoice_url_input,
                                                   "CosyVoice 服务地址"))
        cosy_conn_group.setLayout(cosy_conn_layout)
        cosyvoice_layout.addWidget(cosy_conn_group)

        stub_label = QLabel("🚧 CosyVoice 语音合成功能开发中，敬请期待…")
        stub_label.setObjectName("StubLabel")
        stub_label.setAlignment(Qt.AlignCenter)
        stub_label.setStyleSheet("padding: 24px 0px; font-size: 14px;")
        cosyvoice_layout.addWidget(stub_label)

        cosyvoice_layout.addStretch()
        layout.addWidget(self._tts_cosyvoice_widget)

        layout.addStretch()

        # Apply initial visibility
        self._update_tts_widget_states()

        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page

    # ──────────────────────────────────────────
    # Monitor / Vision tab
    # ──────────────────────────────────────────

    def _build_monitor_tab(self) -> QWidget:
        """Build the Monitor/Vision settings tab (Phase 5 — functional).

        Note: monitor/vision settings take effect on the next backend
        start (backends read config.yaml at startup), consistent with
        the LLM settings.
        """
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Scroll area for when content overflows
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(4, 8, 4, 4)
        layout.setSpacing(12)

        # ── 1. Vision API ──
        vision_group = QGroupBox("视觉分析 (Vision API)")
        vision_layout = QVBoxLayout()
        vision_layout.setSpacing(8)

        self._monitor_vision_api_combo = QComboBox()
        for value, label in VISION_API_OPTIONS:
            self._monitor_vision_api_combo.addItem(label, value)
        idx = self._monitor_vision_api_combo.findData(self._monitor_vision_api)
        if idx >= 0:
            self._monitor_vision_api_combo.setCurrentIndex(idx)
        self._monitor_vision_api_combo.currentIndexChanged.connect(
            self._on_vision_api_changed
        )
        vision_layout.addLayout(
            _make_form_row("提供商 (API):", self._monitor_vision_api_combo)
        )

        self._monitor_vision_model_input = QLineEdit(self._monitor_vision_model)
        self._monitor_vision_model_input.setPlaceholderText("gpt-4o-mini")
        vision_layout.addLayout(
            _make_form_row("模型 (Model):", self._monitor_vision_model_input,
                           "如 gpt-4o-mini / qwen-vl-plus / claude-3-5-sonnet-latest")
        )

        self._monitor_vision_api_key_input = QLineEdit(self._monitor_vision_api_key)
        self._monitor_vision_api_key_input.setPlaceholderText("sk-...")
        self._monitor_vision_api_key_input.setEchoMode(QLineEdit.Password)
        vision_layout.addLayout(
            _make_form_row("API Key:", self._monitor_vision_api_key_input,
                           "或设置环境变量 LIVE2DPET_VISION_API_KEY")
        )

        self._monitor_vision_base_url_input = QLineEdit(self._monitor_vision_api_base_url)
        self._monitor_vision_base_url_input.setPlaceholderText(
            "留空使用提供商默认地址"
        )
        vision_layout.addLayout(
            _make_form_row("API 地址 (URL):", self._monitor_vision_base_url_input)
        )

        vision_group.setLayout(vision_layout)
        layout.addWidget(vision_group)

        # ── 2. Screenshot ──
        shot_group = QGroupBox("屏幕截图 (Screenshot)")
        shot_layout = QVBoxLayout()
        shot_layout.setSpacing(8)

        self._monitor_screenshot_enabled_cb = QCheckBox(
            "启用屏幕截图与视觉分析 (关闭即隐私硬开关)"
        )
        self._monitor_screenshot_enabled_cb.setChecked(self._monitor_screenshot_enabled)
        shot_layout.addWidget(self._monitor_screenshot_enabled_cb)

        self._monitor_screenshot_interval_spin = QDoubleSpinBox()
        self._monitor_screenshot_interval_spin.setRange(5.0, 3600.0)
        self._monitor_screenshot_interval_spin.setSingleStep(5.0)
        self._monitor_screenshot_interval_spin.setDecimals(1)
        self._monitor_screenshot_interval_spin.setValue(self._monitor_screenshot_interval_s)
        shot_layout.addLayout(
            _make_form_row("截图间隔 (s):", self._monitor_screenshot_interval_spin,
                           "每多少秒分析一次屏幕")
        )

        self._monitor_screenshot_quality_spin = QSpinBox()
        self._monitor_screenshot_quality_spin.setRange(10, 95)
        self._monitor_screenshot_quality_spin.setSingleStep(5)
        self._monitor_screenshot_quality_spin.setValue(self._monitor_screenshot_quality)
        shot_layout.addLayout(
            _make_form_row("JPEG 质量:", self._monitor_screenshot_quality_spin)
        )

        self._monitor_screenshot_max_width_spin = QSpinBox()
        self._monitor_screenshot_max_width_spin.setRange(320, 7680)
        self._monitor_screenshot_max_width_spin.setSingleStep(160)
        self._monitor_screenshot_max_width_spin.setValue(self._monitor_screenshot_max_width)
        shot_layout.addLayout(
            _make_form_row("最大宽度 (px):", self._monitor_screenshot_max_width_spin,
                           "发送前缩放，越小越省流量")
        )

        self._monitor_hw_poll_interval_spin = QDoubleSpinBox()
        self._monitor_hw_poll_interval_spin.setRange(0.5, 60.0)
        self._monitor_hw_poll_interval_spin.setSingleStep(0.5)
        self._monitor_hw_poll_interval_spin.setDecimals(1)
        self._monitor_hw_poll_interval_spin.setValue(self._monitor_hw_poll_interval_s)
        shot_layout.addLayout(
            _make_form_row("硬件轮询间隔 (s):", self._monitor_hw_poll_interval_spin,
                           "CPU/内存等统计广播周期")
        )

        shot_group.setLayout(shot_layout)
        layout.addWidget(shot_group)

        # ── 3. Proactive ambient comments ──
        proactive_group = QGroupBox("主动搭话 (Proactive)")
        proactive_layout = QVBoxLayout()
        proactive_layout.setSpacing(8)

        self._monitor_proactive_enabled_cb = QCheckBox(
            "允许宠物在空闲时主动说话（基于屏幕/硬件状态）"
        )
        self._monitor_proactive_enabled_cb.setChecked(self._monitor_proactive_enabled)
        proactive_layout.addWidget(self._monitor_proactive_enabled_cb)

        self._monitor_proactive_interval_spin = QDoubleSpinBox()
        self._monitor_proactive_interval_spin.setRange(60.0, 3600.0)
        self._monitor_proactive_interval_spin.setSingleStep(30.0)
        self._monitor_proactive_interval_spin.setDecimals(0)
        self._monitor_proactive_interval_spin.setValue(self._monitor_proactive_interval_s)
        proactive_layout.addLayout(
            _make_form_row("检查间隔 (s):", self._monitor_proactive_interval_spin,
                           "每多少秒评估一次是否搭话")
        )

        self._monitor_context_suggestion_cb = QCheckBox(
            "生成建议 (Suggestion) —— 视觉模型/规则给出评论建议"
        )
        self._monitor_context_suggestion_cb.setChecked(self._monitor_context_suggestion_enabled)
        proactive_layout.addWidget(self._monitor_context_suggestion_cb)

        self._monitor_proactive_button_cb = QCheckBox(
            "[DEV] 在聊天输入框下方显示'立即吐槽'按钮，点击立刻让 AI 吐槽一次"
        )
        self._monitor_proactive_button_cb.setChecked(self._monitor_proactive_button)
        proactive_layout.addWidget(self._monitor_proactive_button_cb)

        proactive_group.setLayout(proactive_layout)
        layout.addWidget(proactive_group)

        layout.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page

    # ──────────────────────────────────────────
    # Slots
    # ──────────────────────────────────────────

    def _browse_model_dir(self) -> None:
        """Open a directory chooser for the Live2D model directory."""
        start_dir = self._model_dir_input.text().strip()
        if not start_dir:
            start_dir = str(Path.cwd())

        directory = QFileDialog.getExistingDirectory(
            self,
            "选择 Live2D 模型目录 (Select Model Directory)",
            start_dir,
        )
        if directory:
            self._model_dir_input.setText(directory)
            logger.info(f"Model directory selected: {directory}")

    def _on_engine_changed(self, index: int) -> None:
        """Update defaults when LLM engine selection changes."""
        engine = self._llm_engine_combo.currentData()
        if engine == "ollama":
            self._llm_base_url_input.setText("http://localhost:11434/v1")
            self._llm_model_input.setText("qwen2.5:7b")
            self._llm_api_key_input.setPlaceholderText("Ollama 本地无需填写")
        elif engine == "openai":
            self._llm_base_url_input.setText("https://api.openai.com/v1")
            self._llm_model_input.setText("gpt-4o-mini")
            self._llm_api_key_input.setPlaceholderText("sk-...")
        elif engine == "openrouter":
            self._llm_base_url_input.setText("https://openrouter.ai/api/v1")
            self._llm_model_input.setText("openai/gpt-4o-mini")
            self._llm_api_key_input.setPlaceholderText("sk-or-...")

    def _on_vision_api_changed(self, index: int) -> None:
        """Update defaults when the vision API selection changes."""
        api = self._monitor_vision_api_combo.currentData()
        if api == "openai":
            self._monitor_vision_model_input.setText("gpt-4o-mini")
            self._monitor_vision_base_url_input.setText("https://api.openai.com/v1")
        elif api == "claude":
            self._monitor_vision_model_input.setText("claude-3-5-sonnet-latest")
            self._monitor_vision_base_url_input.setText("https://api.anthropic.com")
        elif api == "qwen":
            self._monitor_vision_model_input.setText("qwen-vl-plus")
            self._monitor_vision_base_url_input.setText(
                "https://dashscope.aliyuncs.com/compatible-mode/v1"
            )

    def _on_tts_engine_changed(self, index: int) -> None:
        """Update widget states when TTS engine selection changes."""
        self._update_tts_widget_states()

    def _update_tts_widget_states(self) -> None:
        """Show/hide TTS settings panels based on engine selection.

        - GPT-SoVITS: show full settings group (API URL, ref audio, audio output).
        - CosyVoice: show API URL + "开发中" placeholder (engine is a stub).
        """
        engine = self._tts_engine_combo.currentData()
        is_gptsovits = engine == "gptsovits"

        self._tts_gptsovits_widget.setVisible(is_gptsovits)
        self._tts_cosyvoice_widget.setVisible(not is_gptsovits)

    def _browse_ref_audio_dir(self) -> None:
        """Open a directory chooser for the reference audio directory."""
        start_dir = self._tts_ref_audio_dir_input.text().strip()
        if not start_dir:
            start_dir = str(Path.cwd())

        directory = QFileDialog.getExistingDirectory(
            self,
            "选择参考音频目录 (Select Reference Audio Directory)",
            start_dir,
        )
        if directory:
            self._tts_ref_audio_dir_input.setText(directory)
            logger.info(f"Reference audio directory selected: {directory}")

    def _browse_gpt_model(self) -> None:
        """Open a file chooser for the GPT model weights (.ckpt)."""
        start_path = self._tts_gptsovits_gpt_model_input.text().strip()
        if not start_path:
            start_path = str(Path.cwd())

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 GPT 模型权重 (Select GPT Model Weights)",
            start_path,
            "Model files (*.ckpt *.pt *.pth *.safetensors);;All files (*)",
        )
        if file_path:
            self._tts_gptsovits_gpt_model_input.setText(file_path)
            logger.info(f"GPT model path selected: {file_path}")

    def _browse_sovits_model(self) -> None:
        """Open a file chooser for the SoVITS model weights (.pth)."""
        start_path = self._tts_gptsovits_sovits_model_input.text().strip()
        if not start_path:
            start_path = str(Path.cwd())

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 SoVITS 模型权重 (Select SoVITS Model Weights)",
            start_path,
            "Model files (*.pth *.pt *.ckpt *.safetensors);;All files (*)",
        )
        if file_path:
            self._tts_gptsovits_sovits_model_input.setText(file_path)
            logger.info(f"SoVITS model path selected: {file_path}")

    def _on_resize_mode_requested(self) -> None:
        """Save the dialog settings, then enter free-resize mode after close.

        main.py checks ``resize_mode_requested()`` after exec() returns and
        enters the mode on the pet window (settings are applied as usual).
        """
        self._resize_requested = True
        self._on_save()

    def _on_save(self) -> None:
        """Validate and accept the dialog."""
        model_dir = self.model_dir()
        if model_dir and not Path(model_dir).exists():
            logger.warning(f"Model directory does not exist: {model_dir}")

        # Diagnostics must never abort the save: a getter rename (N4
        # cleanup: llm_max_history → llm_max_history_messages) previously
        # raised AttributeError here and silently blocked accept().
        try:
            self._log_saved_settings(model_dir)
        except Exception as e:
            logger.error(f"Failed to build settings-saved log: {e}")

        self.accept()

    def _log_saved_settings(self, model_dir: str) -> None:
        """Log the settings that are about to be persisted."""
        logger.info(
            f"Settings saved: "
            f"model_dir={model_dir}, model_name={self.model_name()}, "
            f"always_on_top={self.always_on_top()}, "
            f"llm_engine={self.llm_engine()}, llm_model={self.llm_model()}, "
            f"llm_personality={self.llm_personality()}, "
            f"llm_char_desc_len={len(self.llm_character_description())}, "
            f"llm_user_identity={self.llm_user_identity()}, "
            f"llm_temperature={self.llm_temperature()}, "
            f"llm_max_tokens={self.llm_max_tokens()}, "
            f"llm_max_history={self.llm_max_history_messages()}, "
            f"tts_engine={self.tts_engine()}, "
            f"tts_gpt_model={self.tts_gptsovits_gpt_model_path()}, "
            f"tts_sovits_model={self.tts_gptsovits_sovits_model_path()}, "
            f"tts_text_lang={self.tts_text_lang()}, "
            f"tts_top_k={self.tts_top_k()}, tts_top_p={self.tts_top_p()}, "
            f"tts_temperature={self.tts_temperature()}, "
            f"tts_speed_factor={self.tts_speed_factor()}, "
            f"tts_split_method={self.tts_text_split_method()}, "
            f"tts_seed={self.tts_seed()}, "
            f"tts_sample_rate={self.tts_sample_rate()}, "
            f"tts_streaming={self.tts_streaming()}, "
            f"tts_streaming_mode={self.tts_streaming_mode()}, "
            f"tts_debug_audio={self.tts_debug_audio_export()}, "
            f"vision_api={self.vision_api()}, vision_model={self.vision_model()}, "
            f"screenshot_interval={self.screenshot_interval_s()}, "
            f"screenshot_enabled={self.screenshot_enabled()}, "
            f"proactive_enabled={self.proactive_enabled()}, "
            f"proactive_interval={self.proactive_interval_s()}"
        )
        self.accept()
