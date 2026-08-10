"""LLM Backend process entry point.

Runs a ZeroMQ REP server that receives chat requests from the frontend
and returns emotion-tagged responses from the configured LLM engine.

Phase 3: Full LLM integration with personality system, conversation history,
         sliding-window summarization, and emotion-aware responses.

Architecture:
    main.py              — ZMQ REP server loop, orchestrates all components
    engine.py            — LLM provider abstraction (Ollama/OpenAI/OpenRouter)
    personality.py       — Character personality definitions & prompt builder
    history.py           — Per-session conversation history with summarization

Health:
    A dedicated health REP socket runs in a daemon thread so health checks
    remain responsive even when the main REP is blocked on a long LLM call.
"""

from __future__ import annotations

import asyncio
import logging
import signal
import sys
import threading
import time
from typing import Optional

import zmq

from shared.config import AppConfig, load_config
from shared.logging_config import setup_logging
from shared.protocol import ChatChunk, ChatDone, ChatRequest, ControlMessage, MessageType
from shared.zmq_utils import create_socket, get_context, health_server_loop, recv_json, send_json

from llm_backend.engine import BaseLLMEngine, get_engine
from llm_backend.history import HistoryManager
from llm_backend.personality import (
    build_proactive_prompt,
    build_system_prompt,
    build_wake_prompt,
    get_personality,
)

log: Optional[logging.Logger] = None


# ──────────────────────────────────────────────
# Streaming chat handler (with PUB for chunks)
# ──────────────────────────────────────────────

async def _handle_chat_request_stream(
    msg: ChatRequest,
    engine: BaseLLMEngine,
    history_manager: HistoryManager,
    config: AppConfig,
    pub_socket: "zmq.Socket",
) -> ChatDone:
    """Process a chat request with streaming chunks published via PUB socket.

    Pipeline:
    1. Build system prompt with personality + screen context
    2. Manage conversation history
    3. Call engine.chat_stream() and publish ChatChunk messages via PUB
    4. Parse emotion from the accumulated response
    5. Add assistant reply to history
    6. Return ChatDone (caller sends via REP)

    The PUB socket allows the frontend to display text in real-time
    as the LLM generates it, before the final ChatDone is received.
    """
    session_id = msg.id

    # ── Get personality & build system prompt ──
    personality = get_personality(config.llm.personality)
    system_prompt = build_system_prompt(
        personality=personality,
        character_name=config.llm.character_name,
        character_description=config.llm.character_description,
        user_identity=config.llm.user_identity,
        screen_context=msg.context,
    )

    # ── Manage conversation history ──
    history = history_manager.get_session(session_id)
    if msg.history:
        for entry in msg.history:
            if entry.role == "user":
                history.add_user_message(entry.content)
            elif entry.role == "assistant":
                history.add_assistant_message(entry.content)
    history.add_user_message(msg.text)

    # ── Build messages for LLM ──
    messages = history.to_messages(system_prompt)

    log.info(
        f"Chat [{session_id}]: '{msg.text[:60]}...' "
        f"(history={len(history.messages)}msgs, personality={personality.name})"
    )

    # ── Stream from LLM, accumulate raw text (DON'T publish raw yet) ──
    # Raw LLM output often contains JSON wrapper like {"emotion":..., "reply":...}.
    # We must parse first, then publish only the clean reply text as chunks.
    raw_text = ""
    seq = 0
    try:
        async for chunk in engine.chat_stream(
            messages=messages,
            temperature=config.llm.temperature,
            max_tokens=config.llm.max_tokens,
        ):
            if chunk.text:
                raw_text += chunk.text
            if chunk.finish_reason:
                log.debug(f"Stream finished: reason={chunk.finish_reason}")
    except Exception as e:
        log.error(f"Streaming error: {e}", exc_info=True)

    # ── Parse emotion & reply from accumulated raw text ──
    from llm_backend.engine import LLMResponse
    parsed = LLMResponse.from_json(raw_text)
    reply_text = parsed.reply
    if not reply_text.strip():
        # Model returned valid JSON with an empty reply — never fall back
        # to the raw text: that would stream the JSON wrapper itself to the
        # user, exactly what the "DON'T publish raw yet" comment above forbids.
        reply_text = "(嗯...我不知道该说什么...)"

    # ── Now publish the PARSED reply as chunks (simulated streaming) ──
    # This gives the visual streaming effect WITHOUT showing raw JSON to the user.
    chunk_size = 3  # characters per chunk for smooth streaming feel
    for i in range(0, len(reply_text), chunk_size):
        chunk_text = reply_text[i:i + chunk_size]
        chat_chunk = ChatChunk(id=session_id, text=chunk_text, seq=seq)
        send_json(pub_socket, chat_chunk)
        seq += 1

    log.debug(f"Published {seq} parsed chunks via PUB")

    # ── Record assistant response ──
    history.add_assistant_message(reply_text)

    log.info(
        f"Chat [{session_id}]: emotion={parsed.emotion}, "
        f"reply='{reply_text[:60]}...' ({len(reply_text)} chars, raw={len(raw_text)} chars)"
    )

    return ChatDone(
        id=session_id,
        full_text=reply_text,
        emotion=parsed.emotion,  # type: ignore
    )


# ──────────────────────────────────────────────
# Shared retry helper (roast-now / startled-wake)
# ──────────────────────────────────────────────

# Engine fallback/error placeholder lines (llm_backend/engine.py) and the
# empty-reply placeholder — a reply starting with any of these is a failure
# line, not something to say out loud. Keep in sync with engine.py's texts.
_FALLBACK_PREFIXES = ("(抱歉", "(嗯")


async def _speak_or_retry(
    engine: BaseLLMEngine,
    config: AppConfig,
    system_prompt: str,
    user_prompt: str,
    hard_instruction: str,
    history,
    request_id: str,
    tag: str,
) -> ChatDone:
    """Ask the LLM once; if the reply is empty or an engine fallback/error
    line, retry ONCE with a hard instruction before giving up.

    Shared by the roast-now and startled-wake paths — both are user actions
    that deserve a spoken line, so silence is not allowed (the frontend
    silently skips an empty ChatDone either way).
    """
    llm_response = await engine.chat(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=config.llm.temperature,
        max_tokens=config.llm.max_tokens,
    )
    reply = (llm_response.reply or "").strip()
    if reply and not reply.startswith(_FALLBACK_PREFIXES):
        history.add_assistant_message(reply)
        log.info(f"{tag} [{request_id}]: emotion={llm_response.emotion}, reply='{reply[:60]}'")
        return ChatDone(id=request_id, full_text=reply, emotion=llm_response.emotion)  # type: ignore

    # Empty or engine-fallback line → retry once with a hard instruction
    log.info(f"{tag} [{request_id}]: empty reply — retrying")
    retry = await engine.chat(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": hard_instruction},
        ],
        temperature=config.llm.temperature,
        max_tokens=config.llm.max_tokens,
    )
    retry_reply = (retry.reply or "").strip()
    if retry_reply and not retry_reply.startswith(_FALLBACK_PREFIXES):
        history.add_assistant_message(retry_reply)
        log.info(f"{tag} [{request_id}]: retry spoke, reply='{retry_reply[:60]}'")
        return ChatDone(id=request_id, full_text=retry_reply, emotion=retry.emotion)  # type: ignore
    log.info(f"{tag} [{request_id}]: still silent after retry — skipping")
    return ChatDone(id=request_id, full_text="", emotion="neutral")


# ──────────────────────────────────────────────
# Proactive chat handler
# ──────────────────────────────────────────────

async def _handle_proactive_request(
    msg: ChatRequest,
    engine: BaseLLMEngine,
    history_manager: HistoryManager,
    config: AppConfig,
) -> ChatDone:
    """Process a proactive ambient-comment request.

    The pet speaks unprompted based on observed screen/hardware context.
    Differences from a normal chat request:
        - uses build_proactive_prompt() (silence allowed, no data dumps)
        - fixed "proactive" session — never pollutes user conversations;
          HistoryManager trims it and TTL-evicts after 1h idle
        - no user message is appended to history
        - an empty reply (silence) or an engine fallback/error line is
          passed through as an empty ChatDone so the frontend skips TTS
    When msg.roast_now (user clicked "roast now"), silence is NOT allowed:
    the prompt forbids empty replies and an empty result is retried once
    before giving up.
    """
    personality = get_personality(config.llm.personality)
    history = history_manager.get_session("proactive")
    recent = [m["content"] for m in history.messages if m["role"] == "assistant"]

    system_prompt = build_proactive_prompt(
        personality=personality,
        character_name=config.llm.character_name,
        character_description=config.llm.character_description,
        user_identity=config.llm.user_identity,
        context=msg.context,
        recent_history=recent[-5:],
        allow_silence=not msg.roast_now,
    )

    user_prompt = (
        "现在，看看当前的观察，说一句该说的话。"
        if msg.roast_now
        else "现在，看看当前的观察，说一句该说的话，或者保持沉默。"
    )

    # Log the FULL context (was [:80]) — the vision summaries are appended at
    # the end, so truncating hid the 屏幕观察 parts from diagnosis.
    log.info(f"Proactive [{msg.id}]: context='{msg.context or ''}' roast_now={msg.roast_now}")

    if msg.roast_now:
        # User explicitly asked for a comment — silence not allowed, retry once
        return await _speak_or_retry(
            engine,
            config,
            system_prompt,
            user_prompt,
            f"{config.llm.user_identity}点了你，你必须吐槽一句！只输出JSON，reply不许为空字符串！",
            history,
            msg.id,
            "Proactive",
        )

    llm_response = await engine.chat(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        temperature=config.llm.temperature,
        max_tokens=config.llm.max_tokens,
    )

    reply = (llm_response.reply or "").strip()
    # Silence, or the engine's fallback/error lines → stay silent (the pet
    # shouldn't blurt out an unprompted apology/error message)
    if not reply or reply.startswith(_FALLBACK_PREFIXES):
        log.info("Proactive: silence — skipping")
        return ChatDone(id=msg.id, full_text="", emotion="neutral")

    history.add_assistant_message(reply)
    log.info(f"Proactive [{msg.id}]: emotion={llm_response.emotion}, reply='{reply[:60]}'")

    return ChatDone(id=msg.id, full_text=reply, emotion=llm_response.emotion)  # type: ignore


# ──────────────────────────────────────────────
# Wake handler (startled awake by a click)
# ──────────────────────────────────────────────

async def _handle_wake_request(
    msg: ChatRequest,
    engine: BaseLLMEngine,
    history_manager: HistoryManager,
    config: AppConfig,
) -> ChatDone:
    """Process a startled-wake request: the user clicked the sleeping pet.

    The pet must say something — a user click deserves a spoken reaction,
    so this mirrors the roast-now path: build_wake_prompt() has no silence
    escape hatch, and an empty / engine-fallback reply is retried once
    before giving up (frontend silently skips an empty ChatDone).
    """
    personality = get_personality(config.llm.personality)
    history = history_manager.get_session("proactive")
    recent = [m["content"] for m in history.messages if m["role"] == "assistant"]

    system_prompt = build_wake_prompt(
        personality=personality,
        character_name=config.llm.character_name,
        character_description=config.llm.character_description,
        user_identity=config.llm.user_identity,
        recent_history=recent[-5:],
    )

    log.info(f"Wake [{msg.id}]: pet startled awake by user click")

    # A click must get a reaction — retry once with a hard instruction
    # before falling back to silence (mirrors the roast-now path).
    return await _speak_or_retry(
        engine,
        config,
        system_prompt,
        "你刚被弄醒，说一句你被吵醒时该说的话。",
        f"{config.llm.user_identity}把你弄醒了，你必须迷迷糊糊地回应一句！只输出JSON，reply不许为空字符串！",
        history,
        msg.id,
        "Wake",
    )


# ──────────────────────────────────────────────
# Main entry point
# ──────────────────────────────────────────────

def main() -> None:
    """LLM Backend entry point — ZMQ REP server with full LLM integration."""
    global log

    # ── Load config & setup logging ──
    config = load_config()
    log = setup_logging(
        "llm",
        log_dir=config.logging.log_dir,
        level=config.logging.level,
        fmt=config.logging.format,
        date_format=config.logging.date_format,
        max_file_size_mb=config.logging.max_file_size_mb,
        backup_count=config.logging.backup_count,
    )
    log.info("=" * 50)
    log.info("LLM Backend process starting (Phase 3: Full LLM)...")
    log.info(f"Engine: {config.llm.engine}, Model: {config.llm.model}")
    log.info(f"Base URL: {config.llm.base_url}")
    log.info(f"Personality: {config.llm.personality}, Character: {config.llm.character_name}")
    log.info(f"Max history: {config.llm.max_history_messages}, "
             f"Summarization: {config.llm.summarization_enabled}")

    # ── Shared running flag (list so the health thread can mutate it) ──
    running: list[bool] = [True]

    def shutdown(signum=None, frame=None):
        nonlocal running
        log.info(f"Received signal {signum}, shutting down...")
        running[0] = False

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # ── Initialize LLM engine ──
    try:
        engine = get_engine(config.llm)
    except Exception as e:
        log.error(f"Failed to initialize LLM engine: {e}")
        sys.exit(1)

    # ── Initialize history manager ──
    history_manager = HistoryManager.from_config(config.llm)

    # ── ZeroMQ setup ──
    ctx = get_context()

    rep_socket = create_socket(
        zmq.REP,
        f"tcp://127.0.0.1:{config.zeromq.llm_port}",
        bind=True,
    )

    pub_socket = create_socket(
        zmq.PUB,
        f"tcp://127.0.0.1:{config.zeromq.llm_pub_port}",
        bind=True,
    )

    # Health REP socket — dedicated to PING/PONG so health checks
    # remain responsive even when the main REP is blocked on LLM inference.
    health_socket = create_socket(
        zmq.REP,
        f"tcp://127.0.0.1:{config.zeromq.llm_health_port}",
        bind=True,
    )

    log.info(f"LLM Backend bound to tcp://127.0.0.1:{config.zeromq.llm_port} (REP)")
    log.info(f"LLM Streaming PUB bound to tcp://127.0.0.1:{config.zeromq.llm_pub_port}")
    log.info(f"LLM Health REP bound to tcp://127.0.0.1:{config.zeromq.llm_health_port}")
    log.info(f"Active sessions: {history_manager.session_count}")
    log.info("LLM Backend ready. Waiting for chat requests...")

    # ── Start health check thread ──
    health_thread = threading.Thread(
        target=health_server_loop,
        args=(health_socket, "llm", running, log),
        daemon=True,
        name="llm-health",
    )
    health_thread.start()

    # ── Main request loop ──
    try:
        while running[0]:
            try:
                msg = recv_json(rep_socket)
                log.debug(f"Received: {msg.type}")

                if msg.type == MessageType.PING:
                    reply = ControlMessage(
                        type=MessageType.PONG,
                        sender="llm",
                        timestamp=time.time(),
                    )
                    send_json(rep_socket, reply)

                elif msg.type == MessageType.SHUTDOWN:
                    log.info("Shutdown requested by frontend")
                    reply = ControlMessage(
                        type=MessageType.PONG,
                        sender="llm",
                        payload={"status": "shutting_down"},
                    )
                    send_json(rep_socket, reply)
                    running[0] = False

                elif msg.type == MessageType.CHAT_REQUEST and msg.proactive and msg.event == "wake":
                    # ── Startled wake (user clicked the sleeping pet) ──
                    # Must be dispatched BEFORE the generic proactive branch.
                    # No streaming; like roast-now, silence is not allowed
                    # (the handler retries once internally).
                    try:
                        chat_done = asyncio.run(
                            _handle_wake_request(msg, engine, history_manager, config)
                        )
                        send_json(rep_socket, chat_done)
                    except Exception as e:
                        log.error(f"Wake processing error: {e}", exc_info=True)
                        send_json(
                            rep_socket,
                            ChatDone(id=msg.id, full_text="", emotion="neutral"),
                        )

                elif msg.type == MessageType.CHAT_REQUEST and msg.proactive:
                    # ── Proactive ambient comment (pet speaks unprompted) ──
                    # No streaming — a single short line; empty full_text
                    # means "silence" and the frontend skips bubble/TTS.
                    try:
                        chat_done = asyncio.run(
                            _handle_proactive_request(msg, engine, history_manager, config)
                        )
                        send_json(rep_socket, chat_done)
                    except Exception as e:
                        log.error(f"Proactive processing error: {e}", exc_info=True)
                        send_json(
                            rep_socket,
                            ChatDone(id=msg.id, full_text="", emotion="neutral"),
                        )

                elif msg.type == MessageType.CHAT_REQUEST:
                    # ── Process chat through streaming LLM pipeline ──
                    # Chunks are published via PUB socket in real-time;
                    # final ChatDone is sent via REP.
                    try:
                        chat_done = asyncio.run(
                            _handle_chat_request_stream(
                                msg, engine, history_manager, config, pub_socket
                            )
                        )
                        send_json(rep_socket, chat_done)
                        log.debug(
                            f"ChatDone sent: emotion={chat_done.emotion}, "
                            f"text_len={len(chat_done.full_text)}"
                        )
                    except Exception as e:
                        log.error(f"Chat processing error: {e}", exc_info=True)
                        reply = ChatDone(
                            id=msg.id,
                            full_text="(抱歉，我出错了，请稍后再试...)",
                            emotion="neutral",
                        )
                        send_json(rep_socket, reply)

                else:
                    log.warning(f"Unhandled message type: {msg.type}")
                    reply = ControlMessage(
                        type=MessageType.PONG,
                        sender="llm",
                        payload={"status": "unknown_type"},
                    )
                    send_json(rep_socket, reply)

            except zmq.Again:
                continue  # No request within timeout, loop again
            except (ValueError, TypeError, AttributeError) as e:
                # Malformed frame from the client (bad JSON, non-object JSON,
                # unknown/missing type, validation failure). One bad frame
                # must not kill the process — and a REP socket MUST answer
                # every request or its strict send/recv alternation breaks
                # (EFSM on the next recv).
                log.error(f"Malformed request, replying ERROR: {e}")
                try:
                    send_json(
                        rep_socket,
                        ControlMessage(
                            type=MessageType.ERROR,
                            sender="llm",
                            payload={"status": "malformed", "error": str(e)},
                        ),
                    )
                except Exception as e2:
                    log.error(f"Failed to reply ERROR: {e2}")
                continue

    except KeyboardInterrupt:
        log.info("Keyboard interrupt received")
    finally:
        # ── Cleanup ──
        log.info("Shutting down LLM backend...")
        running[0] = False

        # Wait for health thread to finish
        if health_thread.is_alive():
            health_thread.join(timeout=3.0)

        # Close async HTTP client
        try:
            asyncio.run(engine.close())
        except Exception as e:
            log.debug(f"Engine close error: {e}")

        rep_socket.close()
        pub_socket.close()
        health_socket.close()
        ctx.term()

        log.info(f"Final session count: {history_manager.session_count}")
        log.info("LLM Backend stopped.")


if __name__ == "__main__":
    main()
