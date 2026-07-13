"""Newline-delimited JSON message framing shared by server.py and client.py."""
import json
import socket

MAX_MESSAGE_BYTES = 8192
ENCODING = "utf-8"


class ProtocolError(Exception):
    """Raised when a peer sends malformed or oversized data."""


class JSONConnection:
    """Wraps a TCP socket to send/receive one JSON object per line."""

    def __init__(self, sock: socket.socket):
        self.sock = sock
        self._buffer = b""

    def send(self, obj: dict) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode(ENCODING) + b"\n"
        self.sock.sendall(data)

    def receive(self):
        """Blocks until one JSON message is available.

        Returns None if the peer closed the connection cleanly.
        Raises ProtocolError on malformed or oversized input.
        """
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_MESSAGE_BYTES:
                raise ProtocolError("message exceeds max size")
            chunk = self.sock.recv(4096)
            if not chunk:
                return None
            self._buffer += chunk

        line, self._buffer = self._buffer.split(b"\n", 1)
        if not line.strip():
            return self.receive()
        try:
            return json.loads(line.decode(ENCODING))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ProtocolError(f"invalid JSON: {exc}") from exc

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass
