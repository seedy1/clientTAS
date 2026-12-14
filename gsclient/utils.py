"""Small helpers shared by the protocol and terminal modules."""

from __future__ import annotations

import argparse
import math


def normalize_label(text: str) -> str:
    """Lowercase text, treat underscores as spaces and collapse whitespace.

    Dashes are left alone here. Metric lookup replaces them explicitly, while
    numeric command-line input such as ``-1`` must remain negative.
    """
    return " ".join(text.strip().lower().replace("_", " ").split())


def positive_float(value: str) -> float:
    """argparse type for a finite number greater than zero."""
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(
            "must be a finite number greater than zero"
        )
    return number


def require_uint(value: int, bits: int, name: str) -> None:
    """Raise ValueError unless value fits in an unsigned integer of that width."""
    if not 0 <= value <= (1 << bits) - 1:
        raise ValueError(f"{name} must fit in {bits} bits")
