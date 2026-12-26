"""Unified roll PPO pipeline (ADR-143/144): config, init, trace, rejection, optimize, plan.

Never imports scripts/adr*.py. Uses official stable_baselines3.PPO (whose train and
_setup_model are byte-identical to the old inline subclass) and RollPolicy with
explicit mix/roll_lambda attributes instead of action_net forward hooks.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, perf_counter_ns, sleep
import gc
import hashlib
import json
import math

import numpy as np
import stable_baselines3 as sb3
from stable_baselines3 import PPO
from stable_baselines3.common.buffers import RolloutBuffer
from stable_baselines3.common.logger import Logger
from stable_baselines3.common.utils import configure_logger
import gymnasium as gym
import torch

from .directed import BulletRollScores, DirectedBuffer, LandingScores, RollPolicy
from .dodge import BONUS, MAX_PAID
from .mpc import WIDTH  # noqa: F401 (kept for parity checks)
from .outcome import HORIZON
from .roll_env import FixedRoomRollEnv, TraceClient, Wire, make_roll_env, roster_guids
from .roll_guide import (CP_RISK_HORIZON, CP_SUB_T, CP_T_GRID, CP_W_TIME,
                         choose_guided, score_rolls, threat_bullets)
from .roll_metrics import episode_diagnostics, stop_reason, totals_summary
from .roll_prediction import PROFILE, roll_features
from .temporal import LAGS

ROOT = Path(__file__).resolve().parents[2]
SEED = 20261221
EPISODE_KL = 0.003
ROLL_PRIOR = 0.01
PARAMS = dict(learning_rate=2.5e-5, batch_size=128, n_epochs=3, gamma=1.0, gae_lambda=0.95,
              clip_range=0.1, clip_range_vf=None, normalize_advantage=True, ent_coef=0.0,
              vf_coef=0.5, max_grad_norm=0.5, target_kl=0.003)
PERF_LOG = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log")
RESET_TIMEOUT = repr(RuntimeError("TCP observation failed: timed out"))
EXPECTED_DLL_SHA256 = "d54538208afad7f31c9178e26d26bddbae587039c09de1b3a77d8b0f69d7d5b2"
BC_SOURCE = ROOT / "artifacts/adr111_paired_bc/zero_bc.zip"
BC_REFERENCE = ROOT / "docs/30-reports/adr111-paired-bc.json"
TRAIN = 24
STAGES = ((0, 8, 0.8), (8, 16, 0.4), (16, 24, 0.0))
GUIDE_MODE = "match"
FALLBACK_AVOID_PROB = 0.0


# ---------------------------------------------------------------------------
# JSON / hashing / file helpers
# ---------------------------------------------------------------------------

def load_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def save_new_json(path: Path, data):
    with Path(path).open("x", encoding="utf8") as f:
        json.dump(data, f, indent=2, allow_nan=False)


def write_atomic(path: Path, data):
    tmp = Path(path).with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf8")
    tmp.replace(path)


def read_rows(path: Path):
    with Path(path).open(encoding="utf8") as stream:
        return [json.loads(line) for line in stream]


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@contextmanager
def bounded_capture():
    enabled = gc.isenabled()
    if enabled:
        gc.disable()
    try:
        yield
    finally:
        if enabled:
            gc.enable()


# ---------------------------------------------------------------------------
# Readiness, recoverability, frame checks, checkpoint verification
# ---------------------------------------------------------------------------

def recoverable(error: str) -> bool:
    return error == RESET_TIMEOUT or (error.startswith('RuntimeError("Invalid arena frame:')
                                      and "'dt_clipped': True" in error)


def wait_ready(log: Path, seconds=30):
    deadline = monotonic() + seconds
    start = datetime.now(timezone.utc)
    while monotonic() < deadline:
        with Path(log).open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - 65536))
            lines = stream.read().decode("utf8", errors="replace").splitlines()
        perf = [dict(s.split("=", 1) for s in line.split() if "=" in s)
                for line in lines if "[arena-perf] utc=" in line and " tracked=" in line][-2:]
        now = datetime.now(timezone.utc)
        if len(perf) == 2 and all(
                start <= datetime.fromisoformat(r["utc"]) <= now
                and (now - datetime.fromisoformat(r["utc"])).total_seconds() <= 12
                and r["focus"] == r["paused"] == r["owned"] == "True"
                and r["train"] == "False" and float(r["max_ms"]) < 65
                for r in perf) and int(perf[1]["frame"]) > int(perf[0]["frame"]):
            return perf
        sleep(1)
    return None


def verify_checkpoint(model, path: Path):
    state = np.random.get_state()
    try:
        saved = PPO.load(path, device="cpu")
        assert saved.num_timesteps == model.num_timesteps
        assert all(torch.equal(t, saved.policy.state_dict()[k])
                   for k, t in model.policy.state_dict().items())
        a, b = model.policy.optimizer.state_dict(), saved.policy.optimizer.state_dict()
        assert a["param_groups"] == b["param_groups"] and a["state"].keys() == b["state"].keys()
        for idx, params in a["state"].items():
            assert all(torch.equal(t, b["state"][idx][k]) for k, t in params.items())
    finally:
        np.random.set_state(state)


def frame_ok(raw, expected_enemy_guids=None):
    from collections import Counter
    enemies = raw["room"]["enemies"]
    if expected_enemy_guids is None:
        if len(enemies) != 3:
            raise RuntimeError("Unexpected enemy or projectile count")
    else:
        expected = tuple(expected_enemy_guids)
        if not expected or Counter(str(e.get("guid", "")) for e in enemies) != Counter(expected):
            raise RuntimeError("Unexpected enemy roster")
    if raw["projectiles"]["enemy"] != len(raw["projectiles"]["items"]):
        raise RuntimeError("Unexpected enemy or projectile count")


def step_cap(horizon: float) -> int:
    return max(2001, int(float(horizon) * 15) + 2)


# ---------------------------------------------------------------------------
# Config presets & plan
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RollRunConfig:
    name: str = "adr142"
    train_episodes: int = TRAIN
    seed_offset: int = 15000
    roster: int = 3
    horizon: float = 180.0
    stages: tuple = STAGES                      # (start, end, p_guide)
    # ADR-144-C1 stage table: (start, end, aux_kl_base_budget, aux_kl_mix_budget).
    aux_stages: tuple = ((0, 8, 0.0, 0.0), (8, 16, 0.0, 0.0), (16, 24, 0.0, 0.0))
    guide_mode: str = GUIDE_MODE
    fallback_avoid_prob: float = FALLBACK_AVOID_PROB
    roll_lambda: float = 0.0
    attempt_bonus: float = 0.0
    effective_bonus: float = 0.5
    effective_max_paid: int | None = None
    native_only_bonus: bool = False
    bullet_geometry: bool = False
    aux_lr: float = 1e-3
    aux_max_epochs: int = 20
    # ADR-145: optional continuation init and training-only anti-pin/idle-roll shaping.
    init_from: str | None = None
    init_sha256: str | None = None
    wall_pin_rate: float = 0.0
    idle_roll_penalty: float = 0.0
    idle_roll_max_count: int = 200
    # ADR-146: training-only swept cross-potential * landing-safety reward on native rolls.
    cross_potential_bonus: float = 0.0
    cross_potential_max_paid: int = 10
    independent_settlement: bool = False
    sharpen_moves: bool = True
    credit_at_launch: bool = False

    def __post_init__(self):
        if type(self.credit_at_launch) is not bool or (self.credit_at_launch and
                (not self.independent_settlement or not self.native_only_bonus or self.attempt_bonus)):
            raise ValueError("Launch credit requires independent, native-only effective bonuses")
        if type(self.independent_settlement) is not bool or type(self.sharpen_moves) is not bool:
            raise ValueError("Expected boolean settlement and direction modes")
        if not self.sharpen_moves and self.roll_lambda:
            raise ValueError("Unsharpened sampling requires roll_lambda=0")

    def _sampling_fields(self):
        if self.independent_settlement or not self.sharpen_moves:
            fields = dict(independent_settlement=self.independent_settlement,
                          sharpen_moves=self.sharpen_moves)
            if self.credit_at_launch:
                fields["credit_at_launch"] = True
            return fields
        return {}

    def p_guide_at(self, i: int) -> float:
        if type(i) is not int or not 0 <= i < self.train_episodes:
            raise ValueError(f"Invalid training index: {i}")
        for start, end, pg in self.stages:
            if start <= i < end:
                return float(pg)
        raise AssertionError(f"No stage covers index {i}")

    def aux_budget_at(self, i: int) -> tuple[float, float]:
        for start, end, b_base, b_mix in self.aux_stages:
            if start <= i < end:
                return float(b_base), float(b_mix)
        raise AssertionError(f"No aux stage covers index {i}")

    def episode_p_guide(self, name: str, train: bool) -> float:
        return self.p_guide_at(int(name.replace("train", "")) - 1) if train else 0.0

    def episode_aux_budget(self, name: str, train: bool) -> tuple[float, float]:
        return self.aux_budget_at(int(name.replace("train", "")) - 1) if train else (0.0, 0.0)

    def plan(self):
        for i in range(self.train_episodes + 2):
            train = i < self.train_episodes
            det = (not train) and (i == self.train_episodes)
            name = f"train{i + 1:02d}" if train else ("det1" if det else "sample1")
            yield "redonly", name, SEED + self.seed_offset + i, train, det

    def _cp_setup_fields(self) -> dict:
        if self.cross_potential_bonus <= 0.0:
            return {}
        return dict(cross_potential_bonus=self.cross_potential_bonus,
                    cross_potential_max_paid=self.cross_potential_max_paid,
                    cross_potential_constants=dict(
                        risk_horizon=CP_RISK_HORIZON, t_grid=list(CP_T_GRID),
                        w_time=list(CP_W_TIME), sub_t=list(CP_SUB_T)))

    def setup_dict(self):
        return dict(config_name=self.name, train_episodes=self.train_episodes,
                    seed_offset=self.seed_offset, roster=self.roster, horizon=self.horizon,
                    stages=list(map(list, self.stages)), aux_stages=list(map(list, self.aux_stages)),
                    guide_mode=self.guide_mode, fallback_avoid_prob=self.fallback_avoid_prob,
                    roll_lambda=self.roll_lambda, attempt_bonus=self.attempt_bonus,
                    effective_bonus=self.effective_bonus, effective_max_paid=self.effective_max_paid,
                    native_only_bonus=self.native_only_bonus, bullet_geometry=self.bullet_geometry,
                    aux_lr=self.aux_lr, aux_max_epochs=self.aux_max_epochs,
                    wall_pin_rate=self.wall_pin_rate, idle_roll_penalty=self.idle_roll_penalty,
                    idle_roll_max_count=self.idle_roll_max_count, init_from=self.init_from,
                    init_sha256=self.init_sha256,
                    seed=SEED, sb3_version=sb3.__version__,
                    params=PARAMS, rollout_prior=ROLL_PRIOR, kl_limit=EPISODE_KL,
                    landing_profile=PROFILE, lags=list(LAGS)) | self._cp_setup_fields() | self._sampling_fields()


PRESETS = {
    "adr141": RollRunConfig(name="adr141", effective_bonus=0.02, effective_max_paid=5),
    "adr142": RollRunConfig(name="adr142", effective_bonus=0.5, effective_max_paid=None),
    "adr144": RollRunConfig(name="adr144", effective_bonus=0.5, effective_max_paid=None,
                            native_only_bonus=True, bullet_geometry=True,
                            aux_stages=((0, 8, 0.0015, 0.0018), (8, 16, 0.00075, 0.0009),
                                        (16, 24, 0.0, 0.0)),
                            aux_lr=1e-3, aux_max_epochs=20),
    "adr145": RollRunConfig(
        name="adr145", train_episodes=16, seed_offset=17000,
        stages=((0, 16, 0.0),), aux_stages=((0, 16, 0.0, 0.0),),
        effective_bonus=0.5, effective_max_paid=None, native_only_bonus=True,
        bullet_geometry=True, roll_lambda=0.0, attempt_bonus=0.0,
        init_from="artifacts/adr144_bullet_native_aux/train_20261225_122029/redonly/train24.zip",
        init_sha256="1b68be6dff9b588c5092191e8d8ac6c99362929303973623db62968c7b2137c4",
        wall_pin_rate=0.10, idle_roll_penalty=0.005, idle_roll_max_count=200),
    "adr146": RollRunConfig(
        name="adr146", train_episodes=16, seed_offset=18000,
        stages=((0, 16, 0.0),), aux_stages=((0, 16, 0.0, 0.0),),
        effective_bonus=0.5, effective_max_paid=None, native_only_bonus=True,
        bullet_geometry=True, roll_lambda=0.0, attempt_bonus=0.0,
        init_from="artifacts/adr145_native_consolidation/train_20261225_134335/redonly/train16.zip",
        init_sha256="9f482f03d705763ff21e16f6bbeb9654815ccb65881ed0ba552bc707439e4827",
        wall_pin_rate=0.10, idle_roll_penalty=0.005, idle_roll_max_count=200,
        cross_potential_bonus=0.5, cross_potential_max_paid=10),
}


PRESETS["adr147_mix"] = replace(PRESETS["adr146"], name="adr147_mix", independent_settlement=True)
PRESETS["adr147_base"] = replace(PRESETS["adr147_mix"], name="adr147_base", sharpen_moves=False)
for _arm in ("mix", "base"):
    PRESETS[f"adr148_{_arm}"] = replace(PRESETS[f"adr147_{_arm}"], name=f"adr148_{_arm}",
                                        credit_at_launch=True)


def preset_config(name: str) -> RollRunConfig:
    if name not in PRESETS:
        raise ValueError(f"Unknown preset {name!r}; expected one of {sorted(PRESETS)}")
    return PRESETS[name]


# ---------------------------------------------------------------------------
# Model initialization & loading into RollPolicy
# ---------------------------------------------------------------------------

class FrozenBC:
    """Immutable ADR-111 BC reference used for initialization and integrity checks."""

    def __init__(self):
        reference = json.loads(BC_REFERENCE.read_text(encoding="utf8"))
        self.digest = sha256(BC_SOURCE)
        assert self.digest == reference["zero_sha256"] and reference["seed"] == SEED
        self.bc = PPO.load(BC_SOURCE, device="cpu")
        assert self.bc.num_timesteps == 0 and self.bc.seed == SEED
        assert self.bc.observation_space.shape == (9, 16) and self.bc.action_space.n == 9
        p = self.bc.policy
        assert not p.features_extractor.fixed_penalty
        p.requires_grad_(False)
        p.set_training_mode(False)
        self.initial = {k: v.clone() for k, v in p.state_dict().items()}

    def check(self):
        assert self.digest == sha256(BC_SOURCE)
        assert all(torch.equal(v, self.initial[k]) for k, v in self.bc.policy.state_dict().items())


def build_roll_model(cfg: RollRunConfig, *, bc: FrozenBC | None = None):
    """Create fresh RollPolicy PPO initialized exactly like legacy joint.initialize."""
    torch.set_num_threads(1)
    if bc is None:
        bc = FrozenBC()
    feat_cls = BulletRollScores if cfg.bullet_geometry else LandingScores
    env = make_roll_env(Wire([]), roster=cfg.roster, horizon=cfg.horizon,
                        bullet_geometry=cfg.bullet_geometry)
    model = PPO(RollPolicy, env, device="cpu", seed=SEED, n_steps=512, **PARAMS,
                policy_kwargs=dict(features_extractor_class=feat_cls,
                                   share_features_extractor=False, ortho_init=False,
                                   net_arch=[], features_extractor_kwargs=dict(fixed_penalty=False),
                                   optimizer_kwargs=dict(eps=1e-5)))
    model.set_logger(Logger(None, []))
    policy = model.policy
    actor = bc.bc.policy.pi_features_extractor.state_dict()
    extra = policy.features_extractor.score[0].in_features - 16
    actor["score.0.weight"] = torch.nn.functional.pad(actor["score.0.weight"], (0, extra))
    with torch.no_grad():
        policy.pi_features_extractor.load_state_dict(actor)
        head = policy.action_net
        head.weight.zero_()
        head.weight[:9, :9].copy_(bc.bc.policy.action_net.weight)
        head.bias[:9].copy_(bc.bc.policy.action_net.bias)
        head.bias[9:].fill_(math.log(ROLL_PRIOR / (1. - ROLL_PRIOR)))
    policy.mix, policy.roll_lambda = False, 0.0
    policy.set_training_mode(False)
    assert not model.num_timesteps and not policy.optimizer.state
    assert policy.pi_features_extractor is not policy.vf_features_extractor
    bc.check()
    return model, bc


def build_initial_model(cfg: RollRunConfig, *, bc: FrozenBC | None = None):
    """Shared initial model for run_plan and verify_saved_dir (ADR-145 init_from).

    With cfg.init_from=None this is identical to build_roll_model. Otherwise loads
    policy weights from the sha256-locked checkpoint onto the freshly built policy
    while keeping the fresh, unstepped Adam optimizer.
    """
    model, bc = build_roll_model(cfg, bc=bc)
    if cfg.init_from is not None:
        p = Path(cfg.init_from)
        if not p.is_absolute():
            p = ROOT / p
        if not p.is_file():
            raise FileNotFoundError(f"init_from checkpoint not found: {p}")
        if cfg.init_sha256 is not None and sha256(p) != cfg.init_sha256:
            raise RuntimeError(f"init_from sha256 mismatch: {p}")
        src = PPO.load(str(p), device="cpu")
        model.policy.load_state_dict(src.policy.state_dict())
        model.num_timesteps = 0
        model._n_updates = 0
        model.policy.mix, model.policy.roll_lambda = False, 0.0
        model.policy.set_training_mode(False)
        assert not model.policy.optimizer.state
    return model, bc


def load_roll_weights(path: Path, reference_model, *, freeze=False):
    """Load a saved checkpoint's weights/optimizer into a RollPolicy copy of reference_model.

    For resume we reload from reference_model's exact class architecture by building a fresh
    model via state_dict copy so RollPolicy attributes stay on the instance.
    """
    src = PPO.load(path, device="cpu")
    loaded = build_model_like(reference_model)
    loaded.policy.load_state_dict(src.policy.state_dict())
    loaded.policy.optimizer.load_state_dict(src.policy.optimizer.state_dict())
    loaded.num_timesteps = src.num_timesteps
    loaded._n_updates = getattr(src, "_n_updates", loaded._n_updates)
    loaded._logger = reference_model._logger if reference_model._logger is not None else src._logger
    loaded._current_progress_remaining = 1.0
    loaded.policy.mix, loaded.policy.roll_lambda = False, 0.0
    loaded.policy.set_training_mode(False)
    if freeze:
        loaded.policy.requires_grad_(False)
    return loaded


def build_model_like(ref_model):
    policy = ref_model.policy
    feat_cls = type(policy.features_extractor)
    obs_space = ref_model.observation_space
    # Lightweight unconnected env shell exposing matching spaces (never reset/stepped).
    shell = FixedRoomRollEnv.__new__(FixedRoomRollEnv)
    gym.Env.__init__(shell)
    shell.observation_space = obs_space
    shell.action_space = ref_model.action_space
    shell.close = lambda: None
    model = PPO(RollPolicy, shell, device="cpu", seed=ref_model.seed, n_steps=ref_model.n_steps,
                **PARAMS,
                policy_kwargs=dict(features_extractor_class=feat_cls,
                                   share_features_extractor=False, ortho_init=False, net_arch=[],
                                   features_extractor_kwargs=dict(fixed_penalty=False),
                                   optimizer_kwargs=dict(eps=1e-5)))
    model.set_logger(Logger(None, []))
    return model


# ---------------------------------------------------------------------------
# Forward decision, distribution utilities, verification, GAE buffer
# ---------------------------------------------------------------------------

@torch.no_grad()
def _decision(model, x, det):
    a, value, logp = model.policy(torch.from_numpy(np.asarray(x, dtype=np.float32)[None]),
                                  deterministic=det)
    if not np.isfinite([value.item(), logp.item()]).all():
        raise ValueError("Nonfinite policy output")
    return a[0].tolist(), value.item(), logp.item()


@torch.no_grad()
def decision(model, x, det, lock=0):
    with model.policy.locked([int(lock)]):
        return _decision(model, x, det)


@torch.no_grad()
def probabilities(policy, x, mix, roll_lambda=0.0):
    if not 0. <= roll_lambda < 1.:
        raise ValueError("Invalid roll_lambda")
    prev = (policy.mix, policy.roll_lambda)
    policy.mix, policy.roll_lambda = False, 0.0
    try:
        move, roll = [dist.logits.double().softmax(-1)
                      for dist in policy.get_distribution(x).distribution]
    finally:
        policy.mix, policy.roll_lambda = prev
    if mix:
        sharp = move.pow(6)
        move = .25 * move + .75 * sharp / sharp.sum(-1, keepdim=True)
        if roll_lambda:
            roll = (1. - roll_lambda) * roll + .5 * roll_lambda
    return move, roll


@torch.no_grad()
def verify_distribution(policy, x, actions, mix, locks, roll_lambda=0.0):
    move, roll = probabilities(policy, x, mix, roll_lambda)
    joint = move[:, :, None] * roll
    with policy.mixed(mix, roll_lambda):
        joint[:, 0, 0] = move[:, 0]
        joint[:, 0, 1] = 0
        locked = locks != 0
        joint[locked] = 0
        joint[locked, locks[locked], 0] = 1
        expected = joint[torch.arange(len(x)), actions[:, 0], actions[:, 1]].log()
        with policy.locked(locks):
            v, lp, entropy = policy.evaluate_actions(x, actions)
    torch.testing.assert_close(entropy.double(), -torch.special.xlogy(joint, joint).sum((1, 2)),
                               atol=1e-5, rtol=0)
    error = float((lp - expected).abs().max())
    if not error < 1e-5:
        raise ValueError(f"Joint probability mismatch: {error}")
    return error, v


def _require_complete_episode(rows):
    if len(rows) < 3 or not rows[-1]["terminated"] or any(
            r["truncated"] or (r["terminated"] and i != len(rows) - 1)
            for i, r in enumerate(rows)):
        raise ValueError("A complete single episode is required")


def training_rewards(rows, cfg: RollRunConfig, *, train, bonus, trace):
    """Return a PPO-only timeline. Index zero is the clean reset, never an action."""
    _require_complete_episode(rows)
    rewards = [r["reward"] for r in rows]
    transfers = []
    if not (cfg.credit_at_launch and train and bonus):
        return rewards, transfers
    if len(trace) != len(rows) - 1:
        raise ValueError("Missing decision origins")
    starts, settled = {}, set()
    for i, row in enumerate(rows[1:], 1):
        info = row["info"]
        if info["roll_started"]:
            rid = row["raw"]["events"]["roll"]["id"]
            move, button = row["action"]
            if (rid <= 0 or rid in starts or not button or move not in range(1, 9)
                    or info["roll_direction_locked"]):
                raise ValueError(f"Invalid launch at step {i}")
            starts[rid] = i
        events = info["roll_settlements"]
        paid = info["applied_bonus"]
        if (bool(events) != info["effective_dodge"] or paid != info["candidate_bonus"]
                or paid != sum(e["credit"] for e in events)):
            raise ValueError(f"Inconsistent effective payment at step {i}")
        for e in events:
            rid, amount = e["roll_id"], e["credit"]
            start = starts.get(rid)
            if (start is None or start >= i or rid in settled or row["terminated"]
                    or e["native"] != (trace[start-1] == "native")
                    or amount not in (0., cfg.effective_bonus) or (amount and not e["native"])):
                raise ValueError(f"Invalid settlement for roll {rid} at step {i}")
            settled.add(rid)
            if amount:
                rewards[start] += amount
                transfers.append(dict(roll_id=rid, launch=start, settled=i, amount=amount))
        rewards[i] -= paid
    if not math.isclose(math.fsum(rewards), math.fsum(r["reward"] for r in rows),
                        rel_tol=0, abs_tol=1e-10):
        raise ValueError("Credit transfer changed episode score")
    return rewards, transfers


def build_buffer(model, rows, locks, *, rewards=None):
    _require_complete_episode(rows)
    if rewards is None:
        rewards = [r["reward"] for r in rows]
    if len(rewards) != len(rows) or rewards[0] != 0:
        raise ValueError("Expected one reward per row including a zero reset")
    buf = DirectedBuffer(len(rows) - 1, model.observation_space, model.action_space,
                         device="cpu", gamma=model.gamma, gae_lambda=model.gae_lambda)
    assert buf.gamma == 1. and buf.gae_lambda == .95
    for i, (before, row) in enumerate(zip(rows, rows[1:])):
        buf.add(np.asarray(before["obs"], np.float32), np.array([row["action"]]),
                np.array([rewards[i+1]]), np.array([i == 0]),
                torch.tensor([row["value"]]), torch.tensor([row["logp"]]))
    assert buf.full and buf.episode_starts.sum() == 1
    buf.compute_returns_and_advantage(torch.zeros(1), np.array([True]))
    ret = value = error = 0.
    for i in reversed(range(len(rows) - 1)):
        row = rows[i + 1]
        ret = rewards[i+1] + .05 * value + .95 * ret
        value = row["value"]
        error = max(error, abs(float(buf.returns[i, 0]) - ret),
                    abs(float(buf.advantages[i, 0]) - (ret - value)))
    assert np.isfinite(buf.returns).all() and error < 1e-5
    buf.bind(model.policy, locks)
    return buf, error


# ---------------------------------------------------------------------------
# Guided decision (exact legacy RNG draw sequence)
# ---------------------------------------------------------------------------

def guided_decide(model, x, det, lock, raw, p_guide, guide_mode=GUIDE_MODE,
                  fallback_avoid_prob=FALLBACK_AVOID_PROB, trace=None):
    if not 0.0 <= float(p_guide) <= 1.0:
        raise ValueError(f"Invalid p_guide: {p_guide}")
    cand = None
    if p_guide > 0.0 and float(torch.rand(1).item()) < p_guide:
        cand = choose_guided(raw, lock, guide_mode=guide_mode,
                             fallback_avoid_prob=fallback_avoid_prob)
    if cand is not None:
        move, button, tag = cand
        if lock != 0 or move == 0 or button != 1:
            raise RuntimeError(f"Guide violated controller constraints: {cand}, lock={lock}")
        a = [int(move), int(button)]
        obs = torch.from_numpy(np.asarray(x[None], dtype=np.float32))
        with model.policy.locked([int(lock)]):
            v, lp, _ = model.policy.evaluate_actions(obs, torch.tensor([a], dtype=torch.long))
        value, logp = float(v.item()), float(lp.item())
        if not np.isfinite([value, logp]).all():
            raise ValueError("Nonfinite policy output")
    else:
        tag = "native"
        a, value, logp = decision(model, x, det, lock)
    if trace is not None:
        trace.append(tag)
    return a, value, logp, tag


# ---------------------------------------------------------------------------
# Unified live capture + offline replay (capture saves tape then runs replay)
# ---------------------------------------------------------------------------

def _env_kwargs(cfg: RollRunConfig, bonus: bool):
    return dict(bonus=bonus, directed=True, landing=True, roster=cfg.roster,
                horizon=cfg.horizon, attempt_bonus=cfg.attempt_bonus,
                effective_bonus=cfg.effective_bonus, effective_max_paid=cfg.effective_max_paid,
                native_only_bonus=cfg.native_only_bonus, bullet_geometry=cfg.bullet_geometry,
                wall_pin_rate=cfg.wall_pin_rate, idle_roll_penalty=cfg.idle_roll_penalty,
                idle_roll_max_count=cfg.idle_roll_max_count,
                cross_potential_bonus=cfg.cross_potential_bonus,
                cross_potential_max_paid=cfg.cross_potential_max_paid,
                independent_settlement=cfg.independent_settlement)


def capture_episode(folder: Path, name: str, model, seed, det, mix, bonus, cfg: RollRunConfig,
                    p_guide):
    folder.mkdir(parents=True, exist_ok=False)
    env = make_roll_env(None, **_env_kwargs(cfg, bonus))
    client = env.base.client
    rows, trace = [], []
    a = value = logp = None
    i = 0
    try:
        torch.manual_seed(seed)
        model.policy.mix, model.policy.roll_lambda = bool(mix and cfg.sharpen_moves), float(cfg.roll_lambda)
        model.policy.set_training_mode(False)
        with bounded_capture():
            for i in range(step_cap(cfg.horizon)):
                if i == 0:
                    x, info = env.reset()
                    reset_event = client.events[-1]
                    reset_event["reset_return_ns"] = perf_counter_ns()
                    connection = client.sock
                    reward, done, trunc = 0., False, False
                else:
                    if i == 1:
                        reset_event["decision_start_ns"] = perf_counter_ns()
                    a, value, logp, tag = guided_decide(
                        model, x, det, env.lock, env.last_raw, p_guide,
                        cfg.guide_mode, cfg.fallback_avoid_prob, trace=trace)
                    if i == 1:
                        reset_event["decision_end_ns"] = perf_counter_ns()
                    env.origin_native = (tag == "native")
                    x, reward, done, trunc, info = env.step(a)
                raw = env.last_raw
                frame_ok(raw, expected_enemy_guids=cfg and roster_guids(cfg.roster))
                assert client.sock is connection and not trunc
                rows.append(dict(action=a, value=value, logp=logp, raw=raw, obs=x.tolist(),
                                 reward=reward, info=info, seq=client.seq, terminated=done,
                                 truncated=trunc))
                if done:
                    return
            raise RuntimeError("Missing episode boundary")
    except Exception as exc:
        save_new_json(folder / "failure.json",
                      dict(name=name, step=i, action=a, requested=client.seq, error=repr(exc),
                           raw=env.last_raw))
        raise
    finally:
        client.save(folder / (name + ".wire.jsonl"))
        with (folder / (name + ".jsonl")).open("x", encoding="utf8") as f:
            for row in rows:
                f.write(json.dumps(row, allow_nan=False) + "\n")
        env.close()
        model.policy.mix, model.policy.roll_lambda = False, 0.0


def replay_episode(folder: Path, name: str, model, seed, det, mix, bonus, cfg: RollRunConfig,
                   p_guide):
    rows = read_rows(folder / (name + ".jsonl"))
    wire = Wire(read_rows(folder / (name + ".wire.jsonl")))
    expected = roster_guids(cfg.roster)
    horizon = float(cfg.horizon)
    env = make_roll_env(wire, **_env_kwargs(cfg, bonus))
    locks, trace = [], []
    torch.manual_seed(seed)
    # 'mix' is the historical training flag. Verify the actual sampling law.
    use_mix = bool(mix and cfg.sharpen_moves)
    model.policy.mix, model.policy.roll_lambda = use_mix, float(cfg.roll_lambda)
    model.policy.set_training_mode(False)
    try:
        x, info = env.reset()
        assert rows[0]["action"] is None and not rows[0]["reward"]
        total = survival = credit = loss = pen_total = cp_total = 0.
        for i, r in enumerate(rows):
            if i:
                lock = env.lock
                locks.append(lock)
                raw_now = env.last_raw
                assert raw_now == rows[i - 1]["raw"]
                a, value, lp, tag = guided_decide(model, x, det, lock, raw_now, p_guide,
                                                 cfg.guide_mode, cfg.fallback_avoid_prob,
                                                 trace=trace)
                assert (a, value, lp) == (r["action"], r["value"], r["logp"]), (i, a, r["action"])
                env.origin_native = (tag == "native")
                x, reward, done, trunc, info = env.step(a)
                assert reward == r["reward"] and not trunc and done == r["terminated"]
                total += reward
                survival += info["survival_reward"]
                credit += info["candidate_bonus"]
                loss += info["damage_taken"]
                pen_total += (float(info.get("wall_pin_penalty", 0.0))
                              + float(info.get("idle_roll_penalty", 0.0)))
                cp_total += float(info.get("cross_potential_bonus", 0.0))
                seconds = min(horizon, r["raw"]["time"] - rows[0]["raw"]["time"])
                death = r["raw"]["events"]["death_count"] > rows[0]["raw"]["events"]["death_count"]
                assert abs(survival - (.1 * seconds - loss - 3 * death)) < 1e-7
                assert abs(total - survival - (credit if bonus else 0.)
                           + pen_total - cp_total) < 1e-7
            frame_ok(r["raw"], expected_enemy_guids=expected)
            assert r["raw"] == env.last_raw and r["seq"] == wire.seq
            assert info == r["info"] and not r["truncated"]
            np.testing.assert_array_equal(x, r["obs"])
        wire.finish()
        native_effective = env.native_effective
    finally:
        env.close()
        model.policy.mix, model.policy.roll_lambda = False, 0.0

    rewards, transfers = training_rewards(rows, cfg, train=mix, bonus=bonus, trace=trace)
    buf, gae = build_buffer(model, rows, locks, rewards=rewards)
    a = torch.tensor([r["action"] for r in rows[1:]])
    np.testing.assert_array_equal(buf.actions[:, 0], a.numpy())
    x = torch.from_numpy(buf.observations[:, 0])
    # Exact layout reconstruction check (TemporalArena LAGS + clock + roll geometry).
    expanded = build_expected_obs(rows, cfg.bullet_geometry)
    torch.testing.assert_close(x, expanded, rtol=0, atol=0)

    lk = torch.tensor(locks)
    err, _ = verify_distribution(model.policy, x, a, use_mix, lk, roll_lambda=cfg.roll_lambda)
    with torch.no_grad(), model.policy.mixed(use_mix, cfg.roll_lambda), model.policy.locked(lk):
        vb, lpb, _ = model.policy.evaluate_actions(x, a)
    stored_v = torch.tensor([r["value"] for r in rows[1:]])
    stored_lp = torch.tensor([r["logp"] for r in rows[1:]])
    torch.testing.assert_close(vb.flatten(), stored_v, atol=1e-5, rtol=0)
    batch_logp_abs_err = float((lpb - stored_lp).abs().max())
    if not batch_logp_abs_err < 1e-3:
        raise ValueError(f"Batch vs single logp mismatch too large: {batch_logp_abs_err}")

    mv, rl = probabilities(model.policy, x, use_mix, cfg.roll_lambda)
    jp = mv[:, :, None] * rl
    jp[:, 0, 0] = mv[:, 0]
    jp[:, 0, 1] = 0
    lk_m = lk != 0
    jp[lk_m] = 0
    jp[lk_m, lk[lk_m], 0] = 1
    expected_lp = jp[torch.arange(len(x)), a[:, 0], a[:, 1]].log()
    err = max(err, float((stored_lp - expected_lp).abs().max()),
              float(((lpb - stored_lp).exp() - 1).abs().max()))

    stats = episode_diagnostics(model, rows, det, horizon=horizon)
    if cfg.credit_at_launch:
        stats["credit_transfers"] = transfers
    stats.update(seed=seed, training=bool(mix), deterministic=det, bonus_enabled=bonus,
                 candidate=round(credit, 6), survival=round(survival, 6), gae_error=gae,
                 joint_error=err, p_guide=p_guide, batch_logp_abs_err=batch_logp_abs_err,
                 guide_mode=cfg.guide_mode, fallback_avoid_prob=cfg.fallback_avoid_prob,
                 guide_trace={k: trace.count(k) for k in ("match", "avoid", "native")},
                  native_effective=int(native_effective),
                  injected_effective=int(stats["effective"] - native_effective))
    if cfg.cross_potential_bonus > 0.0:
        assert abs(cp_total - sum(float(r["info"].get("cross_potential_bonus", 0.0))
                                  for r in rows[1:])) < 1e-7
        assert cp_total <= cfg.cross_potential_max_paid * cfg.cross_potential_bonus + 1e-6
        stats["cross_potential_paid"] = round(cp_total, 6)
    return stats, buf, rows


def build_expected_obs(rows, bullet_geometry=False):
    cur = np.stack([np.asarray(r["obs"], np.float32)[:, :16] for r in rows[:-1]])
    parts = [cur]
    for lag in LAGS:
        shifted = np.concatenate([np.repeat(cur[:1], lag, axis=0), cur[:-lag]], axis=0)
        parts.append(cur - shifted)
    clock = np.stack([np.asarray(r["obs"], np.float32)[:, 64:65] for r in rows[:-1]])
    geo = np.stack([roll_features(r["raw"]) for r in rows[:-1]])
    cols = [*parts, clock, geo]
    if bullet_geometry:
        from .roll_guide import bullet_roll_features
        cols.append(np.stack([bullet_roll_features(r["raw"]) for r in rows[:-1]]))
    return torch.from_numpy(np.concatenate(cols, axis=-1))


# ---------------------------------------------------------------------------
# Rejection verification (exact port of coverage.check_rejection semantics)
# ---------------------------------------------------------------------------

def check_rejection(folder: Path, name: str, model, seed, *, det=False, mix=True, bonus=False,
                    cfg: RollRunConfig, p_guide=0.0):
    failure = load_json(folder / "failure.json")
    rows = read_rows(folder / (name + ".jsonl"))
    events = read_rows(folder / (name + ".wire.jsonl"))
    assert failure["name"] == name and len(rows) == failure["step"]
    assert rows and all(not (r["terminated"] or r["truncated"]) for r in rows)
    target = failure["error"]
    chained = target == "RuntimeError('Invalid roll direction, latch or start event')"
    if not (chained or recoverable(target)
            or target.startswith('RuntimeError("Inconsistent transition after seq=')):
        raise RuntimeError(target)
    torch.manual_seed(seed)
    prefix = next(i for i, e in enumerate(events) if e["kind"] == "recv"
                  and e["raw"]["seq"] == rows[-1]["raw"]["seq"]) + 1
    wire = Wire(events if chained else events[:prefix])
    env = make_roll_env(wire, **_env_kwargs(cfg, bonus))
    try:
        model.policy.mix, model.policy.roll_lambda = bool(mix and cfg.sharpen_moves), float(cfg.roll_lambda)
        model.policy.set_training_mode(False)
        x, info = env.reset()
        for i, r in enumerate(rows):
            if i:
                lock = env.lock
                a, v, lp, tag = guided_decide(model, x, det, lock, env.last_raw, p_guide,
                                            cfg.guide_mode, cfg.fallback_avoid_prob)
                assert (a, v, lp) == (r["action"], r["value"], r["logp"])
                env.origin_native = (tag == "native")
                x, reward, done, trunc, info = env.step(a)
                assert reward == r["reward"] and not done and not trunc
            assert info == r["info"] and env.last_raw == r["raw"]
            np.testing.assert_array_equal(x, r["obs"])
        a = guided_decide(model, x, det, env.lock, env.last_raw, p_guide, cfg.guide_mode,
                          cfg.fallback_avoid_prob)[0]
        if chained:
            raise RuntimeError(target)
        assert a == failure["action"]
        wire.finish()
        sent = env.action_6d(a).tolist()
    finally:
        env.close()
        model.policy.mix, model.policy.roll_lambda = False, 0.0
    send, *tail = events[prefix:]
    req = send["request"]
    assert send["kind"] == "send" and not req["reset"]
    assert failure["requested"] == req["seq"] == rows[-1]["seq"] + 1
    assert sent == [req[k] for k in ("move", "aim", "shoot", "roll", "reload", "interact")]
    if target == RESET_TIMEOUT:
        assert len(tail) == 1 and tail[0]["kind"] == "read_error"
        assert tail[0]["error"] == "TimeoutError('timed out')" and failure["raw"] == rows[-1]["raw"]
        return "timeout"
    last = rows[-1]["raw"]
    for e in tail[:-1]:
        assert e["status"] == "old" and e["raw"]["last_action_seq"] == last["last_action_seq"]
    final = tail[-1]
    raw = final["raw"]
    assert final["status"] == "match" and raw == failure["raw"]
    assert raw["last_action_seq"] == req["seq"] and raw["reset_ack_seq"] == last["reset_ack_seq"]
    frame_ok(raw, expected_enemy_guids=roster_guids(cfg.roster))
    assert raw["room"]["fixed"] and not raw["room"]["escape_count"]
    if "'dt_clipped': True" in target:
        assert raw["time"] - last["time"] > .2
        return "clock"
    assert raw["seq"] > last["seq"] + 1
    return "gap"


# ---------------------------------------------------------------------------
# Optimization (PPO + optional native-distribution auxiliary supervision)
# ---------------------------------------------------------------------------

def opportunity_samples(rows, locks):
    """Deterministic DAgger targets on executable geometric good-match states."""
    obs_list, act_list, lock_list = [], [], []
    for i, lock in enumerate(locks):
        if lock != 0:
            continue
        raw = rows[i]["raw"]
        player = raw["player"]
        if (player["dodge_cd"] > 0 or player["rolling"] or player["invuln"]
                or not threat_bullets(raw)):
            continue
        scores = score_rolls(raw)
        good = [m for m, s in scores.items() if s["good_match"]]
        if not good:
            continue
        m_label = min(good, key=lambda m: (scores[m]["wall_loss"], m))
        obs_list.append(np.asarray(rows[i]["obs"], dtype=np.float32))
        act_list.append([int(m_label), 1])
        lock_list.append(0)
    if not obs_list:
        return None
    return (torch.from_numpy(np.stack(obs_list)),
            torch.tensor(act_list, dtype=torch.long),
            torch.tensor(lock_list, dtype=torch.long))


def _aux_kl_pair(ref, cur):
    """Unmasked full-episode KL pair (matches the offline C1 calibration metric)."""
    out = []
    for old, new in zip(ref, cur, strict=True):
        move, roll = [(a * (a.log() - b.log())).sum(-1) for a, b in zip(old, new, strict=True)]
        weighted = (old[0][:, 1:] * roll[:, 1:]).sum(-1)
        out.append(float((move + weighted).mean()))
    return out[0], out[1]


def apply_roll_aux(policy, x_full, xa, m_label, *, lr, max_epochs, budget_base, budget_mix):
    """ADR-144-C1: CE on conditional roll logits only, updating only action_net roll rows.

    Freezing pi_features_extractor and rows 0..8 of action_net leaves move logits exactly
    unchanged. Each epoch measures aux-only base/mix KL against the post-PPO policy and
    rolls back to the last in-budget snapshot once either budget is exceeded.
    Returns (aux_base_kl, aux_mix_kl, done_epochs, mean_loss_at_accepted_or_last).
    """
    if budget_base <= 0.0 or budget_mix <= 0.0 or max_epochs <= 0 or len(xa) == 0:
        return 0.0, 0.0, 0, 0.0
    if not bool((m_label >= 1).all()):
        raise ValueError("Roll label directions must be in 1..8")

    prev_mode = (policy.mix, policy.roll_lambda)
    ref = [probabilities(policy, x_full, mix, 0.0) for mix in (False, True)]
    w0 = policy.action_net.weight.detach()[9:].clone()
    b0 = policy.action_net.bias.detach()[9:].clone()
    w_last, b_last = w0.clone(), b0.clone()
    aux_opt = torch.optim.Adam([policy.action_net.weight, policy.action_net.bias],
                               lr=float(lr), eps=1e-5)
    done_epochs = 0
    loss_vals = []
    policy.set_training_mode(False)
    try:
        for _ in range(int(max_epochs)):
            with torch.no_grad():
                feats = policy.pi_features_extractor(xa)
            z = policy.action_net(feats)
            loss = -torch.nn.functional.logsigmoid(
                z[torch.arange(len(xa)), m_label + 8]).mean()
            aux_opt.zero_grad()
            policy.zero_grad()
            loss.backward()
            with torch.no_grad():
                policy.action_net.weight.grad[:9].zero_()
                policy.action_net.bias.grad[:9].zero_()
            aux_opt.step()
            loss_vals.append(float(loss.item()))
            cur = [probabilities(policy, x_full, mix, 0.0) for mix in (False, True)]
            abkl, amkl = _aux_kl_pair(ref, cur)
            if abkl <= budget_base and amkl <= budget_mix:
                with torch.no_grad():
                    w_last.copy_(policy.action_net.weight[9:])
                    b_last.copy_(policy.action_net.bias[9:])
                done_epochs += 1
            else:
                break
    finally:
        with torch.no_grad():
            policy.action_net.weight[9:].copy_(w_last)
            policy.action_net.bias[9:].copy_(b_last)
        policy.zero_grad(set_to_none=True)
        policy.mix, policy.roll_lambda = prev_mode
        policy.set_training_mode(False)

    final = [probabilities(policy, x_full, mix, 0.0) for mix in (False, True)]
    abkl, amkl = _aux_kl_pair(ref, final)
    assert abkl <= budget_base + 1e-12 and amkl <= budget_mix + 1e-12, (abkl, amkl)
    return abkl, amkl, done_epochs, float(np.mean(loss_vals)) if loss_vals else 0.0


def optimize(model, buf, cfg: RollRunConfig, *, aux_budget=None, aux_samples=None):
    policy = model.policy
    roll_lambda = cfg.roll_lambda
    x = torch.from_numpy(buf.observations[:, 0].copy())
    before = [probabilities(policy, x, mix, roll_lambda) for mix in (False, True)]
    policy.mix, policy.roll_lambda = cfg.sharpen_moves, roll_lambda
    try:
        model.rollout_buffer = buf
        model.batch_size = min(PARAMS["batch_size"], buf.buffer_size)
        while buf.buffer_size % model.batch_size == 1:
            model.batch_size -= 1
        model.num_timesteps += buf.buffer_size
        model.train()
    finally:
        policy.mix, policy.roll_lambda = False, 0.0
    policy.set_training_mode(False)

    aux_result = None
    if aux_budget is not None and aux_samples is not None:
        b_base, b_mix = float(aux_budget[0]), float(aux_budget[1])
        xa, _, _ = aux_samples
        if b_base > 0.0 and b_mix > 0.0 and len(xa) > 0:
            m_label = aux_samples[1][:, 0].long()
            aux_result = apply_roll_aux(
                policy, x, xa, m_label, lr=cfg.aux_lr, max_epochs=cfg.aux_max_epochs,
                budget_base=b_base, budget_mix=b_mix)

    if not all(torch.isfinite(v).all() for v in policy.parameters()):
        raise RuntimeError("Nonfinite policy update")
    after = [probabilities(policy, x, mix, roll_lambda) for mix in (False, True)]

    def kl(old, new):
        move, roll = [(a * (a.log() - b.log())).sum(-1) for a, b in zip(old, new, strict=True)]
        weighted = (old[0][:, 1:] * roll[:, 1:]).sum(-1)
        return float(((move + weighted) * torch.as_tensor(buf.locks == 0)).mean())

    base_kl, mix_kl = [kl(old, new) for old, new in zip(before, after, strict=True)]
    move_delta, roll_delta = [float((a - b).abs().max()) for a, b in zip(before[0], after[0])]
    with torch.no_grad():
        value_delta = float((policy.predict_values(x).flatten()
                             - torch.from_numpy(buf.values.flatten())).abs().max())
    logs = model.logger.name_to_value
    press = after[0][1]
    press = press[:, 1:, 1]
    update = dict(base_kl=base_kl, kl=mix_kl, move_delta=move_delta, roll_delta=roll_delta,
                  value_delta=value_delta, batch_size=model.batch_size,
                  total_steps=model.num_timesteps,
                  optimizer_steps=int(policy.optimizer.state[policy.action_net.weight]["step"]),
                  roll_mean=float(press.mean()), roll_max=float(press.max()),
                  value_loss=float(logs["train/value_loss"]),
                  approx_kl=float(logs["train/approx_kl"]),
                  clip_fraction=float(logs["train/clip_fraction"]),
                  lr=float(logs["train/learning_rate"]))
    if aux_result is not None:
        update["aux_base_kl"], update["aux_mix_kl"], update["aux_epochs_done"], update["aux_loss"] = aux_result
        update["aux_budget_base"] = float(aux_budget[0])
        update["aux_budget_mix"] = float(aux_budget[1])
    if (not np.isfinite([v for v in update.values()]).all() or max(base_kl, mix_kl) > EPISODE_KL
            or min(move_delta, roll_delta, value_delta) <= 0):
        raise RuntimeError(f"Invalid update: {update}")
    return update


# ---------------------------------------------------------------------------
# High-level episode runner, totals and plan loop (resume & offline verify)
# ---------------------------------------------------------------------------

def run_single_episode(base: Path, name: str, arm: str, model, seed, train, det, live: bool,
                       cfg: RollRunConfig, *, max_attempts=4):
    rejected = []
    pg = cfg.episode_p_guide(name, train)
    bonus = bool(train)
    for attempt in range(max_attempts):
        folder = base / name / str(attempt)
        if not folder.exists():
            if not live:
                raise FileNotFoundError(folder)
            if attempt and not wait_ready(PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            print("Collecting", arm, name, attempt, "p_guide", pg, flush=True)
            try:
                capture_episode(folder, name, model, seed, det, train, bonus, cfg, pg)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = check_rejection(folder, name, model, seed, det=det, mix=train,
                                     bonus=bonus, cfg=cfg, p_guide=pg)
            rejected.append(reason)
            print("Rejected", arm, name, attempt, reason, flush=True)
            if attempt + 1 == max_attempts:
                raise RuntimeError(reason)
            continue
        stats, buf, rows = replay_episode(folder, name, model, seed, det, train, bonus, cfg, pg)
        stats["roll_lambda"] = cfg.roll_lambda
        stats["attempt_bonus_rate"] = cfg.attempt_bonus
        stats["effective_bonus"] = cfg.effective_bonus
        stats["effective_max_paid"] = cfg.effective_max_paid
        stats["rejected"] = rejected
        stats["arm"] = arm
        stats["roster"] = cfg.roster
        stats["p_guide"] = pg if train else 0.0
        eligible = stats["native_effective" if cfg.native_only_bonus else "effective"]
        if cfg.effective_max_paid is not None:
            eligible = min(eligible, cfg.effective_max_paid)
        exp_c = round(eligible * cfg.effective_bonus, 6)
        assert abs(stats["candidate"] - exp_c) < 1e-6, (stats["candidate"], exp_c)
        assert abs(sum(float(r["info"]["candidate_bonus"]) for r in rows[1:]) - stats["candidate"]) < 1e-5
        assert all(abs(float(r["info"]["applied_bonus"])
                       - (float(r["info"]["candidate_bonus"]) if bonus else 0.)) < 1e-9
                   for r in rows[1:])
        pen_total = sum(float(r["info"].get("wall_pin_penalty", 0.0))
                        + float(r["info"].get("idle_roll_penalty", 0.0)) for r in rows[1:])
        cp_total = sum(float(r["info"].get("cross_potential_bonus", 0.0)) for r in rows[1:])
        if cfg.cross_potential_bonus > 0.0:
            assert cp_total <= cfg.cross_potential_max_paid * cfg.cross_potential_bonus + 1e-6
            assert abs(stats["cross_potential_paid"] - round(cp_total, 6)) < 1e-5
        assert abs(stats["score"] - stats["survival"] - (stats["candidate"] if bonus else 0.)
                   + pen_total - cp_total) < 1e-5
        assert stats["seconds"] <= cfg.horizon + 1e-6
        return stats, buf, folder
    raise RuntimeError("Retry limit reached")


def find_accepted_folder(name_dir: Path) -> Path:
    for p in sorted(name_dir.iterdir(), key=lambda p: int(p.name)):
        if p.is_dir() and not (p / "failure.json").exists():
            return p
    raise FileNotFoundError(f"No accepted attempt under {name_dir}")


def plan_setup_dict(cfg: RollRunConfig, bc_digest: str) -> dict:
    return dict(models={"redonly": bc_digest}, schedule=list(map(list, cfg.stages)),
                aux_schedule=list(map(list, cfg.aux_stages)), train_bonus=True,
                eval_bonus=False, shuffle_seed_offset=1000, train_episodes=cfg.train_episodes,
                roster=cfg.roster, horizon=cfg.horizon, p_guide_fallback=cfg.fallback_avoid_prob,
                guide_mode=cfg.guide_mode, attempt_bonus_rate=cfg.attempt_bonus,
                roll_lambda=cfg.roll_lambda, effective_bonus=cfg.effective_bonus,
                effective_max_paid=cfg.effective_max_paid,
                native_only_bonus=cfg.native_only_bonus, bullet_geometry=cfg.bullet_geometry,
                aux_lr=cfg.aux_lr, aux_max_epochs=cfg.aux_max_epochs,
                wall_pin_rate=cfg.wall_pin_rate, idle_roll_penalty=cfg.idle_roll_penalty,
                idle_roll_max_count=cfg.idle_roll_max_count, init_from=cfg.init_from,
                init_sha256=cfg.init_sha256,
                seed_offset=cfg.seed_offset, preset=cfg.name) | cfg._cp_setup_fields() | cfg._sampling_fields()


def run_plan(root: Path, cfg: RollRunConfig, live: bool):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    arm = "redonly"
    bc = FrozenBC()
    model, bc = build_initial_model(cfg, bc=bc)
    models = {arm: model}
    games = {arm: {}}
    root = Path(root)
    try:
        if live:
            root.mkdir(parents=True, exist_ok=True)
            if not wait_ready(PERF_LOG, 120):
                raise TimeoutError("Need foreground fixed-room idle pause")
            (root / arm).mkdir(parents=True, exist_ok=True)
        config = plan_setup_dict(cfg, bc.digest)
        if live and not (root / "setup.json").exists():
            save_new_json(root / "setup.json", config)
        assert config == load_json(root / "setup.json")

        for _, name, seed, train, det in cfg.plan():
            base = root / arm
            model = models[arm]
            if name == "det1":
                if model.env is not None:
                    model.env.close()
                model = load_roll_weights(base / f"train{cfg.train_episodes:02d}.zip", model, freeze=True)
                models[arm] = model
            path = base / ((name if train else f"train{cfg.train_episodes:02d}") + ".zip")
            record = base / (name + ".json")
            resumed = record.exists()
            g_stats, buf, folder = run_single_episode(base, name, arm, model, seed, train, det, live, cfg)
            if resumed:
                saved = load_json(record)
                for k, v in saved.items():
                    if k in g_stats:
                        assert g_stats[k] == v, (arm, name, k, g_stats[k], v)
                assert path.exists() and saved["sha256"] == sha256(path)
                g_stats = saved
                if train:
                    if model.env is not None:
                        model.env.close()
                    model = load_roll_weights(path, model)
                    models[arm] = model
            else:
                if train:
                    budget = cfg.episode_aux_budget(name, train)
                    aux_samples = None
                    if budget[0] > 0.0 and budget[1] > 0.0:
                        rows_ok = read_rows(folder / (name + ".jsonl"))
                        aux_samples = opportunity_samples(rows_ok, list(buf.locks))
                    np.random.seed(seed + config["shuffle_seed_offset"])
                    g_stats["update"] = optimize(model, buf, cfg, aux_budget=budget, aux_samples=aux_samples)
                    if live and not path.exists():
                        pending = base / (name + ".pending.zip")
                        model.save(pending)
                        verify_checkpoint(model, pending)
                        pending.rename(path)
                if not path.exists():
                    model.save(path)
                verify_checkpoint(model, path)
                g_stats["sha256"] = sha256(path)
                if not train:
                    assert g_stats["sha256"] == games[arm][f"train{cfg.train_episodes:02d}"]["sha256"]
                if live and not record.exists():
                    save_new_json(record, g_stats)
            bc.check()
            assert load_json(record) == g_stats
            games[arm][name] = g_stats
            if live:
                write_atomic(root / "progress.json", totals_summary(games))
            print(arm, name, g_stats["seconds"], g_stats["damage"], g_stats["starts"],
                  g_stats["matched"], g_stats["effective"], g_stats["flags"], flush=True)
            if train and stop_reason(list(games[arm].values())):
                raise RuntimeError("Persistent severe behavior failures")
        if live:
            assert totals_summary(games) == load_json(root / "progress.json")
        print("Verified", len(list(cfg.plan())), "episodes", flush=True)
    finally:
        for model in models.values():
            if model.env is not None:
                model.env.close()


def find_accepted_folder(name_dir: Path) -> Path:
    for p in sorted(name_dir.iterdir(), key=lambda p: int(p.name)):
        if p.is_dir() and not (p / "failure.json").exists():
            return p
    raise FileNotFoundError(f"No accepted attempt under {name_dir}")


def g_stats_replay_attempt(base, name):
    return int(find_accepted_folder(base / name).name)


def _snapshot_shas(root: Path):
    return {p.relative_to(root).as_posix(): sha256(p)
            for p in sorted(root.rglob("*")) if p.is_file()}


def verify_saved_dir(root: Path, cfg: RollRunConfig):
    """Read-only offline verification of an ADR-141/142-format saved directory.

    Replays every episode with its true pre-update weights using FixedRoomRollEnv +
    RollPolicy + unified loop, checks rejection reasons, saved stats fields, checkpoint
    SHA256 and asserts the entire evidence tree is byte-identical afterwards.
    """
    root = Path(root)
    torch.set_num_threads(1)
    before_shas = _snapshot_shas(root)
    cfg = cfg
    bc = FrozenBC()
    model, bc = build_initial_model(cfg, bc=bc)
    games = {"redonly": {}}
    base = root / "redonly"
    for _, name, seed, train, det in cfg.plan():
        if name == "det1":
            if model.env is not None:
                model.env.close()
            model = load_roll_weights(base / f"train{cfg.train_episodes:02d}.zip", model, freeze=True)
        path = base / ((name if train else f"train{cfg.train_episodes:02d}") + ".zip")
        record = base / (name + ".json")
        saved = load_json(record)
        assert saved["sha256"] == sha256(path), (name, "checkpoint sha mismatch")
        g_stats, buf, folder = run_single_episode(base, name, "redonly", model, seed, train,
                                                  det, False, cfg)
        if train:
            budget = cfg.episode_aux_budget(name, train)
            aux_samples = None
            if budget[0] > 0.0 and budget[1] > 0.0:
                aux_samples = opportunity_samples(read_rows(folder / (name + ".jsonl")),
                                                  list(buf.locks))
            np.random.seed(seed + 1000)
            g_stats["update"] = optimize(model, buf, cfg, aux_budget=budget, aux_samples=aux_samples)
        g_stats["sha256"] = saved["sha256"]
        ref_model = PPO.load(str(path), device="cpu")
        ref_model.set_logger(Logger(None, []))
        for (k1, p1), (k2, p2) in zip(model.policy.state_dict().items(),
                                      ref_model.policy.state_dict().items()):
            assert k1 == k2 and torch.equal(p1, p2), (name, "param mismatch", k1)
        for k, v in saved.items():
            assert k in g_stats, (name, "missing key", k)
            assert g_stats[k] == v, (name, k, g_stats[k], v)
        assert load_json(record) == saved
        bc.check()
        games["redonly"][name] = saved
        if train:
            if model.env is not None:
                model.env.close()
            model = load_roll_weights(path, model)
        print("Verified episode", name, g_stats["seconds"], g_stats["candidate"],
              "native_effective", g_stats["native_effective"], flush=True)
    if (root / "progress.json").exists():
        assert totals_summary(games) == load_json(root / "progress.json"), "progress.json mismatch"
    assert _snapshot_shas(root) == before_shas, "Evidence directory was modified!"
    print("Verified", len(list(cfg.plan())), "episodes read-only", flush=True)
    return totals_summary(games)

