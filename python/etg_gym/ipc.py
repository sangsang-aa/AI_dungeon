"""Minimal newline-delimited JSON client for the EtgGym BepInEx plugin."""

from __future__ import annotations

import json
import socket
import time
from typing import Any


class EtgClient:
    def __init__(self, host: str = "127.0.0.1", port: int = 8765, timeout: float = 5.0):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.sock: socket.socket | None = None
        self.reader = None
        self.seq = 0

    def connect(self, retries: int = 10, delay: float = 0.5) -> None:
        self.close()
        last_error: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
                sock.settimeout(self.timeout)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.sock = sock
                self.reader = sock.makefile("r", encoding="utf-8", newline="\n")
                return
            except OSError as exc:
                last_error = exc
                if attempt < retries:
                    time.sleep(delay)
        raise ConnectionError(f"cannot connect to {self.host}:{self.port}: {last_error}")

    def close(self) -> None:
        if self.reader is not None:
            try:
                self.reader.close()
            except OSError:
                pass
            self.reader = None
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def recv_obs(self) -> dict[str, Any]:
        if self.reader is None:
            raise ConnectionError("not connected")
        line = self.reader.readline()
        if not line:
            raise ConnectionError("server closed the connection")
        return json.loads(line)

    def send_action(
        self,
        move: int = 0,
        aim: int = 0,
        shoot: int = 0,
        roll: int = 0,
        reload_: int = 0,
        interact: int = 0,
        reset: int = 0,
        human: int = 0,
        takeover: int = 0,
    ) -> dict[str, Any]:
        if self.sock is None:
            raise ConnectionError("not connected")
        self.seq += 1
        action = {
            "seq": self.seq,
            "move": int(move),
            "aim": int(aim),
            "shoot": int(shoot),
            "roll": int(roll),
            "reload": int(reload_),
            "interact": int(interact),
            "reset": int(reset),
            "client_time": int(time.time() * 1000),
        }
        # ADR-065: only emit the human-teleop negotiation key when enabled so
        # training/eval payloads stay byte-identical to the old protocol.
        if human:
            action["human"] = int(human)
        # ADR-070: hybrid takeover flag, emitted only when enabled (byte-identical
        # payloads otherwise).
        if takeover:
            action["takeover"] = int(takeover)
        self.sock.sendall((json.dumps(action, separators=(",", ":")) + "\n").encode("utf-8"))
        return action
