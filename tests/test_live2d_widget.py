"""Tests for frontend/live2d_widget.py — GL context hygiene + render-error
log throttle. No real GL: QOpenGLWidget methods are mocked (offscreen QPA
platform) and live2d modules are fakes."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest import mock

import pytest
from PySide6.QtWidgets import QApplication

import frontend.live2d_widget as lw


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


class FakeModel:
    """LAppModel stand-in — no-op methods, configurable failures."""

    def __init__(self):
        self.LoadModelJson = mock.Mock()
        self.Update = mock.Mock()
        self.Draw = mock.Mock()

    def GetCanvasSizePixel(self):
        return None

    def SetAutoBlinkEnable(self, enabled):
        pass

    def SetAutoBreathEnable(self, enabled):
        pass


class FakeLive2DModule:
    """live2d module stand-in with call recording."""

    def __init__(self):
        self.calls = []
        self.model = FakeModel()

    def init(self):
        self.calls.append("init")

    def glInit(self):
        self.calls.append("glInit")

    def glRelease(self):
        self.calls.append("glRelease")

    def dispose(self):
        self.calls.append("dispose")

    def LAppModel(self):
        self.calls.append("LAppModel")
        return self.model

    def clearBuffer(self, *args):
        pass


class NoCleanupModule(FakeLive2DModule):
    """v3-style module exposing no glRelease/dispose (C++ wrapper)."""

    glRelease = None
    dispose = None


def make_widget(tmp_path):
    (tmp_path / "model.json").write_text("{}", encoding="utf-8")
    widget = lw.Live2DWidget()
    widget._timer.stop()  # keep the idle QTimer from firing in tests
    widget.makeCurrent = mock.Mock()
    widget.doneCurrent = mock.Mock()
    return widget


def load_ok(widget, mod, tmp_path, version="v2"):
    with mock.patch.object(lw, "_detect_cubism_version", return_value=version), \
         mock.patch.object(lw, "_get_live2d_module", return_value=mod), \
         mock.patch.object(lw, "_patch_live2d_texture_enable"), \
         mock.patch.object(lw, "_read_model_json", return_value={}):
        return widget.load_model(str(tmp_path / "model.json"))


def test_render_error_throttles_log(qapp, tmp_path):
    """Persistent render errors must log ERROR once, then degrade to debug
    until the throttle window elapses — not a full traceback every frame."""
    widget = make_widget(tmp_path)
    widget._model_loaded = True
    widget._model = FakeModel()
    widget._live2d = FakeLive2DModule()
    widget._live2d.clearBuffer = mock.Mock(
        side_effect=RuntimeError("GL context lost")
    )

    with mock.patch.object(lw.time, "monotonic", return_value=100.0), \
         mock.patch.object(lw.logger, "error") as err, \
         mock.patch.object(lw.logger, "debug") as dbg:
        widget._paint_live2d()
        widget._paint_live2d()  # 2nd frame, same throttle window
        assert err.call_count == 1, "only the first failure logs ERROR"
        assert dbg.call_count == 1, "repeats degrade to debug"

    with mock.patch.object(lw.time, "monotonic", return_value=106.0), \
         mock.patch.object(lw.logger, "error") as err2, \
         mock.patch.object(lw.logger, "debug") as dbg2:
        widget._paint_live2d()  # window elapsed -> full ERROR again
        assert err2.call_count == 1
        assert dbg2.call_count == 0


def test_load_model_releases_context_on_init_failure(qapp, tmp_path):
    """If live2d init throws mid-load, doneCurrent must still run — a
    failed load can't leave the GL context current."""
    widget = make_widget(tmp_path)
    mod = FakeLive2DModule()
    mod.glInit = mock.Mock(side_effect=RuntimeError("no GL"))
    with mock.patch.object(lw, "_detect_cubism_version", return_value="v2"), \
         mock.patch.object(lw, "_get_live2d_module", return_value=mod), \
         mock.patch.object(lw, "_patch_live2d_texture_enable"), \
         mock.patch.object(lw, "_read_model_json", return_value={}):
        ok = widget.load_model(str(tmp_path / "model.json"))
    assert ok is False
    widget.doneCurrent.assert_called()
    widget.makeCurrent.assert_called()
    assert widget._live2d_initialized is False


def test_load_model_releases_context_when_model_load_fails(qapp, tmp_path):
    """doneCurrent must also run when LAppModel/LoadModelJson throws."""
    widget = make_widget(tmp_path)
    mod = FakeLive2DModule()
    mod.model.LoadModelJson.side_effect = RuntimeError("bad moc")
    with mock.patch.object(lw, "_detect_cubism_version", return_value="v2"), \
         mock.patch.object(lw, "_get_live2d_module", return_value=mod), \
         mock.patch.object(lw, "_patch_live2d_texture_enable"), \
         mock.patch.object(lw, "_read_model_json", return_value={}):
        ok = widget.load_model(str(tmp_path / "model.json"))
    assert ok is False
    widget.doneCurrent.assert_called()
    assert widget._live2d_initialized is True  # init succeeded, model failed


def test_version_switch_releases_old_module(qapp, tmp_path):
    """v2 -> v3 switch must glRelease/dispose the OLD module before
    initializing the new one (old GL state would otherwise leak), and the
    new module's init must run with a CURRENT context."""
    widget = make_widget(tmp_path)
    mod_v2 = FakeLive2DModule()
    mod_v3 = FakeLive2DModule()
    # Model the GL context state machine: makeCurrent sets it current,
    # doneCurrent releases it — glInit requires a current context.
    context_current = {"on": False}

    def _make_current():
        context_current["on"] = True

    def _done_current():
        context_current["on"] = False

    def _checked_gl_init():
        assert context_current["on"], "glInit requires a current GL context"
        mod_v3.calls.append("glInit")

    widget.makeCurrent.side_effect = _make_current
    widget.doneCurrent.side_effect = _done_current
    mod_v3.glInit = _checked_gl_init
    assert load_ok(widget, mod_v2, tmp_path, version="v2") is True
    assert load_ok(widget, mod_v3, tmp_path, version="v3") is True
    assert "glRelease" in mod_v2.calls
    assert "dispose" in mod_v2.calls
    assert widget._live2d is mod_v3


def test_release_module_tolerates_missing_apis(qapp, tmp_path):
    """_release_live2d_module must no-op safely on v3 (no glRelease/dispose)."""
    widget = make_widget(tmp_path)
    widget._live2d = NoCleanupModule()
    widget._live2d_initialized = True
    widget._release_live2d_module()  # must not raise
    assert widget._live2d_initialized is False
