"""Monitor Backend debug tool — ZMQ-free single-shot diagnostics.

Prints one real hardware snapshot, capture statistics, and (with a vision
API key configured) one vision analysis. All in-memory — nothing is
written to disk.

Usage:
    python scripts/debug_monitor.py [--vision] [--no-capture]
"""

from __future__ import annotations

import argparse
import logging
import sys

from shared.config import load_config

sys.path.insert(0, ".")  # ensure project root importable when run as script


def main() -> None:
    parser = argparse.ArgumentParser(description="Live2D Pet — monitor backend debug tool")
    parser.add_argument("--vision", action="store_true", help="run one vision analysis (needs API key)")
    parser.add_argument("--no-capture", action="store_true", help="skip screen capture")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(levelname)-8s %(message)s")
    log = logging.getLogger("debug_monitor")

    config = load_config()
    log.info(f"Monitor config: hw_poll={config.monitor.hw_poll_interval_s}s, "
             f"screenshot={config.monitor.screenshot_interval_s}s, "
             f"enabled={config.monitor.screenshot_enabled}, "
             f"vision_api={config.monitor.vision_api}/{config.monitor.vision_model}")

    # ── 1. Hardware snapshot ──
    from monitor_backend.hw_collector import collect_hw_stats, seed_cpu_counters

    seed_cpu_counters()
    stats, _ = collect_hw_stats(None)
    print()
    print("── Hardware snapshot ──")
    print(f"  CPU: {stats.cpu_percent:.0f}%  (per-core: {[f'{c:.0f}%' for c in stats.cpu_per_core]})")
    print(f"  RAM: {stats.ram_percent:.0f}%  ({stats.ram_used_gb:.1f}/{stats.ram_total_gb:.1f} GB)")
    print(f"  Disk: {stats.disk_percent:.0f}%")
    print(f"  Net delta: {stats.net_sent_bytes} B/s up, {stats.net_recv_bytes} B/s down")
    if stats.battery_percent is not None:
        print(f"  Battery: {stats.battery_percent:.0f}%"
              f"{' (plugged)' if stats.battery_plugged else ''}")
    else:
        print("  Battery: n/a")

    # ── 2. Screen capture ──
    from monitor_backend.screen_capture import capture_screen_b64, get_foreground_window_title

    app_name = get_foreground_window_title()
    print(f"\n── Screen ──")
    print(f"  Foreground window: {app_name!r}")

    image_b64 = None
    if not args.no_capture:
        image_b64 = capture_screen_b64(config.monitor)
        if image_b64 is None:
            print("  Capture: FAILED (locked screen / Pillow missing?)")
        else:
            import base64

            raw = base64.b64decode(image_b64)
            print(f"  Capture: OK — {len(raw)} bytes JPEG, base64 len={len(image_b64)}")

    # ── 3. Vision analysis (optional) ──
    if args.vision and image_b64:
        from monitor_backend.vision_client import build_vision_prompt, get_vision_client

        client = get_vision_client(config.monitor)
        if client is None:
            log.warning("No vision API key — set LIVE2DPET_VISION_API_KEY")
        else:
            try:
                result = client.analyze(image_b64, build_vision_prompt(config.monitor))
                print("\n── Vision analysis ──")
                print(f"  summary:    {result.summary!r}")
                print(f"  suggestion: {result.suggestion!r}")
            finally:
                client.close()
    elif args.vision:
        log.info("Vision skipped (no capture)")

    # ── 4. Rule suggestion ──
    from monitor_backend.suggestions import build_rule_suggestion

    suggestion = build_rule_suggestion(config.monitor, stats)
    print(f"\n── Rule suggestion ──")
    print(f"  {suggestion!r}")

    print("\nDone.")


if __name__ == "__main__":
    main()
