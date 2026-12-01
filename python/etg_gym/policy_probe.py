"""ADR-045 P3 policy probe and local console-presence heartbeat.

The probe is a pure Python add-on. It never touches the game, C# payload, obs
schema or reward. It only runs when all three conditions hold:

1. ``Telemetry.enabled`` (i.e. the trainer was not started with ``--no-udp``);
2. a model has been attached via :meth:`PolicyProbe.attach`;
3. the read-only console is online, proven by a UDP heartbeat on port 8768.

Every 10 decision steps the probe evaluates the *current* obs (the obs returned
by ``env.step()``) with ``torch.no_grad()`` and publishes a compact ``policy``
object through the existing telemetry channel. Any failure yields
``valid=false`` and never raises into the training loop.

HeartbeatSender lives here too so the console and the trainer share one set of
constants; importing this module is cheap (stdlib only at import time).
"""

from __future__ import annotations

import math
import socket
import threading
import time
from typing import Any

HEARTBEAT_HOST = "127.0.0.1"
HEARTBEAT_PORT = 8768
HEARTBEAT_TOKEN = b"P3PING"
PRESENCE_TIMEOUT_S = 2.0
DEFAULT_EVERY = 10

_MOVE_DIM = 9
_ROLL_DIM = 2


def _finite(value: float, default: float = 0.0) -> tuple[float, bool]:
    """Return a JSON-safe float plus a flag saying whether it was finite."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default, False
    return (number, True) if math.isfinite(number) else (default, False)


def _safe_list(values: Any, size: int) -> tuple[list[float], bool]:
    """Flatten tensor/array-like values to exactly ``size`` finite floats."""
    out = [0.0] * size
    ok = True
    try:
        items = [float(v) for v in values]
    except (TypeError, ValueError):
        return out, False
    if len(items) != size:
        ok = False
    for index in range(min(size, len(items))):
        value, finite = _finite(items[index])
        out[index] = value
        ok = ok and finite
    return out, ok


def invalid_policy(reason: str) -> dict[str, Any]:
    """Fallback payload; keeps the additive field shape stable."""
    return {
        "valid": False,
        "entropy": 0.0,
        "value": 0.0,
        "move_probs": [0.0] * _MOVE_DIM,
        "roll_probs": [0.0] * _ROLL_DIM,
        "reason": reason,
    }


class PolicyProbe:
    """Low-frequency policy inspection gated by telemetry and console presence."""

    def __init__(
        self,
        every: int = DEFAULT_EVERY,
        port: int = HEARTBEAT_PORT,
        presence_timeout: float = PRESENCE_TIMEOUT_S,
        enabled: bool = True,
    ) -> None:
        self.every = max(1, int(every))
        self.enabled = bool(enabled)
        self.presence_timeout = max(0.0, float(presence_timeout))
        self.model: Any = None
        self.steps = 0
        self.observations = 0
        self.failures = 0
        self.last_policy: dict[str, Any] | None = None
        self.last_reason: str | None = None
        self._last_seen = 0.0
        self._sock: socket.socket | None = None
        self.port_available = True
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind((HEARTBEAT_HOST, int(port)))
            sock.setblocking(False)
            self._sock = sock
        except OSError:
            # Port unavailable: treat the console as offline; never fail training.
            self._sock = None
            self.port_available = False

    # -- lifecycle ------------------------------------------------------
    def attach(self, model: Any) -> None:
        """Attach the SB3 model after construction (probe is created earlier)."""
        self.model = model
        self.steps = 0
        self.observations = 0
        self.failures = 0
        self.last_policy = None
        self.last_reason = None

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    # -- console presence ------------------------------------------------
    def mark_presence(self) -> None:
        """Test hook / explicit heartbeat injection."""
        self._last_seen = time.monotonic()

    def _refresh_presence(self) -> None:
        if self._sock is None:
            return
        for _ in range(64):
            try:
                data, _ = self._sock.recvfrom(64)
            except (BlockingIOError, OSError):
                break
            if data.startswith(HEARTBEAT_TOKEN):
                self._last_seen = time.monotonic()

    @property
    def console_connected(self) -> bool:
        if not self.port_available or self._sock is None:
            return False
        return (time.monotonic() - self._last_seen) <= self.presence_timeout

    # -- probe -----------------------------------------------------------
    def maybe_observe(self, obs: Any) -> dict[str, Any] | None:
        """Return a policy payload every N steps, or ``None`` when gated off."""
        if not self.enabled or self.model is None:
            return None
        self._refresh_presence()
        if not self.console_connected:
            return None

        self.steps += 1
        if self.steps % self.every != 0:
            return None

        try:
            policy = self._compute(obs)
            self.last_reason = None if policy["valid"] else policy.get("reason")
        except Exception as exc:  # never let inspection break the training loop
            self.failures += 1
            self.last_reason = f"{type(exc).__name__}: {exc}"
            policy = invalid_policy(self.last_reason)
        self.observations += 1
        self.last_policy = policy
        return policy

    def _compute(self, obs: Any) -> dict[str, Any]:
        import numpy as np
        import torch

        policy = self.model.policy
        if not isinstance(obs, dict):
            return invalid_policy("obs-not-dict")

        batched: dict[str, Any] = {}
        for key, value in obs.items():
            array = np.asarray(value, dtype=np.float32)
            if array.ndim == 0:
                array = array.reshape(1)
            batched[str(key)] = array[None, ...]

        obs_tensor, _ = policy.obs_to_tensor(batched)
        with torch.no_grad():
            dist = policy.get_distribution(obs_tensor)
            value_tensor = policy.predict_values(obs_tensor)
            entropy_tensor = dist.entropy().mean()
            sub_dist = getattr(dist, "distribution", None)
            if not isinstance(sub_dist, (list, tuple)) or len(sub_dist) < 2:
                return invalid_policy("distribution-shape")

            move_raw = sub_dist[0].probs[0].detach().cpu().numpy().reshape(-1).tolist()
            roll_raw = sub_dist[1].probs[0].detach().cpu().numpy().reshape(-1).tolist()

        entropy, entropy_ok = _finite(entropy_tensor.item())
        flat_value = np.asarray(value_tensor.detach().cpu()).reshape(-1)
        value, value_ok = _finite(flat_value[0].item() if flat_value.size else 0.0)
        move_probs, move_ok = _safe_list(move_raw, _MOVE_DIM)
        roll_probs, roll_ok = _safe_list(roll_raw, _ROLL_DIM)

        ok = entropy_ok and value_ok and move_ok and roll_ok
        payload: dict[str, Any] = {
            "valid": ok,
            "entropy": round(entropy, 6),
            "value": round(value, 6),
            "move_probs": [round(p, 6) for p in move_probs],
            "roll_probs": [round(p, 6) for p in roll_probs],
        }
        if not ok:
            payload["reason"] = "nonfinite"
        return payload

    def stats(self) -> dict[str, Any]:
        return {
            "every": self.every,
            "enabled": self.enabled,
            "attached": self.model is not None,
            "console_connected": self.console_connected,
            "steps": self.steps,
            "observations": self.observations,
            "failures": self.failures,
            "last_reason": self.last_reason,
        }


class HeartbeatSender:
    """Console -> trainer UDP heartbeat; no-op if the port cannot be bound."""

    def __init__(
        self,
        host: str = HEARTBEAT_HOST,
        port: int = HEARTBEAT_PORT,
        interval: float = 1.0,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.interval = max(0.1, float(interval))
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        except OSError:
            return
        self._sock = sock
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="p3-heartbeat")
        self._thread.start()

    def _loop(self) -> None:
        assert self._sock is not None
        while not self._stop.wait(self.interval):
            try:
                self._sock.sendto(HEARTBEAT_TOKEN, (self.host, self.port))
            except OSError:
                break

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
