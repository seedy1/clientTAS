"""Metric lookup and value formatting tests."""

from __future__ import annotations

import struct

import pytest

from gsclient import metrics
from gsclient.errors import CorruptFrame


def test_lookup_by_id_and_name():
    assert metrics.get_metric(0x01).name == "OBC temperature"
    assert metrics.get_metric(0x99) is None
    assert metrics.find_metric("temp").id == 0x01
    assert metrics.find_metric("OBC Temperature").id == 0x01
    assert metrics.find_metric("battery").id == 0x02
    assert metrics.find_metric("upside down") is None


def test_format_values_with_units():
    assert metrics.format_value(0x01, 23.5851) == "23.59 °C"
    assert metrics.format_value(0x02, 3744) == "3744 mV"
    assert metrics.format_value(0x03, 1906) == "1906 s"
    assert metrics.format_value(0x04, 3) == "3"


def test_decode_rejects_wrong_value_width():
    with pytest.raises(CorruptFrame, match="expected 2"):
        metrics.decode_value(0x02, struct.pack("<I", 1))


def test_decode_rejects_unknown_metric():
    with pytest.raises(CorruptFrame, match="unknown metric"):
        metrics.decode_value(0x09, b"\x00\x00")


def test_table_lists_all_metrics():
    table = metrics.table()
    for metric in metrics.METRICS:
        assert f"0x{metric.id:02X}" in table
        assert metric.name in table
