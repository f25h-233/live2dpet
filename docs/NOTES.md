# Live2D Desktop Pet — 架构、配置与 FAQ

本文档收录从根 `README.md` 拆出的内部进程架构、完整配置与环境变量表、依赖清单及常见问题。

## 架构说明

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

- 所有通信走 TCP `127.0.0.1`，不对外暴露。
- `REQ/REP`：请求-响应（聊天、TTS、健康检查、关闭）。
- `PUB/SUB`：广播（流式文本块、音频块、硬件状态、屏幕上下文）。
- 消息序列化：JSON（文本）/ 多帧消息（音频二进制：帧 0 为 JSON 头，帧 1+ 为 WAV 字节）。
- 健康检查：每个后端有独立健康 REP 端口，前端定期 PING，REQ 超时自动重建 socket。
- 前端自动拉起/关闭三个后端子进程；设 `LIVE2DPET_EXTERNAL_BACKENDS=1` 可改为外部管理。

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

- **流式显示**：LLM 后端先累积完整输出，解析 JSON（提取 `emotion` + `reply`），再按 3 字符/块 PUB 发布纯文本，避免用户看到原始 JSON。
- **情感提取**：6 层回退解析器（纯 JSON → Markdown 代码块 → JSON 块正则 → 全文宽松正则 → 情感前缀标记 → 纯文本 fallback）。
- **情感驱动 TTS**：`ChatDone` 携带 `emotion`（8 种），前端选择对应语速/提示词风格发送 TTS。
- **对话历史**：滑动窗口 + 轻量摘要，会话空闲过期。
- **主动搭话可沉默**：`ChatRequest.proactive=True` 允许返回空回复（不弹气泡、不动画、不 TTS）；吐槽/唤醒则禁用沉默并重试一次。
- **吐槽前先采样**：不复用缓存的屏幕数据，而是采样真实前台窗口并多数投票。
- **睡眠**：空闲触发概率入睡，窗口隐藏；点击惊醒并说台词；醒后 `proactive_wake_grace_s`（默认 10 s）内抑制环境触发式主动搭话。
- **统一事件调度**：自主行为注册为 `PetEvent`，由单一 `EventManager` tick 驱动；公共 gate（忙碌 / 睡眠 / 发声 / 吐槽采样 / 醒后宽限）统一判定。
- **视觉分析不阻塞广播**：视觉调用在工作线程 + 队列解耦，PUB 主循环不阻塞。
- **Live2D 渲染**：支持 Cubism 2.x 和 3+，包含 `live2d-py` 纹理加载器 monkey-patch 修复。

## 配置说明

配置文件位于根目录 `config.yaml`，由 Pydantic 校验：

| 分区 | 内容 |
|---|---|
| `zeromq` | 各进程端口（主/流式/健康）、超时、心跳间隔 |
| `frontend` | 窗口参数、模型路径、点击音效（`click_sound_path` / `click_sound_cooldown_s`）、睡眠（`sleep_enabled` / `sleep_idle_min_s` / `sleep_probability` / `sleep_min_s` / `sleep_max_s` / `wake_speech_enabled`） |
| `llm` | 引擎/模型/API、性格、角色卡（`character_description` 覆盖性格）、历史窗口 |
| `gsv` | GPT-SoVITS 参数、模型权重路径、参考音频、8 种情感语速与提示词（`emotion_styles`） |
| `monitor` | 硬件轮询/截图间隔、视觉 API、主动搭话（`proactive_enabled` / `proactive_interval_s` / 阈值 / `proactive_wake_grace_s`）、吐槽采样（`roast_collect_min_s` / `roast_collect_max_s` / `[DEV]` `dev_roast_vision`） |
| `logging` | 日志级别、目录、轮转 |

### 环境变量覆盖

| 环境变量 | 对应配置项 | 说明 |
|---|---|---|
| `LIVE2DPET_LLM_API_KEY` | `llm.api_key` | LLM API 密钥 |
| `LIVE2DPET_LLM_BASE_URL` | `llm.base_url` | LLM API 地址 |
| `LIVE2DPET_LLM_ENGINE` | `llm.engine` | LLM 引擎类型（`ollama` / `openai` / `openrouter`） |
| `LIVE2DPET_LLM_MODEL` | `llm.model` | 模型名称 |
| `LIVE2DPET_GSV_ENGINE` | `gsv.engine` | TTS 引擎（`gptsovits` / `cosyvoice`） |
| `LIVE2DPET_GSV_API_URL` | `gsv.gptsovits_api_url` | GPT-SoVITS API 地址 |
| `LIVE2DPET_GSV_GPT_MODEL_PATH` | `gsv.gptsovits_gpt_model_path` | GPT 模型权重路径 |
| `LIVE2DPET_GSV_SOVITS_MODEL_PATH` | `gsv.gptsovits_sovits_model_path` | SoVITS 模型权重路径 |
| `LIVE2DPET_VISION_API_KEY` | `monitor.vision_api_key` | 视觉 API 密钥 |
| `LIVE2DPET_VISION_MODEL` | `monitor.vision_model` | 视觉模型 |
| `LIVE2DPET_EXTERNAL_BACKENDS` | — | 设为 `1` 时前端不自动启动后端进程 |

### 调试环境变量

| 环境变量 | 说明 |
|---|---|
| `LIVE2DPET_FORCE_RENDERER=v2` | 强制使用纯 Python v2 渲染器 |
| `LIVE2DPET_FORCE_RENDERER=v2cpp` | 强制使用 C++ v2cpp 渲染器 |
| `LIVE2DPET_DEBUG_PARTS=1` | 加载模型时打印所有部件信息 |

## 运行时依赖

| 包名 | 版本 | 用途 | 使用进程 |
|---|---|---|---|
| `pyzmq` | ≥26 | ZeroMQ IPC 通信 | 全部 4 进程 |
| `pyside6` | ≥6.7 | Qt 桌面 UI + QtMultimedia 音频播放 | Frontend |
| `live2d-py` | ≥0.3 | Live2D Cubism SDK Python 绑定 | Frontend |
| `pyyaml` | ≥6 | YAML 配置文件解析 | 全部 4 进程 |
| `pydantic` | ≥2 | 数据校验与配置管理 | 全部 4 进程 |
| `httpx` | ≥0.28 | LLM（异步流式）+ TTS + 视觉 API | LLM / GSV / Monitor |
| `psutil` | ≥6 | 硬件状态采集（CPU/RAM/磁盘/网络/电池） | Monitor |
| `mss` | ≥9 | 快速屏幕截图 | Monitor / Frontend |
| `pillow` | ≥10 | mss BGRA → 降采样 → JPEG 编码 | Monitor |
| `PyOpenGL` | — | OpenGL 绑定（live2d-py 隐式依赖） | Frontend |

## 常见问题

- **启动后看不到宠物窗口**：检查 `config.yaml` 中 `frontend.model_dir` 和 `frontend.model_name` 是否正确；没有 Live2D 模型时会显示蓝色占位动画角色；确认 OpenGL 驱动正常。
- **LLM 对话没有响应**：检查 Ollama 是否运行（`ollama list`）、`config.yaml` 中 `llm.base_url` 与 `llm.model` 是否正确，并查看 `logs/llm.log`。
- **TTS 语音没有声音**：确认 GPT-SoVITS API 已启动（默认 `http://localhost:9880`）、`config.yaml` 中权重路径与 `gsv_backend/voices/` 参考音频配置正确，并查看 `logs/gsv.log`。
- **宠物一直不主动搭话**：确认 `monitor.proactive_enabled: true`，检查 `logs/monitor.log` 中 `ScreenContext` 是否正常广播。
- **睡眠与唤醒**：`frontend.sleep_enabled: true`（默认开启），空闲 `sleep_idle_min_s`（默认 120 s）后概率入睡；点击宠物可唤醒并说起床台词，醒后 10 s 内（`monitor.proactive_wake_grace_s`）不自动搭话。
- **Windows 防火墙弹窗**：应用使用本机 `127.0.0.1` TCP 进行进程间通信，允许即可。
