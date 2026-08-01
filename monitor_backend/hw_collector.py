"""Hardware statistics collection via psutil.

Collects one snapshot of CPU / RAM / disk / network / battery usage and
maps it onto the shared HWStats protocol message. Each sensor is read in
its own try/except so a single failing sensor (e.g. no battery on a
desktop) never kills the broadcast — the field keeps its zero/None default.

Phase 5: real psutil data replaces the Phase-1 placeholder broadcast.
"""

from __future__ import annotations

import logging
import time
from typing import Optional

import psutil

from shared.protocol import HWStats

log = logging.getLogger(__name__)


def seed_cpu_counters() -> None:
    """Prime psutil's CPU counters so the first broadcast is a real delta.

    psutil.cpu_percent(interval=None) returns 0.0 on its first call because
    it has no previous sample to diff against. Called once at startup.
    """
    try:
        psutil.cpu_percent(interval=None)
        psutil.cpu_percent(interval=None)
    except Exception as e:  # pragma: no cover - defensive, psutil is reliable
        log.warning(f"Failed to seed CPU counters: {e}")


def collect_hw_stats(
    last_net: Optional[dict[str, int]] = None,
) -> tuple[HWStats, dict[str, int]]:
    """Collect one hardware snapshot → HWStats.

    Args:
        last_net: Cumulative network counters {'sent', 'recv'} from the
            previous call, or None on the first call (deltas are then zero).

    Returns:
        (HWStats, new_last_net) — the stats message and the network counters
        to pass back on the next call.
    """
    now = time.time()

    # ── CPU (non-blocking; delta since previous call) ──
    cpu_percent = 0.0
    cpu_per_core: list[float] = []
    try:
        cpu_percent = float(psutil.cpu_percent(interval=None) or 0.0)
    except Exception as e:
        log.warning(f"CPU percent read failed: {e}")
    try:
        cpu_per_core = [float(v or 0.0) for v in psutil.cpu_percent(interval=None, percpu=True)]
    except Exception as e:
        log.warning(f"CPU per-core read failed: {e}")

    # ── RAM ──
    ram_percent = 0.0
    ram_used_gb = 0.0
    ram_total_gb = 0.0
    try:
        vm = psutil.virtual_memory()
        ram_percent = float(vm.percent)
        ram_used_gb = vm.used / 2**30
        ram_total_gb = vm.total / 2**30
    except Exception as e:
        log.warning(f"RAM read failed: {e}")

    # ── Disk (system drive) ──
    disk_percent = 0.0
    try:
        mount = psutil.disk_partitions()[0].mountpoint
        disk_percent = float(psutil.disk_usage(mount).percent)
    except Exception as e:
        log.warning(f"Disk read failed: {e}")

    # ── Network (per-interval deltas — a rate is more useful than the
    #    cumulative counters) ──
    net_sent_bytes = 0
    net_recv_bytes = 0
    # On read failure, KEEP the previous cumulative counters: resetting them
    # to zero would make the next successful read report the whole uptime
    # delta as one GB-scale spike. (First call has no baseline — deltas are 0.)
    new_last_net: Optional[dict[str, int]] = last_net or {"sent": 0, "recv": 0}
    try:
        net = psutil.net_io_counters()
        new_last_net = {"sent": net.bytes_sent, "recv": net.bytes_recv}
        if last_net is not None:
            net_sent_bytes = max(0, net.bytes_sent - last_net["sent"])
            net_recv_bytes = max(0, net.bytes_recv - last_net["recv"])
    except Exception as e:
        log.warning(f"Network read failed: {e}")

    # ── Battery (None on desktops — protocol field is Optional) ──
    battery_percent: Optional[float] = None
    battery_plugged: Optional[bool] = None
    try:
        batt = psutil.sensors_battery()
        if batt is not None:
            battery_percent = float(batt.percent)
            battery_plugged = bool(batt.power_plugged)
    except Exception as e:
        log.warning(f"Battery read failed: {e}")

    # GPU fields stay None — no pynvml backend yet.

    stats = HWStats(
        timestamp=now,
        cpu_percent=cpu_percent,
        cpu_per_core=cpu_per_core,
        ram_percent=ram_percent,
        ram_used_gb=ram_used_gb,
        ram_total_gb=ram_total_gb,
        disk_percent=disk_percent,
        net_sent_bytes=net_sent_bytes,
        net_recv_bytes=net_recv_bytes,
        battery_percent=battery_percent,
        battery_plugged=battery_plugged,
    )
    return stats, new_last_net
