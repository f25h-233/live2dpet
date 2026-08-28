"""Chat + TTS protocol state machine for the frontend process.

Owns the four chat-related ZeroMQ sockets (LLM REQ, LLM stream SUB, GSV
REQ, GSV audio SUB) and the strict REQ send→recv alternation between the
frontend and the backends. All ChatRequest sends — user chat, proactive
ambient comments, and startled-wake lines — go through this class, which
also consumes the replies (poll_chat) and dispatches the TTS audio stream
(poll_gsv).

Extracted verbatim from frontend/main.py when the monolithic entry point was
split into domain modules; the nested closures became methods and the
``nonlocal`` state became instance attributes.
"""

import logging
import time
import uuid

import zmq

from shared.protocol import (
    AudioChunkHeader,
    AudioEnd,
    ChatChunk,
    ChatDone,
    ChatRequest,
    MessageType,
    TTSRequest,
)
from shared.zmq_utils import create_socket, recv_json, recv_multipart, send_json

logger = logging.getLogger(__name__)

# Dead-backend recovery: if no reply arrives within this window, reset the
# pending state and recreate the REQ socket so the pet isn't stuck forever.
CHAT_REPLY_TIMEOUT_S = 120.0
TTS_REPLY_TIMEOUT_S = 120.0


class ChatController:
    """Chat/TTS state machine — one instance per frontend process.

    Args:
        config: Shared AppConfig (mutated in place by the settings dialog).
        window: The PetWindow — bubble/input UI lives here.
        llm_socket: REQ socket to the LLM backend main REP port.
        gsv_socket: REQ socket to the GSV backend main REP port.
        gsv_audio_socket: SUB socket for streaming WAV chunks (PUB from GSV).
        llm_stream_socket: SUB socket for streaming ChatChunks (PUB from LLM).
        audio_player: Frontend AudioPlayer (owned by main, shared with
                      proactive/sleep controllers for is_playing checks).
    """

    def __init__(
        self,
        config,
        window,
        llm_socket,
        gsv_socket,
        gsv_audio_socket,
        llm_stream_socket,
        audio_player,
    ):
        self._config = config
        self._window = window
        self._llm_socket = llm_socket
        self._gsv_socket = gsv_socket
        self._gsv_audio_socket = gsv_audio_socket
        self._llm_stream_socket = llm_stream_socket
        self._audio_player = audio_player

        # REQ socket state (send → must recv; strict alternation)
        self._pending_chat_request = False
        self._pending_tts_request = False
        self._chat_pending_since = 0.0
        self._tts_pending_since = 0.0
        self._tts_audio_id = ""  # id of the current TTS stream (GSV echoes it in chunk headers)
        # Single-slot TTS queue: a ChatDone that lands while the previous
        # sentence's TTSRequest is still pending queues the line here
        # (latest wins) instead of dropping it — input is re-enabled at
        # ChatDone, so the user can send a new message mid-speech.
        self._queued_tts: tuple[str, str] | None = None
        # Proactive/wake replies also arrive on the LLM REQ socket — these
        # flags tell poll_chat which kind of ChatDone is being consumed.
        self._proactive_pending = False
        self._wake_pending = False
        # Whether the final ChatDone has been received — after that, any
        # late-arriving streaming chunks are ignored to avoid appending
        # duplicate text on top of the already-finalized reply.
        self._chat_done_received = False

        # Stable conversation session id: ALL user chat requests reuse it so
        # the LLM backend's HistoryManager can accumulate a real sliding
        # window (max_history_messages / summarization). Previously every
        # request got a fresh random id → each message was its own one-turn
        # session and the whole history/summarization machinery never
        # engaged. Proactive / wake requests intentionally do NOT use this
        # id — they route to the backend's fixed "proactive" session.
        self._chat_session_id = uuid.uuid4().hex[:8]

        # Keep the bubble visible until the TTS audio has fully played,
        # plus a natural reading delay — overrides the default auto-hide.
        audio_player.finished.connect(self._on_audio_finished)

    # ── Public API (used by main, proactive and sleep controllers) ──

    def is_busy(self) -> bool:
        """True while the pet can't start a new interaction.

        A chat/proactive/wake request is in flight (REQ send→recv
        alternation) or TTS is pending. The proactive/wake pending flags
        always accompany _pending_chat_request (set together by the send
        path), so they don't need to be checked separately here; roast-now
        collection is tracked by the ProactiveController itself.
        """
        return self._pending_chat_request or self._pending_tts_request

    def send_user_chat(self, text: str):
        """Send a ChatRequest with user text to the LLM backend.

        Called when the user submits a message via the chat input bar
        (window.message_submitted).
        """
        if self._pending_chat_request:
            logger.debug("Chat already pending, skipping")
            return

        if not text or not text.strip():
            logger.debug("Empty text, skipping ChatRequest")
            return

        text = text.strip()
        self._chat_done_received = False  # reset guard for new streaming session

        # Reset audio player from any previous session so old playback
        # finished signals don't affect the new bubble.
        self._audio_player.reset()

        try:
            # Stable session id (see _chat_session_id) — the backend keeps a
            # sliding-window history per session id
            msg = ChatRequest(
                id=self._chat_session_id,
                text=text,
                history=[],
            )
            send_json(self._llm_socket, msg, flags=zmq.NOBLOCK)
            self._pending_chat_request = True
            self._chat_pending_since = time.monotonic()
            self._window.set_input_enabled(False)  # disable input while waiting
            self._window.chat_bubble.clear()       # clear previous bubble content
            logger.info(f"ChatRequest sent: '{text[:60]}'")
        except Exception as e:
            logger.error(f"Failed to send ChatRequest: {e}")
            self._window.set_input_enabled(True)

    def send_proactive(self, context: str, roast_now: bool = False):
        """Send a proactive ambient comment (pet speaks unprompted).

        Used by the ProactiveController for both edge-triggered comments
        (roast_now=False) and the manual roast-now button (roast_now=True).
        The caller must already hold the busy-gate / sleep / TTS guards.
        """
        # This request will stream chunks — re-arm the guard that was
        # consumed by the previous (user-chat) stream, or these chunks
        # would be silently dropped by poll_stream.
        self._chat_done_received = False
        try:
            msg = ChatRequest(
                text="",
                history=[],
                context=context,
                proactive=True,
                roast_now=roast_now,
            )
            send_json(self._llm_socket, msg, flags=zmq.NOBLOCK)
            self._pending_chat_request = True
            self._chat_pending_since = time.monotonic()
            self._proactive_pending = True
            logger.info(
                f"Proactive ChatRequest sent: roast_now={roast_now}"
                + (f", context='{context[:80]}...'" if context else "")
            )
        except Exception as e:
            # Restore the UI on failure (roast-now disabled input before
            # calling; the edge-triggered path is a no-op — input was never
            # disabled there).
            logger.error(f"Failed to send proactive ChatRequest: {e}")
            self._window.set_input_enabled(True)
            self._window.chat_bubble.clear()

    def send_wake(self):
        """Send the startled-wake LLM line (ChatRequest event="wake").

        Called by the SleepController after a click on the sleeping pet
        wakes it. Forbids silence — the LLM prompt has no empty-reply
        escape hatch (mirrors roast-now).
        """
        # Re-arm the streaming guard — same rationale as send_proactive
        self._chat_done_received = False
        try:
            msg = ChatRequest(text="", history=[], proactive=True, event="wake")
            send_json(self._llm_socket, msg, flags=zmq.NOBLOCK)
            self._pending_chat_request = True
            self._chat_pending_since = time.monotonic()
            self._wake_pending = True
            logger.info("Wake ChatRequest sent (startled)")
        except Exception as e:
            logger.error(f"Failed to send wake ChatRequest: {e}")

    def rearm_stream_guard(self) -> None:
        """Re-arm the ChatDone guard before a stream-less send.

        Kept for callers that send ChatRequests through other paths; the
        send_* methods above already re-arm internally.
        """
        self._chat_done_received = False

    def reset_for_restart(self, name: str) -> None:
        """Reset in-flight state before a backend hot-restart (settings).

        The backend about to die may hold an in-flight request — drop the
        pending state and recreate the REQ socket so the strict send→recv
        alternation starts clean.
        """
        if name == "llm":
            # Chat history lives in the LLM process, so it resets too
            # (expected — the engine/model itself changed).
            self._pending_chat_request = False
            self._proactive_pending = False
            self._wake_pending = False
            self._chat_pending_since = 0.0
            self._window.set_input_enabled(True)
            self._window.chat_bubble.clear()
            self.recreate_llm_socket()
        elif name == "gsv":
            self._pending_tts_request = False
            self._tts_pending_since = 0.0
            self._queued_tts = None  # the backend died — a queued line is stale
            self._audio_player.reset()
            self.recreate_gsv_socket()

    # ── Socket recovery ──

    def recreate_llm_socket(self) -> None:
        """Replace the LLM REQ socket after a timeout/error.

        A REQ socket stuck waiting for a reply can't be reused (strict
        send→recv alternation), so recovering from a dead backend requires
        a fresh socket.
        """
        try:
            self._llm_socket.setsockopt(zmq.LINGER, 0)
            self._llm_socket.close()
        except Exception:
            pass
        self._llm_socket = create_socket(
            zmq.REQ,
            f"tcp://127.0.0.1:{self._config.zeromq.llm_port}",
            bind=False,
        )
        logger.warning("LLM REQ socket recreated")

    def recreate_gsv_socket(self) -> None:
        """Replace the GSV REQ socket — see recreate_llm_socket."""
        try:
            self._gsv_socket.setsockopt(zmq.LINGER, 0)
            self._gsv_socket.close()
        except Exception:
            pass
        self._gsv_socket = create_socket(
            zmq.REQ,
            f"tcp://127.0.0.1:{self._config.zeromq.gsv_port}",
            bind=False,
        )
        logger.warning("GSV REQ socket recreated")

    # ── Qt timer callbacks (wired by main) ──

    def poll_chat(self):
        """Poll for ChatDone response from LLM backend (non-blocking).

        Called by a Qt timer every 100ms when a chat request is pending.
        ZMQ REQ sockets enforce send→recv→send→recv alternation, so we
        must recv before sending another request.

        The streaming chunks arrive independently via the SUB socket;
        this poll only handles the final ChatDone completion signal.
        """
        if not self._pending_chat_request:
            return

        # Dead-backend recovery: no reply within the window → reset pending
        # state and recreate the REQ socket so chat isn't stuck forever.
        if time.monotonic() - self._chat_pending_since > CHAT_REPLY_TIMEOUT_S:
            logger.error("Chat reply timed out — recreating LLM socket")
            self._pending_chat_request = False
            self._proactive_pending = False
            self._wake_pending = False
            self._chat_pending_since = 0.0
            self._window.set_input_enabled(True)
            self._window.chat_bubble.clear()  # drop any "observing" hint
            self.recreate_llm_socket()
            return

        try:
            msg = recv_json(self._llm_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.CHAT_DONE:
                chat_done: ChatDone = msg  # type: ignore
                if self._wake_pending:
                    # Startled-wake response: bubble + TTS, but NO emotion
                    # motion — the scripted wake motion (surprised01) is
                    # already playing and shouldn't be overridden.
                    self._wake_pending = False
                    if not chat_done.full_text.strip():
                        logger.info("Wake reply was empty — skipping bubble/TTS")
                        self._window.set_input_enabled(True)
                        self._window.chat_bubble.clear()
                        self._pending_chat_request = False
                        self._chat_pending_since = 0.0
                        return
                    self._window.update_chat_bubble(
                        chat_done.full_text, final=True, emotion=chat_done.emotion
                    )
                    self._chat_done_received = True
                    self._window.set_input_enabled(True)
                    self._pending_chat_request = False
                    self._chat_pending_since = 0.0
                    self.start_tts(chat_done.full_text, chat_done.emotion)
                    return
                if self._proactive_pending:
                    # Proactive ambient comment — an empty reply means the
                    # pet chose silence: skip bubble / motion / TTS entirely.
                    self._proactive_pending = False
                    if not chat_done.full_text.strip():
                        logger.info("Proactive reply was silent — skipping bubble/TTS")
                        self._window.set_input_enabled(True)
                        self._window.chat_bubble.clear()  # drop any "observing" hint
                        self._pending_chat_request = False
                        self._chat_pending_since = 0.0
                        return
                logger.info(
                    f"ChatDone received: emotion={chat_done.emotion}, "
                    f"text='{chat_done.full_text[:80]}...'"
                )
                # Final update to bubble with parsed text + emotion
                self._window.update_chat_bubble(
                    chat_done.full_text, final=True, emotion=chat_done.emotion
                )
                # Play Live2D motion matching the emotion label
                self._window.live2d_widget.play_emotion_motion(chat_done.emotion)
                # Block any late-arriving streaming chunks from appending
                # duplicate text after the final reply is already shown
                self._chat_done_received = True
                # Re-enable input
                self._window.set_input_enabled(True)
                self._pending_chat_request = False
                self._chat_pending_since = 0.0
                # Send to GSV backend for TTS
                self.start_tts(chat_done.full_text, chat_done.emotion)
            else:
                logger.warning(f"Unexpected response type: {msg.type}")
                self._pending_chat_request = False
                self._wake_pending = False
                self._chat_pending_since = 0.0
                self._window.set_input_enabled(True)
        except zmq.Again:
            pass  # No response yet, try again next tick
        except Exception as e:
            logger.error(f"Chat response error: {e}")
            self._pending_chat_request = False
            self._proactive_pending = False
            self._wake_pending = False
            self._chat_pending_since = 0.0
            self._window.set_input_enabled(True)
            self.recreate_llm_socket()

    def poll_stream(self):
        """Poll for streaming ChatChunks from LLM backend via SUB socket.

        Runs at 50ms for low-latency text display. Each chunk appends
        text to the chat bubble in real-time as the LLM generates it.
        Chunks arriving after ChatDone are ignored to prevent duplication.
        """
        try:
            msg = recv_json(self._llm_stream_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.CHAT_CHUNK and not self._chat_done_received:
                chunk: ChatChunk = msg  # type: ignore
                self._window.update_chat_bubble(chunk.text, final=False)
                logger.debug(f"ChatChunk seq={chunk.seq}: '{chunk.text[:30]}'")
        except zmq.Again:
            pass  # No chunk available yet
        except Exception as e:
            logger.debug(f"Stream poll error: {e}")

    def poll_gsv(self):
        """Poll for streaming audio chunks and final AudioEnd from GSV backend.

        Audio chunks arrive via gsv_audio_socket (SUB), AudioEnd arrives via
        gsv_socket (REQ). Both are polled non-blocking every 100ms.
        """
        if not self._pending_tts_request:
            return

        # Dead-backend recovery: no AudioEnd within the window → reset state
        # and recreate the GSV REQ socket so future TTS works.
        if time.monotonic() - self._tts_pending_since > TTS_REPLY_TIMEOUT_S:
            logger.error("TTS reply timed out — recreating GSV socket")
            self._pending_tts_request = False
            self._tts_pending_since = 0.0
            self._audio_player.reset()
            self.recreate_gsv_socket()
            self._flush_queued_tts()
            return

        # 1. Drain ALL queued PUB chunks (not just one per tick)
        self._drain_audio_chunks()

        # 2. Poll REQ socket for final AudioEnd
        try:
            msg = recv_json(self._gsv_socket, flags=zmq.NOBLOCK)
            if msg.type == MessageType.AUDIO_END:
                audio_end: AudioEnd = msg  # type: ignore
                logger.info(
                    f"Audio complete: {audio_end.total_chunks} chunks, "
                    f"{audio_end.total_duration_ms}ms total, "
                    f"format={audio_end.format}, sample_rate={audio_end.sample_rate}"
                )
                # Drain BEFORE play(): chunks still in flight when AudioEnd
                # arrived (PUB/REP cross-socket race) must reach the player
                # while it is still open — the old order called play() first,
                # whose idle-sink cleanup released the player, and the
                # stream-ended guard then dropped the whole tail.
                self._drain_audio_chunks()
                self._audio_player.play()
                self._pending_tts_request = False
                self._tts_pending_since = 0.0
                # Stragglers that landed while play() was processing — the
                # player is still open, so they are written, not dropped.
                self._drain_audio_chunks()
                # A line queued while the previous TTS was pending can go
                # now that the REQ socket is free.
                self._flush_queued_tts()
            elif msg.type == MessageType.ERROR:
                logger.warning(f"TTS error: {msg.payload}")
                self._pending_tts_request = False
                self._tts_pending_since = 0.0
                self._audio_player.reset()
                self._flush_queued_tts()
            else:
                logger.warning(f"Unexpected GSV response type: {msg.type}")
                self._pending_tts_request = False
                self._tts_pending_since = 0.0
                self._flush_queued_tts()
        except zmq.Again:
            pass
        except Exception as e:
            logger.error(f"GSV response error: {e}")
            self._pending_tts_request = False
            self._tts_pending_since = 0.0
            self._audio_player.reset()
            self.recreate_gsv_socket()
            self._flush_queued_tts()

    # ── TTS / audio internals ──

    def start_tts(self, text: str, emotion: str) -> None:
        """Send a TTSRequest to the GSV backend for voice synthesis.

        Called after ChatDone is received. Audio chunks arrive via the
        gsv_audio_socket (SUB), and the final AudioEnd arrives via gsv_socket (REQ).

        If a TTS request is already pending (the previous sentence hasn't
        finished yet — ChatDone re-enables input while TTS is still
        playing), the line is queued in a single slot (latest wins) and
        sent as soon as the current request clears the REQ socket —
        otherwise this sentence would be permanently silent (the old code
        just returned, dropping it).
        """
        if self._pending_tts_request:
            self._queued_tts = (text, emotion)
            logger.debug("TTS already pending — queued line for later")
            return
        self._send_tts(text, emotion)

    def _send_tts(self, text: str, emotion: str) -> None:
        """Send a TTSRequest now — the GSV REQ socket is free."""
        # Reset the player between TTS sessions. send_user_chat does this
        # for user chats, but proactive/wake/roast streams bypass it — after
        # the first stream completes, the stale _stream_ended flag makes
        # AudioPlayer.enqueue() drop the first chunk of every subsequent
        # stream (silent playback, "total: 0.00s" in the logs).
        self._audio_player.reset()
        try:
            msg = TTSRequest(text=text, emotion=emotion)
            # GSV echoes this id in every AudioChunkHeader — used to drop
            # stale chunks from earlier streams (see _drain_audio_chunks)
            self._tts_audio_id = msg.id
            send_json(self._gsv_socket, msg, flags=zmq.NOBLOCK)
            self._pending_tts_request = True
            self._tts_pending_since = time.monotonic()
            logger.info(
                f"TTSRequest sent: emotion={emotion}, "
                f"text='{text[:60]}{'...' if len(text) > 60 else ''}'"
            )
        except Exception as e:
            logger.error(f"Failed to send TTSRequest: {e}")

    def _flush_queued_tts(self) -> None:
        """Send the queued line once the GSV REQ socket is free.

        Called from every path that clears _pending_tts_request (AudioEnd,
        ERROR, timeout, exception). If the send fails (backend down again)
        the line is dropped — the 120 s timeout resets the socket and the
        pet recovers on the next request.
        """
        if self._queued_tts is None:
            return
        text, emotion = self._queued_tts
        self._queued_tts = None
        logger.info("Sending queued TTS line")
        self._send_tts(text, emotion)

    def _on_audio_finished(self):
        """Hide the chat bubble shortly after audio playback completes.

        This overrides the default auto-hide timer so the bubble stays
        visible until the TTS audio has fully played, plus a natural
        reading delay (~1.5s) for human reading comfort.
        """
        self._window.chat_bubble.dismiss_after_ms(
            self._window.chat_bubble.POST_AUDIO_HIDE_DELAY_MS
        )

    def _drain_audio_chunks(self) -> None:
        """Enqueue every pending audio chunk from the GSV PUB socket.

        Drains until EAGAIN (vs one chunk per tick) so a burst of chunks is
        never left behind once AudioEnd stops the polling — otherwise the
        tail of the utterance gets truncated.

        Chunks whose id doesn't match the current TTSRequest are stale
        leftovers from an earlier stream (e.g. a chunk published just before
        AudioEnd but drained only after audio_player.reset()); replaying
        them would spawn a new QAudioSink and re-open the chat bubble.
        """
        try:
            while True:
                header, data_frames = recv_multipart(
                    self._gsv_audio_socket, flags=zmq.NOBLOCK
                )
                if header.type == MessageType.AUDIO_CHUNK:
                    chunk_header: AudioChunkHeader = header  # type: ignore
                    if chunk_header.id != self._tts_audio_id:
                        logger.debug(
                            f"Dropping stale audio chunk: id={chunk_header.id} "
                            f"(current stream={self._tts_audio_id})"
                        )
                        continue
                    audio_bytes = data_frames[0] if data_frames else b""
                    logger.info(
                        f"Audio chunk: id={chunk_header.id}, seq={chunk_header.seq}, "
                        f"{len(audio_bytes)} bytes, duration={chunk_header.duration_ms}ms"
                    )
                    # Play the received audio chunk
                    try:
                        self._audio_player.enqueue(audio_bytes)
                    except Exception as e:
                        logger.error(f"Failed to play audio chunk: {e}")
                else:
                    logger.debug(f"GSV audio stream: unexpected header {header.type}")
        except zmq.Again:
            pass  # queue drained
        except Exception as e:
            logger.debug(f"GSV audio stream poll error: {e}")
