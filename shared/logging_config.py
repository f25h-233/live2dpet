"""Unified logging configuration for all four processes.

Each process calls setup_logging(process_name, config) at startup.
Output goes to both console (stderr) and a rotating log file.
"""

import logging
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Optional


def setup_logging(
    process_name: str,
    log_dir: str = "logs",
    level: str = "INFO",
    fmt: str = "%(asctime)s | %(name)-12s | %(levelname)-8s | %(message)s",
    date_format: str = "%H:%M:%S",
    max_file_size_mb: int = 10,
    backup_count: int = 3,
) -> logging.Logger:
    """Configure logging for a process with console + rotating file output.

    Args:
        process_name: Human-readable name, e.g. "frontend", "llm", "gsv", "monitor".
            Also used as the log file name stem.
        log_dir: Directory for log files.
        level: Log level string (DEBUG, INFO, WARNING, ERROR).
        fmt: Log message format string.
        date_format: Date format string.
        max_file_size_mb: Max log file size before rotation.
        backup_count: Number of rotated log files to keep.

    Returns:
        A logger named after process_name; the console/file handlers live on
        the ROOT logger so module loggers reach the same output.
    """
    # Ensure log directory exists
    log_path = Path(log_dir)
    log_path.mkdir(parents=True, exist_ok=True)

    # Resolve log level
    log_level = getattr(logging, level.upper(), logging.INFO)

    # Formatter
    formatter = logging.Formatter(fmt=fmt, datefmt=date_format)

    # Console handler (stderr so it doesn't interfere with stdout piping)
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(log_level)
    console_handler.setFormatter(formatter)

    # Rotating file handler
    log_file = log_path / f"{process_name}.log"
    file_handler = logging.handlers.RotatingFileHandler(
        str(log_file),
        maxBytes=max_file_size_mb * 1024 * 1024,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(log_level)
    file_handler.setFormatter(formatter)

    # Handlers live on the ROOT logger, not on the process-named logger:
    # module loggers (logging.getLogger(__name__), e.g. monitor_backend.*,
    # shared.*, llm_backend.engine) are not children of the process logger,
    # so with propagate=False they used to fall through to a handlerless
    # root — INFO/DEBUG were silently dropped and ERROR only reached stderr
    # via lastResort, never the rotating file. A single handler set on root
    # catches every logger in the process.
    root = logging.getLogger()
    root.setLevel(log_level)
    root.handlers.clear()  # Remove handlers from a previous setup_logging call
    root.addHandler(console_handler)
    root.addHandler(file_handler)

    logger = logging.getLogger(process_name)
    logger.setLevel(log_level)
    logger.handlers.clear()  # Remove any handlers from a previous setup call
    logger.propagate = True  # Bubble up to the root handlers

    logger.info(f"Logging initialized: level={level}, file={log_file}")
    return logger


def get_logger(name: str) -> logging.Logger:
    """Get a logger by name (handlers live on the root logger).

    Usage:
        log = get_logger(__name__)  # e.g. "llm_backend.engine"
    """
    return logging.getLogger(name)
