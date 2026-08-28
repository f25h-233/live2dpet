"""Incremental audio player for WAV chunks from GSV backend.

Each WAV chunk is played immediately as it arrives — no more waiting for
the entire TTS synthesis to finish before hearing anything.

Uses QAudioSink (low-level push mode) instead of QMediaPlayer so we can
feed PCM data in real-time as chunks stream in.
"""

from __future__ import annotations

import io
import logging
import wave
from typing import Optional

from PySide6.QtCore import QIODevice, QObject, Signal
from PySide6.QtMultimedia import QAudio, QAudioFormat, QAudioSink, QMediaDevices

logger = logging.getLogger(__name__)


class AudioPlayer(QObject):
    """Plays WAV audio chunks incrementally as they arrive.

    Usage::

        player = AudioPlayer()

        # As chunks arrive from GSV backend (PUB socket):
        for wav_bytes in audio_chunks:
            player.enqueue(wav_bytes)   # plays immediately

        # When all chunks are done — marks stream complete,
        # playback auto-stops when the sink finishes the buffer:
        player.play()

        # To stop early:
        player.stop()
    """

    finished = Signal()

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)

        # Audio format — inferred from the first WAV chunk
        self._sample_rate: int = 24000
        self._channels: int = 1
        self._sample_width: int = 2
        self._fmt_initialized: bool = False

        # QAudioSink state
        self._sink: Optional[QAudioSink] = None
        self._device: Optional[QIODevice] = None
        self._playing: bool = False

        # Stream lifecycle
        self._stream_ended: bool = False
        self._finished_emitted: bool = False
        # True once the sink has been released (_cleanup). enqueue() drops
        # chunks only after release — chunks that arrive while the stream
        # is merely "ended" (play() called) are in-flight tail data and
        # must still be played.
        self._released: bool = False

        # Total accumulated PCM frames (for duration tracking)
        self._total_pcm_frames: int = 0

    # ──────────────────────────────────────────────
    # Public API
    # ──────────────────────────────────────────────

    def enqueue(self, wav_bytes: bytes) -> None:
        """Parse a WAV chunk and feed its PCM data to the audio output.

        The first chunk determines audio format (sample rate, channels,
        sample width). Playback starts as soon as the first chunk arrives.
        Subsequent chunks are appended to the playing stream.

        Args:
            wav_bytes: A complete WAV file as bytes (RIFF header + PCM data).
        """
        # Stream-over guard: once play() marked the stream complete AND the
        # sink has been released, this is a late chunk. Replaying it would
        # spawn a fresh QAudioSink for a stale tail and _start_playback would
        # reset the finished-emitted flag → a second finished signal that
        # dismisses the chat bubble early. Note: "stream ended but sink not
        # yet released" is NOT late — those chunks are in flight (PUB/REP
        # cross-socket delivery) and must still play.
        if self._stream_ended and self._released:
            logger.debug("Dropping late audio chunk after stream ended")
            return

        # ── Parse WAV → extract PCM ──
        try:
            with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
                sr = wf.getframerate()
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                n_frames = wf.getnframes()
                pcm = wf.readframes(n_frames)
        except Exception as e:
            logger.error(f"Failed to parse WAV chunk: {e}")
            return

        if not pcm:
            logger.debug("Empty PCM data, skipping")
            return

        # ── Initialise format on first chunk ──
        if not self._fmt_initialized:
            self._sample_rate = sr
            self._channels = ch
            self._sample_width = sw
            self._fmt_initialized = True
            logger.info(
                f"Audio format: {sr}Hz, {ch}ch, {sw * 8}bit"
            )

        # Track total for duration reporting
        self._total_pcm_frames += n_frames
        duration_s = n_frames / sr if sr > 0 else 0
        logger.debug(
            f"Chunk enqueued: {len(pcm)} bytes PCM, "
            f"{n_frames} frames, {duration_s:.2f}s"
        )

        # ── Start playback on first chunk ──
        if not self._playing:
            self._start_playback()

        # ── Feed PCM data to the audio device ──
        self._write_pcm(pcm)

    @property
    def total_duration_s(self) -> float:
        """Total duration of all accumulated PCM data in seconds."""
        if self._sample_rate <= 0:
            return 0.0
        return self._total_pcm_frames / self._sample_rate

    @property
    def is_playing(self) -> bool:
        """Whether audio is currently playing (or buffered and pending).

        Used by the frontend's busy gates — the pet shouldn't fall asleep
        while its TTS line is still being spoken.
        """
        return self._playing

    def play(self) -> None:
        """Mark the audio stream as complete.

        Called when AudioEnd is received from the GSV backend.
        Playback continues asynchronously; the sink auto-cleans
        once all buffered data has finished playing.

        The sink is deliberately kept open: AudioEnd and the audio chunks
        travel on DIFFERENT sockets, so chunks can still be in flight when
        it arrives. Cleaning up here (the old behavior when the sink was
        idle) would make enqueue() drop that tail — 语尾截断.
        """
        self._stream_ended = True
        logger.info(
            f"Audio stream complete, waiting for playback to finish "
            f"(total: {self.total_duration_s:.2f}s)"
        )

        # Never started → nothing to clean up; a late first chunk must
        # still be able to start playback.
        if not self._playing:
            return

        # Sink drained before AudioEnd arrived → restart it so it cycles
        # through a fresh drain; the final IdleState fires finished and
        # cleanup. In-flight tail chunks can still be written meanwhile.
        if self._sink is not None and self._sink.state() == QAudio.State.IdleState:
            logger.debug(
                "Audio sink idle at stream end — restarting to accept "
                "in-flight tail chunks"
            )
            self._sink.start()

    def stop(self) -> None:
        """Stop playback immediately and release all audio resources."""
        self._stream_ended = True
        self._finished_emitted = False
        self._cleanup()
        logger.info("Audio player stopped")

    def reset(self) -> None:
        """Reset for the next TTS session (stops current playback)."""
        self.stop()
        self._stream_ended = False

    # ──────────────────────────────────────────────
    # Internal helpers
    # ──────────────────────────────────────────────

    def _start_playback(self) -> None:
        """Initialise QAudioSink and begin playback.

        Creates a QAudioSink configured for the audio format deduced
        from the first WAV chunk, then starts it to obtain a writeable
        QIODevice.
        """
        # Reset the finished-emitted guard: a new playback session is starting,
        # so we want the finished signal to fire when this session completes.
        self._finished_emitted = False
        self._released = False  # a fresh sink session accepts new chunks

        fmt = QAudioFormat()
        fmt.setSampleRate(self._sample_rate)
        fmt.setChannelCount(self._channels)

        # Map WAV sample width → Qt sample format
        if self._sample_width == 2:
            fmt.setSampleFormat(QAudioFormat.Int16)
        elif self._sample_width == 4:
            fmt.setSampleFormat(QAudioFormat.Int32)
        elif self._sample_width == 1:
            fmt.setSampleFormat(QAudioFormat.UInt8)
        else:
            logger.warning(
                f"Unsupported sample width {self._sample_width}, "
                f"falling back to Int16"
            )
            fmt.setSampleFormat(QAudioFormat.Int16)

        audio_device = QMediaDevices.defaultAudioOutput()
        self._sink = QAudioSink(audio_device, fmt)
        # Set a generous buffer to hold an entire TTS utterance,
        # preventing data drops on large single chunks (default 16KB ≈ 250ms).
        self._sink.setBufferSize(1_048_576)  # 1 MB ≈ 16s at 32000Hz/16bit/mono
        self._device = self._sink.start()
        self._playing = True

        # Watch for state changes so we can auto-cleanup when
        # the buffer drains after the stream ends.
        self._sink.stateChanged.connect(self._on_state_changed)

        logger.info(
            f"Playback started: {self._sample_rate}Hz, "
            f"{self._channels}ch, {self._sample_width * 8}bit"
        )

    def _on_state_changed(self, state: QAudio.State) -> None:
        """Handle audio sink state transitions.

        When the sink reaches IdleState and the stream has been marked
        as complete (AudioEnd received), release audio resources and
        emit the finished signal.
        """
        if state == QAudio.State.IdleState:
            if self._stream_ended:
                logger.info(
                    f"Playback completed: {self.total_duration_s:.2f}s total"
                )
                self._emit_finished()
                self._cleanup()
            else:
                logger.debug(
                    "Audio sink idle — waiting for more data chunks"
                )
        elif state == QAudio.State.StoppedState:
            logger.debug("Audio sink stopped")

    def _write_pcm(self, pcm: bytes) -> None:
        """Write PCM data to the active audio output device.

        Handles partial writes by looping until all data is consumed
        or the device buffer is full.
        """
        if self._device is None:
            return

        offset = 0
        while offset < len(pcm):
            written = self._device.write(pcm[offset:])
            if written < 0:
                # Device write error (Qt: -1, e.g. audio device unplugged).
                # Without this guard offset would decrease and the loop
                # would spin forever, freezing the GUI thread.
                logger.error(
                    f"Audio device write error, dropping "
                    f"{len(pcm) - offset} bytes"
                )
                break
            if written == 0:
                # Device ring buffer is full — this is extremely rare at
                # real-time playback pace. Drop the remainder to avoid
                # blocking the event loop.
                logger.warning(
                    f"Audio device buffer full, "
                    f"dropping {len(pcm) - offset} bytes"
                )
                break
            offset += written
        logger.debug(f"Wrote {offset} PCM bytes to audio device")

    def _emit_finished(self) -> None:
        """Emit the finished signal, but only once per stream."""
        if not self._finished_emitted:
            self._finished_emitted = True
            self.finished.emit()
            logger.debug("Audio playback finished signal emitted")

    def _cleanup(self) -> None:
        """Release audio sink and device."""
        # Only emit finished if there was actual playback in this session,
        # not during spurious stop()/reset() calls before playback started.
        if self._stream_ended and self._playing:
            self._emit_finished()

        if self._sink is not None:
            try:
                self._sink.stateChanged.disconnect(self._on_state_changed)
            except (TypeError, RuntimeError):
                pass
            try:
                self._sink.stop()
            except Exception:
                pass
            self._sink = None
            self._device = None

        self._playing = False
        self._released = True  # the sink is gone — any further chunk is stale
        self._fmt_initialized = False
        self._total_pcm_frames = 0
