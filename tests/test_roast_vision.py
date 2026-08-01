"""Tests for monitor_backend.roast_vision — [DEV] roast-now multimodal sampling.

Mocks the capture and the vision client at the module seams; no live API
calls, no real screenshots, no real sleeping.
"""

import unittest.mock as mock

from monitor_backend.roast_vision import (
    DEFAULT_SHOT_FRACTIONS,
    build_vision_context_part,
    build_vision_prompt,
    collect_roast_vision_shots,
)
from monitor_backend.vision_client import VisionResult
from shared.config import MonitorConfig


class FakeTime:
    """Deterministic monotonic clock; sleep() advances it (no real waiting)."""

    def __init__(self, start=1000.0):
        self.now = start

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, seconds)


class FakeVisionClient:
    def __init__(self, results):
        self.results = list(results)
        self.closed = False

    def analyze(self, image_b64, prompt):
        return self.results.pop(0) if self.results else VisionResult()

    def close(self):
        self.closed = True


def _config(**overrides) -> MonitorConfig:
    cfg = MonitorConfig()
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _run(fake_time, client=None, capture_results=("b64", "b64", "b64"), **kwargs):
    """Run collect_roast_vision_shots with everything mocked.

    Returns (results, fake_client, capture_times).
    """
    capture_times = []
    capture_results = list(capture_results)

    def _fake_capture(config):
        capture_times.append(fake_time.monotonic())
        return capture_results.pop(0) if len(capture_results) > 1 else capture_results[0]

    if client is None:
        client = FakeVisionClient(
            [VisionResult(summary=f"s{i}") for i in range(1, 4)]
        )

    with mock.patch("monitor_backend.roast_vision.time", fake_time), mock.patch(
        "monitor_backend.roast_vision.capture_screen_b64", side_effect=_fake_capture
    ), mock.patch(
        "monitor_backend.roast_vision.get_vision_client", return_value=client
    ):
        results = collect_roast_vision_shots(_config(), window_s=10.0, **kwargs)
    return results, client, capture_times


class TestCollectRoastVisionShots:
    def test_three_shots_at_spread_times(self):
        fake_time = FakeTime()
        results, client, capture_times = _run(fake_time)
        # fractions (0.15, 0.5, 0.85) × 10s window from t=1000
        assert capture_times == [1001.5, 1005.0, 1008.5]
        assert [r.summary for r in results] == ["s1", "s2", "s3"]
        assert client.closed

    def test_no_key_returns_empty(self):
        fake_time = FakeTime()
        with mock.patch("monitor_backend.roast_vision.time", fake_time), mock.patch(
            "monitor_backend.roast_vision.capture_screen_b64"
        ) as fake_capture, mock.patch(
            "monitor_backend.roast_vision.get_vision_client", return_value=None
        ):
            results = collect_roast_vision_shots(_config(), window_s=10.0)
        assert results == []
        fake_capture.assert_not_called()

    def test_client_init_raises_returns_empty(self):
        fake_time = FakeTime()
        with mock.patch("monitor_backend.roast_vision.time", fake_time), mock.patch(
            "monitor_backend.roast_vision.capture_screen_b64"
        ) as fake_capture, mock.patch(
            "monitor_backend.roast_vision.get_vision_client",
            side_effect=ValueError("bad vision_api"),
        ):
            results = collect_roast_vision_shots(_config(), window_s=10.0)
        assert results == []
        fake_capture.assert_not_called()

    def test_all_captures_fail_returns_empty(self):
        fake_time = FakeTime()
        client = FakeVisionClient([])
        results, client, _ = _run(fake_time, client=client, capture_results=("", "", ""))
        assert results == []
        assert client.closed  # client still closed even with zero shots

    def test_partial_capture_failure_keeps_others(self):
        fake_time = FakeTime()
        client = FakeVisionClient([VisionResult(summary="a"), VisionResult(summary="b")])
        # 2nd capture fails → analyze called exactly twice (shots 1 & 3)
        results, client, capture_times = _run(
            fake_time, client=client, capture_results=("b64", "", "b64")
        )
        assert len(capture_times) == 3
        assert [r.summary for r in results] == ["a", "b"]
        assert client.closed

    def test_empty_summary_dropped(self):
        fake_time = FakeTime()
        client = FakeVisionClient(
            [VisionResult(summary="s1"), VisionResult(summary=""), VisionResult(summary="s3")]
        )
        results, _, _ = _run(fake_time, client=client)
        assert [r.summary for r in results] == ["s1", "s3"]

    def test_deadline_stops_scheduling(self):
        fake_time = FakeTime()
        results, _, capture_times = _run(fake_time, deadline=1003.0)
        assert capture_times == [1001.5]  # shot 2 (t=1005) not scheduled
        assert [r.summary for r in results] == ["s1"]

    def test_deadline_passed_returns_empty(self):
        fake_time = FakeTime()
        results, _, capture_times = _run(fake_time, deadline=1000.0)
        assert capture_times == []
        assert results == []

    def test_fractions_respected_with_n_shots(self):
        fake_time = FakeTime()
        results, client, capture_times = _run(
            fake_time, n_shots=2, shot_fractions=(0.1, 0.5, 0.9)
        )
        assert capture_times == [1001.0, 1005.0]  # only first 2 fractions used


class TestBuildVisionContextPart:
    def test_empty(self):
        assert build_vision_context_part([]) == ""

    def test_two_results(self):
        part = build_vision_context_part(
            [VisionResult(summary="A"), VisionResult(summary="B")]
        )
        assert part == "；屏幕观察1：A；屏幕观察2：B"

    def test_empty_summaries_dropped_and_renumbered(self):
        part = build_vision_context_part(
            [
                VisionResult(summary=""),
                VisionResult(summary="A"),
                VisionResult(summary=""),
                VisionResult(summary="B"),
            ]
        )
        assert part == "；屏幕观察1：A；屏幕观察2：B"

    def test_suggestion_ignored(self):
        part = build_vision_context_part(
            [VisionResult(summary="A", suggestion="suggest")]
        )
        assert part == "；屏幕观察1：A"


class TestBuildVisionPrompt:
    def test_contains_base_prompt_and_json_instruction(self):
        cfg = _config(context_analysis_prompt="简要描述屏幕上的内容。")
        prompt = build_vision_prompt(cfg)
        assert "简要描述屏幕上的内容。" in prompt
        assert '"summary"' in prompt
        assert '"suggestion"' in prompt

    def test_default_prompt_from_config(self):
        prompt = build_vision_prompt(_config())
        assert prompt.startswith(MonitorConfig().context_analysis_prompt)
