"""Command execution, response matching, timing and session statistics."""

from __future__ import annotations

import secrets
import time
from dataclasses import dataclass
from typing import Protocol

from . import satellite
from .errors import (
    AckTimeout,
    ClientError,
    CorruptFrame,
    ProtocolError,
    ResponseTimeout,
    SatelliteCommandError,
)
from .gsframe import Frame, encode_frame
from .utils import require_uint


class Link(Protocol):
    """The part of the transport the session needs."""

    def send(self, frame: bytes) -> None: ...

    def next_ack(self, deadline: float) -> Frame: ...

    def next_response(self, deadline: float) -> Frame: ...


class IdSource:
    """Generate command sequences and satellite correlation IDs.

    The ground station remembers the last ten command sequence numbers across
    client restarts and refuses to forward duplicates. Starting at a random
    32-bit sequence makes an accidental collision with those entries very
    unlikely, which matters when the client is stopped and started again while
    the ground station keeps running.
    """

    def __init__(
        self,
        sequence: int | None = None,
        correlation: int | None = None,
    ) -> None:
        seed_sequence = secrets.randbits(32) if sequence is None else sequence
        seed_correlation = secrets.randbits(32) if correlation is None else correlation
        self._sequence = seed_sequence & 0xFFFFFFFF
        # Correlation 0 is reserved for ERROR packets that cannot be attributed
        # to a command, so never use it for a command of our own.
        self._correlation = (seed_correlation & 0xFFFFFFFF) or 1

    def next_sequence(self) -> int:
        value = self._sequence
        self._sequence = (self._sequence + 1) & 0xFFFFFFFF
        return value

    def next_correlation(self) -> int:
        value = self._correlation
        self._correlation = (self._correlation + 1) & 0xFFFFFFFF
        if self._correlation == 0:
            self._correlation = 1
        return value


@dataclass
class Stats:
    commands: int = 0
    succeeded: int = 0
    failed: int = 0

    acks_received: int = 0
    acks_missing: int = 0

    response_timeouts: int = 0
    satellite_errors: int = 0
    protocol_errors: int = 0

    ignored_acks: int = 0
    ignored_responses: int = 0
    unsolicited_frames: int = 0
    corrupt_frames: int = 0

    def summary(self) -> str:
        return "\n".join(
            (
                f"commands: {self.commands} sent, {self.succeeded} succeeded, "
                f"{self.failed} failed",
                f"ACKs: {self.acks_received} received, {self.acks_missing} missing",
                f"failures: {self.response_timeouts} response timeouts, "
                f"{self.satellite_errors} satellite errors, "
                f"{self.protocol_errors} protocol errors",
                f"ignored/dropped: {self.ignored_acks} ACKs, "
                f"{self.ignored_responses} responses, "
                f"{self.unsolicited_frames} beacons/unsolicited, "
                f"{self.corrupt_frames} corrupt frames",
            )
        )


@dataclass(frozen=True)
class CommandResult:
    label: str
    sequence: int
    correlation_id: int
    response: satellite.Pong | satellite.MetricResponse
    ack_latency_ms: float
    satellite_latency_ms: int | None
    total_latency_ms: float
    gs_response_sequence: int


class Session:
    def __init__(
        self,
        link: Link,
        *,
        ack_timeout: float = 1.0,
        response_timeout: float = 2.0,
        ids: IdSource | None = None,
    ) -> None:
        if ack_timeout <= 0 or response_timeout <= 0:
            raise ValueError("timeouts must be positive")
        self._link = link
        self._ack_timeout = ack_timeout
        self._response_timeout = response_timeout
        self._ids = ids or IdSource()
        self.stats = Stats()

    @property
    def ack_timeout(self) -> float:
        return self._ack_timeout

    @property
    def response_timeout(self) -> float:
        return self._response_timeout

    def ping(self) -> CommandResult:
        correlation_id = self._ids.next_correlation()
        return self._execute(
            "PING",
            satellite.ping_packet(correlation_id),
            correlation_id,
            satellite.PONG,
        )

    def get_metric(self, metric_id: int) -> CommandResult:
        require_uint(metric_id, 8, "metric ID")
        correlation_id = self._ids.next_correlation()
        return self._execute(
            f"GET_METRIC 0x{metric_id:02X}",
            satellite.get_metric_packet(correlation_id, metric_id),
            correlation_id,
            satellite.METRIC_RESPONSE,
            metric_id=metric_id,
        )

    def _execute(
        self,
        label: str,
        packet: bytes,
        correlation_id: int,
        expected_type: int,
        *,
        metric_id: int | None = None,
    ) -> CommandResult:
        sequence = self._ids.next_sequence()
        command_frame = encode_frame(
            sequence=sequence,
            timestamp_ms=int(time.time() * 1000),
            payload=packet,
        )
        sent_at = time.monotonic()
        self.stats.commands += 1

        try:
            self._link.send(command_frame)

            ack = self._wait_for_ack(sequence, sent_at + self._ack_timeout)
            if ack is None:
                self.stats.acks_missing += 1
                raise AckTimeout(f"no ACK within {self._ack_timeout:.1f} s")
            self.stats.acks_received += 1
            ack_received_at = time.monotonic()

            # The ACK confirms the command reached the transmit path. Start
            # the response window only after the ACK has arrived.
            response_deadline = time.monotonic() + self._response_timeout
            response_frame, response = self._wait_for_response(
                expected_correlation=correlation_id,
                expected_type=expected_type,
                metric_id=metric_id,
                deadline=response_deadline,
            )
        except SatelliteCommandError:
            self.stats.satellite_errors += 1
            self.stats.failed += 1
            raise
        except ResponseTimeout:
            self.stats.response_timeouts += 1
            self.stats.failed += 1
            raise
        except ProtocolError:
            self.stats.protocol_errors += 1
            self.stats.failed += 1
            raise
        except ClientError:
            # Includes AckTimeout; response_timeouts only counts a missing
            # response after a successful ACK.
            self.stats.failed += 1
            raise

        total_latency_ms = (time.monotonic() - sent_at) * 1000.0
        ack_latency_ms = (ack_received_at - sent_at) * 1000.0

        satellite_latency_ms: int | None = None
        delta = response_frame.timestamp_ms - ack.timestamp_ms
        if delta >= 0:
            satellite_latency_ms = delta

        self.stats.succeeded += 1

        return CommandResult(
            label=label,
            sequence=sequence,
            correlation_id=correlation_id,
            response=response,
            ack_latency_ms=ack_latency_ms,
            satellite_latency_ms=satellite_latency_ms,
            total_latency_ms=total_latency_ms,
            gs_response_sequence=response_frame.sequence,
        )

    def _wait_for_ack(self, sequence: int, deadline: float) -> Frame | None:
        while True:
            try:
                frame = self._link.next_ack(deadline)
            except TimeoutError:
                return None
            except CorruptFrame:
                # The frame boundary was known, so drop it and keep reading.
                self.stats.corrupt_frames += 1
                continue

            if frame.sequence != sequence:
                self.stats.ignored_acks += 1
                continue
            if frame.payload:
                raise ProtocolError(
                    f"ACK frame for sequence 0x{sequence:08X} has a payload"
                )
            return frame

    def _wait_for_response(
        self,
        expected_correlation: int,
        expected_type: int,
        metric_id: int | None,
        deadline: float,
    ) -> tuple[Frame, satellite.Pong | satellite.MetricResponse]:
        ignored = 0
        corrupt = 0

        while True:
            try:
                frame = self._link.next_response(deadline)
            except TimeoutError as exc:
                details = []
                if ignored:
                    details.append(f"{ignored} unrelated frame(s)")
                if corrupt:
                    details.append(f"{corrupt} corrupt frame(s)")
                suffix = f"; ignored {', '.join(details)}" if details else ""
                raise ResponseTimeout(
                    f"no matching satellite response within "
                    f"{self._response_timeout:.1f} s{suffix}"
                ) from exc
            except CorruptFrame:
                self.stats.corrupt_frames += 1
                corrupt += 1
                continue

            try:
                packet = satellite.decode_packet(frame.payload)
            except CorruptFrame:
                self.stats.corrupt_frames += 1
                corrupt += 1
                continue

            # The mock sends unsolicited satellite packets (beacons). They are
            # not responses to this command and must not stop the wait.
            if packet.type not in satellite.RESPONSE_TYPES:
                self.stats.unsolicited_frames += 1
                ignored += 1
                continue

            response_correlation = satellite.packet_correlation_id(packet)
            if response_correlation is None:
                self.stats.corrupt_frames += 1
                corrupt += 1
                continue

            # Ground station response sequence numbers belong to the ground
            # station, not to the command. The satellite correlation ID is the
            # only reliable way to match a response with a command.
            relevant = response_correlation == expected_correlation
            if packet.type == satellite.ERROR and response_correlation == 0:
                # The satellite could not attribute the bad packet.
                relevant = True
            if not relevant:
                self.stats.ignored_responses += 1
                ignored += 1
                continue

            try:
                response = satellite.decode_response(packet)
            except CorruptFrame as exc:
                raise ProtocolError(f"malformed satellite response: {exc}") from exc

            if isinstance(response, satellite.ErrorResponse):
                raise SatelliteCommandError(
                    response.code,
                    response.correlation_id,
                    satellite.error_code_name(response.code),
                )

            if packet.type != expected_type:
                raise ProtocolError(
                    f"expected response type 0x{expected_type:02X}, "
                    f"got 0x{packet.type:02X}"
                )

            if isinstance(response, satellite.MetricResponse):
                if metric_id is not None and response.metric_id != metric_id:
                    raise ProtocolError(
                        f"requested metric 0x{metric_id:02X}, satellite "
                        f"returned 0x{response.metric_id:02X}"
                    )

            return frame, response
