"""Shared validation and text helper tests."""

from __future__ import annotations

import argparse

import pytest

from gsclient.utils import normalize_label, positive_float, require_uint


def test_normalize_label_collapses_case_and_whitespace():
    assert normalize_label("  OBC__Temperature  ") == "obc temperature"


def test_positive_float_accepts_positive_values():
    assert positive_float("1.5") == 1.5


@pytest.mark.parametrize("value", ["0", "-0.1", "nan", "inf"])
def test_positive_float_rejects_non_positive_values(value):
    with pytest.raises(
        argparse.ArgumentTypeError,
        match="finite number greater than zero",
    ):
        positive_float(value)


def test_require_uint_accepts_limits():
    require_uint(0, 8, "value")
    require_uint(0xFF, 8, "value")
    require_uint(0xFFFFFFFF, 32, "value")
    require_uint(0xFFFFFFFFFFFFFFFF, 64, "value")


@pytest.mark.parametrize(
    ("value", "bits"),
    [
        (-1, 8),
        (0x100, 8),
        (0x1_0000_0000, 32),
        (0x1_0000_0000_0000_0000, 64),
    ],
)
def test_require_uint_rejects_out_of_range(value, bits):
    with pytest.raises(ValueError, match=f"value must fit in {bits} bits"):
        require_uint(value, bits, "value")
