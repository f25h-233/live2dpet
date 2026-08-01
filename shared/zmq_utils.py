"""ZeroMQ utility functions for inter-process communication.

Provides helpers for socket creation, JSON message serialization,
multipart messaging (for audio streaming), and health checking.

All four processes use these utilities for consistent ZeroMQ behavior.
"""

import json
import logging
import threading
import time
from typing import Optional, TypeVar

import zmq

from shared.protocol import BaseModel, ControlMessage, MessageType, parse_message

logger = logging.getLogger(__name__)

# Default ZeroMQ context (shared per process, lazy-initialized)
_context: Optional[zmq.Context] = None
_context_lock = threading.Lock()


def get_context() -> zmq.Context:
    """Get or create the process-global ZeroMQ context.

    ZeroMQ recommends one context per process. This ensures we reuse it.
    """
    global _context
    with _context_lock:
        if _context is None:
            _context = zmq.Context()
        return _context


def create_socket(
    socket_type: int,
    endpoint: str,
    bind: bool = False,
    send_timeout_ms: int = 5000,
    recv_timeout_ms: int = 5000,
    linger_ms: int = 1000,
) -> zmq.Socket:
    """Create a ZeroMQ socket with sensible defaults.

    Args:
        socket_type: zmq.REQ, zmq.REP, zmq.PUB, zmq.SUB, zmq.DEALER, etc.
        endpoint: Address string, e.g. "tcp://127.0.0.1:15555"
        bind: If True, bind to endpoint (server). If False, connect (client).
        send_timeout_ms: Max wait for send operations.
        recv_timeout_ms: Max wait for receive operations.
        linger_ms: How long to wait before dropping messages on close.

    Returns:
        Configured ZeroMQ socket ready for use.
    """
    ctx = get_context()
    socket = ctx.socket(socket_type)

    # Set socket options
    socket.setsockopt(zmq.SNDTIMEO, send_timeout_ms)
    socket.setsockopt(zmq.RCVTIMEO, recv_timeout_ms)
    socket.setsockopt(zmq.LINGER, linger_ms)

    # For SUB sockets, subscribe to all messages by default
    if socket_type == zmq.SUB:
        socket.setsockopt(zmq.SUBSCRIBE, b"")

    if bind:
        socket.bind(endpoint)
        logger.info(f"ZMQ socket bound to {endpoint} (type={socket_type})")
    else:
        socket.connect(endpoint)
        logger.info(f"ZMQ socket connected to {endpoint} (type={socket_type})")

    return socket


# ──────────────────────────────────────────────
# JSON message helpers
# ──────────────────────────────────────────────

T = TypeVar("T", bound=BaseModel)


def send_json(socket: zmq.Socket, data: BaseModel | dict, flags: int = 0) -> None:
    """Serialize a Pydantic model or dict to JSON and send via ZeroMQ.

    Args:
        socket: ZeroMQ socket to send on.
        data: Pydantic model instance or plain dict.
        flags: ZeroMQ send flags (e.g. zmq.NOBLOCK).
    """
    if isinstance(data, BaseModel):
        payload = data.model_dump_json().encode("utf-8")
    elif isinstance(data, dict):
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    else:
        raise TypeError(f"Expected BaseModel or dict, got {type(data)}")

    socket.send(payload, flags=flags)


def recv_json(socket: zmq.Socket, flags: int = 0) -> BaseModel:
    """Receive a JSON message and parse into the correct Pydantic model.

    Args:
        socket: ZeroMQ socket to receive from.
        flags: ZeroMQ recv flags (e.g. zmq.NOBLOCK for non-blocking poll).

    Returns:
        Typed Pydantic model instance (ChatRequest, ChatDone, HWStats, etc.).

    Raises:
        zmq.Again: If no message received within timeout or with NOBLOCK.
        ValueError: If message has unknown type or invalid fields.
    """
    raw = socket.recv(flags=flags)
    data = json.loads(raw.decode("utf-8"))
    return parse_message(data)


# ──────────────────────────────────────────────
# Multipart message helpers (for audio streaming)
# ──────────────────────────────────────────────

def send_multipart(
    socket: zmq.Socket,
    header: BaseModel | dict,
    *data_frames: bytes,
    flags: int = 0,
) -> None:
    """Send a multipart message: JSON header frame + binary data frames.

    Used for audio streaming: frame 0 = AudioChunkHeader JSON, frame 1+ = PCM bytes.

    Args:
        socket: ZeroMQ socket.
        header: Pydantic model or dict for the JSON header frame.
        *data_frames: One or more binary data frames.
        flags: ZeroMQ send flags.
    """
    if isinstance(header, BaseModel):
        header_bytes = header.model_dump_json().encode("utf-8")
    elif isinstance(header, dict):
        header_bytes = json.dumps(header, ensure_ascii=False).encode("utf-8")
    else:
        raise TypeError(f"Expected BaseModel or dict, got {type(header)}")

    frames = [header_bytes, *data_frames]
    socket.send_multipart(frames, flags=flags)


def recv_multipart(socket: zmq.Socket, flags: int = 0) -> tuple[BaseModel, list[bytes]]:
    """Receive a multipart message and parse header + return data frames.

    Args:
        socket: ZeroMQ socket.
        flags: ZeroMQ recv flags (e.g. zmq.NOBLOCK for non-blocking poll).

    Returns:
        Tuple of (parsed_header_model, list_of_binary_data_frames).
    """
    frames = socket.recv_multipart(flags=flags)
    header_bytes = frames[0]
    data_frames = frames[1:]

    header_data = json.loads(header_bytes.decode("utf-8"))
    header_model = parse_message(header_data)

    return header_model, data_frames


# ──────────────────────────────────────────────
# Health checker
# ──────────────────────────────────────────────

def health_server_loop(
    health_socket: zmq.Socket,
    sender: str,
    running: list[bool],
    logger: logging.Logger,
) -> None:
    """Daemon thread: respond to PING and SHUTDOWN on a dedicated REP socket.

    Shared by all three backends (llm / gsv / monitor) — the single
    implementation instead of three hand-copied loops. The socket is ALWAYS
    responsive because this thread never blocks on long-running work, unlike
    the main REP socket which can be tied up for many seconds during LLM
    inference or TTS synthesis.
    """
    while running[0]:
        try:
            msg = recv_json(health_socket)
            if msg.type == MessageType.PING:
                reply = ControlMessage(
                    type=MessageType.PONG,
                    sender=sender,
                    timestamp=time.time(),
                )
                send_json(health_socket, reply)
            elif msg.type == MessageType.SHUTDOWN:
                logger.info("Shutdown requested via health socket")
                send_json(
                    health_socket,
                    ControlMessage(
                        type=MessageType.PONG,
                        sender=sender,
                        payload={"status": "shutting_down"},
                    ),
                )
                running[0] = False
            else:
                logger.debug(f"Health socket: unhandled msg type {msg.type}")
                send_json(
                    health_socket,
                    ControlMessage(
                        type=MessageType.PONG,
                        sender=sender,
                        payload={"status": "unknown_type"},
                    ),
                )
        except zmq.Again:
            continue  # no request within timeout, loop again
        except zmq.ZMQError as e:
            if running[0]:
                logger.error(f"Health socket ZMQ error: {e}")
            break
    logger.debug("Health loop exiting")


class HealthChecker:
    """Frontend-side backend health monitor via periodic ping/pong.

    The frontend pings each backend's dedicated health REP port; backends
    answer with the shared health_server_loop() helper. If a backend misses
    too many heartbeats, it's considered dead (on_dead fires; on_alive on
    recovery).

    Usage:
        hc = HealthChecker("frontend", interval_s=2.0, timeout_s=10.0)
        hc.on_dead = lambda name: print(f"{name} died!")
        hc.add_target("llm", "tcp://127.0.0.1:15561")
        hc.start()
    """

    def __init__(
        self,
        process_name: str,
        interval_s: float = 2.0,
        timeout_s: float = 10.0,
    ):
        self.process_name = process_name
        self.interval_s = interval_s
        self.timeout_s = timeout_s
        self._running = False
        self._thread: Optional[threading.Thread] = None

        # Track backend health
        self._targets: dict[str, dict] = {}  # name → {socket, last_pong, endpoint}
        self.on_dead: Optional[callable] = None  # callback(name) when backend dies
        self.on_alive: Optional[callable] = None  # callback(name) when backend recovers

        self.logger = logging.getLogger(f"health.{process_name}")

    def start(self) -> None:
        """Start the health check background thread."""
        self._running = True
        self._thread = threading.Thread(
            target=self._client_loop, daemon=True, name=f"health-{self.process_name}"
        )
        self._thread.start()
        self.logger.info("Health checker started")

    def stop(self) -> None:
        """Stop the health checker."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=5.0)
        for t in self._targets.values():
            if t.get("socket"):
                t["socket"].close()
        self.logger.info("Health checker stopped")

    def add_target(self, name: str, endpoint: str) -> None:
        """Add a backend to monitor."""
        socket = create_socket(zmq.REQ, endpoint, bind=False)
        self._targets[name] = {
            "socket": socket,
            "endpoint": endpoint,
            "last_pong": time.time(),
            "alive": False,  # starts unknown, first pong marks alive
        }
        self.logger.info(f"Health target added: {name} @ {endpoint}")

    def _client_loop(self) -> None:
        """Client: periodically ping all targets, detect timeouts."""
        while self._running:
            for name, target in list(self._targets.items()):
                try:
                    socket = target["socket"]
                    ping = ControlMessage(
                        type=MessageType.PING,
                        sender=self.process_name,
                        timestamp=time.time(),
                    )
                    send_json(socket, ping)

                    # Wait for pong
                    reply = recv_json(socket)
                    if reply.type == MessageType.PONG:
                        was_alive = target["alive"]
                        target["last_pong"] = time.time()
                        target["alive"] = True
                        if not was_alive and self.on_alive:
                            self.on_alive(name)

                except zmq.ZMQError as e:
                    # ZMQ REQ socket enters EFSM error state if recv times
                    # out and a second send is attempted. Close the broken
                    # socket and create a fresh one so health checks can
                    # recover after the backend becomes responsive again.
                    self.logger.debug(
                        f"Health target '{name}' ZMQ error ({e}), "
                        f"recreating socket..."
                    )
                    try:
                        target["socket"].close()
                    except Exception:
                        pass
                    target["socket"] = create_socket(
                        zmq.REQ, target["endpoint"], bind=False
                    )
                    # Fall through to timeout check below
                    elapsed = time.time() - target["last_pong"]
                    if elapsed > self.timeout_s and target["alive"]:
                        target["alive"] = False
                        self.logger.warning(
                            f"Health target '{name}' timed out after {elapsed:.1f}s"
                        )
                        if self.on_dead:
                            self.on_dead(name)

                except (zmq.Again, ConnectionError) as e:
                    # Check if timed out
                    elapsed = time.time() - target["last_pong"]
                    if elapsed > self.timeout_s and target["alive"]:
                        target["alive"] = False
                        self.logger.warning(
                            f"Health target '{name}' timed out after {elapsed:.1f}s"
                        )
                        if self.on_dead:
                            self.on_dead(name)

            time.sleep(self.interval_s)

    def is_alive(self, name: str) -> bool:
        """Check if a specific backend is alive."""
        target = self._targets.get(name)
        return target["alive"] if target else False

    def get_alive_backends(self) -> list[str]:
        """Return list of currently alive backend names."""
        return [name for name, t in self._targets.items() if t["alive"]]
