"""TCP transport for the three ground station ports.

The ports are independent connections, so they are opened together and all
closed together. No background threads are needed: commands are handled one at
a time and each read has an absolute deadline provided by the session.
"""

from __future__ import annotations

import socket

from .errors import ConnectionFailed, ConnectionLost
from .gsframe import Frame, FrameReader

DEFAULT_CONNECT_TIMEOUT = 3.0
DEFAULT_WRITE_TIMEOUT = 3.0


class TcpLink:
    def __init__(
        self,
        command_sock: socket.socket,
        ack_sock: socket.socket,
        response_sock: socket.socket,
    ) -> None:
        self._command_sock = command_sock
        self._ack_sock = ack_sock
        self._response_sock = response_sock
        self._ack_reader = FrameReader(ack_sock)
        self._response_reader = FrameReader(response_sock)

    @classmethod
    def connect(
        cls,
        host: str,
        command_port: int = 5001,
        ack_port: int = 5002,
        response_port: int = 5003,
        timeout: float = DEFAULT_CONNECT_TIMEOUT,
    ) -> "TcpLink":
        opened: list[socket.socket] = []
        try:
            for port in (command_port, ack_port, response_port):
                sock = socket.create_connection((host, port), timeout=timeout)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                # Reads and writes have their own deadlines, so do not keep the
                # connection-wide timeout around.
                sock.settimeout(None)
                opened.append(sock)
        except OSError as exc:
            for sock in opened:
                sock.close()
            raise ConnectionFailed(
                f"cannot connect to ground station at {host}: {exc}"
            ) from exc

        return cls(opened[0], opened[1], opened[2])

    def send(self, frame: bytes) -> None:
        try:
            self._command_sock.settimeout(DEFAULT_WRITE_TIMEOUT)
            self._command_sock.sendall(frame)
        except OSError as exc:
            raise ConnectionLost(f"could not send command frame: {exc}") from exc

    def next_ack(self, deadline: float) -> Frame:
        return self._ack_reader.read(deadline)

    def next_response(self, deadline: float) -> Frame:
        return self._response_reader.read(deadline)

    def close(self) -> None:
        for sock in (self._command_sock, self._ack_sock, self._response_sock):
            try:
                sock.close()
            except OSError:
                pass

    def __enter__(self) -> "TcpLink":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
