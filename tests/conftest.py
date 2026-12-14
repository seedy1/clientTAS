"""Shared frame builders for the unit tests."""

from __future__ import annotations

import pytest

from gsclient.gsframe import Frame, decode_frame, encode_frame


@pytest.fixture
def make_ack():
    def _make(sequence: int, timestamp_ms: int = 1000) -> Frame:
        return decode_frame(encode_frame(sequence, timestamp_ms, b""))

    return _make


@pytest.fixture
def make_response():
    def _make(
        satellite_frame: bytes,
        sequence: int = 1,
        timestamp_ms: int = 1500,
    ) -> Frame:
        return decode_frame(
            encode_frame(sequence, timestamp_ms, satellite_frame)
        )

    return _make
