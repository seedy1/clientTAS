"""Ground station frame codec and stream reader tests."""

from __future__ import annotations

import socket
from collections import deque

import pytest

from gsclient.errors import ConnectionLost, CorruptFrame, ProtocolError
from gsclient.gsframe import (
    Frame,
    FrameReader,
    decode_frame,
    encode_frame,
)


class ScriptedSocket:
    """Minimal socket replacement that returns bytes or raises exceptions."""

    def __init__(self, actions):
        self.actions = deque(actions)
        self.timeouts = []

    def settimeout(self, value):
        self.timeouts.append(value)

    def recv(self, _size):
        if not self.actions:
            raise AssertionError("reader asked for more data than scripted")
        action = self.actions.popleft()
        if isinstance(action, BaseException):
            raise action
        return action


def test_encoded_frame_matches_icd_example():
    payload = bytes.fromhex("01 02 03 04 05 06")
    frame = encode_frame(42, 1767225600000, payload)
    assert frame.hex(" ") == (
        "47 53 01 00 00 00 2a 00 00 01 9b 76 da a8 00 00 06 "
        "01 02 03 04 05 06 79 00 ef 8a"
    )


def test_decode_ack_example():
    raw = bytes.fromhex(
        "47 53 01 00 00 00 2a 00 00 01 9b 76 da a8 57 "
        "00 00 56 15 3a 8c"
    )
    frame = decode_frame(raw)
    assert frame == Frame(sequence=42, timestamp_ms=1767225600087, payload=b"")


def test_decode_rejects_bad_magic():
    raw = bytearray(encode_frame(1, 1000, b"abc"))
    raw[0] = 0x00
    with pytest.raises(ProtocolError, match="magic"):
        decode_frame(bytes(raw))


def test_decode_rejects_bad_version():
    raw = bytearray(encode_frame(1, 1000, b"abc"))
    raw[2] = 2
    with pytest.raises(ProtocolError, match="version"):
        decode_frame(bytes(raw))


def test_decode_rejects_bad_crc():
    raw = bytearray(encode_frame(1, 1000, b"abc"))
    raw[-1] ^= 0xFF
    with pytest.raises(CorruptFrame, match="CRC32"):
        decode_frame(bytes(raw))


def test_decode_rejects_wrong_length():
    raw = encode_frame(1, 1000, b"abc")
    with pytest.raises(ProtocolError, match="length"):
        decode_frame(raw[:-1])


def test_encode_rejects_oversized_payload():
    with pytest.raises(ValueError, match="maximum"):
        encode_frame(1, 1000, b"x" * 257)


def test_reader_handles_fragmented_and_coalesced_frames():
    first = encode_frame(1, 1000, b"abc")
    second = encode_frame(2, 2000, b"defg")
    combined = first + second
    reader = FrameReader(
        ScriptedSocket([combined[:2], combined[2:10], combined[10:]])
    )

    assert reader.read(deadline=10**9) == Frame(1, 1000, b"abc")
    assert reader.read(deadline=10**9) == Frame(2, 2000, b"defg")


def test_reader_keeps_partial_frame_when_read_times_out():
    raw = encode_frame(7, 1000, b"payload")
    split = len(raw) // 2
    fake = ScriptedSocket([raw[:split], socket.timeout(), raw[split:]])
    reader = FrameReader(fake)

    with pytest.raises(TimeoutError):
        reader.read(deadline=10**9)

    assert reader.read(deadline=10**9) == Frame(7, 1000, b"payload")


def test_reader_can_drop_a_corrupt_frame_and_continue():
    bad = bytearray(encode_frame(1, 1000, b"bad"))
    bad[-1] ^= 0xFF
    good = encode_frame(2, 2000, b"good")
    reader = FrameReader(ScriptedSocket([bytes(bad) + good]))

    with pytest.raises(CorruptFrame):
        reader.read(deadline=10**9)

    assert reader.read(deadline=10**9) == Frame(2, 2000, b"good")


def test_reader_reports_closed_connection():
    reader = FrameReader(ScriptedSocket([b""]))
    with pytest.raises(ConnectionLost, match="closed"):
        reader.read(deadline=10**9)
