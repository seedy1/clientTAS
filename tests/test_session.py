"""Command-session tests using scripted frames instead of real sockets."""

from __future__ import annotations

import struct
from collections import deque

import pytest

from gsclient import satellite
from gsclient.errors import (
    AckTimeout,
    CorruptFrame,
    ProtocolError,
    ResponseTimeout,
    SatelliteCommandError,
)
from gsclient.gsframe import decode_frame
from gsclient.session import IdSource, Session


class FakeLink:
    def __init__(self, acks=(), responses=()):
        self.acks = deque(acks)
        self.responses = deque(responses)
        self.sent: list[bytes] = []

    def send(self, frame: bytes) -> None:
        self.sent.append(frame)

    def next_ack(self, deadline: float):
        if not self.acks:
            raise TimeoutError
        item = self.acks.popleft()
        if isinstance(item, BaseException):
            raise item
        return item

    def next_response(self, deadline: float):
        if not self.responses:
            raise TimeoutError
        item = self.responses.popleft()
        if isinstance(item, BaseException):
            raise item
        return item


def make_session(link: FakeLink) -> Session:
    return Session(link, ids=IdSource(sequence=0x10, correlation=0x20))


def pong(correlation_id: int = 0x20) -> bytes:
    return satellite.encode_packet(
        satellite.PONG,
        struct.pack("<I", correlation_id),
    )


def metric_response(
    correlation_id: int,
    metric_id: int,
    raw_value: bytes,
) -> bytes:
    payload = struct.pack("<IB", correlation_id, metric_id) + raw_value
    return satellite.encode_packet(satellite.METRIC_RESPONSE, payload)


def error_response(correlation_id: int, code: int) -> bytes:
    return satellite.encode_packet(
        satellite.ERROR,
        struct.pack("<IB", correlation_id, code),
    )


def test_ping_success(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[make_response(pong())],
    )
    session = make_session(link)

    result = session.ping()

    assert result.label == "PING"
    assert result.sequence == 0x10
    assert result.correlation_id == 0x20
    assert result.response == satellite.Pong(0x20)
    assert result.ack_latency_ms is not None
    assert result.satellite_latency_ms == 500
    assert session.stats.succeeded == 1
    assert session.stats.acks_received == 1


def test_metric_success_and_request_wire_format(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[
            make_response(metric_response(0x20, 0x02, struct.pack("<H", 3700)))
        ],
    )
    session = make_session(link)

    result = session.get_metric(0x02)

    assert result.label == "GET_METRIC 0x02"
    assert isinstance(result.response, satellite.MetricResponse)
    assert result.response.metric_id == 0x02
    assert result.response.value == 3700

    command = decode_frame(link.sent[0])
    assert command.sequence == 0x10
    packet = satellite.decode_packet(command.payload)
    assert packet.type == satellite.GET_METRIC
    assert satellite.packet_correlation_id(packet) == 0x20
    assert packet.payload[4] == 0x02


def test_missing_ack_fails_before_response_is_read(make_response):
    link = FakeLink(acks=[], responses=[make_response(pong())])
    session = make_session(link)

    with pytest.raises(AckTimeout):
        session.ping()

    assert len(link.responses) == 1
    assert session.stats.acks_missing == 1
    assert session.stats.response_timeouts == 0
    assert session.stats.succeeded == 0
    assert session.stats.failed == 1


def test_no_ack_and_no_response_is_an_ack_timeout():
    session = make_session(FakeLink())

    with pytest.raises(AckTimeout):
        session.ping()

    assert session.stats.acks_missing == 1
    assert session.stats.response_timeouts == 0
    assert session.stats.failed == 1


def test_response_timeout_after_ack(make_ack):
    session = make_session(FakeLink(acks=[make_ack(0x10)]))

    with pytest.raises(ResponseTimeout):
        session.ping()

    assert session.stats.acks_received == 1
    assert session.stats.response_timeouts == 1
    assert session.stats.failed == 1


def test_unrelated_ack_is_skipped(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x99), make_ack(0x10)],
        responses=[make_response(pong())],
    )
    session = make_session(link)

    session.ping()

    assert session.stats.ignored_acks == 1
    assert session.stats.succeeded == 1


def test_beacons_and_unrelated_responses_are_skipped(make_ack, make_response):
    beacon = satellite.encode_packet(0x90, struct.pack("<I", 2070))
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[
            make_response(beacon, sequence=1),
            make_response(pong(0x99), sequence=2),
            make_response(pong(0x20), sequence=3),
        ],
    )
    session = make_session(link)

    session.ping()

    assert session.stats.unsolicited_frames == 1
    assert session.stats.ignored_responses == 1
    assert session.stats.succeeded == 1


def test_corrupt_ground_station_frame_is_skipped(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[
            CorruptFrame("bad CRC"),
            make_response(pong()),
        ],
    )
    session = make_session(link)

    session.ping()

    assert session.stats.corrupt_frames == 1
    assert session.stats.succeeded == 1


def test_corrupt_satellite_frame_is_skipped(make_ack, make_response):
    bad = bytearray(pong())
    bad[-1] ^= 0xFF
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[
            make_response(bytes(bad)),
            make_response(pong()),
        ],
    )
    session = make_session(link)

    session.ping()

    assert session.stats.corrupt_frames == 1
    assert session.stats.succeeded == 1


def test_satellite_error_is_reported(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[make_response(error_response(0x20, 1))],
    )
    session = make_session(link)

    with pytest.raises(SatelliteCommandError) as caught:
        session.ping()

    assert caught.value.code == 1
    assert caught.value.correlation_id == 0x20
    assert session.stats.satellite_errors == 1
    assert session.stats.failed == 1


def test_unattributed_satellite_error_is_reported(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[make_response(error_response(0, 2))],
    )
    session = make_session(link)

    with pytest.raises(SatelliteCommandError) as caught:
        session.ping()

    assert caught.value.code == 2
    assert caught.value.correlation_id == 0


def test_wrong_response_type_is_a_protocol_error(make_ack, make_response):
    wrong = metric_response(0x20, 0x01, struct.pack("<f", 1.0))
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[make_response(wrong)],
    )
    session = make_session(link)

    with pytest.raises(ProtocolError, match="expected response type"):
        session.ping()

    assert session.stats.protocol_errors == 1


def test_wrong_metric_id_is_a_protocol_error(make_ack, make_response):
    link = FakeLink(
        acks=[make_ack(0x10)],
        responses=[
            make_response(metric_response(0x20, 0x03, struct.pack("<I", 1)))
        ],
    )
    session = make_session(link)

    with pytest.raises(ProtocolError, match="requested metric"):
        session.get_metric(0x02)

    assert session.stats.protocol_errors == 1


def test_ids_wrap_and_correlation_never_uses_zero():
    ids = IdSource(sequence=0xFFFFFFFF, correlation=0xFFFFFFFF)

    assert ids.next_sequence() == 0xFFFFFFFF
    assert ids.next_sequence() == 0
    assert ids.next_correlation() == 0xFFFFFFFF
    assert ids.next_correlation() == 1

    zero_seed = IdSource(sequence=1, correlation=0)
    assert zero_seed.next_correlation() == 1


def test_stats_summary_contains_counters(make_ack):
    session = make_session(FakeLink(acks=[make_ack(0x10)]))
    with pytest.raises(ResponseTimeout):
        session.ping()

    summary = session.stats.summary()
    assert "1 sent" in summary
    assert "1 failed" in summary
    assert "response timeouts" in summary


def test_timeouts_must_be_positive():
    with pytest.raises(ValueError):
        Session(FakeLink(), ack_timeout=0)
    with pytest.raises(ValueError):
        Session(FakeLink(), response_timeout=-1)
