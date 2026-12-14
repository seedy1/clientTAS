"""Satellite packet encoding and decoding (the inner protocol)."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from . import metrics
from .errors import CorruptFrame
from .utils import require_uint

SYNC_BYTE = 0x7E
MAX_PAYLOAD = 255
FRAME_OVERHEAD = 4  # sync + type + length + checksum

PING = 0x01
GET_METRIC = 0x02
PONG = 0x81
METRIC_RESPONSE = 0x82
ERROR = 0xFF

RESPONSE_TYPES = frozenset((PONG, METRIC_RESPONSE, ERROR))

ERROR_CODE_NAMES = {
    1: "unknown metric",
    2: "bad packet",
}


def error_code_name(code: int) -> str:
    return ERROR_CODE_NAMES.get(code, f"error code {code}")


@dataclass(frozen=True)
class Packet:
    type: int
    payload: bytes


@dataclass(frozen=True)
class Pong:
    correlation_id: int


@dataclass(frozen=True)
class MetricResponse:
    correlation_id: int
    metric_id: int
    value: float | int
    raw_value: bytes


@dataclass(frozen=True)
class ErrorResponse:
    correlation_id: int
    code: int


Response = Pong | MetricResponse | ErrorResponse


def encode_packet(packet_type: int, payload: bytes) -> bytes:
    """Build one satellite radio frame."""
    require_uint(packet_type, 8, "packet type")
    if len(payload) > MAX_PAYLOAD:
        raise ValueError(
            f"satellite payload is {len(payload)} bytes, maximum is {MAX_PAYLOAD}"
        )

    body = bytes((packet_type, len(payload))) + payload
    checksum = sum(body) & 0xFF
    return bytes((SYNC_BYTE,)) + body + bytes((checksum,))


def ping_packet(correlation_id: int) -> bytes:
    require_uint(correlation_id, 32, "correlation ID")
    return encode_packet(PING, struct.pack("<I", correlation_id))


def get_metric_packet(correlation_id: int, metric_id: int) -> bytes:
    require_uint(correlation_id, 32, "correlation ID")
    require_uint(metric_id, 8, "metric ID")
    return encode_packet(GET_METRIC, struct.pack("<IB", correlation_id, metric_id))


def decode_packet(raw: bytes) -> Packet:
    """Decode exactly one complete satellite frame."""
    if len(raw) < FRAME_OVERHEAD:
        raise CorruptFrame(
            f"satellite frame is {len(raw)} bytes, minimum is {FRAME_OVERHEAD}"
        )
    if raw[0] != SYNC_BYTE:
        raise CorruptFrame(f"bad satellite sync byte: 0x{raw[0]:02X}")

    packet_type = raw[1]
    payload_length = raw[2]
    expected_length = FRAME_OVERHEAD + payload_length
    if len(raw) != expected_length:
        raise CorruptFrame(
            f"satellite frame length is {len(raw)}, expected {expected_length}"
        )

    expected_checksum = raw[-1]
    actual_checksum = sum(raw[1 : 3 + payload_length]) & 0xFF
    if expected_checksum != actual_checksum:
        raise CorruptFrame(
            f"satellite checksum mismatch: got 0x{expected_checksum:02X}, "
            f"expected 0x{actual_checksum:02X}"
        )

    return Packet(type=packet_type, payload=raw[3 : 3 + payload_length])


def packet_correlation_id(packet: Packet) -> int | None:
    """Return the leading 32-bit field of the payload, if there is one.

    This is only meaningful for PONG, METRIC_RESPONSE and ERROR packets.
    Unsolicited traffic is filtered by packet type before this is used.
    """
    if len(packet.payload) < 4:
        return None
    return struct.unpack_from("<I", packet.payload)[0]


def decode_response(packet: Packet) -> Response:
    """Decode a PONG, METRIC_RESPONSE or ERROR packet."""
    if packet.type == PONG:
        if len(packet.payload) != 4:
            raise CorruptFrame(
                f"PONG payload has length {len(packet.payload)}, expected 4"
            )
        return Pong(struct.unpack("<I", packet.payload)[0])

    if packet.type == ERROR:
        if len(packet.payload) != 5:
            raise CorruptFrame(
                f"ERROR payload has length {len(packet.payload)}, expected 5"
            )
        correlation_id, code = struct.unpack("<IB", packet.payload)
        return ErrorResponse(correlation_id, code)

    if packet.type == METRIC_RESPONSE:
        if len(packet.payload) < 5:
            raise CorruptFrame(
                f"METRIC_RESPONSE payload has length {len(packet.payload)}, "
                "minimum is 5"
            )
        correlation_id, metric_id = struct.unpack_from("<IB", packet.payload)
        raw_value = packet.payload[5:]
        value = metrics.decode_value(metric_id, raw_value)
        return MetricResponse(
            correlation_id=correlation_id,
            metric_id=metric_id,
            value=value,
            raw_value=raw_value,
        )

    raise CorruptFrame(f"packet type 0x{packet.type:02X} is not a response")
