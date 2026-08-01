"""Live2D model file discovery.

Extracted verbatim from frontend/main.py when the monolithic entry point was
split into domain modules.
"""

import logging
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def find_model(config) -> Optional[str]:
    """Search for a Live2D model file in the configured model directory.

    Supports both Cubism 3+ (*.model3.json) and Cubism 2.x (model.json) formats.

    Looks for:
      1. config.frontend.model_dir / config.frontend.model_name / *.model3.json
      2. config.frontend.model_dir / config.frontend.model_name / model.json
      3. Recursive search for either pattern under model_dir

    Returns:
        Absolute path to the model descriptor JSON, or None if not found.
    """
    model_dir = Path(config.frontend.model_dir)
    model_name = config.frontend.model_name

    # Try named model directory first
    named_dir = model_dir / model_name
    if named_dir.is_dir():
        for pattern in ("*.model3.json", "model.json"):
            candidates = list(named_dir.glob(pattern))
            if candidates:
                logger.info(f"Found model: {candidates[0]}")
                return str(candidates[0])

    # Try any model in the model directory (recursive)
    if model_dir.is_dir():
        for pattern in ("**/*.model3.json", "**/model.json"):
            candidates = list(model_dir.glob(pattern))
            if candidates:
                logger.info(f"Found model: {candidates[0]}")
                return str(candidates[0])

    return None
