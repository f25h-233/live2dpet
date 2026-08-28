"""Tests for frontend/settings_handler.py — the settings save path must
NOT block the Qt main thread: backend readiness after a hot-restart is
polled asynchronously on a QTimer, never via a synchronous wait."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest import mock

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from frontend.settings_handler import SettingsHandler
from shared.config import load_config


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


class FakeDialog:
    """SettingsDialog stand-in with the real dialog's collect_values contract.

    The real dialog pre-fills its widgets from the config it is constructed
    with and collect_values() returns {section: {config_key: value}} for the
    keys the handler reads/writes. The llm.model value is read from a fresh
    load_config() (the persisted, pre-edit state) — the handler snapshots
    the in-memory config (already mutated by the test) before the dialog,
    so a dialog value differing from that snapshot marks the llm section
    dirty, exactly like a user editing the model field.
    """

    Accepted = 1

    def __init__(self, *args, **kwargs):
        self._config = args[0]
        self._values = self._collect_like_real_dialog()

    def _collect_like_real_dialog(self):
        values = {"frontend": {}, "llm": {}, "gsv": {}, "monitor": {}}
        values["frontend"] = {
            "always_on_top": self._config.frontend.always_on_top,
            "model_dir": self._config.frontend.model_dir,
            "model_name": self._config.frontend.model_name,
        }
        # Simulate the user's edit: the llm model the dialog returns is the
        # persisted one, which differs from the test's pre-mutated in-memory
        # config.llm.model — so the llm section counts as changed on save.
        values["llm"] = {"model": load_config().llm.model}
        return values

    def exec(self):
        return self.Accepted

    def collect_values(self):
        return self._values

    def resize_mode_requested(self):
        return False


def pump_until(condition, timeout_ms=3000):
    """Drive the Qt event loop until `condition()` or timeout."""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if condition():
            return True
        QTest.qWait(30)
    return condition()


def test_restart_verification_is_async(qapp):
    """show() must return immediately with the backend still pending — no
    synchronous wait — then confirm on the QTimer poll."""
    with mock.patch("frontend.settings_handler.SettingsDialog", FakeDialog), \
         mock.patch("frontend.settings_handler.save_config"), \
         mock.patch(
             "frontend.settings_handler.probe_backend_health",
             side_effect=[False, True],  # first poll misses, second hits
         ) as probe:
        config = load_config()
        old_model = config.llm.model
        config.llm.model = "gpt-m5-test-42"  # force the llm section dirty

        handler = SettingsHandler(
            mock.Mock(), config, mock.Mock(), mock.Mock(), mock.Mock()
        )
        handler.show()

        # The save path must NOT have blocked: show() is back, restart fired,
        # and readiness is still pending (async).
        assert "llm" in handler._pending_health, \
            "backend must be verified asynchronously, not awaited in show()"
        assert handler._health_timer.isActive()

        done = pump_until(lambda: not handler._health_timer.isActive())
        assert done, "QTimer polling never finished"
        assert "llm" not in handler._pending_health
        assert probe.call_count == 2

    assert config.llm.model == old_model  # restore for other tests


def test_restart_verification_times_out(qapp):
    """A backend that never answers must time out (warning + drop) instead
    of blocking forever."""
    with mock.patch("frontend.settings_handler.SettingsDialog", FakeDialog), \
         mock.patch("frontend.settings_handler.save_config"), \
         mock.patch(
             "frontend.settings_handler.probe_backend_health",
             return_value=False,
         ):
        config = load_config()
        config.llm.model = "gpt-m5-test-42"

        handler = SettingsHandler(
            mock.Mock(), config, mock.Mock(), mock.Mock(), mock.Mock()
        )
        handler.show()
        assert "llm" in handler._pending_health

        # Push the deadline into the past and poll once.
        handler._pending_health["llm"] = time.monotonic() - 1.0
        handler._poll_backend_health()

        assert "llm" not in handler._pending_health
        assert not handler._health_timer.isActive()


def test_no_changes_trigger_no_restart(qapp):
    """Unchanged settings must not restart any backend nor start polling."""
    with mock.patch("frontend.settings_handler.SettingsDialog", FakeDialog), \
         mock.patch("frontend.settings_handler.save_config"):
        config = load_config()
        proc_manager = mock.Mock()
        handler = SettingsHandler(
            mock.Mock(), config, mock.Mock(), mock.Mock(), proc_manager
        )
        handler.show()
        proc_manager.restart.assert_not_called()
        assert handler._pending_health == {}
        assert not handler._health_timer.isActive()
