"""Live2D OpenGL widget — renders a Live2D Cubism model via live2d-py.

Supports both Cubism 2.x (model.json + .moc) via live2d.v2cpp/v2,
and Cubism 3+ (*.model3.json) via live2d.v3.

Uses QOpenGLWidget for rendering with idle animation.
Falls back to a simple placeholder animation when no model is loaded.

Environment variables for debugging:
    LIVE2DPET_FORCE_RENDERER=v2     — force pure-Python v2 renderer
    LIVE2DPET_FORCE_RENDERER=v2cpp  — force C++ v2cpp renderer
    LIVE2DPET_DEBUG_PARTS=1         — log all model parts after loading
"""

import json
import logging
import math
import os
import random
import time
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QCursor
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from OpenGL import GL as gl

from frontend.sleep_logic import find_eye_param_ids, pick_sleep_expression

logger = logging.getLogger(__name__)

# ── Monkey-patch live2d-py's broken glEnable(GL_TEXTURE_2D) ──
# live2d-py v0.7.x platform_manager.py calls glEnable(GL_TEXTURE_2D) which
# is NOT a valid GL capability enum — it generates GL_INVALID_ENUM and can
# cause texture sampling to return white in some GL implementations.
_patched_gl_enable = False


def _patch_live2d_texture_enable():
    """Replace glEnable(GL_TEXTURE_2D) with a no-op in live2d-py's texture loader."""
    global _patched_gl_enable
    if _patched_gl_enable:
        return
    try:
        from live2d.v2 import platform_manager as pm

        _original_loadTexture = pm.PlatformManager.loadTexture

        def _fixed_loadTexture(self, live2DModel, no, path):
            """Fixed version without the invalid glEnable(GL_TEXTURE_2D) call."""
            from PIL import Image

            image = Image.open(path)
            if image.mode != "RGBA":
                image = image.convert("RGBA")
            image_data = image.tobytes()
            width, height = image.size
            # NOTE: glEnable(GL_TEXTURE_2D) removed — not a valid capability enum
            texture = gl.glGenTextures(1)
            gl.glBindTexture(gl.GL_TEXTURE_2D, texture)
            gl.glTexImage2D(
                gl.GL_TEXTURE_2D, 0, gl.GL_RGBA, width, height,
                0, gl.GL_RGBA, gl.GL_UNSIGNED_BYTE, image_data,
            )
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MIN_FILTER, gl.GL_LINEAR_MIPMAP_NEAREST)
            gl.glTexParameteri(gl.GL_TEXTURE_2D, gl.GL_TEXTURE_MAG_FILTER, gl.GL_LINEAR)
            gl.glGenerateMipmap(gl.GL_TEXTURE_2D)
            gl.glBindTexture(gl.GL_TEXTURE_2D, 0)
            live2DModel.setTexture(no, texture)

        pm.PlatformManager.loadTexture = _fixed_loadTexture
        _patched_gl_enable = True
        logger.info("Patched live2d-py PlatformManager.loadTexture (removed invalid glEnable(GL_TEXTURE_2D))")
    except Exception as e:
        logger.debug(f"Could not patch live2d-py texture loader: {e}")


# ──────────────────────────────────────────────
# Helpers — Cubism version detection & module selection
# ──────────────────────────────────────────────

def _detect_cubism_version(model_json_path: str) -> str:
    """Detect whether a Live2D model is Cubism 2 or Cubism 3+.

    Cubism 3+ models use ``*.model3.json`` filenames.
    Cubism 2.x models use ``model.json`` with a ``.moc`` data file.

    Returns:
        ``"v2"`` or ``"v3"``.
    """
    filename = Path(model_json_path).name
    if filename.endswith(".model3.json"):
        return "v3"
    # model.json → Cubism 2.x
    return "v2"


def _get_live2d_module(version: str) -> ModuleType:
    """Return the appropriate live2d module for the given Cubism version.

    Default: ``live2d.v2`` (pure Python) — the v2cpp C++ module has known
    rendering bugs (e.g. white eyes) with certain Cubism 2.x models.

    Set ``LIVE2DPET_FORCE_RENDERER=v2cpp`` to opt into the faster C++ renderer.

    Args:
        version: ``"v2"`` or ``"v3"``.

    Returns:
        A live2d module with ``init()``, ``glInit()``, ``LAppModel``, etc.
    """
    force = os.environ.get("LIVE2DPET_FORCE_RENDERER", "").lower()

    if version == "v2":
        if force == "v2cpp":
            try:
                import live2d.v2cpp as mod
                logger.info("Using live2d.v2cpp (C++ Cubism 2 renderer) [forced]")
                return mod
            except ImportError:
                logger.warning("live2d.v2cpp not available, falling back to v2")
        # Default: pure Python v2 (v2cpp has rendering bugs with some models)
        import live2d.v2 as mod
        logger.info("Using live2d.v2 (pure Python Cubism 2 renderer)")
        return mod
    else:
        import live2d.v3 as mod
        logger.info("Using live2d.v3 (Cubism Native SDK)")
        return mod


def _read_model_json(model_json_path: str) -> dict:
    """Read and parse the model descriptor JSON file.

    Returns:
        Parsed JSON as a dict, or empty dict on failure.
    """
    try:
        return json.loads(Path(model_json_path).read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"Failed to read model JSON {model_json_path}: {e}")
        return {}


# ──────────────────────────────────────────────
# Emotion → Live2D motion group mapping
# ──────────────────────────────────────────────

# Maps LLM output emotion labels to Live2D model motion group names.
# Each emotion maps to one or more candidate groups; a random group
# is selected at playback time for variety.
# Groups cover the motion files in frontend/models/037_live_event_307_ur/model.json.
EMOTION_MOTION_MAP: dict[str, list[str]] = {
    "happy":     ["smile01", "smile02", "smile03", "smile04", "wink01"],
    "sad":       ["sad01", "sad02", "cry01", "cry02"],
    "angry":     ["angry01", "angry02", "angry03", "angry04"],
    "neutral":   ["idle01"],
    "excited":   ["kandou01", "kandou02", "kime01", "kime02"],
    "gentle":    ["smile01", "smile02", "wink01"],
    "surprised": ["surprised01"],
    "fearful":   ["shame01", "shame02", "nf01", "nf02", "nf03", "nf04", "nf05"],
}

# ──────────────────────────────────────────────
# Live2D Widget
# ──────────────────────────────────────────────

class Live2DWidget(QOpenGLWidget):
    """OpenGL widget that renders a Live2D model with idle animation.

    Signals:
        clicked(x, y): Emitted when the pet is clicked (model coords).
    """

    clicked = Signal(float, float)

    # ── frame timing ──
    FRAME_INTERVAL_MS = 16  # ~60 FPS
    RENDER_ERROR_LOG_INTERVAL_S = 5.0  # full traceback at most this often

    # ── fallback rendering ──
    FALLBACK_COLOR = (0.2, 0.6, 1.0)  # blue-ish body
    FALLBACK_EYE_COLOR = (1.0, 1.0, 1.0)
    FALLBACK_PUPIL_COLOR = (0.1, 0.1, 0.2)

    def __init__(self, parent=None):
        super().__init__(parent)

        # ── Allow sibling widgets (chat bubble, chat input) to render on
        #     top of this OpenGL widget by telling Qt the surface has alpha.
        self.setAttribute(Qt.WA_TranslucentBackground)

        self._model: Optional[Any] = None  # LAppModel instance (v2 or v3)
        self._live2d: Optional[ModuleType] = None  # active live2d module
        self._cubism_version: Optional[str] = None  # "v2" or "v3"
        self._model_path: Optional[str] = None  # path to model descriptor JSON
        self._model_json_data: dict = {}  # cached model.json contents (for v2 fallback)
        self._model_loaded = False
        self._live2d_initialized = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._animate)
        self._elapsed = 0.0  # seconds since widget created (for fallback animation)

        # Render-error log throttle: a persistent GL error would otherwise
        # log a full traceback every frame (~60/s) — disk + perf impact.
        self._last_render_error_at = float("-inf")

        # Sleep state. Eye-closing strategy is decided once at sleep entry:
        #   "expression"  → model registers a sleep-ish expression (privileged
        #                   layer; probe list in sleep_logic)
        #   "parameter"   → frame-atomic eye-open param = 0 re-press (universal;
        #                   v2 all-caps or v3 camelCase ids, case-insensitive)
        #   "motion_only" → neither available; just motions (worst-case fallback)
        self._sleeping = False
        self._sleep_eye_mode: Optional[str] = None
        self._sleep_eye_hold = False  # true while parameter-layer eyes are closed
        self._sleep_eye_param_ids: list = []  # 1 (shared) or 2 (per-eye) ids

        # Mouse eye/head tracking (model.Drag). Disabled on sleep entry —
        # Drag(0, 0) then lets the smoothed drag point ease the pose back to
        # neutral. On a startled wake it stays off until the startle motion
        # finishes (_eye_tracking_pending), so the eyes don't snap to the
        # cursor mid-animation.
        self._eye_tracking_enabled = True
        self._eye_tracking_pending = False

        # Character rotation (deg, clockwise) around the canvas center —
        # drives the edge-dive behavior (head aims at the screen center
        # while the pet crosses a screen edge). No-op without a model.
        self._rotation_deg = 0.0

        # Canvas size from model (or default)
        self._canvas_width = 400
        self._canvas_height = 400

        # Enable mouse tracking
        self.setMouseTracking(True)

        # Focus policy for keyboard events
        self.setFocusPolicy(Qt.StrongFocus)

    # ──────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────

    @property
    def model_loaded(self) -> bool:
        """Whether a Live2D model is currently loaded."""
        return self._model_loaded

    def load_model(self, model_json_path: str) -> bool:
        """Load a Live2D Cubism model from its descriptor JSON.

        Supports both Cubism 3+ (*.model3.json) and Cubism 2.x (model.json) formats.
        Automatically selects the correct live2d-py backend.

        Args:
            model_json_path: Absolute path to the model's descriptor JSON file.

        Returns:
            True if the model was loaded successfully, False otherwise.
        """
        model_path = Path(model_json_path)
        if not model_path.exists():
            logger.error(f"Model file not found: {model_json_path}")
            return False

        try:
            # ── Detect Cubism version & select module ──
            cubism_version = _detect_cubism_version(model_json_path)
            live2d_mod = _get_live2d_module(cubism_version)

            # Patch broken glEnable(GL_TEXTURE_2D) in live2d-py's texture loader
            _patch_live2d_texture_enable()

            # Dispose previous model if any
            if self._model is not None:
                self._unload_model()

            # Cache model JSON data (used for v2 GetMotionGroups/GetExpressionIds fallback)
            self._model_json_data = _read_model_json(model_json_path)

            # Ensure live2d is initialized with active GL context. The
            # context is released in a finally so a mid-load failure can't
            # leave it current (a leaked current context wedges later GL).
            self.makeCurrent()
            try:
                if not self._live2d_initialized:
                    live2d_mod.init()
                    live2d_mod.glInit()
                    self._live2d_initialized = True
                elif self._live2d is not live2d_mod:
                    # Switching Cubism versions — release the old module's
                    # GL resources before re-initializing with the new one.
                    self._release_live2d_module()
                    # _release_live2d_module() releases the context
                    # (doneCurrent) — re-acquire it for the new module's
                    # init/glInit, which need a current context.
                    self.makeCurrent()
                    live2d_mod.init()
                    live2d_mod.glInit()
                    self._live2d_initialized = True
                # else: already initialized — context just needs to be
                # current for the model load below (framebuffer creation).

                model = live2d_mod.LAppModel()
                model.LoadModelJson(str(model_path))
            finally:
                self.doneCurrent()

            # Get canvas size from model (cap to reasonable desktop pet size)
            canvas_size = model.GetCanvasSizePixel()
            MAX_PET_SIZE = 500
            if canvas_size:
                w, h = int(canvas_size[0]), int(canvas_size[1])
                if max(w, h) > MAX_PET_SIZE:
                    scale = MAX_PET_SIZE / max(w, h)
                    w, h = int(w * scale), int(h * scale)
                    logger.info(f"Model canvas scaled: {canvas_size} -> {w}x{h} (max={MAX_PET_SIZE})")
                self._canvas_width = w
                self._canvas_height = h
                logger.info(f"Model canvas size: {self._canvas_width}x{self._canvas_height}")

            # Enable auto behaviors
            model.SetAutoBlinkEnable(True)
            model.SetAutoBreathEnable(True)

            self._model = model
            self._live2d = live2d_mod
            self._cubism_version = cubism_version
            self._model_path = model_json_path
            self._model_loaded = True
            logger.info(f"Live2D model loaded (Cubism {cubism_version}): {model_json_path}")

            # ── Diagnostic: log model parts ──
            if os.environ.get("LIVE2DPET_DEBUG_PARTS"):
                self._log_model_parts()

            # Resize to model's native canvas
            if self._canvas_width > 0 and self._canvas_height > 0:
                self.resize(self._canvas_width, self._canvas_height)

            return True

        except Exception as e:
            logger.error(f"Failed to load Live2D model: {e}", exc_info=True)
            return False

    def play_motion(self, group: str, index: int = 0, priority: int = 3) -> None:
        """Play a specific motion by group name and index.

        Args:
            group: Motion group name (e.g. "Idle", "TapBody").
            index: Motion index within the group (default 0).
            priority: MotionPriority value (3=FORCE, 2=NORMAL, 1=IDLE).
        """
        if self._model is not None:
            self._model.StartMotion(group, index, priority)
            logger.debug(f"Motion started: {group}[{index}] pri={priority}")

    def play_random_motion(self, group: Optional[str] = None, priority: int = 3) -> None:
        """Play a random motion, optionally filtered by group.

        Args:
            group: Motion group name, or None for any group.
            priority: MotionPriority value.
        """
        if self._model is not None:
            self._model.StartRandomMotion(group, priority)
            logger.debug(f"Random motion started: group={group} pri={priority}")

    def set_expression(self, expression_id: str) -> None:
        """Set the model's facial expression.

        Skips silently if the expression is not registered in the loaded
        model — SetExpression raises KeyError on unknown names, and other
        models may not have the same expression set.

        Args:
            expression_id: Expression identifier from the model.
        """
        if self._model is None:
            return
        if expression_id not in self.get_expression_ids():
            logger.debug(f"set_expression({expression_id}): not in model, skipping")
            return
        self._model.SetExpression(expression_id)
        logger.debug(f"Expression set: {expression_id}")

    def reset_expression(self) -> None:
        """Stop all active expressions (parameters return to saved values).

        Only available on renderers that expose ``ResetExpression``; no-op
        otherwise.
        """
        if self._model is not None:
            reset = getattr(self._model, "ResetExpression", None)
            if callable(reset):
                reset()
                logger.debug("Expressions reset")

    def get_parameter_ids(self) -> list:
        """Return the model's parameter IDs ('' if the renderer can't list them)."""
        if self._model is None:
            return []
        if self._cubism_version == "v3":
            getter = getattr(self._model, "GetParamIds", None)
            return list(getter()) if callable(getter) else []
        try:
            return [self._model.GetParameter(i).id for i in range(self._model.GetParameterCount())]
        except Exception:
            return []

    def set_auto_blink(self, enabled: bool) -> None:
        """Enable/disable the model's automatic eye blinking."""
        if self._model is not None:
            setter = getattr(self._model, "SetAutoBlinkEnable", None)
            if callable(setter):
                setter(enabled)
                logger.debug(f"Auto blink: {enabled}")

    @property
    def is_sleeping(self) -> bool:
        """Whether the pet is currently in a sleep episode."""
        return self._sleeping

    def set_eye_tracking(self, enabled: bool) -> None:
        """Enable/disable mouse eye/head tracking (model.Drag).

        Disabling also resets the drag point to the origin: both renderers
        smooth the drag toward the target over a few frames, so the pose
        visibly returns to neutral instead of snapping.
        """
        if enabled == self._eye_tracking_enabled:
            return
        self._eye_tracking_enabled = enabled
        if not enabled and self._model is not None:
            self._model.Drag(0, 0)
        logger.info(f"Eye tracking: {'enabled' if enabled else 'disabled'}")

    @property
    def eye_tracking_enabled(self) -> bool:
        """Whether mouse eye/head tracking is currently active."""
        return self._eye_tracking_enabled

    def set_character_rotation(self, degrees: float) -> None:
        """Rotate the rendered character around the canvas center.

        Args:
            degrees: Clockwise on screen; positive puts the head to the
                     right (+90° = lying sideways, head right; 180° =
                     upside down, head down; 0° = upright).

        v2 uses the renderer's MatrixManager.rotate — the rotation is
        applied in NDC space around the viewport center, so the character
        pivots about its own center with no GL surgery here. v3 exposes a
        native ``Rotate`` with the same intent. Skipped (with a small
        epsilon cache so unchanged angles don't re-fire) when no model is
        loaded — the fallback placeholder stays upright.
        """
        degrees = float(degrees)
        if abs(degrees - self._rotation_deg) < 0.5:
            return
        if not self._model_loaded or self._model is None:
            return
        try:
            if self._cubism_version == "v3":
                self._model.Rotate(degrees)
            else:
                # v2 pure-Python renderer: rotation matrix lives on the
                # model's MatrixManager (applied in getMvp before Draw).
                self._model.matrixManager.rotate(degrees)
            self._rotation_deg = degrees
        except Exception as e:
            logger.warning(f"set_character_rotation({degrees}) failed: {e}")

    def enter_sleep(self) -> bool:
        """Close the pet's eyes and enter sleep state.

        Eye-closing strategy (decided once, cached in ``_sleep_eye_mode``):
        1. Sleep expression (fade transition, beats auto-blink/motions) —
           first of sleep01/sleep/sleeping that the model registers.
        2. Frame-atomic parameter hold: auto-blink off + eye-open param = 0
           re-pressed between Update() and Draw() every frame — works on any
           model exposing the standard eye-open params (v2 all-caps or v3
           camelCase, case-insensitive, single-shared-param models OK).
        3. Motion-only: nothing closed here; caller still plays motions.

        Mouse tracking is disabled first — the drag point resets so the
        pose eases back to neutral, then the eyes close (and the caller
        plays the sleep-entry motion).

        Returns True if the pet actually entered sleep (model loaded).
        """
        if self._model is None or self._sleeping:
            return False

        # Stop following the cursor; Drag(0, 0) returns the pose to neutral.
        self.set_eye_tracking(False)

        expression_ids = self.get_expression_ids()
        sleep_exp = pick_sleep_expression(expression_ids)
        if sleep_exp:
            self.set_expression(sleep_exp)
            self._sleep_eye_mode = "expression"
        else:
            eye_ids = find_eye_param_ids(self.get_parameter_ids())
            if eye_ids:
                self.set_auto_blink(False)
                self._sleep_eye_hold = True
                self._sleep_eye_param_ids = eye_ids
                self._sleep_eye_mode = "parameter"
            else:
                self._sleep_eye_mode = "motion_only"

        self._sleeping = True
        logger.info(f"Pet asleep (eye mode: {self._sleep_eye_mode})")
        return True

    def wake_up(self, startled: bool = False) -> None:
        """Restore the pet's open eyes and leave sleep state.

        Args:
            startled: True when woken by a click (caller plays the startle
                      motion); False for a natural wake.

        Mouse tracking stays off after a startled wake until the startle
        motion finishes (_animate polls IsMotionFinished) — re-enabled
        immediately on a natural wake, which plays no motion.
        """
        if not self._sleeping:
            return

        if self._sleep_eye_mode == "expression":
            if "default" in self.get_expression_ids():
                self.set_expression("default")
            else:
                self.reset_expression()
        elif self._sleep_eye_mode == "parameter":
            self._sleep_eye_hold = False
            self._sleep_eye_param_ids = []
            self.set_auto_blink(True)
        self._sleep_eye_mode = None
        self._sleeping = False
        if startled:
            self._eye_tracking_pending = True
        else:
            self.set_eye_tracking(True)
        logger.info(f"Pet woke up (startled={startled})")

    def play_emotion_motion(self, emotion: str, priority: int = 3) -> None:
        """Play a random motion corresponding to the given LLM emotion label.

        Maps the emotion to candidate motion groups defined in
        EMOTION_MOTION_MAP, selects one at random, and plays a random motion
        from that group at the given priority (default FORCE).

        If the emotion is unknown or no matching group exists in the loaded
        model, the call is silently skipped.

        Args:
            emotion: Emotion label from LLM
                (e.g. "happy", "sad", "angry", "neutral", "excited",
                 "gentle", "surprised", "fearful").
            priority: MotionPriority (3=FORCE, 2=NORMAL, 1=IDLE).
        """
        if self._model is None:
            logger.debug(f"play_emotion_motion({emotion}): no model loaded")
            return

        groups = EMOTION_MOTION_MAP.get(emotion)
        if not groups:
            logger.debug(f"play_emotion_motion({emotion}): unknown emotion")
            return

        # Pick a random group from the candidates
        group = random.choice(groups)

        # Verify the group exists in the actual loaded model
        available = self.get_motion_groups()
        if group not in available:
            logger.debug(
                f"play_emotion_motion({emotion}): group '{group}' "
                f"not available in current model, skipping"
            )
            return

        self._model.StartRandomMotion(group, priority)
        logger.debug(f"Emotion motion: {emotion} -> group={group} pri={priority}")

    def get_motion_groups(self) -> dict:
        """Return available motion groups and their motion counts.

        For Cubism 3 models this delegates to the native ``GetMotionGroups()``.
        For Cubism 2 models it reads the motion groups from ``model.json``.
        """
        if self._model is None:
            return {}

        if self._cubism_version == "v3":
            return self._model.GetMotionGroups()

        # v2 fallback — parse from model.json
        motions = self._model_json_data.get("motions", {})
        return {name: len(entries) for name, entries in motions.items()}

    def get_expression_ids(self) -> list:
        """Return available expression IDs.

        For Cubism 3 models this delegates to the native ``GetExpressionIds()``.
        For Cubism 2 models it reads expression names from ``model.json``.
        """
        if self._model is None:
            return []

        if self._cubism_version == "v3":
            return self._model.GetExpressionIds()

        # v2 fallback — parse from model.json
        expressions = self._model_json_data.get("expressions", [])
        return [exp["name"] for exp in expressions if "name" in exp]

    def get_canvas_size(self) -> tuple[int, int]:
        """Return the model's canvas size in pixels."""
        return (self._canvas_width, self._canvas_height)

    def _log_model_parts(self) -> None:
        """Diagnostic: log all model parts, their opacities, and screen/multiply colors.

        Triggered by setting ``LIVE2DPET_DEBUG_PARTS=1``.
        Helps debug rendering issues like white eyes, missing parts, etc.
        """
        if self._model is None:
            return
        try:
            part_count = self._model.GetPartCount()
            logger.info(f"=== Model Parts Diagnostic ({part_count} parts) ===")
            logger.info(f"  Cubism version: {self._cubism_version}")
            logger.info(f"  Canvas size: {self._canvas_width}x{self._canvas_height}")

            part_ids = self._model.GetPartIds()
            for i in range(part_count):
                pid = part_ids[i] if i < len(part_ids) else "?"
                try:
                    opacity = self._model.GetPartOpacity(i)
                except Exception:
                    opacity = "N/A"
                try:
                    sc = self._model.GetPartScreenColor(i)
                except Exception:
                    sc = "N/A"
                try:
                    mc = self._model.GetPartMultiplyColor(i)
                except Exception:
                    mc = "N/A"

                # Highlight eye-related parts
                marker = " <-- EYE" if ("eye" in str(pid).lower() or "目" in str(pid)) else ""
                logger.info(
                    f"  [{i:3d}] {str(pid):35s} opacity={opacity} "
                    f"screenColor={sc}  multiplyColor={mc}{marker}"
                )

            # Log eye-related parameters
            param_count = self._model.GetParameterCount()
            eye_params = []
            for j in range(param_count):
                try:
                    p = self._model.GetParameter(j)
                    if "EYE" in p.id.upper():
                        eye_params.append(f"{p.id}={p.value:.3f}")
                except Exception:
                    pass
            if eye_params:
                logger.info(f"  Eye params: {', '.join(eye_params)}")

            logger.info("=== End Parts Diagnostic ===")
        except Exception as e:
            logger.warning(f"Failed to log model parts: {e}")

    # ──────────────────────────────────────────
    # OpenGL lifecycle
    # ──────────────────────────────────────────

    def initializeGL(self) -> None:
        """Initialize OpenGL state.

        Live2D init is deferred to ``load_model()`` so the correct
        module (v2/v3) can be selected based on the actual model format.
        """
        # OpenGL defaults for live2d
        gl.glEnable(gl.GL_BLEND)
        gl.glBlendFunc(gl.GL_ONE, gl.GL_ONE_MINUS_SRC_ALPHA)
        gl.glClearColor(0.0, 0.0, 0.0, 0.0)
        gl.glClearDepth(1.0)

        # Start animation timer
        self._timer.start(self.FRAME_INTERVAL_MS)

    def resizeGL(self, width: int, height: int) -> None:
        """Handle widget resize — update viewport and model projection."""
        gl.glViewport(0, 0, width, height)
        if self._model is not None:
            self._model.Resize(width, height)

    def paintGL(self) -> None:
        """Render one frame: either the Live2D model or the fallback placeholder."""
        if self._model_loaded and self._model is not None and self._live2d is not None:
            self._paint_live2d()
        else:
            self._paint_fallback()

    # ──────────────────────────────────────────
    # Live2D rendering
    # ──────────────────────────────────────────

    def _paint_live2d(self) -> None:
        """Render the Live2D model using the active module."""
        try:
            self._live2d.clearBuffer(0.0, 0.0, 0.0, 0.0)
            self._model.Update()
            if self._sleep_eye_hold:
                # Universal-layer closed eyes: re-press after Update() so
                # auto-blink / motion curves can't reopen them this frame.
                # Loop — models may expose 1 (shared) or 2 (per-eye) params.
                for param_id in self._sleep_eye_param_ids:
                    self._model.SetParameterValue(param_id, 0.0, 1.0)
            self._model.Draw()
        except Exception as e:
            now = time.monotonic()
            if now - self._last_render_error_at >= self.RENDER_ERROR_LOG_INTERVAL_S:
                logger.error(f"Live2D render error: {e}", exc_info=True)
                self._last_render_error_at = now
            else:
                logger.debug(f"Live2D render error (throttled): {e}")

    # ──────────────────────────────────────────
    # Fallback rendering (no model loaded)
    # ──────────────────────────────────────────

    def _paint_fallback(self) -> None:
        """Render a simple animated placeholder character when no model is loaded.

        Draws a cute bouncing creature with eyes — just enough to verify
        the window is working before a real model is installed.
        """
        gl.glClear(gl.GL_COLOR_BUFFER_BIT | gl.GL_DEPTH_BUFFER_BIT)
        gl.glClearColor(0.0, 0.0, 0.0, 0.0)

        w = self.width() or self._canvas_width
        h = self.height() or self._canvas_height

        # Set up simple orthographic projection
        gl.glMatrixMode(gl.GL_PROJECTION)
        gl.glLoadIdentity()
        gl.glOrtho(0, w, h, 0, -1, 1)
        gl.glMatrixMode(gl.GL_MODELVIEW)
        gl.glLoadIdentity()

        # ── Animated bounce ──
        bounce = math.sin(self._elapsed * 3.0) * 10
        cx = w / 2
        cy = h / 2 + bounce

        # ── Body (circle) ──
        body_radius = min(w, h) * 0.28
        self._draw_filled_circle(cx, cy, body_radius, *self.FALLBACK_COLOR)

        # ── Eyes (two white circles) ──
        eye_offset_x = body_radius * 0.35
        eye_offset_y = body_radius * 0.15
        eye_radius = body_radius * 0.22
        pupil_radius = body_radius * 0.1

        # Left eye
        lx = cx - eye_offset_x
        ly = cy - eye_offset_y
        self._draw_filled_circle(lx, ly, eye_radius, *self.FALLBACK_EYE_COLOR)
        # Left pupil (follows sine for "looking around" effect)
        pupil_dx = math.sin(self._elapsed * 1.7) * eye_radius * 0.3
        pupil_dy = math.cos(self._elapsed * 1.3) * eye_radius * 0.2
        self._draw_filled_circle(lx + pupil_dx, ly + pupil_dy, pupil_radius, *self.FALLBACK_PUPIL_COLOR)

        # Right eye
        rx = cx + eye_offset_x
        ry = cy - eye_offset_y
        self._draw_filled_circle(rx, ry, eye_radius, *self.FALLBACK_EYE_COLOR)
        # Right pupil
        self._draw_filled_circle(rx + pupil_dx, ry + pupil_dy, pupil_radius, *self.FALLBACK_PUPIL_COLOR)

        # ── Mouth (simple arc / smile) ──
        mouth_y = cy + body_radius * 0.15
        mouth_w = body_radius * 0.3
        mouth_smile = abs(math.sin(self._elapsed * 2.0)) * body_radius * 0.08
        gl.glColor3f(1.0, 0.4, 0.4)
        gl.glLineWidth(2.0)
        gl.glBegin(gl.GL_LINE_STRIP)
        steps = 20
        for i in range(steps + 1):
            t = i / steps
            mx = cx - mouth_w + t * mouth_w * 2
            my = mouth_y - math.sin(t * math.pi) * (body_radius * 0.08 + mouth_smile)
            gl.glVertex2f(mx, my)
        gl.glEnd()

    @staticmethod
    def _draw_filled_circle(cx: float, cy: float, radius: float, r: float, g: float, b: float) -> None:
        """Draw a filled circle using a triangle fan."""
        segments = 32
        gl.glColor3f(r, g, b)
        gl.glBegin(gl.GL_TRIANGLE_FAN)
        gl.glVertex2f(cx, cy)  # center
        for i in range(segments + 1):
            angle = 2.0 * math.pi * i / segments
            x = cx + math.cos(angle) * radius
            y = cy + math.sin(angle) * radius
            gl.glVertex2f(x, y)
        gl.glEnd()

    # ──────────────────────────────────────────
    # Animation tick
    # ──────────────────────────────────────────

    def _animate(self) -> None:
        """Called by timer to advance animation and trigger repaint.

        Also polls the global cursor position so the pet's eyes/head track
        the mouse pointer even when it's outside the widget bounds — while
        the pet sleeps, or a startled wake is still mid-motion, this is
        skipped so the eyes can't wander.
        """
        self._elapsed += self.FRAME_INTERVAL_MS / 1000.0

        if self._model_loaded and self._model is not None:
            if self._eye_tracking_enabled:
                # Global cursor tracking for eye/head follow
                local_pos = self.mapFromGlobal(QCursor.pos())
                self._model.Drag(local_pos.x(), local_pos.y())
            elif self._eye_tracking_pending:
                # Startled wake: wait for the startle motion to finish
                # before letting the eyes track the cursor again.
                try:
                    finished = self._model.IsMotionFinished()
                except Exception as e:
                    logger.warning(f"IsMotionFinished failed — re-enabling eye tracking: {e}")
                    finished = True
                if finished:
                    self._eye_tracking_pending = False
                    self.set_eye_tracking(True)

        self.update()

    # ──────────────────────────────────────────
    # Mouse interaction
    # ──────────────────────────────────────────

    def mousePressEvent(self, event) -> None:
        """Handle mouse press — update model eye tracking and emit click."""
        x, y = event.position().x(), event.position().y()

        if (
            self._eye_tracking_enabled
            and self._model_loaded
            and self._model is not None
            and self._live2d is not None
        ):
            self._model.Drag(x, y)

        # Only LEFT clicks are "clicks" — right-clicks open the context menu
        # (consumed by PetWindow's event filter; this is defense in depth).
        if event.button() == Qt.LeftButton:
            # Always emit clicked regardless of model state or hit-test —
            # the chat input bar must be accessible on every click.
            self.clicked.emit(x, y)

    def mouseMoveEvent(self, event) -> None:
        """Handle mouse move — update eye tracking.

        Window dragging is handled by PetWindow's event filter (this widget
        has no drag state of its own).
        """
        x, y = event.position().x(), event.position().y()

        # Always update drag position so eyes/head track the cursor
        # even when the mouse is just hovering, not dragging — except
        # while sleeping / mid-startle, when tracking is disabled.
        if self._eye_tracking_enabled and self._model_loaded and self._model is not None:
            self._model.Drag(x, y)

    # ──────────────────────────────────────────
    # Cleanup
    # ──────────────────────────────────────────

    def _unload_model(self) -> None:
        """Release the current Live2D model resources.

        v3 models need an explicit ``DestroyRenderer()`` call.
        v2 models are cleaned up by Python GC — just drop the reference.
        The GL context is released in a finally so a cleanup failure can't
        leave it current.
        """
        if self._model is not None:
            try:
                self.makeCurrent()
                if self._cubism_version == "v3":
                    self._model.DestroyRenderer()
            except Exception as e:
                logger.warning(f"Error during model cleanup: {e}")
            finally:
                try:
                    self.doneCurrent()
                except Exception:
                    pass
            self._model = None
            self._model_loaded = False
            self._model_path = None
            self._model_json_data = {}
            logger.info("Live2D model unloaded")

    def _release_live2d_module(self) -> None:
        """glRelease + dispose the active live2d module (context current).

        Shared by closeEvent and the v2→v3 switch in load_model. Defensive
        getattr: v3's C++ wrapper does not expose glRelease/dispose (only
        v2 / v2cpp do). Safe to call repeatedly — no-ops when not initialized.
        """
        if not self._live2d_initialized or self._live2d is None:
            return
        try:
            self.makeCurrent()
            release = getattr(self._live2d, "glRelease", None)
            if callable(release):
                release()
            dispose = getattr(self._live2d, "dispose", None)
            if callable(dispose):
                dispose()
            self.doneCurrent()
            self._live2d_initialized = False
        except Exception as e:
            logger.warning(f"Error during live2d cleanup: {e}")

    def closeEvent(self, event) -> None:
        """Clean up Live2D resources on widget close."""
        self._timer.stop()
        self._unload_model()
        self._release_live2d_module()
        self._live2d = None
        self._cubism_version = None
        super().closeEvent(event)
