"""Small TCP client for the CORTEX inference service.

The model runs in its own process/venv (``cortex/.venv``) so that the ROS node
does not need torch. This mirrors the final embedded deployment: the language
model is an isolated service behind a JSON protocol.
"""

from __future__ import annotations

import json
import socket
from typing import Any


class CortexError(RuntimeError):
    pass


class CortexClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, timeout: float = 2.0):
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)

    def parse(self, text: str, prev: str | None = None) -> dict[str, Any]:
        request = json.dumps({"text": text, "prev": prev}) + "\n"
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.settimeout(self.timeout)
                sock.sendall(request.encode("utf-8"))
                chunks: list[bytes] = []
                while True:
                    chunk = sock.recv(65536)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if b"\n" in chunk:
                        break
        except OSError as exc:
            raise CortexError(
                f"CORTEX service unavailable at {self.host}:{self.port}: {exc}"
            ) from exc
        payload = b"".join(chunks).decode("utf-8").strip()
        if not payload:
            raise CortexError("empty response from CORTEX service")
        try:
            data = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise CortexError(f"invalid JSON from CORTEX service: {exc}") from exc
        if isinstance(data, dict) and data.get("error"):
            raise CortexError(f"CORTEX service error: {data['error']}")
        return data

    def ping(self) -> bool:
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
                sock.sendall(b'{"ping": true}\n')
                return b"\n" in sock.recv(4096)
        except OSError:
            return False
