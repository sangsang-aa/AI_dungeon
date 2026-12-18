"""P1 telemetry: fire-and-forget UDP sender for the local Pygame console.

Design (S2.5-P1):
- Sends a compact per-step snapshot to 127.0.0.1:8767 over UDP.
- The console is a separate process and is optional: if nobody is listening,
  no exception is raised and training is unaffected (fire-and-forget).
- Payload is deliberately small (~1-2KB): entity positions/scalars only, never
  the full grid. P2 rebuilds the 64x64 dot map from walls + entities locally.
- Disabled by default; call ``Telemetry(enabled=True)`` or pass to the env.

Wire format: one JSON object per datagram, UTF-8, no newline required.

S3 integration (no rework): use ``TelemetryWrapper`` (wrappers.py), the single
ADR-030 integration point. Raw obs comes from the public ``env.last_raw_obs``.
Direct calls still work:

    telemetry.send_reset(raw_obs, info, episode=1)
    telemetry.send_step(raw_obs, action, reward, info, episode=1)

Both payloads carry ``schema`` / ``type`` / ``episode`` so the console can
clear its map on ``reset`` and split metrics by episode. Access is duck-typed.
"""

from __future__ import annotations

import json
import socket
import time
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8767
SCHEMA = "etggym.step.v1"


def pack_step(
    raw: dict[str, Any],
    action: Any = None,
    reward: float = 0.0,
    info: dict[str, Any] | None = None,
    episode: int = 0,
    msg_type: str = "step",
    policy: dict[str, Any] | None = None,
    run_kind: str | None = None,
) -> dict[str, Any]:
    """Build the compact payload from a C# v2 observation dict.

    Only fields the console needs for the dot map and basic metrics are kept;
    walls are room-relative 1m cells (small) and are included so P2 can draw
    the room outline without the 7x64x64 grid.

    ``msg_type`` is ``"step"`` (default) or ``"reset"``; P1 callers that omit
    the new args keep the exact same step payload plus the additive fields
    ``schema`` / ``episode``. ADR-045 adds an optional ``policy`` object; it is
    omitted entirely when not supplied, so old payloads stay byte-compatible.
    """
    player = raw.get("player") or {}
    room = raw.get("room") or {}
    projectiles = (raw.get("projectiles") or {}).get("items") or []

    def ent(e: dict[str, Any]) -> dict[str, Any]:
        return {
            "x": round(float(e.get("x", 0.0)), 3),
            "y": round(float(e.get("y", 0.0)), 3),
            "vx": round(float(e.get("vx", 0.0)), 3),
            "vy": round(float(e.get("vy", 0.0)), 3),
            "hp": round(float(e.get("hp", 0.0)), 3),
            "radius": round(float(e.get("radius", 0.0)), 3),
        }

    # action may be a numpy array / list / None -> normalize to plain ints.
    if action is None:
        action_list: list[int] = []
    else:
        try:
            action_list = [int(v) for v in action]
        except (TypeError, ValueError):
            action_list = []

    payload: dict[str, Any] = {
        "schema": SCHEMA,
        "type": msg_type,
        "episode": int(episode),
        "seq": int(raw.get("seq", -1)),
        "t": round(float(raw.get("time", 0.0)), 3),
        "player": {
            "x": round(float(player.get("x", 0.0)), 3),
            "y": round(float(player.get("y", 0.0)), 3),
            "vx": round(float(player.get("vx", 0.0)), 3),
            "vy": round(float(player.get("vy", 0.0)), 3),
            "hp": round(float(player.get("hp", 0.0)), 3),
            "max_hp": round(float(player.get("max_hp", 3.0)), 3),
            "rolling": bool(player.get("rolling", False)),
            "invuln": bool(player.get("invuln", False)),
        },
        "room": {
            "base_x": int(room.get("base_x", 0)),
            "base_y": int(room.get("base_y", 0)),
            "dims_x": int(room.get("dims_x", 0)),
            "dims_y": int(room.get("dims_y", 0)),
            "walls": room.get("walls") or [],
        },
        "enemies": [ent(e) for e in (room.get("enemies") or [])],
        "projectiles": [ent(p) for p in projectiles],
        "action": action_list,
        "reward": round(float(reward), 4),
        "info": {
            "episode_reason": str((info or {}).get("episode_reason", "running")),
            "death_count": int((info or {}).get("death_count", 0)),
        },
        "sent_at": round(time.time(), 4),
    }
    # ADR-053: additive roll A/B evidence. Only copied when the wrapper put
    # them in info, so old payloads stay byte-compatible.
    for key in ("requested_roll", "effective_roll", "roll_disabled"):
        if info is not None and key in info:
            payload["info"][key] = info[key]
    # ADR-057: additive anti-camping evidence, same opt-in pattern.
    for key in ("displacement", "move_factor", "reward_effective_dt", "escape_source",
                "escape_count", "fixed"):
        if info is not None and key in info:
            payload["info"][key] = info[key]
    # ADR-058/059: additive anti-pacing evidence, same opt-in pattern.
    for key in ("net_disp_8", "window_factor", "coherence_8", "coherence_factor"):
        if info is not None and key in info:
            payload["info"][key] = info[key]
    # ADR-060: additive wall-escape diagnostics (stage 0/1), never a gate.
    for key in (
        "near_wall",
        "wall_dist",
        "pushing_wall",
        "wall_escape_enabled",
        "wall_escape_applied",
        "wall_escape_original_move",
        "wall_escape_effective_move",
        "threat_aware_enabled",
        "threat_score_original",
        "threat_score_selected",
        "threat_bullets_near",
        "threat_nearest_bullet",
    ):
        if info is not None and key in info:
            payload["info"][key] = info[key]
    # ADR-064: additive human-demo fields. Absent on policy/gym runs, so old
    # payloads and replays remain byte-compatible.
    for key in (
        "demo_source",
        "demo_move",
        "demo_roll_forced",
        "demo_timestamp_wall",
        "demo_timestamp_unix",
        "demo_episode",
        "demo_outcome_hint",
    ):
        if info is not None and key in info:
            payload["info"][key] = info[key]
    # ADR-065: additive human teleop observed input, only present when the
    # plugin negotiated human mode; old payloads stay byte-compatible.
    for key in (
        "human_active",
        "human_move",
        "human_x",
        "human_y",
        "human_roll",
        # ADR-070 hybrid DAgger takeover flags (absent on ADR-065 payloads).
        "human_hybrid",
        "human_takeover",
    ):
        if info is not None and key in info:
            payload["info"][key] = info[key]
    # ADR-045: additive only. Existing consumers (and receiver.validate) keep
    # working when this field is absent, so no schema version bump is needed.
    if policy is not None:
        payload["policy"] = policy
    # ADR-049: additive run_kind lets the console distinguish a training run
    # from a 1-episode eval; absent on old payloads, so no schema bump.
    if run_kind is not None:
        payload["run_kind"] = run_kind
    return payload


class Telemetry:
    """UDP step sender with a no-op disabled mode and lazy socket creation."""

    def __init__(
        self,
        enabled: bool = False,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        run_kind: str | None = None,
    ) -> None:
        self.enabled = bool(enabled)
        self.host = host
        self.port = int(port)
        self.run_kind = run_kind  # ADR-049: train / eval / replay / None
        self._sock: socket.socket | None = None
        self.sent = 0
        self.failed = 0

    def _ensure_sock(self) -> None:
        if self._sock is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            # No timeout: sendto on a local UDP socket is non-blocking in practice.
            self._sock = sock

    def _emit(self, payload: dict[str, Any]) -> bool:
        """Serialize + send one payload, swallowing all errors (fire-and-forget)."""
        if not self.enabled:
            return False
        try:
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self._ensure_sock()
            assert self._sock is not None
            self._sock.sendto(data, (self.host, self.port))
            self.sent += 1
            return True
        except Exception:
            # The console is optional: never let telemetry affect training.
            self.failed += 1
            return False

    def send_step(
        self,
        raw: dict[str, Any],
        action: Any = None,
        reward: float = 0.0,
        info: dict[str, Any] | None = None,
        episode: int = 0,
        policy: dict[str, Any] | None = None,
    ) -> bool:
        """Send one step datagram. Disabled mode is a true zero-cost no-op."""
        if not self.enabled:
            return False
        return self._emit(pack_step(raw, action, reward, info, episode, "step",
                                    policy, run_kind=self.run_kind))

    def send_reset(
        self,
        raw: dict[str, Any],
        info: dict[str, Any] | None = None,
        episode: int = 0,
    ) -> bool:
        """Send one reset datagram so the console can clear the map/episode.

        Carries the same compact snapshot as a step so P2 can draw the initial
        room; ``action`` is empty and ``reward`` is 0. Fire-and-forget like
        ``send_step``.
        """
        if not self.enabled:
            return False
        return self._emit(pack_step(raw, None, 0.0, info, episode, "reset",
                                    run_kind=self.run_kind))

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
