# Live2D Desktop Pet

[![CI](https://github.com/f25h-233/live2dpet/actions/workflows/ci.yml/badge.svg)](https://github.com/f25h-233/live2dpet/actions/workflows/ci.yml)

基于 Live2D Cubism 的 Windows 桌面宠物应用，支持 LLM 对话、情感驱动 TTS、系统监控、屏幕视觉分析、随机睡眠与主动搭话。

A Windows desktop companion with a Live2D Cubism avatar, LLM conversation, emotion-driven TTS, system monitoring, screen vision analysis, random sleep, and proactive comments.

## 功能概览

- **Live2D 渲染**：支持 Cubism 2.x 与 3+ 模型，自动眨眼、呼吸动画与鼠标视线追踪。
- **LLM 对话**：接入 Ollama / OpenAI / OpenRouter / DeepSeek 等 OpenAI 兼容 API，支持流式输出、5 种内置性格与自定义角色卡（`character_description`）。
- **情感 TTS**：按 LLM 输出的情感标签（8 种）切换语音风格，通过 GPT-SoVITS v2 流式合成并在前端实时播放。
- **系统监控与屏幕视觉**：`psutil` 采集 CPU/RAM/磁盘/网络/电池状态；可选 `mss` 截图并调用多模态视觉 API（openai / claude / qwen）生成屏幕摘要。
- **主动搭话与吐槽**：电量低、CPU 高、应用切换或视觉建议触发主动搭话（支持沉默）；点击「立即吐槽」会先采样真实前台窗口再生成回复。
- **随机睡眠与桌面交互**：空闲后概率入睡并隐藏窗口，点击唤醒；无边框透明置顶窗口、系统托盘与毛玻璃设置面板。
- **四进程架构**：Frontend / LLM / GSV / Monitor 四进程分离，通过 ZeroMQ IPC（`127.0.0.1`）通信。

## 系统要求

| 项目 | 最低要求 | 推荐 |
|---|---|---|
| 操作系统 | Windows 10+ | Windows 11 |
| Python | 3.11+ | 3.12+ |
| GPU | OpenGL 3.3+ | 独立显卡 |
| 内存 | 4 GB | 8 GB+ |
| 磁盘 | 500 MB | 1 GB+（含模型文件） |

外部服务：LLM 需要 [Ollama](https://ollama.com/) 或 OpenAI/DeepSeek 等兼容 API；TTS 需要 [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS)（`api_v2.py`，默认端口 `9880`）。

## 快速开始

### 1. 安装依赖

```bash
git clone <repo-url>
cd live2dpet
python -m venv venv
venv\Scripts\activate
pip install -e ".[dev]"
```

### 2. 准备 Live2D 模型

将 Live2D Cubism 模型放入 `frontend/models/<模型名>/`，并在 `config.yaml` 中设置 `frontend.model_dir` 与 `frontend.model_name`（示例模型可从 [Live2D 官网](https://www.live2d.com/en/download/sample-data/) 下载）。

### 3. 配置 LLM（与可选视觉 API）

编辑 `config.yaml` 或设置环境变量：

```bash
# Ollama（本地）
set LIVE2DPET_LLM_ENGINE=ollama
set LIVE2DPET_LLM_BASE_URL=http://localhost:11434/v1
set LIVE2DPET_LLM_MODEL=qwen2.5:7b

# 或 OpenAI 兼容 API（如 DeepSeek）
set LIVE2DPET_LLM_ENGINE=openai
set LIVE2DPET_LLM_BASE_URL=https://api.deepseek.com/v1
set LIVE2DPET_LLM_API_KEY=sk-xxxxxxxx
set LIVE2DPET_LLM_MODEL=deepseek-chat
```

不配置视觉 API Key 也可运行，主动搭话将仅基于硬件规则与前台窗口标题。

### 4. 启动 GPT-SoVITS 与宠物

如需语音合成，先在 GPT-SoVITS 目录启动 `python api_v2.py`，并在 `config.yaml` 的 `gsv:` 下配置模型权重路径与 `gsv_backend/voices/` 参考音频。

```bash
# 一键启动所有进程（推荐）
start_pet.bat

# 或单独启动前端（会自动拉起后端进程）
python -m frontend.main
```

设 `LIVE2DPET_EXTERNAL_BACKENDS=1` 可由外部管理后端进程（例如 `scripts/start_all.bat`）。

## 项目结构

```
live2dpet/
├── start_pet.bat         # 一键启动脚本
├── config.yaml           # 主配置文件
├── pyproject.toml        # 项目元数据与依赖
├── shared/               # 跨进程协议（Pydantic）、配置、ZMQ 与 Win32 工具
├── frontend/             # PySide6 桌面前端、Live2D 渲染、事件循环与音频播放
├── llm_backend/          # LLM 对话、性格系统与历史管理
├── gsv_backend/          # GPT-SoVITS 流式语音合成与参考音频
├── monitor_backend/      # 硬件采集、截图、视觉客户端与搭话建议
├── scripts/              # 启动、模型/监控诊断与日志查看脚本
└── tests/                # pytest 单元测试与冒烟测试
```

## 开发与测试

```bash
pytest                         # 运行全部测试
python tests/smoke_test.py     # 快速冒烟测试（无需 pytest）
python scripts/debug_monitor.py # 单次硬件/截图/视觉检查（免 ZMQ）
python scripts/debug_model.py [path/to/model.json]  # 分析 Live2D 模型部件
python scripts/log_monitor.py --log-dir logs        # 彩色日志查看器
scripts\debug_frontend.bat     # 调试模式启动前端
```

详细进程通信拓扑、设计决策、完整配置/环境变量表与 FAQ 见 [`docs/NOTES.md`](docs/NOTES.md)。

## License

本项目采用 **GNU General Public License v3.0（GPL-3.0）**，Copyright (C) 2026 f25h-233。全文见 [LICENSE](LICENSE)。
