"""P2 telemetry receiver: decode, validate, and drain UDP datagrams.

Validation rules are frozen in S2.5-console.md 5.6-B. A datagram is counted as
``bad`` when any of these hold:

- payload is not valid UTF-8 bytes (or is not bytes/dict);
- payload is not valid JSON;
- a required key (``schema`` / ``type`` / ``player`` / ``room``) is missing;
- ``schema != "etggym.step.v1"``;
- ``type`` is not one of ``step`` / ``reset``;
- ``player`` / ``room`` are not objects.

Everything else passes; optional fields (``episode`` / ``seq`` / ``t``) are
handled by the app state machine (implicit reset) rather than rejected here.
"""

from __future__ import annotations

import json
import socket
from typing import Any, Iterable

from etg_gym.telemetry import SCHEMA

REQUIRED_KEYS = ("schema", "type", "player", "room")
VALID_TYPES = ("step", "reset")


def validate(obj: Any) -> tuple[dict[str, Any] | None, str]:
    """Return (payload, "") on success or (None, reason) on failure."""
    if not isinstance(obj, dict):
        return None, "not-object"
    for key in REQUIRED_KEYS:
        if key not in obj:
            return None, "missing-" + key
    if obj.get("schema") != SCHEMA:
        return None, "bad-schema"
    if obj.get("type") not in VALID_TYPES:
        return None, "bad-type"
    if not isinstance(obj.get("player"), dict):
        return None, "bad-player"
    if not isinstance(obj.get("room"), dict):
        return None, "bad-room"
    return obj, ""


def decode(datagram: bytes | dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """Decode one datagram (bytes from UDP or an already-parsed dict)."""
    if isinstance(datagram, dict):
        return validate(datagram)
    if not isinstance(datagram, (bytes, bytearray)):
        return None, "not-bytes"
    try:
        obj = json.loads(bytes(datagram).decode("utf-8"))
    except UnicodeDecodeError:
        return None, "not-utf8"
    except (ValueError, TypeError):
        return None, "not-json"
    return validate(obj)


class Receiver:
    """Thin UDP wrapper around :func:`decode`; owns the bound socket."""

    def __init__(self, port: int = 8767, host: str = "127.0.0.1") -> None:
        self.host = host
        self.port = int(port)
        self.sock: socket.socket | None = None

    def bind(self) -> None:
        """Bind once. Raises OSError on failure (app maps it to exit code 2)."""
        # No SO_REUSEADDR: on Windows it lets a second console bind the same
        # UDP port successfully, violating the frozen "second instance exits
        # 2" rule (S2.5-console.md 5.1).
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind((self.host, self.port))
        sock.settimeout(0.01)
        self.sock = sock

    def drain(self, max_packets: int = 512) -> list[tuple[dict[str, Any] | None, str]]:
        """Drain all immediately-available datagrams, oldest first."""
        if self.sock is None:
            return []
        out: list[tuple[dict[str, Any] | None, str]] = []
        while len(out) < max_packets:
            try:
                data, _ = self.sock.recvfrom(65535)
            except socket.timeout:
                break
            except OSError:
                break
            out.append(decode(data))
        return out

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
