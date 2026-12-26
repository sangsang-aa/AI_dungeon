"""Gymnasium wrapper for the EtgGym TCP MVP.

The C# plugin owns the room, enemies, and soft reset; observations are the
S2 grid/scalars/rays contract. Reward is dt-based since S3-A (ADR-034).
"""

from __future__ import annotations

import math
import time
from collections import Counter, deque
from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from . import obs as obs_pack
from .ipc import EtgClient, check_shot_velocity, validate_shot_velocity

# S3-A / ADR-034 reward constants. One decision is 1/15 game-second, so a
# 200ms cap is 3 missed decisions; anything beyond that is a fault, not a
# survival reward. near-miss is OFF for the S3-A baseline.
DT_CAP = 3.0 / 15.0  # 0.2 s
# ADR-136: fixed-arena enemy rosters. None (default) keeps the legacy exact
# three-enemy count check; explicit tuples validate the GUID multiset strictly.
BULLET_KIN_GUID = "01972dee89fc4404a5c408d50007dad5"
RED_SHOTGUN_GUID = "128db2f0781141bcb505d8f00f9e4d47"
BULLET_KIN_ROSTER = (BULLET_KIN_GUID,) * 3
RED_SHOTGUN_ROSTER = BULLET_KIN_ROSTER + (RED_SHOTGUN_GUID,)
MIXED_ROSTER = (BULLET_KIN_GUID,) * 2 + (RED_SHOTGUN_GUID,) * 2  # ADR-137: 2 Kin + 2 Red
TWO_RED_ROSTER = (RED_SHOTGUN_GUID,) * 2  # ADR-139: 2 Red only (no Bullet Kin)
NEAR_MISS_WEIGHT = 0.0
NEAR_MISS_STEP_CAP = 0.01
REWARD_MIN, REWARD_MAX = -12.0, 2.0
DEATH_PENALTY = 10.0

# ADR-057 anti-camping: survival dt is only fully earned while the player
# actually moves. MOVE_REF ~= p25 of normal per-decision displacement (0.187
# world units); the square makes near-zero displacement cheap fast. Default
# displacement=None keeps the legacy ADR-034 reward byte-for-byte.
MOVE_REF = 0.20
ANTI_CAMP_POWER = 2

# ADR-058 anti-pacing: the single-step factor above can be gamed by pacing
# back and forth (every step has displacement, net progress ~= 0). The window
# factor instead measures net displacement over PACE_WINDOW decisions, so
# "moved but went nowhere" earns only the floor. Calibrated on 1000-episode
# replay: pacing factor 0.671->0.159, real movement 0.926->1.000, pacing leak 0%.
PACE_WINDOW = 8
PACE_REF = 1.0
PACE_FLOOR = 0.15

# ADR-059 direction coherence: ADR-058 still paid almost full dt for zigzag
# steps whose 8-step net displacement was nonzero. Coherence normalizes the
# net by distance walked, so "moved 2.4m to end 1m away" is much cheaper than
# "walked 1m straight". COH_REF=0.6 separates the replay's middle bucket
# (mean 0.435) from the straight bucket (mean 0.738).
COH_REF = 0.6
COH_FLOOR = 0.25


def coherence_factor(coherence: float | None) -> float:
    """ADR-059: fraction of dt earned for keeping a consistent heading."""
    if coherence is None:
        return 1.0
    value = max(0.0, min(1.0, float(coherence)))
    return float(min(1.0, max(COH_FLOOR, (value / COH_REF) ** 2)))


def window_movement_factor(net_disp: float | None) -> float:
    """ADR-058: fraction of dt earned for net displacement over a window.

    ``None`` (first PACE_WINDOW steps after reset) returns 1.0 so the reward
    is unchanged there. Otherwise ``clamp((net/PACE_REF)^2, PACE_FLOOR, 1)``;
    the floor keeps a small credit for genuine in-place dodging.
    """
    if net_disp is None:
        return 1.0
    net = max(0.0, float(net_disp))
    return float(min(1.0, max(PACE_FLOOR, (net / PACE_REF) ** 2)))


def movement_factor(displacement: float | None) -> float:
    """ADR-057: fraction of dt earned for a step's displacement.

    ``None`` means no displacement information (e.g. the first step after a
    reset) and returns 1.0 so the legacy reward is unchanged there.
    """
    if displacement is None:
        return 1.0
    d = max(0.0, float(displacement))
    return float(min(1.0, (d / MOVE_REF) ** ANTI_CAMP_POWER))


def compute_dt_reward(
    game_time: float,
    prev_game_time: float,
    hp: float,
    prev_hp: float,
    death_delta: int,
    near_miss: int = 0,
    displacement: float | None = None,
    net_disp: float | None = None,
    coherence: float | None = None,
) -> tuple[float, float, bool, float]:
    """Pure reward function (ADR-034 / ADR-057 / ADR-058 / ADR-059).

    Returns ``(reward, dt, dt_clipped, damage)``. ``dt`` is measured in scaled
    game seconds and capped at 200ms; ``dt_clipped`` reports whether the cap
    fired. ADR-057: when ``displacement`` is supplied, dt is multiplied by
    ``movement_factor(displacement)`` so camping a safe corner earns no free
    survival credit. ADR-058: when ``net_disp`` is supplied it takes priority
    and uses ``window_movement_factor(net_disp)`` to defeat back-and-forth
    pacing. ADR-059: when ``coherence`` is supplied, that base factor is
    multiplied by ``coherence_factor(coherence)`` with the ADR-058 floor kept.
    All optional arguments ``None`` keeps the frozen S3-A formula unchanged.
    """
    raw_dt = max(0.0, float(game_time) - float(prev_game_time))
    dt_clipped = raw_dt > DT_CAP + 1e-9
    dt = min(raw_dt, DT_CAP)
    damage = max(0.0, float(prev_hp) - float(hp))
    bonus = (
        min(NEAR_MISS_WEIGHT * int(near_miss), NEAR_MISS_STEP_CAP)
        if NEAR_MISS_WEIGHT > 0.0
        else 0.0
    )
    base_factor = (
        window_movement_factor(net_disp)
        if net_disp is not None
        else movement_factor(displacement)
    )
    factor = (
        max(PACE_FLOOR, base_factor * coherence_factor(coherence))
        if coherence is not None
        else base_factor
    )
    effective_dt = dt * factor
    reward = effective_dt - damage - DEATH_PENALTY * int(death_delta) + bonus
    reward = float(np.clip(reward, REWARD_MIN, REWARD_MAX))
    return reward, dt, dt_clipped, damage


class EtgGymEnv(gym.Env):
    """Single-room Enter the Gungeon environment over localhost TCP.

    The game must already be in the fixed 1-1 arena with 3 Bullet Kin before
    ``reset`` is called. ``reset`` invokes the C# ``SoftReset`` path; it never
    uses ``QuickRestart``.
    """

    metadata = {"render_modes": []}

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        max_episode_seconds: float = 60.0,
        timeout: float = 5.0,
        obs_version: str = "v2",
        strict_arena_reset: bool = False,
        expected_enemy_guids: tuple[str, ...] | None = None,
        reset_red_shotgun: bool | int | None = None,
        shot_velocity: int = 0,
    ) -> None:
        super().__init__()
        validate_shot_velocity(shot_velocity)
        self.shot_velocity = shot_velocity
        self.host = host
        self.port = port
        self.max_episode_seconds = float(max_episode_seconds)
        self.timeout = float(timeout)
        self.strict_arena_reset = strict_arena_reset
        if reset_red_shotgun is not None and not (
                isinstance(reset_red_shotgun, bool)
                or (isinstance(reset_red_shotgun, int) and reset_red_shotgun in (0, 1, 2, 3))):
            raise ValueError("reset_red_shotgun must be 0, 1, 2, 3, bool or None")
        # ADR-136/137: when set, reset requests carry red_shotgun=0/1/2 to pick
        # the per-episode roster (0 = 3 Kin, 1 = 3 Kin + 1 Red, 2 = 2 Kin + 2 Red);
        # None keeps legacy reset payloads byte-identical.
        self.reset_red_shotgun = reset_red_shotgun
        if expected_enemy_guids is not None:
            if isinstance(expected_enemy_guids, str):
                raise ValueError("expected_enemy_guids must be a tuple of GUID strings, not a string")
            expected_enemy_guids = tuple(expected_enemy_guids)
            if not expected_enemy_guids or any(not isinstance(g, str) or not g
                                               for g in expected_enemy_guids):
                raise ValueError("expected_enemy_guids must be a non-empty tuple of GUID strings")
        self.expected_enemy_guids = expected_enemy_guids
        if obs_version not in obs_pack.OBS_VERSIONS:
            raise ValueError(f"unknown obs_version: {obs_version!r}")
        # ADR-075: obs schema selector ("v2" archived default, "v3" relative-position).
        self.obs_version = obs_version

        self.client = EtgClient(host, port, timeout=timeout)
        # ADR-065: when True the C# plugin negotiates read-only human teleop
        # (action.human=1): no forced input is applied, the game's real input
        # drives the player, and human_* additive fields appear in info.
        self.human_teleop = False
        # ADR-070: hybrid takeover (requires human_teleop): policy drives unless
        # the human presses a move key; human overrides per frame.
        self.human_takeover = False

        # ADR-057: previous player world position for anti-camping displacement.
        self._prev_pos: tuple[float, float] | None = None
        # ADR-058: rolling position history (oldest -> newest) for window net
        # displacement. Length PACE_WINDOW+1 so net over PACE_WINDOW decisions
        # is available; reset() seeds it with the spawn position.
        self._pos_history: deque[tuple[float, float]] = deque(maxlen=PACE_WINDOW + 1)

        # ADR-075: observation space depends on obs_version (v2 archived, v3 default
        # for new work: 4-channel grid, 16 scalars, 80 relative ray features).
        self.observation_space = self._obs_space_for(self.obs_version)
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])

        self._start_time = 0.0
        self._prev_hp = 0.0
        self._prev_game_time = 0.0
        self._start_death_count = 0
        self.dt_clipped_steps = 0  # per-episode count; S3-A acceptance requires 0
        self._last_obs: dict[str, Any] | None = None
        # ADR-036: cumulative count of non-finite floats repaired at the IPC
        # boundary. Kept for the whole env lifetime so evidence can assert 0.
        self.nonfinite_obs_fields = 0
        self.nonfinite_obs_fields_step = 0

    def _sanitize_raw(self, raw: dict[str, Any]) -> dict[str, Any]:
        """Replace NaN/Infinity from the C# payload with 0 before any use.

        ADR-036: C# ``F()`` already emits 0.000 at the source, but this is the
        last line of defence for older DLLs / malformed payloads. Sanitizing
        here also keeps UDP and JSONL free of invalid JSON NaN literals.
        """
        count = 0

        def visit(value: Any) -> Any:
            nonlocal count
            if isinstance(value, dict):
                return {key: visit(item) for key, item in value.items()}
            if isinstance(value, list):
                return [visit(item) for item in value]
            if isinstance(value, tuple):
                return tuple(visit(item) for item in value)
            if isinstance(value, (float, np.floating)) and not math.isfinite(float(value)):
                count += 1
                return 0.0
            return value

        clean = visit(raw)
        self.nonfinite_obs_fields_step = count
        self.nonfinite_obs_fields += count
        return clean if isinstance(clean, dict) else raw

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        """Last C# v2 observation dict (public, read-only).

        ADR-030: the telemetry wrapper reads through this accessor instead of
        the private ``_last_obs``. Returns None before the first reset/step.
        """
        return self._last_obs

    @staticmethod
    def _obs_space_for(obs_version: str) -> spaces.Dict:
        if obs_version == "v3":
            return spaces.Dict({
                "grid": spaces.Box(0.0, 1.0,
                                   shape=(obs_pack.V3_GRID_CHANNELS, obs_pack.GRID_SIZE,
                                          obs_pack.GRID_SIZE), dtype=np.float32),
                "scalars": spaces.Box(-1.0, 1.0, shape=(obs_pack.V3_SCALAR_DIM,),
                                      dtype=np.float32),
                "rays": spaces.Box(-1.0, 1.0, shape=(obs_pack.V3_RAYS_DIM,),
                                   dtype=np.float32),
            })
        if obs_version == "v4":
            # ADR-081: env emits the single-frame v4 obs (19 scalars, 104 rays);
            # ThreatTracker appends 4 hurt scalars in the model-input path.
            return spaces.Dict({
                "grid": spaces.Box(0.0, 1.0,
                                   shape=(obs_pack.V3_GRID_CHANNELS, obs_pack.GRID_SIZE,
                                          obs_pack.GRID_SIZE), dtype=np.float32),
                "scalars": spaces.Box(-1.0, 1.0, shape=(obs_pack.V4_SCALAR_DIM,),
                                      dtype=np.float32),
                "rays": spaces.Box(-1.0, 1.0, shape=(obs_pack.V4_RAYS_DIM,),
                                   dtype=np.float32),
            })
        if obs_version == "v4.1":
            # ADR-082: single-frame v4.1 obs (19 scalars unchanged, 112 rays:
            # 12 bullets x 7 + 4 enemies x 7). ThreatTracker still appends 4.
            return spaces.Dict({
                "grid": spaces.Box(0.0, 1.0,
                                   shape=(obs_pack.V3_GRID_CHANNELS, obs_pack.GRID_SIZE,
                                          obs_pack.GRID_SIZE), dtype=np.float32),
                "scalars": spaces.Box(-1.0, 1.0, shape=(obs_pack.V4_SCALAR_DIM,),
                                      dtype=np.float32),
                "rays": spaces.Box(-1.0, 1.0, shape=(obs_pack.V4_1_RAYS_DIM,),
                                   dtype=np.float32),
            })
        return spaces.Dict({
            "grid": spaces.Box(0.0, 1.0, shape=(obs_pack.GRID_CHANNELS, obs_pack.GRID_SIZE,
                                                 obs_pack.GRID_SIZE), dtype=np.float32),
            "scalars": spaces.Box(-1.0, 1.0, shape=(20,), dtype=np.float32),
            "rays": spaces.Box(-1.0, 1.0, shape=(obs_pack.RADAR_CELLS * 4,),
                               dtype=np.float32),
        })

    def set_obs_version(self, version: str) -> None:
        """ADR-075: switch obs schema and rebuild the observation space."""
        if version not in obs_pack.OBS_VERSIONS:
            raise ValueError(f"unknown obs_version: {version!r}")
        self.obs_version = version
        self.observation_space = self._obs_space_for(version)

    def set_human_teleop(self, enabled: bool = True, takeover: bool = False) -> None:
        """ADR-065: opt into C#-side read-only human teleop negotiation.

        ADR-070: ``takeover=True`` additionally enables hybrid DAgger takeover
        (policy drives; human move keys override per frame).
        """
        self.human_teleop = bool(enabled)
        self.human_takeover = bool(enabled) and bool(takeover)

    # ------------------------------------------------------------------
    # Gym API
    # ------------------------------------------------------------------
    def _request_reset(self, deadline: float) -> dict[str, Any]:
        kwargs: dict[str, Any] = dict(
            move=0, aim=0, shoot=0, roll=0, reload_=0, interact=0, reset=1,
            human=1 if self.human_teleop else 0,
            takeover=1 if self.human_takeover else 0,
        )
        if self.reset_red_shotgun is not None:
            kwargs["red_shotgun"] = int(self.reset_red_shotgun)
        if self.shot_velocity:
            kwargs["shot_velocity"] = self.shot_velocity
        request = self.client.send_action(**kwargs)
        raw: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            raw = self._sanitize_raw(self._recv_obs())
            if int(raw.get("reset_ack_seq", -1)) >= int(request["seq"]):
                break

        if raw is None or int(raw.get("reset_ack_seq", -1)) < int(request["seq"]):
            raise RuntimeError("timed out waiting for C# reset acknowledgement")
        if self.strict_arena_reset and (
            raw["reset_ack_seq"] != request["seq"] or raw.get("last_action_seq") != request["seq"]
        ):
            raise RuntimeError("Unexpected action or acknowledgement during arena reset")
        check_shot_velocity(raw, self.shot_velocity)
        if not bool(raw.get("reset_ok", False)):
            raise RuntimeError(
                "C# soft reset failed; ensure the game is in the fixed 1-1 arena "
                "and the plugin has DeathGuard/SoftReset available"
            )
        return raw

    def _arena_start(self, raw: dict[str, Any], deadline: float) -> tuple[dict[str, Any], float]:
        # ADR-092: healing does not stop the game's post-hit coroutine. ADR-135:
        # a soft reset does not end an active dodge roll either. Let both end
        # outside the episode, verify every wait frame's acknowledgement/clock,
        # then issue exactly one more reset and validate its final ack/start.
        wait = 0.
        if raw["player"].get("invuln") is True or raw["player"].get("rolling") is True:
            previous_time = float(raw["time"])
            while time.monotonic() < deadline:
                frame = self._sanitize_raw(self._recv_obs())
                check_shot_velocity(frame, self.shot_velocity)
                now = float(frame["time"])
                if (not math.isfinite(now) or not now > previous_time
                        or frame.get("last_action_seq") != raw["reset_ack_seq"]
                        or frame.get("reset_ack_seq") != raw["reset_ack_seq"]):
                    raise RuntimeError("Invalid observation during reset wait")
                previous_time = now
                fp = frame["player"]
                if fp.get("invuln") is False and fp.get("rolling") is False:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Timed out during reset wait")
                    wait = now - float(raw["time"])
                    raw = self._request_reset(deadline)
                    break
            else:
                raise RuntimeError(
                    "Timed out waiting for post-hit invulnerability or rolling to end")

        p, room, shots = raw["player"], raw["room"], raw["projectiles"]
        if not (p.get("invuln") is False and p.get("rolling") is False
                and p["hp"] == p["max_hp"] == 3 and room["fixed"] and room["escape_count"] == 0
                and self._enemy_roster_ok(room) and shots["count"] == 0 and not shots["items"]):
            raise RuntimeError("Invalid fixed arena start after soft reset")
        return raw, wait

    def _enemy_roster_ok(self, room: dict[str, Any]) -> bool:
        """ADR-136: legacy default checks count==3; configured roster checks GUIDs."""
        enemies = room["enemies"]
        if self.expected_enemy_guids is None:
            return len(enemies) == 3
        actual = Counter(str(e.get("guid", "")) for e in enemies)
        return actual == Counter(self.expected_enemy_guids)

    def reset(self, *, seed: int | None = None, options: dict | None = None):
        super().reset(seed=seed)
        self._ensure_connected()
        deadline = time.monotonic() + self.timeout
        raw = self._request_reset(deadline)
        if self.strict_arena_reset:
            raw, wait = self._arena_start(raw, deadline)

        self._start_time = float(raw.get("time", 0.0))
        self._prev_game_time = self._start_time
        self._prev_hp = float(raw.get("player", {}).get("hp", 0.0))
        start_player = raw.get("player") or {}
        # ADR-057: seed position so the first step has a real displacement; if
        # x/y are absent we leave it None and the step falls back to factor=1.
        if "x" in start_player and "y" in start_player:
            self._prev_pos = (
                float(start_player["x"]), float(start_player["y"])
            )
            # ADR-058: seed window history with spawn; net over PACE_WINDOW
            # decisions becomes available from step PACE_WINDOW onward.
            self._pos_history.clear()
            self._pos_history.append(self._prev_pos)
        else:
            self._prev_pos = None
            self._pos_history.clear()
        self._start_death_count = int((raw.get("events") or {}).get("death_count", 0))
        self.dt_clipped_steps = 0
        self._last_obs = raw
        info = self._info(
            raw, dt=0.0, dt_clipped=False, death_delta=0, near_miss=0,
            episode_reason="reset", dt_clipped_steps=self.dt_clipped_steps,
            nonfinite_obs_fields=self.nonfinite_obs_fields,
            nonfinite_obs_fields_step=self.nonfinite_obs_fields_step,
        )
        if self.strict_arena_reset:
            info["reset_wait_s"] = wait
        return self._pack_obs(raw), info

    def step(self, action):
        action = np.asarray(action, dtype=np.int64)
        if action.shape != (6,):
            raise ValueError(f"expected 6 action values, got shape {action.shape}")
        if not self.action_space.contains(action):
            raise ValueError(f"action {action.tolist()} is outside {self.action_space}")

        self._ensure_connected()
        request = self.client.send_action(
            move=int(action[0]),
            aim=int(action[1]),
            shoot=int(action[2]),
            roll=int(action[3]),
            reload_=int(action[4]),
            interact=int(action[5]),
            human=1 if self.human_teleop else 0,
            takeover=1 if self.human_takeover else 0,
        )
        raw = self._sanitize_raw(self._wait_for_action(int(request["seq"])))
        check_shot_velocity(raw, self.shot_velocity)
        self._last_obs = raw

        obs = self._pack_obs(raw)
        hp = float(raw.get("player", {}).get("hp", 0.0))
        events = raw.get("events") or {}
        death_count = int(events.get("death_count", 0))
        death_delta = max(0, death_count - self._start_death_count)

        # S3-A dt reward (ADR-034) + ADR-057 anti-camping: survival scales with
        # scaled GAME time, but only fully counts while the player moves. A
        # static safe corner therefore earns ~0 dt instead of free credit.
        game_time = float(raw.get("time", 0.0))
        player = raw.get("player") or {}
        cur_pos: tuple[float, float] | None = (
            (float(player["x"]), float(player["y"]))
            if "x" in player and "y" in player else None
        )
        displacement: float | None = None
        if cur_pos is not None and self._prev_pos is not None:
            displacement = math.hypot(
                cur_pos[0] - self._prev_pos[0], cur_pos[1] - self._prev_pos[1]
            )
        # ADR-058: append current position, then net displacement over the
        # PACE_WINDOW-decision window = distance from oldest retained position
        # to current. Only valid once the window is full (first PACE_WINDOW
        # steps keep legacy factor=1).
        if cur_pos is not None:
            self._pos_history.append(cur_pos)
        net_disp: float | None = None
        coherence: float | None = None
        if cur_pos is not None and len(self._pos_history) >= PACE_WINDOW + 1:
            oldest = self._pos_history[0]
            net_disp = math.hypot(cur_pos[0] - oldest[0], cur_pos[1] - oldest[1])
            # ADR-059: path efficiency over the same 8 decisions. Zero-length
            # steps count as zero heading so pushing into a wall cannot earn
            # coherence credit just because the action run is long.
            history = list(self._pos_history)
            sum_x = 0.0
            sum_y = 0.0
            for start, end in zip(history[:-1], history[1:]):
                dx = end[0] - start[0]
                dy = end[1] - start[1]
                mag = math.hypot(dx, dy)
                if mag > 1e-9:
                    sum_x += dx / mag
                    sum_y += dy / mag
            coherence = math.hypot(sum_x, sum_y) / PACE_WINDOW
        reward, dt, dt_clipped, damage = compute_dt_reward(
            game_time=game_time,
            prev_game_time=self._prev_game_time,
            hp=hp,
            prev_hp=self._prev_hp,
            death_delta=death_delta,
            near_miss=0,
            displacement=displacement,
            net_disp=net_disp,
            coherence=coherence,
        )
        move_factor = movement_factor(displacement)
        window_factor = window_movement_factor(net_disp)
        coh_factor = coherence_factor(coherence)
        # ADR-059: apply the same factor used by compute_dt_reward. Before the
        # window fills, coherence is None and this is ADR-058 behavior.
        effective_factor = (
            max(PACE_FLOOR, window_factor * coh_factor)
            if coherence is not None
            else (window_factor if net_disp is not None else move_factor)
        )
        if dt_clipped:
            self.dt_clipped_steps += 1
        self._prev_hp = hp
        self._prev_game_time = game_time
        self._prev_pos = cur_pos

        terminated = bool(death_delta > 0)
        truncated = bool(
            self.max_episode_seconds > 0.0
            and game_time - self._start_time >= self.max_episode_seconds
        )
        reason = "death" if terminated else ("timeout" if truncated else "running")
        return obs, float(reward), terminated, truncated, self._info(
            raw,
            dt=dt,
            dt_clipped=dt_clipped,
            death_delta=death_delta,
            near_miss=0,
            damage_taken=damage,
            episode_reason=reason,
            dt_clipped_steps=self.dt_clipped_steps,
            nonfinite_obs_fields=self.nonfinite_obs_fields,
            nonfinite_obs_fields_step=self.nonfinite_obs_fields_step,
            displacement=displacement,
            move_factor=move_factor,
            net_disp_8=net_disp,
            window_factor=window_factor,
            coherence_8=coherence,
            coherence_factor=coh_factor,
            reward_effective_dt=dt * effective_factor,
        )

    def render(self):
        return None

    def close(self):
        self.client.close()

    # ------------------------------------------------------------------
    # TCP helpers
    # ------------------------------------------------------------------
    def _ensure_connected(self) -> None:
        if self.client.sock is None:
            self.client.connect()

    def _recv_obs(self) -> dict[str, Any]:
        try:
            return self.client.recv_obs()
        except (ConnectionError, OSError) as exc:
            raise RuntimeError(f"TCP observation failed: {exc}") from exc

    def _wait_for_action(self, seq: int) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        last: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            raw = self._recv_obs()
            last = raw
            if int(raw.get("last_action_seq", -1)) >= int(seq):
                return raw
        raise RuntimeError(
            f"timed out waiting for action seq={seq}; last obs={None if last is None else last.get('last_action_seq')}"
        )

    # ------------------------------------------------------------------
    # Observation conversion
    # ------------------------------------------------------------------
    def _pack_obs(self, raw: dict[str, Any]) -> dict[str, np.ndarray]:
        return obs_pack.pack_obs(raw, version=self.obs_version)

    @staticmethod
    def _info(
        raw: dict[str, Any],
        dt: float = 0.0,
        dt_clipped: bool = False,
        death_delta: int = 0,
        near_miss: int = 0,
        damage_taken: float = 0.0,
        episode_reason: str = "running",
        dt_clipped_steps: int = 0,
        nonfinite_obs_fields: int = 0,
        nonfinite_obs_fields_step: int = 0,
        displacement: float | None = None,
        move_factor: float = 1.0,
        reward_effective_dt: float = 0.0,
        net_disp_8: float | None = None,
        window_factor: float = 1.0,
        coherence_8: float | None = None,
        coherence_factor: float = 1.0,
    ) -> dict[str, Any]:
        # ADR-051: additive arena-membership evidence. `fixed`/`escape_count`
        # are optional C# fields (schema stays version=2). When absent we mark
        # escape_source="unavailable" so eval cannot pass on an old DLL.
        room = raw.get("room") or {}
        has_fixed = "fixed" in room
        has_escape = "escape_count" in room
        if has_fixed and has_escape:
            escape_source = "additive"
            arena_fixed = bool(room.get("fixed", False))
            arena_escape_count = int(room.get("escape_count", 0))
        else:
            escape_source = "unavailable"
            arena_fixed = bool(room.get("fixed", False)) if has_fixed else False
            arena_escape_count = -1  # sentinel: not reported by this DLL
        result = {
            "seq": int(raw.get("seq", -1)),
            "game_time": float(raw.get("time", 0.0)),
            "last_action_seq": int(raw.get("last_action_seq", -1)),
            "reset_ack_seq": int(raw.get("reset_ack_seq", -1)),
            "reset_ok": bool(raw.get("reset_ok", False)),
            "death_count": int((raw.get("events") or {}).get("death_count", 0)),
            "death_delta": int(death_delta),
            "dt": float(dt),
            "dt_clipped": bool(dt_clipped),
            "dt_clipped_steps": int(dt_clipped_steps),
            "near_miss": int(near_miss),
            "damage_taken": float(damage_taken),
            "episode_reason": episode_reason,
            "nonfinite_obs_fields": int(nonfinite_obs_fields),
            "nonfinite_obs_fields_step": int(nonfinite_obs_fields_step),
            # ADR-051 additive fields (not part of obs space):
            "fixed": arena_fixed,
            "escape_count": arena_escape_count,
            "escape_source": escape_source,
            # ADR-057 anti-camping evidence (additive, not part of obs space):
            "displacement": (-1.0 if displacement is None else float(displacement)),
            "move_factor": float(move_factor),
            "reward_effective_dt": float(reward_effective_dt),
            # ADR-058 anti-pacing evidence (additive, not part of obs space):
            "net_disp_8": (-1.0 if net_disp_8 is None else float(net_disp_8)),
            "window_factor": float(window_factor),
            # ADR-059 direction coherence evidence (additive only):
            "coherence_8": (-1.0 if coherence_8 is None else float(coherence_8)),
            "coherence_factor": float(coherence_factor),
        }
        # ADR-065: additive human teleop input, only present when the C# plugin
        # negotiated human mode (old payloads stay byte-compatible).
        human = raw.get("human")
        if isinstance(human, dict):
            result["human_active"] = bool(human.get("active", False))
            result["human_move"] = int(human.get("move", 0))
            result["human_x"] = float(human.get("x", 0.0))
            result["human_y"] = float(human.get("y", 0.0))
            result["human_roll"] = int(human.get("roll", 0))
            # ADR-070 additive hybrid/takeover flags (absent on ADR-065 payloads).
            if "hybrid" in human:
                result["human_hybrid"] = bool(human.get("hybrid", False))
            if "takeover" in human:
                result["human_takeover"] = bool(human.get("takeover", False))
        return result
