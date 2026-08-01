"""Conversation history manager with sliding window and summarization.

Manages per-session chat history for the LLM. Supports:
- Sliding window: keeps the most recent N messages in full detail
- Summarization: older messages beyond the window are compressed into a summary
- Formatting: outputs history as OpenAI-compatible message list

Architecture:
    ConversationHistory  — per-session history with sliding window + summarization
    HistoryManager       — manages multiple sessions, creates/destroys histories
"""

from __future__ import annotations

import logging
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Optional

from shared.config import LLMConfig

logger = logging.getLogger(__name__)


# ──────────────────────────────────────────────
# Conversation history for a single session
# ──────────────────────────────────────────────

@dataclass
class ConversationHistory:
    """Manages conversation history for a single chat session.

    Implements sliding window: recent messages are kept in full,
    older messages may be summarized to save context space.

    Attributes:
        session_id: Unique identifier for this conversation.
        max_messages: Maximum number of recent messages to keep in full.
        summarization_enabled: Whether to summarize older messages.
        messages: The sliding window as {"role", "content"} dicts.
        summary: Condensed summary of messages that fell out of the window.
        created_at: Unix timestamp when this session was created.
        last_activity: Unix timestamp of last message exchange.
    """

    session_id: str
    max_messages: int = 20
    summarization_enabled: bool = True
    messages: list[dict[str, str]] = field(default_factory=list)
    summary: str = ""
    created_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)

    def add_user_message(self, text: str) -> None:
        """Add a user message to the history."""
        self.messages.append({"role": "user", "content": text})
        self.last_activity = time.time()
        self._maybe_trim()

    def add_assistant_message(self, text: str) -> None:
        """Add an assistant (pet) message to the history."""
        self.messages.append({"role": "assistant", "content": text})
        self.last_activity = time.time()
        self._maybe_trim()

    def _maybe_trim(self) -> None:
        """Trim history if it exceeds the max message count.

        When summarization is enabled, older messages are condensed into
        a summary string. Otherwise, oldest messages are simply dropped.
        """
        if len(self.messages) <= self.max_messages:
            return

        overflow = len(self.messages) - self.max_messages
        old_messages = self.messages[:overflow]
        self.messages = self.messages[overflow:]

        if self.summarization_enabled and old_messages:
            # Build a simple summary from dropped messages
            # (Advanced: could call LLM for better summarization,
            #  but that's costly. For now, extract key phrases.)
            old_summary = self._build_summary_from(old_messages)
            if self.summary:
                self.summary = self.summary + " | " + old_summary
            else:
                self.summary = old_summary

            logger.debug(
                f"Session {self.session_id}: trimmed {overflow} messages, "
                f"summary now {len(self.summary)} chars"
            )

    @staticmethod
    def _build_summary_from(messages: list[dict[str, str]]) -> str:
        """Build a simple summary string from a list of messages.

        Extracts the first few words of each message to create a
        lightweight summary without an extra LLM call.
        """
        parts = []
        for msg in messages:
            role = "用户" if msg["role"] == "user" else "宠物"
            # Take first 30 chars of each message
            preview = msg["content"][:30].replace("\n", " ")
            parts.append(f"{role}: {preview}...")
        return "；".join(parts)

    def to_messages(self, system_prompt: str) -> list[dict[str, str]]:
        """Build the full message list for the LLM API call.

        Includes:
        1. System prompt
        2. Optional summary context (if summarization is enabled and has content)
        3. Recent messages in the sliding window

        Args:
            system_prompt: The full system prompt (from personality module).

        Returns:
            List of {"role", "content"} dicts ready for the LLM API.
        """
        result = [{"role": "system", "content": system_prompt}]

        # Inject summary as context if available
        if self.summarization_enabled and self.summary:
            summary_context = (
                f"[之前的对话摘要] {self.summary}\n"
                f"[以下是最近的对话]"
            )
            result.append({"role": "system", "content": summary_context})

        result.extend(self.messages)
        return result


# ──────────────────────────────────────────────
# Session manager
# ──────────────────────────────────────────────

class HistoryManager:
    """Manages multiple conversation sessions.

    Each session is identified by a session_id string.
    Sessions idle for too long are cleaned up automatically.

    Usage:
        manager = HistoryManager(config)
        history = manager.get_session("default")
        history.add_user_message("你好")
        messages = history.to_messages(system_prompt)
    """

    def __init__(
        self,
        max_messages: int = 20,
        summarization_enabled: bool = True,
        max_sessions: int = 100,
        session_ttl_s: float = 3600.0,  # 1 hour idle timeout
    ):
        """Initialize the history manager.

        Args:
            max_messages: Max messages per session window.
            summarization_enabled: Whether to summarize overflow.
            max_sessions: Max number of concurrent sessions to track.
            session_ttl_s: Idle time after which a session is cleaned up.
        """
        self.max_messages = max_messages
        self.summarization_enabled = summarization_enabled
        self.max_sessions = max_sessions
        self.session_ttl_s = session_ttl_s
        self._sessions: OrderedDict[str, ConversationHistory] = OrderedDict()

    @classmethod
    def from_config(cls, config: LLMConfig) -> "HistoryManager":
        """Create a HistoryManager from LLMConfig."""
        return cls(
            max_messages=config.max_history_messages,
            summarization_enabled=config.summarization_enabled,
        )

    def get_session(self, session_id: str) -> ConversationHistory:
        """Get or create a conversation session.

        Args:
            session_id: Unique session identifier.

        Returns:
            The existing or newly created ConversationHistory.
        """
        # Clean up expired sessions
        self._cleanup_expired()

        if session_id not in self._sessions:
            # Evict oldest if at capacity
            if len(self._sessions) >= self.max_sessions:
                oldest_id, _ = self._sessions.popitem(last=False)
                logger.debug(f"Evicted oldest session: {oldest_id}")

            history = ConversationHistory(
                session_id=session_id,
                max_messages=self.max_messages,
                summarization_enabled=self.summarization_enabled,
            )
            self._sessions[session_id] = history
            logger.info(f"Created new session: {session_id}")

        # Move to end (most recently used)
        self._sessions.move_to_end(session_id)
        return self._sessions[session_id]

    def delete_session(self, session_id: str) -> bool:
        """Delete a session by ID.

        Returns:
            True if the session existed and was deleted.
        """
        if session_id in self._sessions:
            del self._sessions[session_id]
            logger.debug(f"Deleted session: {session_id}")
            return True
        return False

    def _cleanup_expired(self) -> None:
        """Remove sessions that have been idle too long."""
        now = time.time()
        expired = [
            sid for sid, hist in self._sessions.items()
            if now - hist.last_activity > self.session_ttl_s
        ]
        for sid in expired:
            del self._sessions[sid]
            logger.debug(f"Cleaned up expired session: {sid}")

    @property
    def session_count(self) -> int:
        """Number of active sessions."""
        return len(self._sessions)
