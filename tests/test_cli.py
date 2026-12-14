"""Small helpers in the CLI that are worth testing without a terminal."""

from __future__ import annotations

from gsclient import satellite
from gsclient.cli import format_result, parse_metric_selector
from gsclient.session import CommandResult


def make_result(response, *, satellite_latency_ms=500):
    return CommandResult(
        label="PING",
        sequence=0x10,
        correlation_id=0x20,
        response=response,
        ack_latency_ms=12.5,
        satellite_latency_ms=satellite_latency_ms,
        total_latency_ms=600.0,
        gs_response_sequence=7,
    )


def test_metric_selector_accepts_names_and_numbers():
    assert parse_metric_selector("1") == 1
    assert parse_metric_selector("0x02") == 2
    assert parse_metric_selector("OBC Temperature") == 1
    assert parse_metric_selector("OBC_temperature") == 1
    assert parse_metric_selector("OBC-temperature") == 1
    assert parse_metric_selector("battery voltage") == 2
    assert parse_metric_selector("9") == 9
    assert parse_metric_selector("300") is None
    assert parse_metric_selector("-1") is None
    assert parse_metric_selector("not a metric") is None


def test_ping_result_is_readable():
    text = format_result(make_result(satellite.Pong(0x20)))
    assert "OK    PING" in text
    assert "pong received" in text
    assert "ack=12.5 ms" in text
    assert "sat=500 ms" in text


def test_metric_result_shows_value_and_unit():
    response = satellite.MetricResponse(
        correlation_id=0x20,
        metric_id=0x01,
        value=21.5,
        raw_value=b"\x00\x00\xac\x41",
    )
    text = format_result(make_result(response))
    assert "OBC temperature = 21.50 °C" in text


def test_missing_satellite_timestamp_is_visible():
    text = format_result(
        make_result(satellite.Pong(0x20), satellite_latency_ms=None)
    )
    assert "ack=12.5 ms" in text
    assert "sat=n/a" in text
