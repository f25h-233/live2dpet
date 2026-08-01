"""Tests for monitor_backend.hw_collector — psutil → HWStats mapping.

Uses unittest.mock to fake psutil so tests run anywhere (no real sensors).
"""

import unittest.mock as mock

from monitor_backend.hw_collector import collect_hw_stats, seed_cpu_counters


class FakeNetCounters:
    bytes_sent = 1000
    bytes_recv = 2000


class FakeVM:
    percent = 55.5
    used = 4 * 2**30
    total = 16 * 2**30


class FakeBattery:
    percent = 80.0
    power_plugged = True


class TestSeedCpuCounters:
    def test_calls_cpu_percent_twice(self):
        psutil = mock.MagicMock()
        with mock.patch("monitor_backend.hw_collector.psutil", psutil):
            seed_cpu_counters()
        assert psutil.cpu_percent.call_count == 2

    def test_seed_failure_is_silent(self):
        psutil = mock.MagicMock()
        psutil.cpu_percent.side_effect = RuntimeError("boom")
        with mock.patch("monitor_backend.hw_collector.psutil", psutil):
            seed_cpu_counters()  # must not raise


class TestCollectHwStats:
    def _fake_psutil(self):
        psutil = mock.MagicMock()
        psutil.cpu_percent.return_value = 42.0
        psutil.virtual_memory.return_value = FakeVM()
        psutil.disk_partitions.return_value = [mock.Mock(mountpoint="C:\\")]
        psutil.disk_usage.return_value = mock.Mock(percent=61.0)
        psutil.net_io_counters.return_value = FakeNetCounters()
        psutil.sensors_battery.return_value = FakeBattery()
        return psutil

    def test_maps_cpu_ram_disk_network_battery(self):
        with mock.patch(
            "monitor_backend.hw_collector.psutil", self._fake_psutil()
        ):
            stats, last_net = collect_hw_stats(None)

        assert stats.cpu_percent == 42.0
        assert stats.ram_percent == 55.5
        assert abs(stats.ram_used_gb - 4.0) < 1e-6
        assert abs(stats.ram_total_gb - 16.0) < 1e-6
        assert stats.disk_percent == 61.0
        assert stats.battery_percent == 80.0
        assert stats.battery_plugged is True
        # First call → zero deltas
        assert stats.net_sent_bytes == 0
        assert stats.net_recv_bytes == 0
        assert last_net == {"sent": 1000, "recv": 2000}
        # GPU fields stay None (no pynvml backend)
        assert stats.gpu_percent is None
        assert stats.gpu_name is None

    def test_net_deltas_on_second_call(self):
        psutil = self._fake_psutil()
        with mock.patch("monitor_backend.hw_collector.psutil", psutil):
            _, last_net = collect_hw_stats(None)
            psutil.net_io_counters.return_value = mock.Mock(
                bytes_sent=1500, bytes_recv=2600
            )
            stats2, _ = collect_hw_stats(last_net)

        assert stats2.net_sent_bytes == 500
        assert stats2.net_recv_bytes == 600

    def test_no_battery_returns_none(self):
        psutil = self._fake_psutil()
        psutil.sensors_battery.return_value = None  # desktop
        with mock.patch("monitor_backend.hw_collector.psutil", psutil):
            stats, _ = collect_hw_stats(None)
        assert stats.battery_percent is None
        assert stats.battery_plugged is None

    def test_single_sensor_failure_keeps_defaults(self):
        """One failing sensor must not kill the broadcast."""
        psutil = self._fake_psutil()
        psutil.virtual_memory.side_effect = RuntimeError("no permission")

        def _sensors_battery():
            raise RuntimeError("no battery driver")

        psutil.sensors_battery.side_effect = _sensors_battery

        with mock.patch("monitor_backend.hw_collector.psutil", psutil):
            stats, last_net = collect_hw_stats(None)

        # Failed sensors → defaults, others still populated
        assert stats.ram_percent == 0.0
        assert stats.battery_percent is None
        assert stats.cpu_percent == 42.0
        assert stats.disk_percent == 61.0
        assert last_net == {"sent": 1000, "recv": 2000}

    def test_per_core_list(self):
        psutil = self._fake_psutil()
        psutil.cpu_percent.side_effect = lambda interval=None, percpu=False: (
            [10.0, 20.0, 30.0] if percpu else 42.0
        )
        with mock.patch("monitor_backend.hw_collector.psutil", psutil):
            stats, _ = collect_hw_stats(None)
        assert stats.cpu_per_core == [10.0, 20.0, 30.0]
