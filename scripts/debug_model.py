"""Diagnostic script: analyze a Live2D model's parts, textures, and parameters.

Usage:
    python scripts/debug_model.py [model_path]

Default model_path: frontend/models/037_live_event_307_ur/model.json
"""

import json
import os
import sys
from pathlib import Path

# Ensure project root on path
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT_ROOT))


def check_texture(path: str) -> dict:
    """Check a texture file for validity and properties."""
    from PIL import Image
    info = {"path": path, "exists": os.path.exists(path)}
    if info["exists"]:
        try:
            img = Image.open(path)
            info["size"] = img.size
            info["mode"] = img.mode
            info["has_alpha"] = img.mode in ("RGBA", "LA", "PA")
            info["file_size_kb"] = os.path.getsize(path) / 1024
            # Check for power-of-two (important for mipmapping on older GL)
            w, h = img.size
            info["power_of_two"] = (w & (w - 1) == 0) and (h & (h - 1) == 0)
            img.close()
        except Exception as e:
            info["error"] = str(e)
    return info


def main():
    # Parse args
    if len(sys.argv) > 1:
        model_path = Path(sys.argv[1])
    else:
        model_path = _PROJECT_ROOT / "frontend" / "models" / "037_live_event_307_ur" / "model.json"

    if not model_path.exists():
        print(f"ERROR: Model not found: {model_path}")
        sys.exit(1)

    model_dir = model_path.parent
    print(f"Model: {model_path}")
    print(f"Model dir: {model_dir}")
    print()

    # ── Read model.json ──
    model_json = json.loads(model_path.read_text(encoding="utf-8"))
    print("=== model.json ===")
    print(f"  Version: {model_json.get('version', 'N/A')}")
    layout = model_json.get("layout", {})
    print(f"  Layout: {layout}")
    print(f"  MOC file: {model_json.get('model', 'N/A')}")
    print(f"  Physics: {model_json.get('physics', 'N/A')}")
    textures = model_json.get("textures", [])
    print(f"  Textures ({len(textures)}):")
    for i, tex in enumerate(textures):
        tex_path = model_dir / tex
        info = check_texture(str(tex_path))
        print(f"    [{i}] {tex}")
        for k, v in info.items():
            if k != "path":
                print(f"        {k}: {v}")

    # Motions
    motions = model_json.get("motions", {})
    print(f"  Motion groups: {list(motions.keys())}")

    # Expressions
    expressions = model_json.get("expressions", [])
    print(f"  Expressions ({len(expressions)}):")
    for exp in expressions[:5]:  # Show first 5
        print(f"    - {exp.get('name', '?')}: {exp.get('file', '?')}")
    if len(expressions) > 5:
        print(f"    ... and {len(expressions) - 5} more")

    print()

    # ── Try loading with live2d-py ──
    print("=== Live2D Model Loading ===")

    try:
        import live2d.v2cpp as v2cpp_mod
        v2cpp_available = True
    except ImportError:
        v2cpp_available = False
        print("  v2cpp: NOT AVAILABLE")

    if v2cpp_available:
        print("  v2cpp: available (fast C++ port)")
        print("  Attempting load with v2cpp...")
        try:
            from live2d.v2cpp import LAppModel
            v2cpp_mod.init()
            model = LAppModel()
            model.LoadModelJson(str(model_path))

            print(f"  Canvas size (pixels): {model.GetCanvasSizePixel()}")
            print(f"  Part count: {model.GetPartCount()}")
            print(f"  Parameter count: {model.GetParameterCount()}")

            # List all parts
            print(f"\n  === Parts ({model.GetPartCount()}) ===")
            part_ids = model.GetPartIds()
            for i, pid in enumerate(part_ids):
                opacity = model.GetPartOpacity(i) if hasattr(model, 'GetPartOpacity') else "N/A"
                print(f"    [{i:3d}] id={pid!s:30s} opacity={opacity}")

            # Show eye-related parameters
            print(f"\n  === Eye-related Parameters ===")
            eye_params = ["PARAM_EYE_L_OPEN", "PARAM_EYE_R_OPEN", "PARAM_EYE_L_SMILE",
                          "PARAM_EYE_R_SMILE", "PARAM_EYE_BALL_X", "PARAM_EYE_BALL_Y",
                          "PARAM_EYE_BALL_FORM"]
            for j in range(model.GetParameterCount()):
                p = model.GetParameter(j)
                if p.id in eye_params or "EYE" in p.id.upper():
                    print(f"    [{j:3d}] id={p.id:30s} value={p.value:.4f} "
                          f"min={p.min:.2f} max={p.max:.2f} default={p.default:.2f}")

            # Show some expression IDs
            exp_ids = model.GetExpressionIds() if hasattr(model, 'GetExpressionIds') else []
            motion_groups = model.GetMotionGroups() if hasattr(model, 'GetMotionGroups') else {}
            print(f"\n  Expression IDs: {exp_ids}")
            print(f"  Motion groups: {list(motion_groups.keys()) if motion_groups else 'N/A'}")

        except Exception as e:
            print(f"  ERROR loading model: {e}")
            import traceback
            traceback.print_exc()

    # ── Also try pure Python v2 for comparison ──
    print(f"\n  Attempting load with pure Python v2...")
    try:
        import live2d.v2 as v2_mod
        v2_mod.init()
        model_v2 = v2_mod.LAppModel()
        model_v2.LoadModelJson(str(model_path))
        print(f"  v2 (pure Python) load: SUCCESS")
        print(f"  Canvas size (pixels): {model_v2.GetCanvasSizePixel()}")
        print(f"  Part count: {model_v2.GetPartCount()}")
        part_ids = model_v2.GetPartIds()
        print(f"  Part IDs:")
        for i, pid in enumerate(part_ids):
            print(f"    [{i:3d}] id={pid!s:30s}")
    except Exception as e:
        print(f"  v2 (pure Python) load: FAILED - {e}")

    print("\nDone.")


if __name__ == "__main__":
    main()
