"""Rule-based proactive comment suggestions.

Pure logic (no psutil/mss/network) so it is unit-testable in isolation.
Used as a fallback when the vision model produced no suggestion, and as a
safety net in the monitor backend so a ScreenContext always carries
something worth commenting on.

Phase 5: rule suggestions power proactive ambient comments.
"""

from __future__ import annotations

from typing import Optional

from shared.config import MonitorConfig
from shared.protocol import HWStats


def build_rule_suggestion(
    config: MonitorConfig,
    stats: HWStats,
) -> Optional[str]:
    """Build a proactive comment suggestion from hardware stats.

    First matching rule wins, in priority order (battery is most urgent):
        battery < threshold and not plugged  → remind to charge
        cpu > cpu_high_threshold + 10        → heavy workload
        ram > suggestion_ram_threshold       → memory pressure
        disk > suggestion_disk_threshold     → disk full

    Args:
        config: Monitor config with proactive_*/suggestion_* thresholds.
        stats: Latest HWStats snapshot.

    Returns:
        A human-sounding suggestion string, or None if nothing applies.
    """
    if (
        stats.battery_percent is not None
        and stats.battery_plugged is not None
        and not stats.battery_plugged
        and stats.battery_percent < config.proactive_battery_low_threshold
    ):
        return f"主人，电量只剩{stats.battery_percent:.0f}%了，记得充电哦~"

    if stats.cpu_percent > config.proactive_cpu_high_threshold + 10:
        return "主人辛苦了，CPU都快跑满啦，歇口气吧~"

    if stats.ram_percent > config.suggestion_ram_threshold:
        return "内存快满了，要不要关掉几个程序呀？"

    if stats.disk_percent > config.suggestion_disk_threshold:
        return "磁盘快满了，该清理一下啦~"

    return None
