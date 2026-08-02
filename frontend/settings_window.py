"""Settings dialog with frosted-glass (毛玻璃) effect.

Provides a tabbed settings UI with:
- Live2D model path picker (functional)
- LLM settings (functional — Phase 3)
- GSV/TTS settings (functional)
- Monitor/Vision settings (functional — Phase 5)

The frosted glass effect is achieved by capturing a screenshot of the
desktop behind the dialog, blurring it, and using it as the background.

The form itself is DATA-DRIVEN: every config field is declared once in the
module-level ``FIELDS`` table (a list of ``FieldSpec``), and the dialog
builds widgets / reads back values generically from that table. Adding a
new config field = one ``FieldSpec`` row; no getters, no hand-written
widget plumbing.
"""

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from PySide6.QtCore import Qt, QRect, QSize, QTimer
from PySide6.QtGui import QPainter, QPixmap, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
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

from shared.config import AppConfig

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

# Same look as the global STYLE line-edit rules, but for multi-line editors
PLAIN_TEXT_STYLE = """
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
# Declarative field table
# ──────────────────────────────────────────────

@dataclass
class FieldSpec:
    """One declarative row describing a single config field in the dialog.

    The dialog builds its widgets and reads values back entirely from this
    table — there are no per-field getters. ``key`` is the config field name
    on the section model (e.g. ``summarization_enabled`` on ``llm``), so
    ``collect_values()`` maps 1:1 back onto the config.
    """

    key: str                      # config field name within the section
    section: str                  # "frontend" | "llm" | "gsv" | "monitor"
    label: str                    # UI text (checkbox label for widget="bool")
    widget: str                   # "line"|"text"|"int"|"float"|"bool"|"combo"
    options: list | None = None   # combo: list of (data, label)
    hint: str = ""                # trailing hint text on the row
    min: float | None = None      # spin bounds
    max: float | None = None
    step: float | None = None     # spin single-step (decimals derived from it)
    decimals: int | None = None   # explicit spin decimals override (else derived from step)
    placeholder: str = ""
    secret: bool = False          # password echo
    browse: str | None = None     # "dir" | "ckpt" | "sovits" → 浏览… button
    group: str = ""               # QGroupBox title; consecutive same-group rows share one
    tab: str = ""                 # "live2d" | "llm" | "gsv" | "monitor"
    collapsible: bool = False     # [DEV] groups start collapsed (declare on first row of group)
    label_above: bool = False     # label sits above the widget (multi-line editors)
    container: str = ""           # gsv engine panels: "gptsovits" | "cosyvoice"
    hook: str | None = None       # combo linkage: "on_engine_changed" | "on_vision_api_changed" | "tts_engine"


def _step_decimals(step: float) -> int:
    """Decimal places implied by a spin step (0.05 → 2, 5.0 → 0)."""
    text = f"{step:g}"
    return len(text.split(".")[1]) if "." in text else 0


# Every editable config field, in UI order (declaration order within each
# tab == widget order; consecutive rows with the same ``group`` share one
# group box). 64 fields total — matches the config models 1:1.
FIELDS: list[FieldSpec] = [
    # ── Live2D tab ──
    FieldSpec("model_dir", "frontend", "模型目录:", "line",
              browse="dir", placeholder="选择 Live2D 模型目录...",
              group="模型路径 (Model Path)", tab="live2d"),
    FieldSpec("model_name", "frontend", "模型名称:", "line",
              placeholder="default",
              group="模型路径 (Model Path)", tab="live2d"),
    FieldSpec("always_on_top", "frontend", "始终置顶 (Always on Top)", "bool",
              group="窗口行为 (Window Behavior)", tab="live2d"),

    FieldSpec("sleep_enabled", "frontend", "启用随机睡眠", "bool",
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d", collapsible=True),
    FieldSpec("sleep_check_interval_s", "frontend", "检查间隔 (s):", "float",
              min=0.2, max=30.0, step=0.1, decimals=1,
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d"),
    FieldSpec("sleep_idle_min_s", "frontend", "闲置多久入睡 (s):", "float",
              min=1.0, max=3600.0, step=5.0, decimals=1,
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d"),
    FieldSpec("sleep_probability", "frontend", "入睡概率 (0-1):", "float",
              min=0.0, max=1.0, step=0.05, decimals=2,
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d"),
    FieldSpec("sleep_min_s", "frontend", "最短睡眠 (s):", "float",
              min=1.0, max=3600.0, step=5.0, decimals=0,
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d"),
    FieldSpec("sleep_max_s", "frontend", "最长睡眠 (s):", "float",
              min=1.0, max=3600.0, step=5.0, decimals=0,
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d"),
    FieldSpec("wake_speech_enabled", "frontend", "惊醒时说话 (LLM 起床台词)", "bool",
              group="随机睡眠 (Random Sleep) [DEV]", tab="live2d"),

    FieldSpec("dive_enabled", "frontend", "启用边缘潜行（跑出屏幕，稍后从随机边缘钻回）", "bool",
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d", collapsible=True),
    FieldSpec("dive_check_interval_s", "frontend", "检查间隔 (s):", "float",
              min=0.2, max=30.0, step=0.1, decimals=1,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_interval_min_s", "frontend", "两次潜行最短间隔 (s):", "float",
              min=10.0, max=86400.0, step=60.0, decimals=0,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_interval_max_s", "frontend", "两次潜行最长间隔 (s):", "float",
              min=10.0, max=86400.0, step=60.0, decimals=0,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_move_s", "frontend", "跑出/钻回时长 (s):", "float",
              min=0.2, max=30.0, step=0.1, decimals=1,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_upright_s", "frontend", "回正时长 (s):", "float",
              min=0.2, max=30.0, step=0.1, decimals=1,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_offscreen_min_s", "frontend", "离屏最短 (s):", "float",
              min=1.0, max=3600.0, step=5.0, decimals=0,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_offscreen_max_s", "frontend", "离屏最长 (s):", "float",
              min=1.0, max=3600.0, step=5.0, decimals=0,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),
    FieldSpec("dive_idle_min_s", "frontend", "闲置多久才潜行 (s):", "float",
              min=0.0, max=3600.0, step=5.0, decimals=1,
              group="边缘潜行 (Edge Dive) [DEV]", tab="live2d"),

    # ── LLM tab ──
    FieldSpec("engine", "llm", "引擎 (Engine):", "combo",
              options=ENGINE_OPTIONS, hook="on_engine_changed",
              group="LLM 提供商 (Provider)", tab="llm"),
    FieldSpec("model", "llm", "模型 (Model):", "line",
              placeholder="qwen2.5:7b", hint="如 qwen2.5:7b / gpt-4o-mini",
              group="LLM 提供商 (Provider)", tab="llm"),
    FieldSpec("base_url", "llm", "API 地址 (URL):", "line",
              placeholder="http://localhost:11434/v1",
              group="LLM 提供商 (Provider)", tab="llm"),
    FieldSpec("api_key", "llm", "API Key:", "line",
              secret=True, placeholder="Ollama 本地无需填写",
              hint="或设置环境变量 LIVE2DPET_LLM_API_KEY",
              group="LLM 提供商 (Provider)", tab="llm"),

    FieldSpec("character_name", "llm", "角色名称:", "line",
              placeholder="Pet",
              group="角色设定 (Character)", tab="llm"),
    FieldSpec("personality", "llm", "性格 (Personality):", "combo",
              options=PERSONALITY_OPTIONS,
              group="角色设定 (Character)", tab="llm"),
    FieldSpec("character_description", "llm", "人物设定 (Character Description):", "text",
              label_above=True,
              placeholder="自定义角色描述，留空则使用上方性格模板。\n"
                          "例：你是一只来自异世界的猫娘，穿越到现代...",
              group="角色设定 (Character)", tab="llm"),
    FieldSpec("user_identity", "llm", "用户身份 (User Identity):", "line",
              placeholder="主人", hint="如：主人 / 前辈 / 搭档",
              group="角色设定 (Character)", tab="llm"),

    FieldSpec("temperature", "llm", "Temperature:", "float",
              min=0.0, max=2.0, step=0.05, decimals=2, hint="越高越随机 (0~2)",
              group="生成参数 (Generation)", tab="llm"),
    FieldSpec("max_tokens", "llm", "Max Tokens:", "int",
              min=64, max=4096, step=64, hint="回复最大长度",
              group="生成参数 (Generation)", tab="llm"),

    FieldSpec("max_history_messages", "llm", "保留消息数:", "int",
              min=4, max=100, step=2, hint="滑动窗口大小",
              group="对话记忆 (Conversation)", tab="llm"),
    FieldSpec("summarization_enabled", "llm", "自动摘要较早的对话 (避免上下文溢出)", "bool",
              group="对话记忆 (Conversation)", tab="llm"),

    # ── TTS / GSV tab ──
    FieldSpec("engine", "gsv", "引擎 (Engine):", "combo",
              options=TTS_ENGINE_OPTIONS, hook="tts_engine",
              group="语音引擎 (TTS Engine)", tab="gsv"),

    FieldSpec("gptsovits_api_url", "gsv", "API 地址:", "line",
              placeholder="http://localhost:9880", hint="GPT-SoVITS v2 服务地址",
              group="GPT-SoVITS 连接 (Connection)", tab="gsv", container="gptsovits"),
    FieldSpec("gptsovits_gpt_model_path", "gsv", "GPT 模型:", "line",
              browse="ckpt", placeholder="GPT_weights_v2/e15.ckpt", hint="GPT 权重文件路径",
              group="GPT-SoVITS 连接 (Connection)", tab="gsv", container="gptsovits"),
    FieldSpec("gptsovits_sovits_model_path", "gsv", "SoVITS 模型:", "line",
              browse="sovits", placeholder="SoVITS_weights_v2/e28s.pth", hint="SoVITS 权重文件路径",
              group="GPT-SoVITS 连接 (Connection)", tab="gsv", container="gptsovits"),

    FieldSpec("ref_audio_dir", "gsv", "参考音频目录:", "line",
              browse="dir", placeholder="gsv_backend/voices",
              group="参考音频 (Reference Audio)", tab="gsv", container="gptsovits"),
    FieldSpec("default_ref_audio", "gsv", "默认参考音频:", "line",
              placeholder="default_reference.wav", hint="目录下的文件名",
              group="参考音频 (Reference Audio)", tab="gsv", container="gptsovits"),
    FieldSpec("default_prompt_text", "gsv", "参考文本:", "line",
              placeholder="参考音频对应的文本内容", hint="参考音频说的内容",
              group="参考音频 (Reference Audio)", tab="gsv", container="gptsovits"),
    FieldSpec("default_prompt_lang", "gsv", "参考语言:", "combo",
              options=TTS_LANG_OPTIONS, hint="参考音频中说的话属于什么语言",
              group="参考音频 (Reference Audio)", tab="gsv", container="gptsovits"),
    FieldSpec("text_lang", "gsv", "目标语言:", "combo",
              options=TTS_LANG_OPTIONS, hint="要合成的文本语言, auto=让服务器自动识别",
              group="参考音频 (Reference Audio)", tab="gsv", container="gptsovits"),

    FieldSpec("top_k", "gsv", "Top-k:", "int",
              min=1, max=100, hint="采样候选数, 越小越稳定",
              group="合成参数 (Synthesis Parameters)", tab="gsv", container="gptsovits"),
    FieldSpec("top_p", "gsv", "Top-p:", "float",
              min=0.0, max=1.0, step=0.05, decimals=2, hint="核采样阈值, 越小越保守",
              group="合成参数 (Synthesis Parameters)", tab="gsv", container="gptsovits"),
    FieldSpec("temperature", "gsv", "Temperature:", "float",
              min=0.1, max=2.0, step=0.05, decimals=2, hint="采样温度, 越低越稳定",
              group="合成参数 (Synthesis Parameters)", tab="gsv", container="gptsovits"),
    FieldSpec("speed_factor", "gsv", "全局语速:", "float",
              min=0.5, max=2.0, step=0.05, decimals=2, hint="在情绪风格语速之上再乘的倍率",
              group="合成参数 (Synthesis Parameters)", tab="gsv", container="gptsovits"),
    FieldSpec("text_split_method", "gsv", "切分方式:", "combo",
              options=TTS_SPLIT_METHOD_OPTIONS,
              group="合成参数 (Synthesis Parameters)", tab="gsv", container="gptsovits"),
    FieldSpec("seed", "gsv", "随机种子:", "int",
              min=-1, max=2147483647, hint="-1=每次随机, 固定值可复现结果",
              group="合成参数 (Synthesis Parameters)", tab="gsv", container="gptsovits"),

    FieldSpec("sample_rate", "gsv", "采样率 (Sample Rate):", "combo",
              options=TTS_SAMPLE_RATE_OPTIONS,
              group="音频输出 (Audio Output)", tab="gsv", container="gptsovits"),
    FieldSpec("streaming", "gsv", "启用流式传输 (Streaming)", "bool",
              group="音频输出 (Audio Output)", tab="gsv", container="gptsovits"),
    FieldSpec("streaming_mode", "gsv", "流式模式:", "combo",
              options=TTS_STREAMING_MODE_OPTIONS, hint="0=关闭, 1=最佳, 2=普通, 3=快速",
              group="音频输出 (Audio Output)", tab="gsv", container="gptsovits"),
    FieldSpec("debug_audio_export", "gsv", "[dev] 每次输出后导出音频至 debug_audio 文件夹", "bool",
              group="音频输出 (Audio Output)", tab="gsv", container="gptsovits"),

    FieldSpec("cosyvoice_api_url", "gsv", "API 地址:", "line",
              placeholder="http://localhost:50000", hint="CosyVoice 服务地址",
              group="CosyVoice 连接 (Connection)", tab="gsv", container="cosyvoice"),

    # ── Monitor / Vision tab ──
    FieldSpec("vision_api", "monitor", "提供商 (API):", "combo",
              options=VISION_API_OPTIONS, hook="on_vision_api_changed",
              group="视觉分析 (Vision API)", tab="monitor"),
    FieldSpec("vision_model", "monitor", "模型 (Model):", "line",
              placeholder="gpt-4o-mini", hint="如 gpt-4o-mini / qwen-vl-plus / claude-3-5-sonnet-latest",
              group="视觉分析 (Vision API)", tab="monitor"),
    FieldSpec("vision_api_key", "monitor", "API Key:", "line",
              secret=True, placeholder="sk-...",
              hint="或设置环境变量 LIVE2DPET_VISION_API_KEY",
              group="视觉分析 (Vision API)", tab="monitor"),
    FieldSpec("vision_api_base_url", "monitor", "API 地址 (URL):", "line",
              placeholder="留空使用提供商默认地址",
              group="视觉分析 (Vision API)", tab="monitor"),

    FieldSpec("screenshot_enabled", "monitor", "启用屏幕截图与视觉分析 (关闭即隐私硬开关)", "bool",
              group="屏幕截图 (Screenshot)", tab="monitor"),
    FieldSpec("screenshot_interval_s", "monitor", "截图间隔 (s):", "float",
              min=5.0, max=3600.0, step=5.0, decimals=1, hint="每多少秒分析一次屏幕",
              group="屏幕截图 (Screenshot)", tab="monitor"),
    FieldSpec("screenshot_quality", "monitor", "JPEG 质量:", "int",
              min=10, max=95, step=5,
              group="屏幕截图 (Screenshot)", tab="monitor"),
    FieldSpec("screenshot_max_width", "monitor", "最大宽度 (px):", "int",
              min=320, max=7680, step=160, hint="发送前缩放，越小越省流量",
              group="屏幕截图 (Screenshot)", tab="monitor"),
    FieldSpec("hw_poll_interval_s", "monitor", "硬件轮询间隔 (s):", "float",
              min=0.5, max=60.0, step=0.5, decimals=1, hint="CPU/内存等统计广播周期",
              group="屏幕截图 (Screenshot)", tab="monitor"),

    FieldSpec("proactive_enabled", "monitor", "允许宠物在空闲时主动说话（基于屏幕/硬件状态）", "bool",
              group="主动搭话 (Proactive)", tab="monitor"),
    FieldSpec("proactive_interval_s", "monitor", "检查间隔 (s):", "float",
              min=60.0, max=3600.0, step=30.0, decimals=0, hint="每多少秒评估一次是否搭话",
              group="主动搭话 (Proactive)", tab="monitor"),
    FieldSpec("context_suggestion_enabled", "monitor", "生成建议 (Suggestion) —— 视觉模型/规则给出评论建议", "bool",
              group="主动搭话 (Proactive)", tab="monitor"),
    FieldSpec("dev_proactive_button", "monitor", "[DEV] 在聊天输入框下方显示'立即吐槽'按钮，点击立刻让 AI 吐槽一次", "bool",
              group="主动搭话 (Proactive)", tab="monitor"),
]

assert len(FIELDS) == 64, f"FIELDS must declare exactly 64 config fields, got {len(FIELDS)}"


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
# Group accumulation helper
# ──────────────────────────────────────────────

class _GroupBuilder:
    """Accumulates FieldSpec rows into consecutive QGroupBoxes.

    Consecutive rows with the same ``group`` share one box; a ``container``
    change (gsv tab) routes rows into a named panel QWidget so the TTS
    engine selector can show/hide whole panels.
    """

    def __init__(self, root_layout: QVBoxLayout):
        self._root = root_layout
        self._current_group: Optional[tuple[Optional[QGroupBox], QVBoxLayout, str]] = None
        self._current_container = ""
        self.container_widgets: dict[str, QWidget] = {}

    def add(self, spec: FieldSpec, widget: QWidget) -> None:
        """Route one field's widget into the right group/container."""
        if spec.container != self._current_container:
            self.close_group()
            self._current_container = spec.container
        if self._current_group is None or self._current_group[2] != spec.group:
            self.close_group()
            if spec.group:
                box = (
                    CollapsibleGroupBox(spec.group)
                    if spec.collapsible
                    else QGroupBox(spec.group)
                )
                body = QVBoxLayout()
                body.setSpacing(8)
                box.setLayout(body)
                self._target_layout().addWidget(box)
                self._current_group = (box, body, spec.group)
            else:
                # Rows without a group go straight into the page layout
                self._current_group = (None, self._target_layout(), "")

        body = self._current_group[1]
        if spec.widget == "bool":
            body.addWidget(widget)
        elif spec.label_above:
            body.addWidget(QLabel(spec.label))
            body.addWidget(widget)
        else:
            body.addLayout(_make_form_row(spec.label, widget, spec.hint))

    def _target_layout(self) -> QVBoxLayout:
        if self._current_container:
            container = self.container_widgets.get(self._current_container)
            if container is None:
                container = QWidget()
                lay = QVBoxLayout(container)
                lay.setContentsMargins(0, 0, 0, 0)
                lay.setSpacing(12)
                self._root.addWidget(container)
                self.container_widgets[self._current_container] = container
            return container.layout()
        return self._root

    def close_group(self) -> None:
        """Close the open group. CollapsibleGroupBox rows (the [DEV] groups)
        start collapsed — collapse() must run now that the body exists."""
        if self._current_group is None:
            return
        box = self._current_group[0]
        self._current_group = None
        if isinstance(box, CollapsibleGroupBox):
            box.collapse()


# ──────────────────────────────────────────────
# Settings dialog
# ──────────────────────────────────────────────

class SettingsDialog(QDialog):
    """Frosted-glass settings dialog with tabbed pages.

    Data-driven: the widget tree is built from the module-level ``FIELDS``
    table. Values are read back via ``collect_values()`` (a nested
    {section: {key: value}} dict mapping 1:1 onto the config models) —
    there are no per-field getters anymore.
    """

    def __init__(self, config: AppConfig, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._config = config
        self._widgets: dict[str, QWidget] = {}
        self._tts_panels: dict[str, QWidget] = {}
        self._resize_requested = False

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
    # Value read-back (replaces the old per-field getters)
    # ──────────────────────────────────────────

    def _value(self, spec: FieldSpec) -> Any:
        """Current config value backing a field."""
        return getattr(getattr(self._config, spec.section), spec.key)

    def collect_values(self) -> dict[str, dict[str, Any]]:
        """Read every field from its widget: {section: {config_key: value}}.

        Keys map 1:1 onto the config models, so the caller (SettingsHandler)
        can write them straight back with ``setattr(config.<section>, key, value)``.
        """
        values: dict[str, dict[str, Any]] = {}
        for spec in FIELDS:
            values.setdefault(spec.section, {})[spec.key] = self._read(spec)
        return values

    def _read(self, spec: FieldSpec) -> Any:
        widget = self._widgets[f"{spec.section}.{spec.key}"]
        if spec.widget == "bool":
            return widget.isChecked()
        if spec.widget == "combo":
            return widget.currentData()
        if spec.widget == "text":
            return widget.toPlainText().strip()
        if spec.widget in ("int", "float"):
            return widget.value()
        return widget.text().strip()

    def resize_mode_requested(self) -> bool:
        """True if the user clicked "自由调整形象大小" (save & adjust)."""
        return self._resize_requested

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

        close_btn = QPushButton("✕")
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
        tabs.addTab(self._build_tab("live2d"), "\U0001f3ad Live2D")
        tabs.addTab(self._build_tab("llm"), "\U0001f916 LLM")
        tabs.addTab(self._build_tab("gsv"), "\U0001f50a 语音 (TTS)")
        tabs.addTab(self._build_tab("monitor"), "\U0001f4f7 识图 (Vision)")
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

    def _build_tab(self, tab_name: str) -> QWidget:
        """Build one tab's page from the FIELDS table.

        Content sits in a QScrollArea (like all tabs): the fixed 540x600
        dialog cannot fit every group at once — the [DEV] collapsible
        groups expand to ~300-430px each — so overflow must scroll instead
        of letting QBoxLayout crush the expanded groups (a crushed group
        renders as a blank box).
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

        builder = _GroupBuilder(layout)
        for spec in FIELDS:
            if spec.tab != tab_name:
                continue
            builder.add(spec, self._build_field(spec))
        builder.close_group()

        if tab_name == "gsv":
            # CosyVoice panel ends with the "开发中" stub banner
            cosy_panel = builder.container_widgets.get("cosyvoice")
            if cosy_panel is not None:
                stub = QLabel("🚧 CosyVoice 语音合成功能开发中，敬请期待…")
                stub.setObjectName("StubLabel")
                stub.setAlignment(Qt.AlignCenter)
                stub.setStyleSheet("padding: 24px 0px; font-size: 14px;")
                cosy_panel.layout().addWidget(stub)
            self._tts_panels = builder.container_widgets
            # Apply initial visibility
            self._update_tts_widget_states()

        if tab_name == "live2d":
            layout.addWidget(self._build_resize_group())

        layout.addStretch()

        scroll.setWidget(inner)
        outer.addWidget(scroll)
        return page

    def _build_resize_group(self) -> QGroupBox:
        """Free-resize mode group (button + hint — not a config field)."""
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
        return resize_group

    # ──────────────────────────────────────────
    # Field widget factory
    # ──────────────────────────────────────────

    def _build_field(self, spec: FieldSpec) -> QWidget:
        """Create the widget for one field spec, initialized from config.

        Registers the VALUE widget under the section-qualified key
        (config field names repeat across sections — llm.engine vs
        gsv.engine) and returns what goes into the layout (a browse
        field returns an edit+button container wrapping the edit).
        """
        key = f"{spec.section}.{spec.key}"

        if spec.widget == "bool":
            cb = QCheckBox(spec.label)
            cb.setChecked(bool(self._value(spec)))
            self._widgets[key] = cb
            return cb

        if spec.widget == "combo":
            combo = QComboBox()
            for data, label in spec.options or []:
                combo.addItem(label, data)
            idx = combo.findData(self._value(spec))
            if idx >= 0:
                combo.setCurrentIndex(idx)
            self._apply_hook(spec, combo)
            self._widgets[key] = combo
            return combo

        if spec.widget == "int":
            spin = QSpinBox()
            if spec.min is not None:
                spin.setRange(int(spec.min), int(spec.max))
            if spec.step:
                spin.setSingleStep(int(spec.step))
            spin.setValue(int(self._value(spec)))
            self._widgets[key] = spin
            return spin

        if spec.widget == "float":
            spin = QDoubleSpinBox()
            if spec.min is not None:
                spin.setRange(spec.min, spec.max)
            if spec.step:
                spin.setSingleStep(spec.step)
            decimals = spec.decimals if spec.decimals is not None else _step_decimals(spec.step or 0.1)
            spin.setDecimals(decimals)
            spin.setValue(float(self._value(spec)))
            self._widgets[key] = spin
            return spin

        if spec.widget == "text":
            edit = QPlainTextEdit()
            edit.setPlainText(str(self._value(spec)))
            edit.setPlaceholderText(spec.placeholder)
            edit.setMaximumHeight(100)
            edit.setStyleSheet(PLAIN_TEXT_STYLE)
            self._widgets[key] = edit
            return edit

        # widget == "line"
        edit = QLineEdit(str(self._value(spec)))
        edit.setPlaceholderText(spec.placeholder)
        if spec.secret:
            edit.setEchoMode(QLineEdit.Password)
        self._widgets[key] = edit
        if spec.browse:
            container = QWidget()
            row = QHBoxLayout(container)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(6)
            row.addWidget(edit, 1)
            browse_btn = QPushButton("浏览...")
            browse_btn.setObjectName("BrowseButton")
            browse_btn.clicked.connect(lambda: self._browse(spec))
            row.addWidget(browse_btn)
            return container
        return edit

    def _apply_hook(self, spec: FieldSpec, combo: QComboBox) -> None:
        """Wire engine-switch linkage (must run AFTER the initial index)."""
        if spec.hook == "on_engine_changed":
            combo.currentIndexChanged.connect(self._on_engine_changed)
        elif spec.hook == "on_vision_api_changed":
            combo.currentIndexChanged.connect(self._on_vision_api_changed)
        elif spec.hook == "tts_engine":
            combo.currentIndexChanged.connect(self._on_tts_engine_changed)

    # ──────────────────────────────────────────
    # Slots
    # ──────────────────────────────────────────

    def _browse(self, spec: FieldSpec) -> None:
        """Open a directory/file chooser for a browse field."""
        edit = self._widgets[f"{spec.section}.{spec.key}"]
        start = edit.text().strip() or str(Path.cwd())
        if spec.browse == "dir":
            path = QFileDialog.getExistingDirectory(
                self, f"选择{spec.label}", start
            )
        else:
            path, _ = QFileDialog.getOpenFileName(
                self, f"选择{spec.label}", start,
                "Model files (*.ckpt *.pt *.pth *.safetensors);;All files (*)",
            )
        if path:
            edit.setText(path)
            logger.info(f"{spec.label} selected: {path}")

    def _on_engine_changed(self) -> None:
        """Update defaults when LLM engine selection changes."""
        engine = self._widgets["llm.engine"].currentData()
        presets = {
            "ollama": ("http://localhost:11434/v1", "qwen2.5:7b", "Ollama 本地无需填写"),
            "openai": ("https://api.openai.com/v1", "gpt-4o-mini", "sk-..."),
            "openrouter": ("https://openrouter.ai/api/v1", "openai/gpt-4o-mini", "sk-or-..."),
        }
        if engine in presets:
            base_url, model, key_placeholder = presets[engine]
            self._widgets["llm.base_url"].setText(base_url)
            self._widgets["llm.model"].setText(model)
            self._widgets["llm.api_key"].setPlaceholderText(key_placeholder)

    def _on_vision_api_changed(self) -> None:
        """Update defaults when the vision API selection changes."""
        api = self._widgets["monitor.vision_api"].currentData()
        presets = {
            "openai": ("gpt-4o-mini", "https://api.openai.com/v1"),
            "claude": ("claude-3-5-sonnet-latest", "https://api.anthropic.com"),
            "qwen": ("qwen-vl-plus", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        }
        if api in presets:
            model, base_url = presets[api]
            self._widgets["monitor.vision_model"].setText(model)
            self._widgets["monitor.vision_api_base_url"].setText(base_url)

    def _on_tts_engine_changed(self) -> None:
        """Update widget states when TTS engine selection changes."""
        self._update_tts_widget_states()

    def _update_tts_widget_states(self) -> None:
        """Show/hide TTS settings panels based on engine selection.

        - GPT-SoVITS: show full settings group (API URL, ref audio, audio output).
        - CosyVoice: show API URL + "开发中" placeholder (engine is a stub).
        """
        engine = self._widgets["gsv.engine"].currentData()
        is_gptsovits = engine == "gptsovits"

        self._tts_panels["gptsovits"].setVisible(is_gptsovits)
        self._tts_panels["cosyvoice"].setVisible(not is_gptsovits)

    def _on_resize_mode_requested(self) -> None:
        """Save the dialog settings, then enter free-resize mode after close.

        main.py checks ``resize_mode_requested()`` after exec() returns and
        enters the mode on the pet window (settings are applied as usual).
        """
        self._resize_requested = True
        self._on_save()

    def _on_save(self) -> None:
        """Validate and accept the dialog."""
        values = self.collect_values()
        model_dir = values["frontend"]["model_dir"]
        if model_dir and not Path(model_dir).exists():
            logger.warning(f"Model directory does not exist: {model_dir}")

        # Diagnostics must never abort the save: a getter rename previously
        # raised AttributeError here and silently blocked accept().
        try:
            self._log_saved_settings(values)
        except Exception as e:
            logger.error(f"Failed to build settings-saved log: {e}")

        self.accept()

    def _log_saved_settings(self, values: dict[str, dict[str, Any]]) -> None:
        """Log the settings that are about to be persisted."""
        fe = values["frontend"]
        llm = values["llm"]
        gsv = values["gsv"]
        mon = values["monitor"]
        logger.info(
            f"Settings saved: "
            f"model_dir={fe['model_dir']}, model_name={fe['model_name']}, "
            f"always_on_top={fe['always_on_top']}, "
            f"llm_engine={llm['engine']}, llm_model={llm['model']}, "
            f"llm_personality={llm['personality']}, "
            f"llm_char_desc_len={len(llm['character_description'])}, "
            f"llm_user_identity={llm['user_identity']}, "
            f"llm_temperature={llm['temperature']}, "
            f"llm_max_tokens={llm['max_tokens']}, "
            f"llm_max_history={llm['max_history_messages']}, "
            f"tts_engine={gsv['engine']}, "
            f"tts_gpt_model={gsv['gptsovits_gpt_model_path']}, "
            f"tts_sovits_model={gsv['gptsovits_sovits_model_path']}, "
            f"tts_text_lang={gsv['text_lang']}, "
            f"tts_top_k={gsv['top_k']}, tts_top_p={gsv['top_p']}, "
            f"tts_temperature={gsv['temperature']}, "
            f"tts_speed_factor={gsv['speed_factor']}, "
            f"tts_split_method={gsv['text_split_method']}, "
            f"tts_seed={gsv['seed']}, "
            f"tts_sample_rate={gsv['sample_rate']}, "
            f"tts_streaming={gsv['streaming']}, "
            f"tts_streaming_mode={gsv['streaming_mode']}, "
            f"tts_debug_audio={gsv['debug_audio_export']}, "
            f"vision_api={mon['vision_api']}, vision_model={mon['vision_model']}, "
            f"screenshot_interval={mon['screenshot_interval_s']}, "
            f"screenshot_enabled={mon['screenshot_enabled']}, "
            f"proactive_enabled={mon['proactive_enabled']}, "
            f"proactive_interval={mon['proactive_interval_s']}"
        )
