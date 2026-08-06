# 🐾 Live2D Desktop Pet

[![CI](https://github.com/f25h-233/live2dpet/actions/workflows/ci.yml/badge.svg)](https://github.com/f25h-233/live2dpet/actions/workflows/ci.yml)

一个基于 Live2D Cubism 的桌面宠物应用，支持 LLM 对话、情感感知语音合成、系统监控、屏幕视觉分析、随机睡眠与主动搭话。当前版本 **v4.8.16 "Crimson Sakura"**。

A desktop companion with a Live2D Cubism avatar, LLM-powered conversation (emotion-aware responses), emotion-driven TTS, system monitoring, screen vision analysis, random sleep, and proactive ambient comments.

---

## 目录 / Table of Contents

- [功能概览 / Features](#功能概览--features)
- [技术栈 / Tech Stack](#技术栈--tech-stack)
- [系统要求 / Requirements](#系统要求--requirements)
- [快速开始 / Quick Start](#快速开始--quick-start)
- [项目结构 / Project Structure](#项目结构--project-structure)
- [架构说明 / Architecture](#架构说明--architecture)
- [配置说明 / Configuration](#配置说明--configuration)
- [依赖项 / Dependencies](#依赖项--dependencies)
- [开发指南 / Development](#开发指南--development)
- [常见问题 / FAQ](#常见问题--faq)
- [License](#license)

---

## 功能概览 / Features

- 🎭 **Live2D 渲染** — 支持 Cubism 2.x 和 Cubism 3+ 模型，自动眨眼、呼吸动画，眼球追踪鼠标
- 💬 **LLM 对话** — 接入 Ollama / OpenAI / OpenRouter / DeepSeek 等 OpenAI 兼容 API，支持流式输出，5 种内置性格 + 自定义角色卡（`character_description` 覆盖）
- 🎤 **情感 TTS** — 根据 LLM 输出的情感标签自动切换语音风格（8 种情感，各自独立的语速与提示词），GPT-SoVITS 流式合成，前端实时播放
- 📊 **系统监控** — 真实 psutil 数据（CPU/RAM/磁盘/网络/电池），每 `hw_poll_interval_s` 广播
- 👁️ **屏幕视觉分析** — mss 截图（内存内降采样 → JPEG → base64）交给多模态视觉 API（openai / claude / qwen），生成屏幕内容摘要与主动搭话建议
- 💬 **主动搭话** — 边缘触发：电池低、CPU 高、应用切换、视觉建议等场景下宠物会主动开口，可沉默（`{"reply": ""}`）
- 🔥 **立即吐槽（Roast Now）** — 点击按钮前先采样真实前台窗口（1 Hz 采样 5–10 s，多数投票聚合），[DEV] 可选在窗口期内额外拍 3 张截图做视觉分析
- 😴 **随机睡眠** — 空闲一段时间后概率入睡（闭眼表情 + 入睡/睡眠/惊醒动作，窗口隐藏），点击会惊醒宠物并说一句起床台词
- 🖥️ **桌面交互** — 无边框透明窗口、置顶显示、拖拽移动、系统托盘、毛玻璃设置面板
- ⚡ **多进程架构** — 四进程分离，ZeroMQ IPC 通信，健康检查（PING/PONG 专用端口）

---

## 技术栈 / Tech Stack

| 层级 | 技术 | 用途 |
|------|------|------|
| **UI 框架** | PySide6 (Qt 6) + QtMultimedia | 桌面窗口、OpenGL 渲染、系统托盘、音频播放（QAudioSink） |
| **Live2D** | live2d-py + OpenGL | Cubism 模型加载与渲染 |
| **IPC** | ZeroMQ (pyzmq) | 四进程间低延迟消息通信（REQ/REP + PUB/SUB + 专用健康端口） |
| **数据模型** | Pydantic v2 | 消息类型定义（判别联合）、配置校验 |
| **配置** | PyYAML | YAML 配置文件读写 |
| **HTTP 客户端** | httpx | LLM API（异步流式）、TTS API、视觉 API（同步，工作线程内） |
| **LLM 后端** | OpenAI 兼容 API | 支持 Ollama / OpenAI / OpenRouter / DeepSeek 等 |
| **TTS 后端** | GPT-SoVITS API v2 | 情感感知语音合成（流式 WAV）；CosyVoice 为桩代码 |
| **系统监控** | psutil / mss / Pillow | 硬件状态采集、屏幕截图、降采样与 JPEG 编码 |
| **前台窗口** | ctypes (Win32) | 获取前台窗口标题（无 pywin32 依赖） |
| **测试** | pytest + pytest-asyncio | 单元测试 |
| **构建** | setuptools | Python 包构建 |

---

## 系统要求 / Requirements

| 项目 | 最低要求 | 推荐 |
|------|----------|------|
| **操作系统** | Windows 10+ | Windows 11 |
| **Python** | 3.11+ | 3.12+ |
| **GPU** | OpenGL 3.3+ 支持 | 独立显卡 |
| **内存** | 4 GB | 8 GB+ |
| **磁盘** | 500 MB | 1 GB+（含模型文件） |

### 外部服务（可选，按需启动）

| 服务 | 用途 | 必需？ |
|------|------|--------|
| [Ollama](https://ollama.com/) | 本地 LLM 推理 | 否（可用 OpenAI/DeepSeek 等替代） |
| [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) | 语音合成 | 是（TTS 功能需要） |
| OpenAI / DeepSeek / SiliconFlow API | 云端 LLM / 视觉 | 否（LLM 必需其一，视觉可选） |

---

## 快速开始 / Quick Start

### 1. 克隆并安装依赖

```bash
git clone <repo-url>
cd live2dpet

# 创建虚拟环境（推荐）
python -m venv venv
venv\Scripts\activate

# 安装依赖
pip install -e ".[dev]"
```

### 2. 准备 Live2D 模型

将 Live2D Cubism 模型放入 `frontend/models/` 目录，并在 `config.yaml` 中设置 `frontend.model_dir` 与 `frontend.model_name`：

```
frontend/models/
└── <模型名>/
    ├── xxx.model3.json    # Cubism 3+ 模型描述文件
    ├── xxx.moc3           # 模型数据
    └── textures/          # 贴图文件
```

> 💡 免费示例模型可从 [Live2D 官网](https://www.live2d.com/en/download/sample-data/) 下载。

### 3. 配置 LLM

编辑 `config.yaml` 或设置环境变量：

```bash
# 使用 Ollama（本地）
set LIVE2DPET_LLM_ENGINE=ollama
set LIVE2DPET_LLM_BASE_URL=http://localhost:11434/v1
set LIVE2DPET_LLM_MODEL=qwen2.5:7b

# 或使用 DeepSeek / 任意 OpenAI 兼容 API
set LIVE2DPET_LLM_ENGINE=openai
set LIVE2DPET_LLM_BASE_URL=https://api.deepseek.com/v1
set LIVE2DPET_LLM_API_KEY=sk-xxxxxxxx
set LIVE2DPET_LLM_MODEL=deepseek-chat
```

### 4. 配置视觉分析（可选，主动搭话/吐槽更聪明）

```yaml
monitor:
  vision_api: openai            # openai / claude / qwen
  vision_api_key: sk-xxxxxxxx
  vision_api_base_url: https://api.siliconflow.cn/v1
  vision_model: Qwen/Qwen3-VL-8B-Instruct
  proactive_enabled: true
```

不配置视觉 API Key 也可以运行 —— 主动搭话退化为仅基于硬件规则与前台窗口标题。

### 5. 启动 GPT-SoVITS（TTS 需要）

```bash
# 在 GPT-SoVITS 项目目录下启动 API 服务（默认端口 9880）
python api_v2.py
```

首次使用还需在 `config.yaml` 的 `gsv:` 下配置模型权重路径（`gptsovits_gpt_model_path` / `gptsovits_sovits_model_path`）与 `gsv_backend/voices/` 中的参考音频。

### 6. 启动宠物

```bash
# 一键启动所有进程（推荐）
start_pet.bat

# 或单独启动前端（会自动拉起后端进程）
python -m frontend.main
```

> 设 `LIVE2DPET_EXTERNAL_BACKENDS=1` 可由外部管理后端进程（如用 `scripts/start_all.bat` 分别开控制台窗口）。

---

## 项目结构 / Project Structure

```
live2dpet/
├── start_pet.bat              # 一键启动脚本
├── config.yaml                # 主配置文件
├── pyproject.toml             # 项目元数据与依赖声明
├── build_release.py           # 发布包构建脚本
├── install_extra_pkgs.bat     # 额外包安装（便携 Python 环境）
│
├── shared/                    # 🔗 跨进程共享模块
│   ├── protocol.py            #   ZeroMQ 消息类型定义（Pydantic，单一事实来源）
│   ├── config.py              #   配置加载/校验/环境变量覆盖
│   ├── zmq_utils.py           #   ZeroMQ 工具（Socket 创建、多帧收发、HealthChecker）
│   ├── windows_utils.py       #   前台窗口标题（ctypes）+ 吐槽采样聚合
│   └── logging_config.py      #   统一日志配置（每进程独立日志文件）
│
├── frontend/                  # 🖥️ PySide6 Qt 桌面前端
│   ├── main.py                #   入口：进程管理、ZMQ 连接、事件注册与编排
│   ├── window.py              #   PetWindow（无边框、置顶、透明、拖拽、点击唤醒）
│   ├── live2d_widget.py       #   Live2DWidget（QOpenGLWidget，Cubism 2/3 渲染）
│   ├── event_manager.py       #   统一事件循环：睡眠/搭话等自主事件 + 共享 gate
│   ├── sleep_logic.py         #   睡眠决策纯函数（Qt-free，可单测）
│   ├── audio_player.py        #   AudioPlayer（QtMultimedia 流式 WAV 播放）
│   ├── chat_bubble.py         #   ChatBubble（对话气泡，情感颜色、淡入淡出）
│   ├── chat_input.py          #   ChatInput（浮动输入框 + 立即吐槽按钮）
│   ├── settings_window.py     #   SettingsDialog（毛玻璃效果，分页设置面板）
│   ├── tray.py                #   PetTray（系统托盘图标与菜单）
│   └── models/                #   Live2D 模型存放目录
│
├── llm_backend/               # 🧠 LLM 对话引擎
│   ├── main.py                #   ZeroMQ REP/PUB 服务器（对话/主动/吐槽/唤醒处理器）
│   ├── engine.py              #   OpenAI 兼容引擎（httpx，流式 + 非流式）
│   ├── personality.py         #   5 种性格 + 系统提示/主动/吐槽/唤醒提示构建
│   └── history.py             #   对话历史管理（滑动窗口 + 摘要压缩）
│
├── gsv_backend/               # 🎤 语音合成引擎
│   ├── main.py                #   ZeroMQ REP/PUB 服务器
│   ├── engine.py              #   GPT-SoVITS 客户端（流式 WAV 分块）+ CosyVoice 桩
│   └── voices/                #   参考音频存放目录
│
├── monitor_backend/           # 📊 系统监控与视觉分析
│   ├── main.py                #   ZeroMQ PUB 广播 + 健康 REP + 视觉工作线程
│   ├── hw_collector.py        #   psutil 硬件采集（CPU/RAM/磁盘/网络/电池）
│   ├── screen_capture.py      #   mss 截图 → 降采样 → JPEG → base64（内存内）
│   ├── vision_client.py       #   视觉 API 客户端（openai/claude/qwen，同步 httpx）
│   ├── suggestions.py         #   规则式搭话建议（电池/CPU/磁盘等回填）
│   └── roast_vision.py        #   [DEV] 吐槽窗口期内多截图视觉分析
│
├── scripts/                   # 🛠️ 工具脚本
│   ├── start_all.bat          #   外部模式启动所有 4 个进程
│   ├── start_frontend.bat     #   单独启动前端
│   ├── debug_model.py         #   Live2D 模型诊断工具
│   ├── debug_monitor.py       #   免 ZMQ 单次硬件/截图/视觉检查
│   ├── verify_sleep_proactive.py  # 睡眠 ↔ 主动搭话/醒后宽限期验证
│   ├── setup_portable_python.bat  # 便携 Python 环境搭建
│   └── log_monitor.py         #   统一彩色日志查看器
│
└── tests/                     # 🧪 测试（pytest）
    ├── test_engine.py         #   LLM 响应解析（6 层回退）
    ├── test_personality.py    #   性格系统
    ├── test_proactive_prompt.py  # 主动搭话提示构建
    ├── test_wake_prompt.py    #   唤醒提示构建
    ├── test_history.py        #   对话历史
    ├── test_protocol.py       #   消息协议解析
    ├── test_gsv_engine.py     #   GSV 引擎（WAV 分块/情感风格/工厂/fake client）
    ├── test_suggestions.py    #   规则式搭话建议（优先级/阈值边界）
    ├── test_monitor_hw.py     #   硬件采集（mock psutil）
    ├── test_monitor_screen.py #   截图管线（mock mss）
    ├── test_vision_client.py  #   视觉客户端（MockTransport）
    ├── test_roast_vision.py   #   吐槽视觉工作线程
    ├── test_event_manager.py  #   事件管理器（gate/节流/优先级/醒后宽限）
    ├── test_sleep_logic.py    #   睡眠决策纯函数
    ├── test_windows_utils.py  #   前台窗口工具
    └── smoke_test.py          #   快速冒烟测试（无需 pytest）
```

---

## 架构说明 / Architecture

### 进程通信拓扑

```
                    ┌──────────────┐
                    │   Frontend   │  PySide6 Qt 桌面窗口
                    │ (REQ+SUB+PUB)│  托盘、Live2D、音频、睡眠
                    └──┬───┬───┬──┘
          REQ ┌────────┘   │   └────────┐
              │            │            │
              ▼            ▼            ▼
    ┌─────────────┐ ┌───────────┐ ┌──────────────┐
    │ LLM Backend │ │GSV Backend│ │Monitor Backend│
    │ (REP+PUB)   │ │ (REP+PUB) │ │  (PUB+REP)   │
    └──────┬──────┘ └─────┬─────┘ └──────┬───────┘
           │              │              │
           ▼              ▼              ▼
       PUB 流式文本    PUB 流式音频    PUB 硬件/屏幕
```

- 所有通信走 TCP `127.0.0.1`，不对外暴露
- REQ/REP：请求-响应模式（聊天、TTS、健康检查、关闭）
- PUB/SUB：广播模式（流式文本块、音频块、硬件状态、屏幕上下文）
- 消息序列化：JSON（文本）/ 多帧消息（音频二进制：帧 0 为 JSON 头，帧 1+ 为 WAV 字节）
- 健康检查：每个后端有**独立**健康 REP 端口，前端定期 PING，超时告警/恢复回调，REQ 超时自动重建 socket
- 前端自动拉起/关闭三个后端子进程；`LIVE2DPET_EXTERNAL_BACKENDS=1` 时改为外部管理

### 一次聊天交互的数据流

```
用户输入 → ChatInput → ChatRequest(REQ) → LLM Backend
                                            │
                                    调用 LLM API (httpx 流式)
                                            │
                               ┌─ ChatChunk(PUB) → Frontend 流式显示
                               │
                               └─ ChatDone(REP)  → Frontend
                                                      │
                                               TTSRequest(REQ) → GSV Backend
                                                                     │
                                                             调用 GPT-SoVITS API
                                                                     │
                                                      ┌─ AudioChunk(PUB, 多帧) → AudioPlayer
                                                      │
                                                      └─ AudioEnd(REP)  → Frontend
```

### 关键设计决策

- **流式显示**：LLM 后端先累积完整输出 → 解析 JSON（提取 emotion + reply）→ 再按 3 字符/块 PUB 发布纯文本，用户看不到原始 JSON
- **情感提取**：6 层回退解析器（纯 JSON → Markdown 代码块 → JSON 块正则 → 全文宽松正则 → 情感前缀标记 → 纯文本 fallback）
- **情感驱动 TTS**：ChatDone 携带 `emotion`（8 种）→ 前端选择对应语速/提示词风格发送 TTS
- **对话历史**：滑动窗口 + 轻量摘要，会话空闲过期
- **主动搭话可沉默**：`ChatRequest.proactive=True` 专用提示词允许返回空回复（不弹气泡、不动画、不 TTS）；吐槽/唤醒则禁用沉默并重试一次
- **吐槽前先采样**：不复用缓存的屏幕数据（那是宠物自己的窗口），而是采样真实前台窗口并多数投票
- **睡眠**：空闲触发概率入睡，窗口隐藏；点击惊醒并说台词；醒后 `proactive_wake_grace_s`（默认 10 s）内抑制环境触发式主动搭话
- **统一事件调度**：所有自主行为（睡眠 / 主动搭话 / 未来新增事件）注册为 `PetEvent`，由单一 `EventManager` tick 驱动；公共 gate（忙碌 / 睡眠 / 发声 / 吐槽采样 / 醒后宽限）由管理器统一判定，事件间互不引用，加新事件只需新增一个 `PetEvent` 子类并在 `frontend/main.py` 注册一行
- **视觉分析不阻塞广播**：视觉调用在工作线程 + 队列解耦，PUB 主循环永不阻塞
- **Live2D 渲染**：支持 Cubism 2.x 和 3+，包含 live2d-py 纹理加载器 monkey-patch 修复

---

## 配置说明 / Configuration

### 配置文件 `config.yaml`

所有配置集中在项目根目录的 `config.yaml`，Pydantic 自动校验。主要分区：

| 分区 | 内容 |
|------|------|
| `zeromq` | 各进程端口（主/流式/健康）、超时、心跳间隔 |
| `frontend` | 窗口参数、模型路径、点击对话与**点击音效**（`click_sound_path` / `click_sound_cooldown_s`）、**睡眠**（`sleep_enabled` / `sleep_idle_min_s` / `sleep_probability` / `sleep_min_s` / `sleep_max_s` / `wake_speech_enabled`） |
| `llm` | 引擎/模型/API、性格、角色卡（`character_description` 覆盖性格）、历史窗口 |
| `gsv` | GPT-SoVITS 引擎参数、模型权重路径、参考音频、**8 种情感各自的语速与提示词**（`emotion_styles`） |
| `monitor` | 硬件轮询/截图间隔、视觉 API、**主动搭话**（`proactive_enabled` / `proactive_interval_s` / 阈值 / `proactive_wake_grace_s`）、**吐槽采样**（`roast_collect_min_s` / `roast_collect_max_s` / [DEV] `dev_roast_vision`） |
| `logging` | 日志级别、目录、轮转 |

### 环境变量覆盖

| 环境变量 | 对应配置项 | 说明 |
|----------|------------|------|
| `LIVE2DPET_LLM_API_KEY` | `llm.api_key` | LLM API 密钥 |
| `LIVE2DPET_LLM_BASE_URL` | `llm.base_url` | LLM API 地址 |
| `LIVE2DPET_LLM_ENGINE` | `llm.engine` | LLM 引擎类型 (ollama/openai/openrouter) |
| `LIVE2DPET_LLM_MODEL` | `llm.model` | 模型名称 |
| `LIVE2DPET_GSV_ENGINE` | `gsv.engine` | TTS 引擎 (gptsovits/cosyvoice) |
| `LIVE2DPET_GSV_API_URL` | `gsv.gptsovits_api_url` | GPT-SoVITS API 地址 |
| `LIVE2DPET_GSV_GPT_MODEL_PATH` | `gsv.gptsovits_gpt_model_path` | GPT 模型权重路径 |
| `LIVE2DPET_GSV_SOVITS_MODEL_PATH` | `gsv.gptsovits_sovits_model_path` | SoVITS 模型权重路径 |
| `LIVE2DPET_VISION_API_KEY` | `monitor.vision_api_key` | 视觉 API 密钥 |
| `LIVE2DPET_VISION_MODEL` | `monitor.vision_model` | 视觉模型 |
| `LIVE2DPET_EXTERNAL_BACKENDS` | — | 设为 `1` 时前端不自动启动后端进程 |

### 调试环境变量

| 环境变量 | 说明 |
|----------|------|
| `LIVE2DPET_FORCE_RENDERER=v2` | 强制使用纯 Python v2 渲染器 |
| `LIVE2DPET_FORCE_RENDERER=v2cpp` | 强制使用 C++ v2cpp 渲染器 |
| `LIVE2DPET_DEBUG_PARTS=1` | 加载模型时打印所有部件信息 |

---

## 依赖项 / Dependencies

### 运行时依赖（全部已实际使用）

| 包名 | 版本 | 用途 | 使用进程 |
|------|------|------|----------|
| `pyzmq` | ≥26 | ZeroMQ IPC 通信 | 全部 4 进程 |
| `pyside6` | ≥6.7 | Qt 桌面 UI + QtMultimedia 音频播放 | Frontend |
| `live2d-py` | ≥0.3 | Live2D Cubism SDK Python 绑定 | Frontend |
| `pyyaml` | ≥6 | YAML 配置文件解析 | 全部 4 进程 |
| `pydantic` | ≥2 | 数据校验与配置管理 | 全部 4 进程 |
| `httpx` | ≥0.28 | LLM（异步流式）+ TTS + 视觉 API | LLM/GSV/Monitor |
| `psutil` | ≥6 | 硬件状态采集（CPU/RAM/磁盘/网络/电池） | Monitor |
| `mss` | ≥9 | 快速屏幕截图 | Monitor / Frontend(吐槽视觉) |
| `pillow` | ≥10 | mss BGRA → 降采样 → JPEG 编码 | Monitor |
| `PyOpenGL` | — | OpenGL 绑定（live2d-py 隐式依赖） | Frontend |

### 未来可能需要的依赖（未声明，待定）

| 项目 | 可能的用途 | 备注 |
|------|------------|------|
| CosyVoice | 替代 TTS 引擎 | 已有桩代码 `CosyVoiceEngine`，待集成 |
| `pynvml`（NVIDIA） | GPU 温度/利用率监控 | HWStats 已预留 GPU 字段，暂无采集后端 |
| `comtypes` / `pycaw` | Windows 音量控制 | 宠物自主调节音量 |

### 外部服务

| 服务 | 说明 | 安装方式 |
|------|------|----------|
| **Ollama** | 本地 LLM 推理引擎 | `ollama pull qwen2.5:7b` |
| **GPT-SoVITS** | 中文情感语音合成 | [GitHub 安装指南](https://github.com/RVC-Boss/GPT-SoVITS) |
| **OpenAI / DeepSeek / SiliconFlow API** | 云端 LLM / 视觉 | 需要 API Key |

---

## 开发指南 / Development

### 常用命令

```bash
# 安装开发依赖
pip install -e ".[dev]"

# 运行所有测试
pytest

# 运行特定模块测试
pytest tests/test_engine.py -v
pytest tests/test_sleep_logic.py -v
pytest tests/test_monitor_hw.py -v

# 快速冒烟测试（无需 pytest）
python tests/smoke_test.py

# 单次硬件/截图/视觉检查（免 ZMQ，免启动完整栈）
python scripts/debug_monitor.py

# 分析 Live2D 模型部件
python scripts/debug_model.py [path/to/model.json]

# 彩色日志查看器
python scripts/log_monitor.py --log-dir logs

# 调试模式启动前端
scripts\debug_frontend.bat
```

### 添加新性格

编辑 `llm_backend/personality.py` 中的 `PERSONALITY_MAP`，添加新的 `Personality` 实例即可。性格定义包含 name、tone、speech_style 等字段，会被注入 LLM 系统提示。自定义角色（如千早爱音）通过 `config.yaml` 的 `llm.character_description` 覆盖默认语气。

### 开发流程

1. Fork 仓库，创建功能分支
2. 修改代码，确保现有测试通过
3. 为新功能添加测试
4. 提交 PR

---

## 常见问题 / FAQ

### Q: 启动后看不到宠物窗口？

- 检查 `config.yaml` 中 `frontend.model_dir` 和 `frontend.model_name` 是否正确
- 如果没有 Live2D 模型，窗口会显示一个蓝色占位动画角色
- 确认 OpenGL 驱动已正确安装

### Q: LLM 对话没有响应？

- 检查 Ollama 是否运行：`ollama list`
- 检查 `config.yaml` 中 `llm.base_url` 和 `llm.model` 是否正确
- 查看 `logs/llm.log` 日志文件

### Q: TTS 语音没有声音？

- 检查 GPT-SoVITS API 是否启动（默认 `http://localhost:9880`）
- 检查 `config.yaml` 中 `gsv.gptsovits_gpt_model_path` / `gptsovits_sovits_model_path` 权重路径
- 检查 `gsv_backend/voices/` 下是否有参考音频文件
- 查看 `logs/gsv.log` 日志文件

### Q: 宠物一直不主动搭话？

- 确认 `monitor.proactive_enabled: true`
- 确认视觉 API 已配置（无 Key 时退化为硬件规则 + 前台窗口标题）
- 检查 `logs/monitor.log` 中 ScreenContext 是否正常广播

### Q: 宠物怎么才会睡觉 / 怎么唤醒？

- `frontend.sleep_enabled: true`（默认开启），空闲 `sleep_idle_min_s`（默认 120 s）后概率入睡
- 睡眠期间窗口隐藏；点击宠物会惊醒它并说一句起床台词
- 醒后 10 s 内不会自动搭话（`monitor.proactive_wake_grace_s`）

### Q: 如何更换 Live2D 模型？

1. 将新模型放入 `frontend/models/<模型名>/`
2. 修改 `config.yaml` 中 `frontend.model_dir` 与 `frontend.model_name`
3. 重启应用

### Q: Windows 防火墙弹窗？

应用使用本机 TCP 127.0.0.1 通信，不会连接外部网络（LLM / TTS / 视觉 API 调用除外）。可以放心允许。

---

## License

本项目采用 **GNU General Public License v3.0（GPL-3.0）**，Copyright (C) 2026 f25h-233。全文见 [LICENSE](LICENSE)。

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**, Copyright (C) 2026 f25h-233. See [LICENSE](LICENSE) for the full text.

- ✅ **Individual developers**: freely use, study, modify, and distribute (modified versions must remain GPL-3.0 and retain the copyright notice)
- ✅ **GitHub ecosystem**: forks automatically show their origin ("forked from")
- ⚠️ **Commercial use**: permitted by GPL, but distributing modified versions requires releasing your changes under GPL-3.0 (copyleft) — closed-source redistribution is not allowed
