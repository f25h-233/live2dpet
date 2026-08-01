"""Message type definitions for inter-process communication.

All messages exchanged between the four processes via ZeroMQ are defined
here as Pydantic models. This is the single source of truth — every
process imports from this module to serialize/deserialize messages.

Message routing uses the `type` discriminator field; `parse_message()` is
the single deserialization entry point (a hand-written model map — a
pydantic discriminated union can't be used here because ControlMessage's
`type` field is the full enum, not a Literal, which pydantic rejects as a
union discriminator). Binary data (audio) uses ZeroMQ multipart messages:
frame 0 = JSON header, frame 1+ = bytes.
"""

import uuid
from enum import StrEnum
from typing import Literal, Optional

from pydantic import BaseModel, Field


# ──────────────────────────────────────────────
# Message type enum
# ──────────────────────────────────────────────

class MessageType(StrEnum):
    """All message types used across processes."""

    # ── LLM conversation (Frontend ↔ LLM Backend) ──
    CHAT_REQUEST   = "chat_request"    # User message → LLM
    CHAT_CHUNK     = "chat_chunk"      # Streaming text chunk ← LLM
    CHAT_DONE      = "chat_done"       # Final reply with emotion ← LLM

    # ── Voice synthesis (Frontend ↔ GSV Backend) ──
    TTS_REQUEST    = "tts_request"     # Text + emotion → GSV
    AUDIO_CHUNK    = "audio_chunk"     # Audio data frame ← GSV (multipart)
    AUDIO_END      = "audio_end"       # End of audio stream ← GSV

    # ── System monitoring (Monitor Backend → Frontend) ──
    HW_STATS       = "hw_stats"        # Hardware stats broadcast
    SCREEN_CONTEXT = "screen_context"  # Screen analysis result

    # ── Control (Frontend ↔ All) ──
    PING           = "ping"
    PONG           = "pong"
    SHUTDOWN       = "shutdown"
    SET_CONFIG     = "set_config"
    READY          = "ready"           # Process startup complete
    ERROR          = "error"


# ──────────────────────────────────────────────
# LLM conversation messages
# ──────────────────────────────────────────────

class HistoryEntry(BaseModel):
    """A single turn in conversation history."""
    role: Literal["user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    """Frontend → LLM Backend: send user message for reply."""
    type: Literal[MessageType.CHAT_REQUEST] = MessageType.CHAT_REQUEST
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    text: str
    history: list[HistoryEntry] = Field(default_factory=list)
    context: Optional[str] = None  # screen context from monitor, for proactive comments
    proactive: bool = False  # True = ambient comment (pet speaks unprompted, no user message)
    roast_now: bool = False  # True = user clicked "roast now": silence is NOT allowed
    event: Optional[str] = None  # event type for proactive-style requests, e.g. "wake" (pet startled awake)


class ChatChunk(BaseModel):
    """LLM Backend → Frontend: streaming text chunk."""
    type: Literal[MessageType.CHAT_CHUNK] = MessageType.CHAT_CHUNK
    id: str
    text: str
    seq: int = 0


class ChatDone(BaseModel):
    """LLM Backend → Frontend: final reply with emotion tag."""
    type: Literal[MessageType.CHAT_DONE] = MessageType.CHAT_DONE
    id: str
    full_text: str
    emotion: Literal[
        "happy", "sad", "angry", "neutral",
        "excited", "gentle", "surprised", "fearful",
    ] = "neutral"


# ──────────────────────────────────────────────
# Voice synthesis messages
# ──────────────────────────────────────────────

class TTSRequest(BaseModel):
    """Frontend → GSV Backend: synthesize speech with emotion."""
    type: Literal[MessageType.TTS_REQUEST] = MessageType.TTS_REQUEST
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    text: str
    emotion: str = "neutral"
    # Optional overrides
    speed: Optional[float] = None
    ref_audio: Optional[str] = None


class AudioChunkHeader(BaseModel):
    """GSV Backend → Frontend: audio metadata (frame 0 of multipart)."""
    type: Literal[MessageType.AUDIO_CHUNK] = MessageType.AUDIO_CHUNK
    id: str
    seq: int = 0
    format: Literal["wav", "ogg", "raw"] = "wav"
    sample_rate: int = 24000
    channels: int = 1
    duration_ms: int = 0  # estimated duration of this chunk


class AudioEnd(BaseModel):
    """GSV Backend → Frontend: audio stream complete."""
    type: Literal[MessageType.AUDIO_END] = MessageType.AUDIO_END
    id: str
    total_chunks: int = 0
    total_duration_ms: int = 0
    format: str = "wav"
    sample_rate: int = 24000


# ──────────────────────────────────────────────
# System monitoring messages
# ──────────────────────────────────────────────

class HWStats(BaseModel):
    """Monitor Backend → Frontend: hardware statistics broadcast."""
    type: Literal[MessageType.HW_STATS] = MessageType.HW_STATS
    timestamp: float = 0.0
    cpu_percent: float = 0.0
    cpu_per_core: list[float] = Field(default_factory=list)
    ram_percent: float = 0.0
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0
    gpu_percent: Optional[float] = None
    gpu_memory_percent: Optional[float] = None
    gpu_name: Optional[str] = None
    disk_percent: float = 0.0
    net_sent_bytes: int = 0
    net_recv_bytes: int = 0
    battery_percent: Optional[float] = None
    battery_plugged: Optional[bool] = None


class ScreenContext(BaseModel):
    """Monitor Backend → Frontend: screen content analysis."""
    type: Literal[MessageType.SCREEN_CONTEXT] = MessageType.SCREEN_CONTEXT
    timestamp: float = 0.0
    summary: str = ""
    app_name: Optional[str] = None
    suggestion: Optional[str] = None  # proactive pet comment suggestion


# ──────────────────────────────────────────────
# Control messages
# ──────────────────────────────────────────────

class ControlMessage(BaseModel):
    """Generic control message for process management."""
    type: MessageType  # PING | PONG | SHUTDOWN | SET_CONFIG | READY | ERROR
    sender: str = ""  # process name: "frontend" | "llm" | "gsv" | "monitor"
    payload: dict = Field(default_factory=dict)
    timestamp: float = 0.0


# ──────────────────────────────────────────────
# Helper: build messages from raw JSON
# ──────────────────────────────────────────────

def parse_message(data: dict) -> BaseModel:
    """Parse a raw JSON dict into the correct Pydantic model.

    Uses the `type` field to discriminate. Returns the typed model instance.
    """
    msg_type = data.get("type")
    if msg_type is None:
        raise ValueError(f"Message missing 'type' field: {data}")

    model_map: dict[str, type[BaseModel]] = {
        MessageType.CHAT_REQUEST:   ChatRequest,
        MessageType.CHAT_CHUNK:     ChatChunk,
        MessageType.CHAT_DONE:      ChatDone,
        MessageType.TTS_REQUEST:    TTSRequest,
        MessageType.AUDIO_CHUNK:    AudioChunkHeader,
        MessageType.AUDIO_END:      AudioEnd,
        MessageType.HW_STATS:       HWStats,
        MessageType.SCREEN_CONTEXT: ScreenContext,
        MessageType.PING:           ControlMessage,
        MessageType.PONG:           ControlMessage,
        MessageType.SHUTDOWN:       ControlMessage,
        MessageType.SET_CONFIG:     ControlMessage,
        MessageType.READY:          ControlMessage,
        MessageType.ERROR:          ControlMessage,
    }

    model_cls = model_map.get(msg_type)
    if model_cls is None:
        raise ValueError(f"Unknown message type: {msg_type}")

    return model_cls(**data)
