"""Tests for monitor_backend.suggestions — rule-based proactive suggestions."""

from monitor_backend.suggestions import build_rule_suggestion
from shared.config import MonitorConfig
from shared.protocol import HWStats


def make_config(**overrides):
    return MonitorConfig(**overrides)


def make_stats(
    cpu=0.0,
    ram=0.0,
    disk=0.0,
    battery_percent=None,
    battery_plugged=None,
):
    return HWStats(
        cpu_percent=cpu,
        ram_percent=ram,
        disk_percent=disk,
        battery_percent=battery_percent,
        battery_plugged=battery_plugged,
    )


class TestPriorityOrder:
    """Battery > CPU > RAM > disk; first matching rule wins."""

    def test_battery_outranks_all(self):
        cfg = make_config()
        stats = make_stats(cpu=99, ram=99, disk=99, battery_percent=15, battery_plugged=False)
        s = build_rule_suggestion(cfg, stats)
        assert s is not None and "电量" in s

    def test_cpu_outranks_ram_and_disk(self):
        cfg = make_config()
        stats = make_stats(cpu=99, ram=99, disk=99)
        s = build_rule_suggestion(cfg, stats)
        assert s is not None and "CPU" in s

    def test_ram_outranks_disk(self):
        cfg = make_config()
        stats = make_stats(cpu=10, ram=99, disk=99)
        s = build_rule_suggestion(cfg, stats)
        assert s is not None and "内存" in s

    def test_disk_last(self):
        cfg = make_config()
        stats = make_stats(cpu=10, ram=10, disk=99)
        s = build_rule_suggestion(cfg, stats)
        assert s is not None and "磁盘" in s

    def test_nothing_applies_returns_none(self):
        cfg = make_config()
        stats = make_stats(cpu=10, ram=50, disk=50)
        assert build_rule_suggestion(cfg, stats) is None


class TestThresholdBoundaries:
    """Rules fire strictly above (below for battery) their threshold."""

    def test_ram_strictly_above_threshold(self):
        cfg = make_config()
        stats = make_stats(cpu=10, ram=90.0, disk=10)
        # Exactly at threshold → no suggestion
        assert build_rule_suggestion(cfg, stats) is None
        stats = make_stats(cpu=10, ram=90.1, disk=10)
        assert build_rule_suggestion(cfg, stats) is not None

    def test_disk_strictly_above_threshold(self):
        cfg = make_config()
        stats = make_stats(cpu=10, ram=10, disk=95.0)
        assert build_rule_suggestion(cfg, stats) is None
        stats = make_stats(cpu=10, ram=10, disk=95.1)
        assert build_rule_suggestion(cfg, stats) is not None

    def test_cpu_uses_plus_10_headroom(self):
        cfg = make_config(proactive_cpu_high_threshold=80.0)
        stats = make_stats(cpu=90.0, ram=10, disk=10)
        assert build_rule_suggestion(cfg, stats) is None
        stats = make_stats(cpu=90.1, ram=10, disk=10)
        assert build_rule_suggestion(cfg, stats) is not None

    def test_battery_strictly_below_threshold(self):
        cfg = make_config(proactive_battery_low_threshold=20.0)
        stats = make_stats(battery_percent=20.0, battery_plugged=False)
        assert build_rule_suggestion(cfg, stats) is None
        stats = make_stats(battery_percent=19.9, battery_plugged=False)
        assert build_rule_suggestion(cfg, stats) is not None

    def test_plugged_battery_skipped(self):
        cfg = make_config()
        stats = make_stats(battery_percent=5, battery_plugged=True)
        assert build_rule_suggestion(cfg, stats) is None

    def test_custom_thresholds_from_config(self):
        cfg = make_config(suggestion_ram_threshold=75.0, suggestion_disk_threshold=80.0)
        stats = make_stats(cpu=10, ram=76, disk=10)
        assert "内存" in build_rule_suggestion(cfg, stats)
        stats = make_stats(cpu=10, ram=10, disk=81)
        assert "磁盘" in build_rule_suggestion(cfg, stats)
