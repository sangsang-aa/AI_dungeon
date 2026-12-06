"""P2 console state machine + main loop.

Two entry modes:

- ``ConsoleApp(headless=True)``: no window, no socket; :meth:`pump` feeds
  datagrams directly and returns a stats dict. Used by offline acceptance.
- ``ConsoleApp()``: binds UDP 8767 (the only binder), drains packets in the
  main loop, and renders via :mod:`console.ui`.

Episode semantics follow ADR-032 / 5.6: the displayed episode is the payload
``episode`` (never incremented locally). A missing/decreasing ``episode`` or a
``seq`` regression is treated as an implicit reset. Explicit ``reset`` packets
clear per-episode metrics and the trail; the first valid packet only
initialises state and never writes a reset log line.
"""

from __future__ import annotations

import math
import os
import time
from collections import deque
from typing import Any, Iterable

from .map_view import TRAIL_MAX, cell_counts, project_cells
from .metrics import compute_danger
from .receiver import Receiver, decode

STALE_AFTER_S = 0.5
LOG_MAX = 12
# ADR-046: bounded time-series history for the TensorBoard-style cards.
HISTORY_WINDOW_S = 60.0
HISTORY_MAX_POINTS = 1200  # 15Hz * 60s + margin; time window is the real bound
HISTORY_KEYS = ("danger", "entropy", "value", "move_probs", "roll_probs")


def _ts() -> str:
    return time.strftime("[%H:%M:%S]")


class ConsoleState:
    """Accumulates telemetry into per-episode metrics and a world-space trail."""

    def __init__(self) -> None:
        self.initialized = False
        self.episode = 0
        self.reset_t = 0.0
        self.steps = 0
        self.reward = 0.0
        self.damage = 0.0
        self.deaths = 0
        self.hp = 0.0
        self.max_hp = 0.0
        self.hp_prev: float | None = None
        self.death_count = 0
        self.enemies = 0
        self.bullets = 0
        self.danger = 0.0
        self.last_policy: dict[str, Any] | None = None
        # ADR-046: (t, value) samples, each series keeps its own timestamps.
        # danger is sampled at 15Hz; policy series at ~1.5Hz. No resampling.
        self.history: dict[str, deque[tuple[float, Any]]] = {
            key: deque(maxlen=HISTORY_MAX_POINTS) for key in HISTORY_KEYS
        }
        self.seq_gap = 0
        self.prev_seq: int | None = None
        self.trail: deque[tuple[float, float]] = deque(maxlen=TRAIL_MAX)
        self.last_payload: dict[str, Any] | None = None
        self.last_valid_recv: float | None = None
        self.logs: deque[str] = deque(maxlen=LOG_MAX)
        self.received = 0
        self.valid = 0
        self.bad = 0
        self.bad_reasons: dict[str, int] = {}
        self._packet_times: deque[float] = deque()
        self.last_reset: dict[str, Any] | None = None
        # ADR-049: additive telemetry run_kind (train/eval/replay/None) and
        # whether this console launched the active training process.
        self.run_kind: str | None = None
        self.local_train_active = False
        self.replay_mode = False
        # ADR-049: P4 control-strip view model, injected by ConsoleApp.
        self.controls: dict[str, Any] = {}

    # ------------------------------------------------------------------
    # packet handling
    # ------------------------------------------------------------------
    def handle(self, payload: dict[str, Any]) -> None:
        """Apply one decoded payload to the state (valid packet)."""
        # ADR-049: old payloads (no run_kind) deliberately clear the label so
        # they are shown as "external live", never as "train: external".
        # During replay the controller owns the label instead.
        if not self.replay_mode:
            kind = payload.get("run_kind")
            self.run_kind = kind if kind in ("train", "eval", "replay") else None
        self.valid += 1
        now = time.monotonic()
        self.last_valid_recv = now
        self._packet_times.append(now)
        while self._packet_times and now - self._packet_times[0] > 1.0:
            self._packet_times.popleft()

        t = float(payload.get("t", 0.0) or 0.0)
        seq_raw = payload.get("seq")
        seq = int(seq_raw) if isinstance(seq_raw, (int, float)) else None
        ep_raw = payload.get("episode")
        ep = int(ep_raw) if isinstance(ep_raw, (int, float)) else None
        ptype = payload.get("type")
        info = payload.get("info") or {}
        dc_raw = info.get("death_count", 0)
        dc = int(dc_raw) if isinstance(dc_raw, (int, float)) else 0

        if not self.initialized:
            # First valid packet: initialise episode/reset_t and empty trail
            # only. No reset log line (5.6-B).
            self.initialized = True
            self.episode = ep if ep is not None else 0
            self.reset_t = t
            self.prev_seq = seq
            self.death_count = dc
            self.trail.clear()
            self._sync_hp(payload)
            if ptype == "reset":
                self._clear_episode()
            elif ptype == "step":
                self._apply_step(payload, t, seq, dc)
        elif ptype == "reset":
            # Explicit reset wins over implicit detection (its episode may be new).
            self._do_reset(payload, t, seq, ep, dc, implicit=False)
        else:
            # A step packet normally repeats the current episode (every
            # pack_step carries it), so only a *change* indicates a reset we
            # did not see as a dedicated reset datagram. See 5.6 CHANGELOG-1.
            implicit = (
                ep is None
                or ep != self.episode
                or (seq is not None and self.prev_seq is not None
                    and seq < self.prev_seq)
            )
            if implicit:
                self._do_reset(payload, t, seq, ep, dc, implicit=True)
            else:
                self._apply_step(payload, t, seq, dc)

        # ADR-046: sample history exactly once per step payload, after all
        # state transitions. Reset frames clear history and are not sampled.
        if ptype == "step" and self.initialized:
            self._append_history(t, payload.get("policy"))

    def _append_history(self, t: float, policy_frame: dict[str, Any] | None) -> None:
        """ADR-046: sample danger every step, policy only on policy frames.

        ``policy_frame`` is the raw field from *this* payload, not the latched
        display value; otherwise the latch would inflate the 1.5Hz series to
        15Hz. A policy frame with ``valid=false`` is recorded as a failure
        point only if it carries finite numbers, which the probe guarantees.
        """
        self.history["danger"].append((t, self.danger))
        if isinstance(policy_frame, dict):
            snap = self._policy_snapshot()
            self.history["entropy"].append((t, snap["entropy"]))
            self.history["value"].append((t, snap["value"]))
            self.history["move_probs"].append((t, snap["move_probs"]))
            self.history["roll_probs"].append((t, snap["roll_probs"]))
        # Slide the 60s window; each series is bounded by its own timestamps.
        for series in self.history.values():
            while series and t - series[0][0] > HISTORY_WINDOW_S:
                series.popleft()

    def _sync_hp(self, payload: dict[str, Any]) -> None:
        player = payload.get("player") or {}
        hp_raw = player.get("hp", 0.0)
        mhp_raw = player.get("max_hp", 0.0)
        self.hp = float(hp_raw) if isinstance(hp_raw, (int, float)) else 0.0
        self.max_hp = float(mhp_raw) if isinstance(mhp_raw, (int, float)) else 0.0
        self.enemies = len(payload.get("enemies") or [])
        self.bullets = len(payload.get("projectiles") or [])
        self.danger = compute_danger(payload)
        raw_policy = payload.get("policy")
        # ADR-046 latch: only replace on a real policy frame; a missing field
        # in the same episode keeps the last valid value (no per-frame flicker).
        if isinstance(raw_policy, dict):
            self.last_policy = raw_policy
        self.last_payload = payload

    def _clear_episode(self) -> None:
        """Clear per-episode metrics. ``hp_prev`` is explicitly reset to None."""
        self.steps = 0
        self.reward = 0.0
        self.damage = 0.0
        self.deaths = 0
        self.hp_prev = None
        self.danger = 0.0
        self.last_policy = None
        self.seq_gap = 0
        self.trail.clear()
        # ADR-046: history never crosses episode boundaries.
        for series in self.history.values():
            series.clear()

    def _do_reset(
        self,
        payload: dict[str, Any],
        t: float,
        seq: int | None,
        ep: int | None,
        dc: int,
        implicit: bool,
    ) -> None:
        ep_before = self.episode
        traj_before = len(self.trail)
        self._clear_episode()
        if ep is not None:
            self.episode = ep
        self.reset_t = t
        self.prev_seq = seq
        self.death_count = dc
        self._sync_hp(payload)
        tag = "implicit" if implicit else "reset"
        line = f"{_ts()} {tag} episode={self.episode}"
        if implicit:
            line += f" (was {ep_before})"
        self.logs.append(line)
        self.last_reset = {
            "ep_before": ep_before,
            "ep_after": self.episode,
            "traj_before": traj_before,
            "traj_after": len(self.trail),
            "log_line": True,
            "implicit": implicit,
        }

    def _apply_step(
        self,
        payload: dict[str, Any],
        t: float,
        seq: int | None,
        dc: int,
    ) -> None:
        self.steps += 1
        try:
            self.reward += float(payload.get("reward", 0.0) or 0.0)
        except (TypeError, ValueError):
            pass
        if dc > self.death_count:
            self.deaths += dc - self.death_count
        self.death_count = dc

        if seq is not None:
            if self.prev_seq is not None and seq > self.prev_seq + 1:
                self.seq_gap += seq - self.prev_seq - 1
            self.prev_seq = seq

        self._sync_hp(payload)
        if self.hp_prev is not None:
            delta = self.hp_prev - self.hp
            if delta > 0:
                self.damage += delta
        self.hp_prev = self.hp

        player = payload.get("player") or {}
        x_raw = player.get("x", 0.0)
        y_raw = player.get("y", 0.0)
        x = float(x_raw) if isinstance(x_raw, (int, float)) else 0.0
        y = float(y_raw) if isinstance(y_raw, (int, float)) else 0.0
        self.trail.append((x, y))

    # ------------------------------------------------------------------
    # introspection
    # ------------------------------------------------------------------
    # -- ADR-049 replay state isolation --------------------------------
    def reset_session(self) -> None:
        """Clear every episode/live field; keep logs and the control view."""
        self.initialized = False
        self.episode = 0
        self.reset_t = 0.0
        self.steps = 0
        self.reward = 0.0
        self.damage = 0.0
        self.deaths = 0
        self.hp = 0.0
        self.max_hp = 0.0
        self.hp_prev = None
        self.death_count = 0
        self.enemies = 0
        self.bullets = 0
        self.danger = 0.0
        self.last_policy = None
        for series in self.history.values():
            series.clear()
        self.seq_gap = 0
        self.prev_seq = None
        self.trail.clear()
        self.last_payload = None
        self.last_valid_recv = None
        self.received = 0
        self.valid = 0
        self.bad = 0
        self.bad_reasons.clear()
        self._packet_times.clear()
        self.last_reset = None
        self.run_kind = None

    @property
    def age(self) -> float | None:
        if self.replay_mode:
            # ADR-049: replay uses a virtual clock; old sent_at must not make
            # the panel look stale while frames are being replayed.
            return 0.0
        if self.last_valid_recv is None:
            return None
        return time.monotonic() - self.last_valid_recv

    @property
    def status(self) -> str:
        age = self.age
        if age is None:
            return "no-data"
        return "live" if age <= STALE_AFTER_S else "stale"

    @property
    def activity(self) -> str:
        """ADR-049: never call an untagged or eval stream "train: external"."""
        if self.replay_mode:
            return "replay"
        if self.run_kind == "train":
            return "train: local" if self.local_train_active else "train: external"
        if self.run_kind == "eval":
            return "eval: external"
        if self.run_kind == "replay":
            return "replay"
        return "external live" if self.status == "live" else "idle"

    def _policy_snapshot(self) -> dict[str, Any]:
        """ADR-045: stable view even when the payload has no policy field."""
        policy = self.last_policy or {}

        def number(key: str) -> float:
            try:
                value = float(policy.get(key, 0.0))
            except (TypeError, ValueError):
                return 0.0
            return value if math.isfinite(value) else 0.0

        def probs(key: str, size: int) -> list[float]:
            raw = policy.get(key) or []
            if not isinstance(raw, (list, tuple)):
                return [0.0] * size
            out = []
            for index in range(size):
                try:
                    value = float(raw[index])
                except (IndexError, TypeError, ValueError):
                    value = 0.0
                out.append(round(max(0.0, min(1.0, value)), 4)
                           if math.isfinite(value) else 0.0)
            return out

        return {
            "valid": bool(policy.get("valid", False)),
            "entropy": round(number("entropy"), 4),
            "value": round(number("value"), 4),
            "move_probs": probs("move_probs", 9),
            "roll_probs": probs("roll_probs", 2),
            "reason": policy.get("reason"),
        }

    def snapshot(self) -> dict[str, Any]:
        """Public stats view (also the seed of the evidence JSON)."""
        payload = self.last_payload or {}
        channels = cell_counts(payload) if self.last_payload is not None else {
            "wall": 0, "enemy": 0, "bullet": 0, "player": 0,
        }
        return {
            "episode": self.episode,
            "steps": self.steps,
            "reward": round(self.reward, 4),
            "survival": round(max(0.0, (payload.get("t", 0.0) or 0.0) - self.reset_t), 3)
            if isinstance(payload.get("t", 0.0), (int, float)) else 0.0,
            "hp": round(self.hp, 3),
            "max_hp": round(self.max_hp, 3),
            "damage": round(self.damage, 4),
            "deaths": self.deaths,
            "enemies": self.enemies,
            "bullets": self.bullets,
            "danger": round(self.danger, 1),
            "policy": self._policy_snapshot(),
            "history_counts": {k: len(v) for k, v in self.history.items()},
            "seq_gap": self.seq_gap,
            "packets_per_s": len(self._packet_times),
            "status": self.status,
            "activity": self.activity,
            "controls": dict(self.controls),
            "run_kind": self.run_kind,
            "age": None if self.age is None else round(self.age, 3),
            "trail_len": len(self.trail),
            "channels": channels,
            "logs": list(self.logs),
            "last_reset": self.last_reset,
            "received": self.received,
            "valid": self.valid,
            "bad": self.bad,
            "bad_reasons": dict(self.bad_reasons),
        }


class ConsoleApp:
    """Headless pump for acceptance, or the live Pygame console when not headless."""

    def __init__(
        self,
        udp_port: int = 8767,
        host: str = "127.0.0.1",
        headless: bool = False,
        process: Any | None = None,
        ckpt_root: Any | None = None,
        replay: Any | None = None,
        fps: int = 30,
    ) -> None:
        self.headless = bool(headless)
        self.state = ConsoleState()
        self.receiver = Receiver(port=udp_port, host=host)
        # ADR-049: P4 owns at most one child training process and a model list.
        self.process = process
        self.ckpt_root = ckpt_root
        self.replay = replay
        self.fps = int(fps)
        self._replay_accum = 0.0
        self.models: list[dict[str, Any]] = []
        self.model_index = 0
        self._refresh_models()
        self._clock: Any = None
        self._screen: Any = None
        self._font: Any = None
        self._running = False
        if self.headless:
            # Must be set before any pygame.init() call (5.6-A).
            os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
        else:
            self.receiver.bind()  # OSError -> caller exits 2

    def pump(self, datagrams: Iterable[bytes | dict[str, Any]]) -> dict[str, Any]:
        """Process datagrams with no socket/window; return stats + tick rate."""
        t0 = time.perf_counter()
        ticks = 0
        for dg in datagrams:
            self.state.received += 1
            payload, reason = decode(dg)
            if payload is None:
                self.state.bad += 1
                self.state.bad_reasons[reason] = self.state.bad_reasons.get(reason, 0) + 1
            else:
                self.state.handle(payload)
            ticks += 1
        elapsed = max(time.perf_counter() - t0, 1e-9)
        stats = self.state.snapshot()
        stats["ticks"] = ticks
        stats["ticks_per_s"] = round(ticks / elapsed, 2)
        return stats

    def _feed(self) -> None:
        for payload, reason in self.receiver.drain():
            self.state.received += 1
            if payload is None:
                self.state.bad += 1
                self.state.bad_reasons[reason] = self.state.bad_reasons.get(reason, 0) + 1
                self.state.logs.append(f"{_ts()} bad={reason}")
            else:
                self.state.handle(payload)

    # -- ADR-049 P4 control surface ------------------------------------
    def _refresh_models(self) -> None:
        from .process import list_checkpoints
        self.models = list_checkpoints(self.ckpt_root)
        if self.models:
            self.model_index = min(self.model_index, len(self.models) - 1)
        else:
            self.model_index = 0

    @property
    def selected_model(self) -> dict[str, Any] | None:
        return self.models[self.model_index] if self.models else None

    def start_training(self, timesteps: int = 100_000) -> bool:
        """Start our own child with a run-scoped stop flag; never steal 8765."""
        if self.process is None or self.process.active:
            return False
        model = self.selected_model
        self.process.start(ckpt=model["path"] if model else None,
                           timesteps=timesteps)
        self.state.local_train_active = True
        self.state.logs.append(f"{_ts()} train start run={self.process.run_id}")
        return True

    def stop_training(self) -> bool:
        if self.process is None:
            return False
        ok = self.process.stop()
        if ok:
            self.state.logs.append(f"{_ts()} stop flag written")
        return ok

    def start_replay(self) -> bool:
        """Enter replay with a clean state; the live receiver is gated in run()."""
        if self.replay is None:
            return False
        if self.state.replay_mode:
            self.exit_replay()
            return True
        if not self.replay.load():
            self.state.logs.append(f"{_ts()} replay: no episode JSONL")
            return False
        self.state.reset_session()
        self.state.replay_mode = True
        self.state.run_kind = "replay"
        self._replay_accum = 0.0
        self.state.logs.append(
            f"{_ts()} replay enter {self.replay.episode_path.name}"
        )
        return True

    def exit_replay(self) -> None:
        if self.replay is not None:
            self.replay.unload()
        self.state.replay_mode = False
        self.state.reset_session()
        self.state.logs.append(f"{_ts()} replay exit")

    def replay_key(self, key: str) -> bool:
        if not self.state.replay_mode or self.replay is None:
            return False
        if key == "space":
            self.replay.toggle_pause()
            return True
        if key in ("left", "right"):
            self.replay.seek(-5.0 if key == "left" else 5.0)
            # ADR-049: seeking clears trail / last_policy / history / seq.
            self.state.reset_session()
            self.state.replay_mode = True
            self.state.run_kind = "replay"
            return True
        if key == "escape":
            self.exit_replay()
            return True
        return False

    def sync_replay(self) -> None:
        """Feed one payload per virtual 1/15s frame; never reads UDP."""
        if not self.state.replay_mode or self.replay is None:
            return
        self._replay_accum += 1.0 / max(1, self.fps)
        step_s = 1.0 / max(1.0, self.replay.hz)
        while self._replay_accum >= step_s:
            self._replay_accum -= step_s
            payload = self.replay.next_payload()
            if payload is None:
                break
            self.state.handle(payload)

    def on_key(self, key: str) -> bool:
        """Handle one Pygame key name; headless tests may call this directly."""
        key = key.lower()
        if key == "up":
            self.model_index = max(0, self.model_index - 1)
            return True
        if key == "down":
            self.model_index = (min(len(self.models) - 1, self.model_index + 1)
                                if self.models else 0)
            return True
        if key in ("return", "enter"):
            return self.start_training()
        if key == "s":
            return self.stop_training()
        if key == "r":
            return self.start_replay()
        if key in ("space", "left", "right", "escape"):
            return self.replay_key(key)
        return False

    def sync_controls(self) -> dict[str, Any]:
        """Poll our child (never anyone else's) and refresh the UI view model."""
        self.sync_replay()
        model = self.selected_model
        if self.process is not None:
            was_active = self.state.local_train_active
            status = self.process.poll()
            self.state.local_train_active = self.process.active
            if was_active and not self.process.active:
                self.state.run_kind = None
                entry = self.process.train_stop()
                if entry:
                    self.state.logs.append(
                        f"{_ts()} train stopped ckpt={entry.get('ckpt')}"
                    )
        else:
            status = "idle"
        replaying = bool(self.state.replay_mode and self.replay is not None)
        self.state.controls = {
            "model": model["name"] if model else "--",
            "train_status": status,
            "replay_label": self.replay.label() if replaying else "--",
            "replay_progress": self.replay.progress_text() if replaying else "",
            "replay_progress_frac": self.replay.progress if replaying else None,
        }
        return self.state.controls

    def run(self, fps: int = 30) -> None:
        """Live main loop: drain UDP, render, P4 keyboard controls."""
        if self.headless:
            raise RuntimeError("ConsoleApp(headless=True).run() is not supported; use pump()")
        import pygame
        from .ui import WIDTH, HEIGHT, draw

        pygame.init()
        # ADR-047: window size comes from the single source of truth in ui.py.
        # The old hardcoded (1280, 720) clipped the 1600x900 three-column layout.
        self._screen = pygame.display.set_mode((WIDTH, HEIGHT))
        pygame.display.set_caption("ETG RL Console (P4)")
        self._clock = pygame.time.Clock()
        self._running = True
        try:
            while self._running:
                for event in pygame.event.get():
                    if event.type == pygame.QUIT:
                        self._running = False
                    elif event.type == pygame.KEYDOWN:
                        self.on_key(pygame.key.name(event.key))
                if not self.state.replay_mode:
                    self._feed()
                self.sync_controls()
                draw(self._screen, self.state, self._font)
                pygame.display.flip()
                self._clock.tick(fps)
        finally:
            self.close()

    def close(self) -> None:
        self._running = False
        if self.process is not None:
            self.process.close()  # never kill a child we did not start
        if self.replay is not None:
            self.replay.unload()
        self.receiver.close()
        if not self.headless:
            try:
                import pygame
                pygame.quit()
            except Exception:
                pass
