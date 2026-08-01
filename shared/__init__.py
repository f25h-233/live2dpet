"""Shared utilities for the Live2D Desktop Pet project.

All four processes (frontend, llm_backend, gsv_backend, monitor_backend)
import from this package for protocol definitions, config loading, ZMQ
helpers, and logging setup.
"""

from shared.config import AppConfig, load_config
from shared.protocol import (
    MessageType,
    ChatRequest,
    ChatChunk,
    ChatDone,
    TTSRequest,
    AudioChunkHeader,
    AudioEnd,
    HWStats,
    ScreenContext,
    ControlMessage,
)
from shared.zmq_utils import (
    create_socket,
    send_json,
    recv_json,
    send_multipart,
    recv_multipart,
    HealthChecker,
)
from shared.logging_config import setup_logging

__all__ = [
    # config
    "AppConfig",
    "load_config",
    # protocol
    "MessageType",
    "ChatRequest",
    "ChatChunk",
    "ChatDone",
    "TTSRequest",
    "AudioChunkHeader",
    "AudioEnd",
    "HWStats",
    "ScreenContext",
    "ControlMessage",
    # zmq_utils
    "create_socket",
    "send_json",
    "recv_json",
    "send_multipart",
    "recv_multipart",
    "HealthChecker",
    # logging
    "setup_logging",
]
