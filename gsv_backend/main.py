"""GSV Backend process entry point.

Runs a ZeroMQ REP server that receives TTS requests with emotion tags
and returns streaming audio data via multipart messages over a PUB socket.

Architecture:
    REP socket (main thread) — receives TTSRequest, returns AudioEnd (or ERROR)
    PUB socket (main thread) — streams AudioChunkHeader + WAV bytes during synthesis
    Health REP socket (daemon thread) — responds to PING/PONG, always responsive
"""

import signal
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import zmq

from gsv_backend.engine import create_engine
from shared.config import load_config
from shared.logging_config import setup_logging
from shared.protocol import (
    AudioChunkHeader,
    AudioEnd,
    ControlMessage,
    MessageType,
    TTSRequest,
)
from shared.zmq_utils import (
    create_socket,
    get_context,
    health_server_loop,
    recv_json,
    send_json,
    send_multipart,
)


def main() -> None:
    """GSV Backend entry point."""
    # ── Load config & setup logging ──
    config = load_config()
    log = setup_logging(
        "gsv",
        log_dir=config.logging.log_dir,
        level=config.logging.level,
        fmt=config.logging.format,
        date_format=config.logging.date_format,
        max_file_size_mb=config.logging.max_file_size_mb,
        backup_count=config.logging.backup_count,
    )
    log.info("GSV Backend process starting...")
    log.info(f"Engine: {config.gsv.engine}")
    log.info(f"Sample rate: {config.gsv.sample_rate}, Streaming: {config.gsv.streaming}")
    log.info(f"Streaming mode: {config.gsv.streaming_mode}")
    log.info(f"Emotion styles configured: {list(config.gsv.emotion_styles.keys())}")

    # ── Initialize TTS engine ──
    try:
        engine = create_engine(config.gsv)
        log.info(f"TTS engine initialized: {type(engine).__name__}")
    except Exception as e:
        log.error(f"Failed to initialize TTS engine: {e}")
        sys.exit(1)

    # ── Shared running flag (list so both threads can mutate) ──
    running: list[bool] = [True]

    def shutdown(signum=None, frame=None):
        log.info(f"Received signal {signum}, shutting down...")
        running[0] = False

    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    # ── ZeroMQ setup ──
    ctx = get_context()

    # REP socket — receives TTSRequest, returns AudioEnd / ERROR
    rep_socket = create_socket(
        zmq.REP,
        f"tcp://127.0.0.1:{config.zeromq.gsv_port}",
        bind=True,
    )

    # PUB socket — streams AudioChunkHeader + WAV bytes during synthesis
    pub_socket = create_socket(
        zmq.PUB,
        f"tcp://127.0.0.1:{config.zeromq.gsv_pub_port}",
        bind=True,
    )

    # Health REP socket — dedicated to PING/PONG so health checks
    # remain responsive even when the main REP is blocked synthesizing.
    health_socket = create_socket(
        zmq.REP,
        f"tcp://127.0.0.1:{config.zeromq.gsv_health_port}",
        bind=True,
    )

    log.info(f"GSV Backend bound to tcp://127.0.0.1:{config.zeromq.gsv_port} (REP)")
    log.info(f"GSV Audio PUB bound to tcp://127.0.0.1:{config.zeromq.gsv_pub_port}")
    log.info(f"GSV Health REP bound to tcp://127.0.0.1:{config.zeromq.gsv_health_port}")
    log.info("GSV Backend ready. Waiting for TTS requests...")

    # ── Start health check thread ──
    health_thread = threading.Thread(
        target=health_server_loop,
        args=(health_socket, "gsv", running, log),
        daemon=True,
        name="gsv-health",
    )
    health_thread.start()

    # ── Main request loop ──
    try:
        while running[0]:
            try:
                msg = recv_json(rep_socket)
                log.debug(f"Received: {msg.type}")

                if msg.type == MessageType.PING:
                    # PING on the main socket — also respond (health checks
                    # primarily use the dedicated health port, but this is
                    # here for backward compat and redundancy).
                    reply = ControlMessage(
                        type=MessageType.PONG,
                        sender="gsv",
                        timestamp=time.time(),
                    )
                    send_json(rep_socket, reply)

                elif msg.type == MessageType.SHUTDOWN:
                    log.info("Shutdown requested by frontend")
                    reply = ControlMessage(
                        type=MessageType.PONG,
                        sender="gsv",
                        payload={"status": "shutting_down"},
                    )
                    send_json(rep_socket, reply)
                    running[0] = False

                elif msg.type == MessageType.TTS_REQUEST:
                    tts_req: TTSRequest = msg  # type: ignore
                    log.info(
                        f"TTS request: id={tts_req.id}, emotion={tts_req.emotion}, "
                        f"text='{tts_req.text[:80]}{'...' if len(tts_req.text) > 80 else ''}'"
                    )

                    try:
                        total_chunks = 0
                        total_duration_ms = 0

                        for seq, wav_bytes, duration_ms in engine.synthesize(
                            text=tts_req.text,
                            emotion=tts_req.emotion,
                            speed=tts_req.speed,
                            ref_audio=tts_req.ref_audio,
                        ):
                            # Publish audio chunk via PUB socket
                            header = AudioChunkHeader(
                                id=tts_req.id,
                                seq=seq,
                                format="wav",
                                sample_rate=config.gsv.sample_rate,
                                channels=1,
                                duration_ms=duration_ms,
                            )
                            send_multipart(pub_socket, header, wav_bytes)
                            log.debug(
                                f"Audio chunk seq={seq}: {len(wav_bytes)} bytes, "
                                f"duration={duration_ms}ms"
                            )

                            # ── Debug: export audio chunk to disk (configurable) ──
                            if config.gsv.debug_audio_export:
                                _ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
                                # Anchor to project root so output is consistent
                                # regardless of the process working directory.
                                _dump_dir = Path(__file__).resolve().parent.parent / "debug_audio"
                                _dump_path = _dump_dir / f"{_ts}_chunk{seq:03d}.wav"
                                _dump_path.parent.mkdir(parents=True, exist_ok=True)
                                _dump_path.write_bytes(wav_bytes)
                                log.debug(f"Exported debug audio: {_dump_path}")
                            total_chunks += 1
                            total_duration_ms += duration_ms

                        # Send completion via REP socket
                        reply = AudioEnd(
                            id=tts_req.id,
                            total_chunks=total_chunks,
                            total_duration_ms=total_duration_ms,
                            format="wav",
                            sample_rate=config.gsv.sample_rate,
                        )
                        send_json(rep_socket, reply)
                        log.info(
                            f"Audio complete: {total_chunks} chunks, "
                            f"{total_duration_ms}ms total"
                        )

                    except RuntimeError as e:
                        log.error(f"TTS synthesis failed: {e}")
                        reply = ControlMessage(
                            type=MessageType.ERROR,
                            sender="gsv",
                            payload={"status": "tts_failed", "error": str(e)},
                        )
                        send_json(rep_socket, reply)

                    except Exception as e:
                        log.error(f"Unexpected TTS error: {e}", exc_info=True)
                        reply = ControlMessage(
                            type=MessageType.ERROR,
                            sender="gsv",
                            payload={"status": "internal_error", "error": str(e)},
                        )
                        send_json(rep_socket, reply)

                else:
                    log.warning(f"Unhandled message type: {msg.type}")
                    reply = ControlMessage(
                        type=MessageType.PONG,
                        sender="gsv",
                        payload={"status": "unknown_type"},
                    )
                    send_json(rep_socket, reply)

            except zmq.Again:
                continue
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
                            sender="gsv",
                            payload={"status": "malformed", "error": str(e)},
                        ),
                    )
                except Exception as e2:
                    log.error(f"Failed to reply ERROR: {e2}")
                continue

    except KeyboardInterrupt:
        log.info("Keyboard interrupt received")
    finally:
        log.info("Shutting down GSV backend...")
        running[0] = False

        # Wait for health thread to finish
        if health_thread.is_alive():
            health_thread.join(timeout=3.0)

        try:
            engine.close()
        except Exception:
            pass
        rep_socket.close()
        pub_socket.close()
        health_socket.close()
        ctx.term()
        log.info("GSV Backend stopped.")


if __name__ == "__main__":
    main()
