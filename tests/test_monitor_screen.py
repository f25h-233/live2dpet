"""Tests for monitor_backend.screen_capture — mss capture only.

Foreground-window helpers now live in shared.windows_utils; see
tests/test_windows_utils.py for those.
"""

import base64
import io
import unittest.mock as mock

from PIL import Image

from monitor_backend.screen_capture import capture_screen_b64
from shared.config import MonitorConfig


class FakeShot:
    """Fake mss screenshot with a tiny real image behind it."""

    def __init__(self, width=200, height=100):
        img = Image.new("RGB", (width, height), (120, 40, 200))
        self.size = (width, height)
        self.rgb = img.tobytes()


class FakeMss:
    """Context-manager fake for mss.mss()."""

    def __init__(self, shot):
        self._shot = shot
        self.monitors = [{"left": 0, "top": 0, "width": 9999, "height": 9999},  # virtual union
                         {"left": 0, "top": 0, "width": 1920, "height": 1080}]  # primary

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def grab(self, monitor):
        return self._shot


def _patch_mss(shot):
    mss_mod = mock.MagicMock()
    mss_mod.mss.return_value = FakeMss(shot)
    return mock.patch("monitor_backend.screen_capture.mss", mss_mod)


def _decode_jpeg(image_b64: str) -> Image.Image:
    raw = base64.b64decode(image_b64)
    assert raw[:3] == b"\xff\xd8\xff", "encoded bytes are not a JPEG"
    return Image.open(io.BytesIO(raw))


class TestCaptureScreenB64:
    def test_returns_jpeg_base64(self):
        with _patch_mss(FakeShot()):
            b64 = capture_screen_b64(MonitorConfig())
        assert b64 is not None and b64.startswith("/9j/")
        img = _decode_jpeg(b64)
        assert img.size == (200, 100)  # no downscale needed

    def test_downscales_to_max_width(self):
        cfg = MonitorConfig(screenshot_max_width=100)
        with _patch_mss(FakeShot(width=200, height=100)):
            b64 = capture_screen_b64(cfg)
        img = _decode_jpeg(b64)
        assert img.width <= 100
        assert img.height == 50  # aspect ratio kept

    def test_capture_failure_returns_none(self):
        mss_mod = mock.MagicMock()
        mss_mod.mss.side_effect = RuntimeError("locked screen")
        with mock.patch("monitor_backend.screen_capture.mss", mss_mod):
            assert capture_screen_b64(MonitorConfig()) is None

    def test_pillow_missing_returns_none(self):
        with mock.patch("monitor_backend.screen_capture.PIL_AVAILABLE", False):
            assert capture_screen_b64(MonitorConfig()) is None
