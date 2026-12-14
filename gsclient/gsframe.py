"""Ground station framing"""

from __future__ import annotations

import socket
import struct
import time
import zlib
from dataclasses import dataclass

from .errors import ConnectionLost, CorruptFrame, ProtocolError
from .utils import require_uint

MAGIC = b"GS"
VERSION = 1
HEADER = struct.Struct(">2sBIQH")
HEADER_SIZE = HEADER.size  # 17
CRC_SIZE = 4
MAX_PAYLOAD = 256
FRAME_OVERHEAD = HEADER_SIZE + CRC_SIZE


@dataclass(frozen=True)
class Frame:
    sequence: int
    timestamp_ms: int
    payload: bytes


def encode_frame(sequence: int, timestamp_ms: int, payload: bytes) -> bytes:
    """Build one ground station frame, including its CRC32."""
    require_uint(sequence, 32, "sequence")
    require_uint(timestamp_ms, 64, "timestamp")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(f"payload is {len(payload)} bytes, maximum is {MAX_PAYLOAD}")

    header = HEADER.pack(MAGIC, VERSION, sequence, timestamp_ms, len(payload))
    body = header + payload
    crc = zlib.crc32(body) & 0xFFFFFFFF
    return body + struct.pack(">I", crc)


def decode_frame(raw: bytes) -> Frame:
    """Validate and decode one complete ground station frame."""
    if len(raw) < FRAME_OVERHEAD:
        raise ProtocolError(
            f"ground station frame is {len(raw)} bytes, minimum is {FRAME_OVERHEAD}"
        )

    magic, version, sequence, timestamp_ms, payload_length = HEADER.unpack_from(raw)
    if magic != MAGIC:
        raise ProtocolError(f"bad ground station magic: {magic!r}")
    if version != VERSION:
        raise ProtocolError(f"unsupported ground station version: {version}")
    if payload_length > MAX_PAYLOAD:
        raise ProtocolError(
            f"ground station payload length {payload_length} exceeds {MAX_PAYLOAD}"
        )

    expected_length = FRAME_OVERHEAD + payload_length
    if len(raw) != expected_length:
        raise ProtocolError(
            f"ground station frame length is {len(raw)}, expected {expected_length}"
        )

    received_crc = struct.unpack(">I", raw[-CRC_SIZE:])[0]
    computed_crc = zlib.crc32(raw[:-CRC_SIZE]) & 0xFFFFFFFF
    if received_crc != computed_crc:
        raise CorruptFrame(
            f"ground station CRC32 mismatch: got 0x{received_crc:08X}, "
            f"expected 0x{computed_crc:08X}"
        )

    return Frame(
        sequence=sequence, timestamp_ms=timestamp_ms, payload=raw[HEADER_SIZE:-CRC_SIZE])


class FrameReader:
    """Incremental reader for one ground station TCP stream.

    A TCP read can stop in the middle of a frame. The buffer is kept between
    calls so a timeout does not lose those bytes and desynchronise the next
    command. A complete frame with a bad CRC is consumed and reported as
    ``CorruptFrame``, which lets the caller skip it and keep the stream aligned.
    """

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock
        self._buffer = bytearray()

    def read(self, deadline: float) -> Frame:
        while True:
            frame = self._take_available()
            if frame is not None:
                return frame

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError

            self._sock.settimeout(remaining)
            try:
                chunk = self._sock.recv(4096)
            except (socket.timeout, TimeoutError) as exc:
                raise TimeoutError from exc
            except OSError as exc:
                raise ConnectionLost(f"ground station read failed: {exc}") from exc

            if not chunk:
                raise ConnectionLost("ground station closed the connection")
            self._buffer.extend(chunk)

    def _take_available(self) -> Frame | None:
        if len(self._buffer) < HEADER_SIZE:
            return None

        magic, version, _, _, payload_length = HEADER.unpack_from(self._buffer)
        if magic != MAGIC:
            raise ProtocolError(f"bad ground station magic: {magic!r}")
        if version != VERSION:
            raise ProtocolError(f"unsupported ground station version: {version}")
        if payload_length > MAX_PAYLOAD:
            raise ProtocolError(
                f"ground station payload length {payload_length} exceeds {MAX_PAYLOAD}"
            )

        total_length = FRAME_OVERHEAD + payload_length
        if len(self._buffer) < total_length:
            return None

        raw = bytes(self._buffer[:total_length])
        del self._buffer[:total_length]
        return decode_frame(raw)
