"""Monitor-driven ambient speech: proactive comments + roast-now button.

Polls the monitor backend broadcasts (HWStats / ScreenContext), caches the
latest snapshot, edge-triggers proactive ChatRequests, and implements the
manual "roast now" flow — foreground-window sampling over a random window
plus the [DEV] dev_roast_vision screenshot pipeline.

It is a PetEvent: the EventManager drives evaluate() on its interval and
applies the shared gates (busy / roasting / audio / sleeping / wake-grace),
so the wake-grace deadline that used to be read from SleepController is now
the manager's own state — this controller no longer references
SleepController at all. poll_monitor() runs as a manager tick callback
(data pipe, not an event).
"""

import logging
import random
import threading
import time
from collections import deque

import zmq
from PySide6.QtCore import QTimer

from frontend.event_manager import EventManager, PetEvent
from monitor_backend.roast_vision import (
    ROAST_VISION_MAX_WAIT_S,
    build_vision_context_part,
    collect_roast_vision_shots,
)
from shared.protocol import MessageType
from shared.windows_utils import get_foreground_window_title, most_frequent_title
from shared.zmq_utils import recv_json

logger = logging.getLogger(__name__)


class ProactiveController(PetEvent):
    """Monitor polling + proactive ambient comments + roast-now button.

    Args:
        config: Shared AppConfig (mutated in place by the settings dialog).
        window: The PetWindow — bubble/input UI and sleep state live here.
        chat: ChatController — the proactive send path (busy/audio/sleeping/
              wake-grace gates come from the EventManager instead).
        audio_player: Frontend AudioPlayer (mid-sentence guard).
        monitor_socket: SUB socket for HWStats / ScreenContext broadcasts.
    """

    # PetEvent declaration — the manager applies these gates and throttle.
    name = "proactive"
    blocked_when = frozenset({"busy", "roasting", "audio", "sleeping", "wake_grace", "diving"})
    priority = 20  # runs after sleep: a same-tick sleep start blocks it

    def __init__(self, config, window, chat, audio_player, monitor_socket):
        super().__init__()
        self.interval_s = config.monitor.proactive_interval_s
        self._config = config
        self._window = window
        self._chat = chat
        self._audio_player = audio_player
        self._monitor_socket = monitor_socket

        self._latest_hw = None
        self._latest_screen = None
        self._prev_app_name = None
        # CPU sample ring — sized for a ~16s window regardless of the
        # configured poll interval (the hardcoded 8 assumed the default 2s poll)
        self._cpu_samples: deque = deque(
            maxlen=max(8, int(16.0 / max(config.monitor.hw_poll_interval_s, 0.5)))
        )
        self._active_reasons: set = set()   # edge-trigger bookkeeping

        # roast-now collection: after the click the frontend samples the
        # foreground window for a few seconds before asking the LLM, so the
        # roast reflects what the user does AFTER clicking, not the pet window
        self._roast_collecting = False
        self._roast_timer: QTimer | None = None
        self._roast_samples: list = []
        # [DEV] dev_roast_vision: daemon worker running roast_vision.collect_*;
        # results are written into the per-round closure list (see
        # request_roast_now) and read once at finalize — never shared
        # between rounds, so a late worker can't pollute the next roast.
        self._roast_vision_thread: threading.Thread | None = None
        self._roast_vision_waiting = False
        self._roast_vision_deadline = 0.0

    # ── Public API (used by main / settings) ──

    def is_roast_collecting(self) -> bool:
        """True while a roast-now collection window is running."""
        return self._roast_collecting

    def reset_cache(self) -> None:
        """Clear cached monitor data (called before a monitor hot-restart).

        The cache describes the pre-restart backend — clear it so nothing
        edge-triggers on stale readings.
        """
        self._latest_hw = None
        self._latest_screen = None
        self._cpu_samples.clear()
        self._active_reasons.clear()
        self._prev_app_name = None

    # ── Qt timer callbacks (wired by main) ──

    def poll_monitor(self):
        """Poll for monitor backend broadcasts and cache the latest data.

        HWStats and ScreenContext are cached for the proactive trigger;
        liveness is implied by HWStats arriving at all.
        """
        try:
            msg = recv_json(self._monitor_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.HW_STATS:
                self._latest_hw = msg  # type: ignore
                self._cpu_samples.append(msg.cpu_percent)
                logger.debug(
                    f"HWStats: cpu={msg.cpu_percent:.0f}%, "
                    f"ram={msg.ram_percent:.0f}%, disk={msg.disk_percent:.0f}%"
                )
            elif msg.type == MessageType.SCREEN_CONTEXT:
                self._latest_screen = msg  # type: ignore
                logger.info(
                    f"ScreenContext: app={msg.app_name!r}, "
                    f"summary='{(msg.summary or '')[:30]}', "
                    f"suggestion={msg.suggestion!r}"
                )
            else:
                logger.debug(f"Monitor: {msg.type}")
        except zmq.Again:
            pass  # No data available
        except Exception as e:
            logger.debug(f"Monitor poll error: {e}")

    def enabled(self) -> bool:
        return self._config.monitor.proactive_enabled

    def evaluate(self, ctx: EventManager) -> None:
        """Decide whether the pet should speak unprompted (manager gates
        apply — busy / roasting / audio / sleeping / wake-grace).

        Edge-triggered on _active_reasons so a persistent condition (low
        battery, sustained high CPU) is commented on once, not every tick.
        Gates on pet-busy state so the REQ send→recv alternation is never
        violated.
        """
        if self._latest_hw is None and self._latest_screen is None:
            return  # no monitor data yet

        reasons: list[str] = []
        hw = self._latest_hw
        if (
            hw
            and hw.battery_percent is not None
            and not hw.battery_plugged
            and hw.battery_percent < self._config.monitor.proactive_battery_low_threshold
        ):
            # Stable key — the percentage must NOT be part of the reason:
            # it changes as the battery drains, which would re-trigger the
            # edge detector on every 1% drop.
            reasons.append("battery_low")
        if (
            hw
            and len(self._cpu_samples) >= 3
            # deque has no slicing — convert before the [-3:] window
            and sum(list(self._cpu_samples)[-3:]) / 3
            > self._config.monitor.proactive_cpu_high_threshold
        ):
            reasons.append("cpu_high")  # sustained (3 samples × 2s avg)
        if (
            self._latest_screen
            and self._latest_screen.app_name
            and self._latest_screen.app_name != self._prev_app_name
        ):
            reasons.append("app_switch")  # foreground app switched
        if self._latest_screen and self._latest_screen.suggestion:
            reasons.append("suggestion")

        new = set(reasons) - self._active_reasons
        if "app_switch" in reasons:
            # A foreground-app name change is its own fresh edge (the
            # _prev_app_name comparison above) — never dedup it against an
            # older app_switch that was already consumed, or a NEW app
            # switch could never fire again.
            new.add("app_switch")
        self._active_reasons = set(reasons)
        self._prev_app_name = self._latest_screen.app_name if self._latest_screen else None
        if not reasons or not new:
            return  # nothing new worth saying

        context = self._build_context(
            self._latest_hw,
            self._latest_screen,
            self._latest_screen.app_name if self._latest_screen else None,
        )
        self._chat.send_proactive(context, roast_now=False)

    def request_roast_now(self):
        """Manual "roast now" button → sample the foreground window, then send.

        Unlike check(), the context is NOT built from cached monitor data:
        the user just clicked on the pet, so the cached foreground window
        (and screen summary) most likely describes the pet's own window —
        the LLM would roast "主人在看自己". Instead, sample the foreground
        window once per second for a random window
        (roast_collect_min_s..roast_collect_max_s, default 5–10 s) so a
        mid-window app switch (e.g. back to the editor) is captured, then
        send with the fresh observation. roast_now=True forbids silence —
        a user click must always get a spoken line.
        """
        if self._chat.is_busy() or self._roast_collecting:
            logger.debug("Pet busy, skipping manual proactive request")
            return
        if self._window.live2d_widget.is_sleeping:
            # Defensive: the roast button lives inside the chat input, which
            # _enter_sleep hides, so this should be unreachable — but the
            # invariant is safer stated here than assumed by UI plumbing.
            logger.debug("Pet is asleep, skipping manual proactive request")
            return
        if self._latest_hw is None and self._latest_screen is None:
            logger.debug("No monitor data yet, skipping manual proactive request")
            return

        # Grey out input immediately so re-clicks can't stack collections;
        # the bubble hints that the pet is observing before it speaks.
        self._window.set_input_enabled(False)
        self._window.chat_bubble.clear()
        self._window.chat_bubble.show_text(
            f"（让我先看看{self._config.llm.user_identity}接下来要做什么…）"
        )
        self._roast_collecting = True
        self._roast_samples = []
        start_screen = self._latest_screen
        window_s = random.uniform(
            self._config.monitor.roast_collect_min_s,
            self._config.monitor.roast_collect_max_s,
        )
        start_time = time.monotonic()

        # [DEV] dev_roast_vision: also take & vision-analyze screenshots
        # during the window, in a daemon worker (reuses monitor_backend
        # modules — no protocol/socket changes). Snapshot the config so a
        # concurrent settings-dialog save can't mutate fields mid-collection.
        # Results land in a per-round LOCAL list captured by the worker
        # closure: the daemon may outlive the collection window (deadline
        # hit), and a quick second roast must never inherit the previous
        # round's late summaries (they used to share one instance list).
        vision_results: list = []
        self._roast_vision_thread = None
        self._roast_vision_waiting = False
        self._roast_vision_deadline = 0.0
        if self._config.monitor.dev_roast_vision and self._config.monitor.vision_api_key:
            monitor_cfg = self._config.monitor.model_copy()

            def _run_roast_vision():
                try:
                    vision_results.extend(
                        collect_roast_vision_shots(
                            monitor_cfg,
                            window_s,
                            deadline=start_time + window_s + ROAST_VISION_MAX_WAIT_S,
                        )
                    )
                except Exception as e:
                    logger.error(f"Roast vision worker failed: {e}")

            self._roast_vision_thread = threading.Thread(
                target=_run_roast_vision, daemon=True, name="roast-vision"
            )
            self._roast_vision_thread.start()
            logger.info("[DEV] dev_roast_vision: 3-shot vision collection started")

        def _collect_tick():
            """Sample the foreground window until the collection window ends.

            Two-phase expiry when dev_roast_vision is active: once the window
            elapses, keep ticking (no sampling) until the vision worker
            finishes or ROAST_VISION_MAX_WAIT_S passes, then finalize with
            whatever completed — the Qt main thread is never blocked.
            """
            was_waiting = self._roast_vision_waiting
            if was_waiting:
                if (
                    self._roast_vision_thread is not None
                    and self._roast_vision_thread.is_alive()
                    and time.monotonic() < self._roast_vision_deadline
                ):
                    return  # keep waiting; worker results arrive on their own
                if self._roast_vision_thread is not None and self._roast_vision_thread.is_alive():
                    logger.warning(
                        "Roast vision deadline hit — sending with "
                        f"{len(vision_results)} completed shot(s)"
                    )
                self._roast_vision_waiting = False

            self._roast_samples.append(get_foreground_window_title())
            if time.monotonic() - start_time < window_s:
                return

            if (
                not was_waiting  # arm the bounded wait only once, on window expiry
                and self._roast_vision_thread is not None
                and self._roast_vision_thread.is_alive()
                and self._config.monitor.dev_roast_vision
            ):
                # Window expired but vision still running — bounded wait
                # (a worker still alive at the deadline finalizes with the
                # partial set below instead of re-arming forever).
                self._roast_vision_waiting = True
                self._roast_vision_deadline = time.monotonic() + ROAST_VISION_MAX_WAIT_S
                return

            if self._roast_timer is not None:
                self._roast_timer.stop()
            # Only data that arrived DURING the window counts — the cached
            # screen describes the pre-click desktop (i.e. the pet window).
            fresh_screen = self._latest_screen if self._latest_screen is not start_screen else None
            app_name = most_frequent_title(self._roast_samples, exclude=self._window.windowTitle())
            if app_name is None and fresh_screen is not None:
                app_name = fresh_screen.app_name
            context = self._build_context(self._latest_hw, fresh_screen, app_name)
            # [DEV] append completed vision summaries (may be zero)
            vision_part = build_vision_context_part(list(vision_results))
            if vision_part:
                context = context + vision_part
            try:
                self._chat.send_proactive(context, roast_now=True)
                logger.info(
                    f"Manual proactive sent: window={window_s:.1f}s "
                    f"samples={len(self._roast_samples)} app={app_name!r} "
                    f"vision_shots={len(vision_results)}"
                )
            except Exception as e:
                logger.error(f"Failed to send manual proactive ChatRequest: {e}")
                self._window.set_input_enabled(True)
                self._window.chat_bubble.clear()
            finally:
                self._roast_collecting = False

        self._roast_timer = QTimer()
        self._roast_timer.timeout.connect(_collect_tick)
        self._roast_timer.start(1000)

    # ── Helpers ──

    def _build_context(self, hw, screen, app_name=None) -> str:
        """Assemble the observation context string for the LLM.

        app_name is passed explicitly so the roast-now path can supply its
        freshly sampled foreground window (which may differ from the
        cached screen's app_name, or there may be no fresh screen at all).
        """
        parts = []
        if hw:
            parts.append(
                f"CPU {hw.cpu_percent:.0f}%，内存 {hw.ram_percent:.0f}%，磁盘 {hw.disk_percent:.0f}%"
            )
            if hw.battery_percent is not None:
                parts.append(
                    f"电量 {hw.battery_percent:.0f}%"
                    f"{'（充电中）' if hw.battery_plugged else ''}"
                )
        if screen and screen.summary:
            parts.append(f"屏幕：{screen.summary}")
        if app_name:
            parts.append(f"前台应用：{app_name}")
        if screen and screen.suggestion:
            parts.append(f"建议：{screen.suggestion}")
        return "；".join(parts)
