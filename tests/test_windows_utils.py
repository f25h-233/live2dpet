"""Tests for shared.windows_utils — foreground window title & sample aggregation.

The foreground-window helpers were moved here from monitor_backend so the
frontend can reuse them without pulling mss/Pillow into the Qt process.
"""

import unittest.mock as mock

from shared.windows_utils import get_foreground_window_title, most_frequent_title


class _FakeBuffer:
    def __init__(self, size):
        self._size = size

    @property
    def value(self):
        return "记事本"


class _FakeUser32:
    def GetForegroundWindow(self):
        return 123

    def GetWindowTextLengthW(self, hwnd):
        return 3

    def GetWindowTextW(self, hwnd, buf, n):
        return 3


class _FakeCtypes:
    windll = mock.Mock(user32=_FakeUser32())

    def create_unicode_buffer(self, size):
        return _FakeBuffer(size)


class TestForegroundWindow:
    def test_non_windows_returns_none(self):
        with mock.patch("sys.platform", "linux"):
            assert get_foreground_window_title() is None

    def test_windows_returns_title(self):
        with mock.patch("sys.platform", "win32"), mock.patch(
            "shared.windows_utils.ctypes", _FakeCtypes()
        ):
            assert get_foreground_window_title() == "记事本"

    def test_ctypes_failure_returns_none(self):
        ctypes_mod = mock.MagicMock()
        ctypes_mod.windll.user32.GetForegroundWindow.side_effect = OSError("no API")
        with mock.patch("sys.platform", "win32"), mock.patch(
            "shared.windows_utils.ctypes", ctypes_mod
        ):
            assert get_foreground_window_title() is None


class TestMostFrequentTitle:
    """The roast-now aggregation: majority vote, own-window excluded."""

    def test_empty_samples_returns_none(self):
        assert most_frequent_title([]) is None

    def test_filters_none_and_empty_titles(self):
        assert most_frequent_title([None, "", "VSCode", "VSCode"]) == "VSCode"

    def test_majority_wins(self):
        samples = ["VSCode", "Chrome", "VSCode", "VSCode"]
        assert most_frequent_title(samples) == "VSCode"

    def test_tie_breaks_to_most_recent(self):
        samples = ["VSCode", "Chrome", "Chrome", "VSCode"]
        assert most_frequent_title(samples) == "VSCode"

    def test_click_then_switch_excludes_own_window(self):
        # User clicked the roast button (pet foreground), then switched to
        # the editor — the pet's own title must not win.
        samples = ["Live2D Pet", "Live2D Pet", "main.py — VSCode", "main.py — VSCode"]
        assert most_frequent_title(samples, exclude="Live2D Pet") == "main.py — VSCode"

    def test_all_excluded_returns_none(self):
        samples = ["Live2D Pet", "Live2D Pet"]
        assert most_frequent_title(samples, exclude="Live2D Pet") is None
