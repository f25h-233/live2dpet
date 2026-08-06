# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Live2D Desktop Pet — a multi-process desktop companion with a Live2D Cubism avatar, LLM-powered conversation, emotion-aware TTS, and system monitoring. Python 3.11+, PySide6, ZeroMQ IPC.

### Process Architecture (4 independent processes)

```
Frontend (PySide6 Qt)  ←→  LLM Backend (LLM engine)
       ↕                      ↕
GSV Backend (TTS)       Monitor Backend (system stats)
```

- **Frontend**: PySide6 Qt window (frameless, transparent, always-on-top). Hosts Live2D rendering (QOpenGLWidget), chat bubble/input overlays, system tray, QtMultimedia audio playback (`audio_player.py`), a unified event manager (`event_manager.py`) driving all autonomous behaviors (random sleep, proactive chat, future events), and the roast-now button. Manages backend subprocess lifecycle.
- **LLM Backend**: ZeroMQ REP server. Receives ChatRequest → calls LLM API (httpx async, streaming) → publishes ChatChunk via PUB, returns ChatDone via REP. Built-in 5 personalities + emotion extraction from JSON output.
- **GSV Backend**: ZeroMQ REP server. Receives TTSRequest → calls GPT-SoVITS API → streams AudioChunkHeader+WAV via PUB multipart, returns AudioEnd via REP.
- **Monitor Backend**: ZeroMQ PUB broadcaster + dedicated health REP (`monitor_health_port`). Modules: `hw_collector.py` (real psutil CPU/RAM/disk/network/battery; GPU fields stay None — no pynvml backend yet), `screen_capture.py` (mss → downscale → JPEG → base64, in-memory only), `vision_client.py` (openai/claude/qwen via sync httpx, worker-thread only), `suggestions.py` (rule-based backfill), `roast_vision.py` (used by the frontend's [DEV] roast-now vision feature). Every `hw_poll_interval_s` broadcasts HWStats; every `screenshot_interval_s` captures the primary monitor and runs vision analysis in a daemon worker thread feeding a queue so the PUB loop never stalls (frontend detects liveness via broadcast absence). ScreenContext carries summary + foreground window title + suggestion. Rule-based suggestions (battery/CPU/RAM/disk) backfill when vision yields none; no API key → app_name-only degradation.

### IPC Layer (shared/)

All cross-process communication uses ZeroMQ (pyzmq) over `tcp://127.0.0.1`. Ports defined in `config.yaml` under `zeromq:`.

| Socket | Pattern | Direction | Purpose |
|--------|---------|-----------|---------|
| LLM main | REQ/REP | Frontend ↔ LLM | ChatRequest → ChatDone |
| LLM stream | PUB/SUB | LLM → Frontend | ChatChunk (streaming text) |
| GSV main | REQ/REP | Frontend ↔ GSV | TTSRequest → AudioEnd |
| GSV audio | PUB/SUB | GSV → Frontend | AudioChunkHeader + WAV bytes (multipart) |
| Monitor | PUB/SUB | Monitor → Frontend | HWStats, ScreenContext |
| Health | REQ/REP (dedicated) | Frontend → LLM/GSV/Monitor | PING/PONG on `llm_health_port` / `gsv_health_port` / `monitor_health_port` |

Key design decisions:
- **Pub before final REP**: streaming chunks go via PUB socket so the frontend can display text/play audio in real-time before the final response arrives.
- **Dedicated health ports**: each backend has a separate REP socket for health checks, running in a daemon thread, so PINGs never block on long LLM/TTS calls.
- **Emotion in the protocol**: ChatDone carries an `emotion` field → drives TTS voice style selection.
- **Audio streaming**: multipart ZMQ messages (frame 0 = JSON header, frame 1+ = WAV bytes).
- **Vision off the PUB thread**: monitor's vision call runs in a worker thread; ZMQ is only touched from the main thread (queue decoupling).
- **Proactive silence via empty reply**: `ChatRequest.proactive=True` uses a dedicated prompt that may answer `{"reply": ""}` — an empty ChatDone full_text makes the frontend skip bubble/motion/TTS. `roast_now=True` (roast-now button) builds the prompt with `allow_silence=False` (no empty-reply escape hatch) and retries once if the model still returns empty.
- **Event manager**: all autonomous behaviors are `PetEvent` subclasses (in `frontend/event_manager.py`) registered on one `EventManager` — a single QTimer drives every event plus non-event tick callbacks (e.g. `proactive.poll_monitor`). Each event declares `name`, `interval_s` (throttle), `blocked_when` (gate names), and `priority` (lower runs first — sleep runs before proactive so a same-tick sleep start gates it). Shared gates — `busy` (chat REQ in flight / TTS phase), `audio` (mid-sentence), `sleeping`, `roasting` (registered by main via `add_gate_provider("roasting", proactive.is_roast_collecting)`), `wake_grace` — are evaluated by the manager, never by the events, so `SleepController` and `ProactiveController` don't reference each other. Adding a new behavior = one `PetEvent` subclass (implement `enabled()` / `evaluate(ctx)`) + a `register()` call in `frontend/main.py`; the manager keeps an unregistered gate open (defaults to not blocking). Logic is Qt-free (QTimer is only created by `start()`), covered by `tests/test_event_manager.py` with an injected fake clock.
- **Wake grace**: after any wake (natural or startled) `monitor.proactive_wake_grace_s` (default 10s) suppresses ambient proactive chatter — edges that accumulated during sleep (e.g. an app_switch, since the is_sleeping guard early-returns before `_prev_app_name`/`_active_reasons` update) would otherwise fire on the first tick after waking and read as "the sleeping pet roasted". The window is edge-detected by the EventManager (sleeping gate flips True→False), not set by SleepController. The grace gate deliberately does NOT update the edge state, so the pending edge still fires once the grace expires. Manual roast-now is unaffected.
- **Roast-now samples before asking**: clicking the roast-now button does NOT reuse the cached monitor data — the cached foreground window/screen summary describes the pet's own window (the user just clicked on it). The frontend instead samples the foreground window once per second over a random `monitor.roast_collect_min_s`–`roast_collect_max_s` window (default 5–10 s) via `shared/windows_utils.get_foreground_window_title()`, aggregates with `most_frequent_title()` (majority vote, pet's own window title excluded — so a click-then-switch to the editor lands on the editor), and only then sends the ChatRequest. Only HWStats/ScreenContext that arrive *during* the window are included; stale pre-click summaries are dropped. With [DEV] `monitor.dev_roast_vision` enabled, the frontend additionally runs `monitor_backend/roast_vision.py` in a daemon worker thread during the same window — 3 evenly-spaced screenshots (fractions 0.15/0.5/0.85) are captured & vision-analyzed inside the frontend process (reusing `capture_screen_b64` + `get_vision_client`; no protocol/socket changes), completed summaries are appended to the ChatRequest context as `屏幕观察N`, and the send is delayed (bounded by `ROAST_VISION_MAX_WAIT_S`, non-blocking two-phase expiry on the 1 Hz tick) until the worker finishes or the deadline passes.
- **Edge dive**: with `frontend.dive_enabled`, at irregular random intervals (`dive_interval_min_s`–`dive_interval_max_s`, re-rolled after each dive; requires `dive_idle_min_s` of no interaction) the pet runs off its *nearest* screen edge (`frontend/dive_logic.py::pick_exit_edge` — shortest run looks intentional), waits off-screen for `dive_offscreen_min_s`–`dive_offscreen_max_s`, then crawls back in through a *random* edge (may be the same one) and rotates back upright as the final step. Smooth eased movement (smoothstep, `frontend/dive_logic.py`) is driven by the controller's own ~60 FPS QTimer interpolating `window.move()` + character rotation per frame — the 1 s event tick only makes state decisions (idle → exiting → offscreen → entering → upright). The head always aims at the screen center: `edge_rotation` maps left→+90° (head right), right→−90°, top→180° (head down), bottom→0°, via the renderer's native canvas-center rotation (v2 `matrixManager.rotate`, v3 `Rotate`); ±90° poses swap the window w/h (center-anchored, invisible when off-screen) so a non-square canvas isn't clipped. The controller exposes the `diving` gate (`add_gate_provider("diving", dive.is_diving)`), listed in sleep/proactive's `blocked_when` so nothing fires while the pet is gone; it is itself blocked by busy/roasting/audio/sleeping, hides the chat input at exit, disables eye tracking (`Drag` reset) for the whole dive, and `note_interaction()`s on return so the off-screen idle time can't trigger an instant sleep. Geometry/decision math lives in `frontend/dive_logic.py` (Qt-free, `tests/test_dive_logic.py`).
- **Random sleep**: with `frontend.sleep_enabled`, after `sleep_idle_min_s` of no interaction the pet rolls `sleep_probability` and sleeps `sleep_min_s`–`sleep_max_s` (window hides; hidden time doesn't count as idle). Decision helpers live in `frontend/sleep_logic.py` — Qt-free (eye-param probing across Cubism 2/3 id conventions, sleep/wake motion-group & expression selection) so tests need no OpenGL context. Clicks, drags, chat submits, and the roast button reset the idle clock; hovering does NOT. Clicking a sleeping pet startles it awake → `ChatRequest(event="wake")` → `build_wake_prompt()` in `personality.py` (no silence escape hatch, one retry — mirrors roast-now) → wake speech TTS (`frontend.wake_speech_enabled`). Mouse eye/head tracking (`model.Drag`) is disabled at sleep entry — `Drag(0, 0)` resets the smoothed drag point so the pose eases back to neutral before the eyes close — and after a startled wake it stays off until the startle motion finishes (widget polls `IsMotionFinished()` every frame; natural wakes re-enable immediately).

### Data Flow (single chat interaction)

```
User input → ChatInput → ChatRequest (REQ) → LLM Backend
  → LLM API call (streaming) → accumulate raw text
  → parse JSON → extract emotion + reply
  → publish ChatChunk via PUB (3-char chunks for visual streaming)
  → return ChatDone (REP) → Frontend
    → TTSRequest (REQ) → GSV Backend
      → GPT-SoVITS API → AudioChunkHeader+WAV (PUB multipart)
      → AudioEnd (REP) → Frontend → play audio
```

## Essential Commands

```bash
# Install (virtual env recommended)
python -m venv venv
venv\Scripts\activate
pip install -e ".[dev]"

# Run all tests
pytest

# Run specific module tests
pytest tests/test_engine.py -v
pytest tests/test_personality.py -v
pytest tests/test_history.py -v

# Quick smoke test (no pytest needed)
python tests/smoke_test.py

# Start the full application
start_pet.bat                          # or
python -m frontend.main                # frontend auto-starts backends

# Debug tools
python scripts/debug_model.py <path>   # analyze Live2D model parts
python scripts/debug_monitor.py        # one-shot hw/capture/vision check (no ZMQ)
python scripts/verify_sleep_proactive.py  # sleep/wake-grace/proactive verification
python scripts/debug_frontend.bat      # frontend with debug params
python scripts/log_monitor.py          # unified color log viewer
```

## Key Code Patterns

### Message Protocol (`shared/protocol.py`)
All IPC messages are Pydantic models defined here, keyed on `type: MessageType`; `parse_message()` is the single parse entry point (documented per-type mapping with graceful fallback). Add new message types here first, then implement handlers in the relevant backend.

```python
class ChatDone(BaseModel):
    type: Literal[MessageType.CHAT_DONE] = MessageType.CHAT_DONE
    id: str
    full_text: str
    emotion: Literal["happy","sad","angry","neutral","excited","gentle","surprised","fearful"]
```

### Emotion Extraction (`llm_backend/engine.py` — `LLMResponse.from_json`)
6-layer fallback parser for LLM output (5 attempts + plain-text fallback). The LLM is prompted to return JSON (`{"emotion": "...", "reply": "..."}`) but real-world output varies. Fallback order: pure JSON → markdown code block → regex JSON block → loose regex → `[EMOTION:xxx]` prefix → plain text.

### Configuration (`shared/config.py`)
Pydantic-validated config loaded from `config.yaml` + `LIVE2DPET_*` environment variable overrides. `load_config()` returns an `AppConfig` with typed sub-models (`LLMConfig`, `GSVConfig`, etc.). `save_config()` writes back with path relativization.

### Settings Dialog (`frontend/settings_window.py`)
Fully data-driven: every editable config field is declared ONCE in the module-level `FIELDS` list (a `FieldSpec` row: key/section/label/widget/options/bounds/group/tab/hook...). The dialog builds its widget tree and `collect_values()` reads it back generically; `settings_handler.py` writes values back with a flat `setattr` loop (only `always_on_top` / `model_dir` / `model_name` are handled explicitly, for their window side-effects). **Adding a config field to the UI = one `FieldSpec` row in `FIELDS`** (guarded by `assert len(FIELDS) == 64`); do NOT reintroduce per-field getters or hand-written widget plumbing. Combo `options` lists (`ENGINE_OPTIONS` etc.) live here; engine-switch default-filling is wired via `hook` on the combo field.

### Streaming Audio (`gsv_backend/main.py`)
Uses ZMQ multipart messages: `send_multipart(pub_socket, AudioChunkHeader(...), wav_bytes)`. The frontend receives via `recv_multipart()` and enqueues chunks into an `AudioPlayer` for playback.

### Personality System (`llm_backend/personality.py`)
`Personality` dataclass with `tone`, `speech_style`, `example_emotions`, and `constraints`. `build_system_prompt()` constructs the full LLM system prompt. Add new personalities to `PERSONALITY_MAP` dict. The `character_description` in config.yaml overrides the personality tone when non-empty (used for custom character definitions).

### Proactive Ambient Comments (monitor → LLM → TTS)
`ChatRequest.proactive=True` (frontend `_check_proactive`, edge-triggered on battery/CPU/app-switch/suggestion) → `build_proactive_prompt()` (in `personality.py`) instructs the LLM to observe-and-speak: no mechanical data dumps, one short line, no questions back, silence allowed (`{"reply": ""}`), no repetition of recent proactive lines (fixed `"proactive"` history session). LLM handler `_handle_proactive_request` passes silence/fallback through as empty ChatDone; frontend skips bubble/motion/TTS on empty full_text.

### Vision Client (`monitor_backend/vision_client.py`)
Mirrors `llm_backend/engine.py` (ABC + factory) but SYNC httpx (runs in the screenshot worker thread). openai/qwen share the OpenAI-compatible client (data-URI `image_url` blocks; qwen defaults to DashScope compatible-mode), claude uses Anthropic Messages (base64 `image` blocks, `x-api-key`). `get_vision_client()` returns None without a key → graceful degradation. `parse_vision_response()` is a 3-layer lenient parser for `{summary, suggestion}`. `build_vision_prompt()` is the single source of truth for the vision prompt (shared by the monitor worker, the frontend roast-now [DEV] feature, and `scripts/debug_monitor.py`). The frontend's [DEV] `dev_roast_vision` feature reuses this module directly inside a worker thread — the httpx client must be created AND closed on the same (worker) thread, never shared across threads. Privacy note: each roast with the feature enabled sends 3 extra in-memory screenshots to the vision provider (same surface as the existing pipeline).

### Health Check (`shared/zmq_utils.py` — `HealthChecker`)
Each backend runs a daemon thread listening on a dedicated health port. Frontend pings all backends every `heartbeat_interval_s`. On timeout → `on_dead` callback; on recovery → `on_alive`. REQ socket errors trigger automatic socket recreation (REQ strict send/recv alternation means a timeout corrupts the socket state).

### Backend Lifecycle (`frontend/process_manager.py` — `ProcessManager`)
Frontend spawns backends as subprocesses via `subprocess.Popen(["python", "-m", f"{module}.main"])`. Set `LIVE2DPET_EXTERNAL_BACKENDS=1` to manage backends externally (e.g., separate console windows via `start_pet.bat`). Clean shutdown: ZMQ SHUTDOWN message → process.terminate() → process.wait(5s) → process.kill().

## Testing Notes

- Tests use `pytest` with `pytest-asyncio` for async tests.
- CI runs on GitHub Actions (`.github/workflows/ci.yml`): pytest on ubuntu/windows × Python 3.12/3.14, plus a `build_release.py` packaging verification step. Tag pushes (`v*`) trigger `release.yml`, which builds the release ZIP and opens a draft GitHub Release.
- `smoke_test.py` tests LLM response parsing, personality prompt building, and history management without pytest.
- Monitor Backend tests (`tests/test_monitor_hw.py`, `test_monitor_screen.py`) mock psutil/mss via `unittest.mock.patch`; vision client tests use `httpx.MockTransport` — no live API calls.
- Frontend logic tests are Qt-free: `test_sleep_logic.py` (pure helpers, deterministic `rng`), `test_dive_logic.py` (edge geometry, entry/exit targets, easing, deterministic `rng`), `test_windows_utils.py`, `test_wake_prompt.py` / `test_proactive_prompt.py` (prompt builders), `test_roast_vision.py` (mock vision client + capture).
- `scripts/debug_monitor.py` gives a ZMQ-free single-shot check of hardware stats, capture, and vision without launching the full stack.
- `scripts/verify_sleep_proactive.py` verifies the sleep ↔ proactive/wake-grace interplay against a running stack.
- Live2D rendering tests require an OpenGL context (no automated tests yet).

## Config Environment Variables

| Variable | Config Path |
|----------|-------------|
| `LIVE2DPET_LLM_API_KEY` | `llm.api_key` |
| `LIVE2DPET_LLM_BASE_URL` | `llm.base_url` |
| `LIVE2DPET_LLM_ENGINE` | `llm.engine` |
| `LIVE2DPET_LLM_MODEL` | `llm.model` |
| `LIVE2DPET_GSV_ENGINE` | `gsv.engine` |
| `LIVE2DPET_GSV_API_URL` | `gsv.gptsovits_api_url` |
| `LIVE2DPET_VISION_API_KEY` | `monitor.vision_api_key` |
| `LIVE2DPET_VISION_MODEL` | `monitor.vision_model` |
| `LIVE2DPET_EXTERNAL_BACKENDS=1` | (no config key — controls process spawning) |
| `LIVE2DPET_FORCE_RENDERER=v2` | (debug: force Live2D renderer) |
| `LIVE2DPET_DEBUG_PARTS=1` | (debug: log model parts) |
