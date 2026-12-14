"""Metric definitions from the satellite ICD and their wire decoding."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from .errors import CorruptFrame
from .utils import normalize_label


@dataclass(frozen=True)
class MetricSpec:
    id: int
    name: str
    kind: str
    unit: str
    aliases: tuple[str, ...] = ()

    @property
    def display_unit(self) -> str:
        return f" {self.unit}" if self.unit else ""


METRICS: tuple[MetricSpec, ...] = (
    MetricSpec(
        0x01,
        "OBC temperature",
        "float32",
        "°C",
        ("temperature", "temp", "obc temperature", "obc"),
    ),
    MetricSpec(
        0x02,
        "Battery voltage",
        "uint16",
        "mV",
        ("battery", "battery voltage", "voltage"),
    ),
    MetricSpec(
        0x03,
        "Uptime",
        "uint32",
        "s",
        ("uptime",),
    ),
    MetricSpec(
        0x04,
        "Reset count",
        "uint16",
        "",
        ("reset count", "reset", "resets"),
    ),
)

METRICS_BY_ID: dict[int, MetricSpec] = {metric.id: metric for metric in METRICS}


def _normalize(text: str) -> str:
    return normalize_label(text.replace("-", " "))


_METRICS_BY_NAME: dict[str, MetricSpec] = {}
for _metric in METRICS:
    for _alias in (_metric.name, *_metric.aliases):
        _METRICS_BY_NAME[_normalize(_alias)] = _metric


def get_metric(metric_id: int) -> MetricSpec | None:
    return METRICS_BY_ID.get(metric_id)


def find_metric(text: str) -> MetricSpec | None:
    """Look up a metric by a human-readable name or alias."""
    return _METRICS_BY_NAME.get(_normalize(text))


def decode_value(metric_id: int, raw: bytes) -> float | int:
    """Decode one metric value from its wire representation."""
    spec = get_metric(metric_id)
    if spec is None:
        raise CorruptFrame(f"unknown metric id 0x{metric_id:02X}")

    if spec.kind == "float32":
        if len(raw) != 4:
            raise CorruptFrame(
                f"{spec.name} value has length {len(raw)}, expected 4"
            )
        return struct.unpack("<f", raw)[0]

    if spec.kind == "uint16":
        if len(raw) != 2:
            raise CorruptFrame(
                f"{spec.name} value has length {len(raw)}, expected 2"
            )
        return struct.unpack("<H", raw)[0]

    if spec.kind == "uint32":
        if len(raw) != 4:
            raise CorruptFrame(
                f"{spec.name} value has length {len(raw)}, expected 4"
            )
        return struct.unpack("<I", raw)[0]

    raise CorruptFrame(f"unsupported metric type {spec.kind!r}")


def format_value(metric_id: int, value: float | int) -> str:
    """Format a decoded value with the unit from the ICD."""
    spec = get_metric(metric_id)
    if spec is None:
        return f"{value} (metric 0x{metric_id:02X})"
    if spec.kind == "float32":
        return f"{value:.2f}{spec.display_unit}"
    return f"{value}{spec.display_unit}"


def table() -> str:
    """Return a small table for the interactive command help."""
    lines = ["Available metrics:"]
    for metric in METRICS:
        unit = metric.unit or "-"
        lines.append(
            f"  0x{metric.id:02X}  {metric.name:<18} {metric.kind:<7} {unit}"
        )
    return "\n".join(lines)
