"""Satellite radio-frame and response decoding tests."""

from __future__ import annotations

import struct

import pytest

from gsclient import metrics, satellite
from gsclient.errors import CorruptFrame


def test_ping_frame_matches_layout():
    assert satellite.ping_packet(42).hex(" ") == "7e 01 04 2a 00 00 00 2f"


def test_get_metric_frame_matches_layout():
    assert satellite.get_metric_packet(42, 1).hex(" ") == (
        "7e 02 05 2a 00 00 00 01 32"
    )


def test_pong_frame_decodes():
    packet = satellite.decode_packet(bytes.fromhex("7e 81 04 2a 00 00 00 af"))
    assert packet == satellite.Packet(
        type=satellite.PONG,
        payload=struct.pack("<I", 42),
    )
    assert satellite.decode_response(packet) == satellite.Pong(42)


def test_metric_response_decodes_float():
    raw = bytes.fromhex("7e 82 09 2a 00 00 00 01 00 00 ac 41 a3")
    packet = satellite.decode_packet(raw)
    response = satellite.decode_response(packet)
    assert isinstance(response, satellite.MetricResponse)
    assert response.correlation_id == 42
    assert response.metric_id == 0x01
    assert response.value == pytest.approx(21.5)
    assert response.raw_value == bytes.fromhex("00 00 ac 41")


def test_error_response_decodes():
    raw = bytes.fromhex("7e ff 05 2a 00 00 00 01 2f")
    response = satellite.decode_response(satellite.decode_packet(raw))
    assert response == satellite.ErrorResponse(correlation_id=42, code=1)


def test_beacon_is_a_valid_packet_but_not_a_response():
    raw = bytes.fromhex("7e 90 04 16 08 00 00 b2")
    packet = satellite.decode_packet(raw)
    assert packet.type == 0x90
    assert packet.payload == struct.pack("<I", 2070)
    assert packet.type not in satellite.RESPONSE_TYPES


def test_decode_rejects_bad_sync():
    raw = bytearray(satellite.ping_packet(1))
    raw[0] = 0x00
    with pytest.raises(CorruptFrame, match="sync"):
        satellite.decode_packet(bytes(raw))


def test_decode_rejects_bad_length():
    raw = satellite.ping_packet(1)
    with pytest.raises(CorruptFrame, match="length"):
        satellite.decode_packet(raw[:-1])


def test_decode_rejects_bad_checksum():
    raw = bytearray(satellite.ping_packet(1))
    raw[-1] ^= 0xFF
    with pytest.raises(CorruptFrame, match="checksum"):
        satellite.decode_packet(bytes(raw))


def test_decode_response_rejects_malformed_pong():
    packet = satellite.Packet(type=satellite.PONG, payload=b"\x01\x02")
    with pytest.raises(CorruptFrame, match="PONG"):
        satellite.decode_response(packet)


def test_decode_response_rejects_unknown_metric():
    payload = struct.pack("<IB", 1, 0x09) + struct.pack("<I", 0)
    packet = satellite.Packet(type=satellite.METRIC_RESPONSE, payload=payload)
    with pytest.raises(CorruptFrame, match="unknown metric"):
        satellite.decode_response(packet)


def test_metric_values_decode_with_the_right_width():
    assert metrics.decode_value(0x01, struct.pack("<f", 21.5)) == pytest.approx(21.5)
    assert metrics.decode_value(0x02, struct.pack("<H", 3700)) == 3700
    assert metrics.decode_value(0x03, struct.pack("<I", 3600)) == 3600
    assert metrics.decode_value(0x04, struct.pack("<H", 2)) == 2
