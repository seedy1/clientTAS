"""Failures that the terminal client can report without a traceback."""

from __future__ import annotations


class ClientError(Exception):
    """Base class for expected client failures."""


class ConnectionFailed(ClientError):
    """A ground station TCP connection could not be established."""


class ConnectionLost(ClientError):
    """An established connection failed or was closed."""


class ProtocolError(ClientError):
    """A frame is structurally invalid or does not follow the ICD."""


class CorruptFrame(ProtocolError):
    """A frame boundary is known but the checksum is wrong."""


class AckTimeout(ClientError):
    """No ACK arrived for the command within the ACK timeout."""


class ResponseTimeout(ClientError):
    """The command was ACKed but the satellite response did not arrive."""


class SatelliteCommandError(ClientError):
    """The satellite answered with an ERROR packet."""

    def __init__(
        self,
        code: int,
        correlation_id: int,
        detail: str | None = None,
    ) -> None:
        self.code = code
        self.correlation_id = correlation_id
        self.detail = detail or f"error code {code}"
        super().__init__(
            f"satellite returned {self.detail} "
            f"(code {code}, correlation 0x{correlation_id:08X})"
        )
