r"""S3-B PPO training entry point (ADR-035).

Game must already be in the fixed 1-1 arena with the F4 layout, and cfg must
have ``[Training] Timescale=2``. This process owns the single TCP client;
the P2 console may attach only to UDP 8767.

Design freeze (docs/20-tasks/S3-ppo.md 2.5):
- ``MultiInputPolicy`` + ``EtgFeaturesExtractor`` on the frozen Dict space.
- 50k chunks on the **same env**; no ``EvalCallback`` second environment.
- After each chunk: 5-episode eval on that env, checkpoint, eval history.
- 100k/500k write fixed-key evidence JSONs; TensorBoard under ``<out>/tb``.
- Ctrl+C / exception saves ``ckpt_interrupt.zip``; ``--resume`` continues
  absolute ``num_timesteps`` (never resets to 0).

``--timesteps`` means *additional* decisions for this invocation. Absolute
checkpoint names continue from a resumed checkpoint.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
import torch as th
from stable_baselines3 import PPO
from stable_baselines3.common.callbacks import BaseCallback, CallbackList
from stable_baselines3.common.monitor import Monitor
from stable_baselines3.common.utils import set_random_seed

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.policies import EtgFeaturesExtractor  # noqa: E402
from etg_gym.policy_probe import HEARTBEAT_PORT, PolicyProbe  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import (  # noqa: E402
    DemoAActionWrapper,
    TelemetryWrapper,
    WallEscapeActionWrapper,
)
from p1_live_wrap import DEFAULT_LOG, tail_log  # noqa: E402
from s3_acceptance import log_evidence  # noqa: E402

# Frozen S3-B hyperparameters (ADR-035 / S3-ppo.md 2.2).
HYPER: dict[str, Any] = {
    "n_steps": 1024,
    "batch_size": 256,
    "learning_rate": 3e-4,
    "gamma": 0.99,
    "gae_lambda": 0.95,
    "clip_range": 0.2,
    "ent_coef": 0.01,
    "n_epochs": 4,
}

MAX_EVAL_STEPS = 2000  # hard guard; normal episode is ~900 steps at 15Hz


class ReconnectWrapper(gym.Wrapper):
    """Outer wrapper: reconnect/reset on TCP loss, and collect flow stats.

    SB3 owns one long-lived VecEnv. If the game side drops the client, the
    learn() call would otherwise crash. Here we close the stale socket, let
    ``EtgGymEnv.reset()`` reconnect, and replay the pending action on the fresh
    episode. A reconnect is counted and surfaced in evidence JSON.
    """

    def __init__(self, env: gym.Env, max_attempts: int = 3) -> None:
        super().__init__(env)
        self.max_attempts = max(1, int(max_attempts))
        self.reconnects = 0
        self.steps = 0
        self.max_step_gap_s = 0.0
        self._last_step_at: float | None = None
        self.last_error: str | None = None

    def _base_env(self) -> gym.Env:
        node: Any = self
        while True:
            inner = getattr(node, "env", None)
            if inner is None:
                return node
            node = inner

    def reset(self, **kwargs):
        result = self.env.reset(**kwargs)
        self._last_step_at = time.perf_counter()
        return result

    def step(self, action):
        now = time.perf_counter()
        if self._last_step_at is not None:
            self.max_step_gap_s = max(self.max_step_gap_s, now - self._last_step_at)
        self._last_step_at = now

        try:
            result = self.env.step(action)
        except RuntimeError as exc:
            self.reconnects += 1
            self.last_error = str(exc)
            for attempt in range(self.max_attempts):
                try:
                    client = getattr(self._base_env(), "client", None)
                    if client is not None:
                        client.close()
                    self.env.reset()
                    result = self.env.step(action)
                    break
                except RuntimeError as retry_exc:
                    self.last_error = str(retry_exc)
                    if attempt + 1 >= self.max_attempts:
                        raise
            else:  # pragma: no cover - loop always breaks or raises
                raise RuntimeError("reconnect loop exited unexpectedly")

            obs, reward, terminated, truncated, info = result
            info = dict(info)
            info["reconnected"] = True
            result = (obs, reward, terminated, truncated, info)

        self.steps += 1
        return result

    def stats(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "steps": self.steps,
            "reconnects": self.reconnects,
            "max_step_gap_s": round(self.max_step_gap_s, 3),
            "last_error": self.last_error,
        }
        # ADR-036: surface the base env's repaired non-finite count so every
        # evidence JSON can assert that the training stream stayed clean.
        base = self._base_env()
        nonfinite = getattr(base, "nonfinite_obs_fields", None)
        if nonfinite is not None:
            result["nonfinite_obs_fields"] = int(nonfinite)
        return result


def build_env(args: argparse.Namespace, out: Path) -> tuple[ReconnectWrapper, PolicyProbe]:
    """Assemble the frozen wrapper chain and optional P1/P3 sinks."""
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout)
    telemetry = Telemetry(enabled=not args.no_udp, port=args.udp_port,
                          run_kind="train")
    recorder = SessionRecorder(
        enabled=bool(args.record),
        run_kind="train",
        root=out / "sessions",
        flush_every=100,
        meta={
            "stage": "S3-B",
            "seed": args.seed,
            "timescale": args.timescale,
            "timesteps": args.timesteps,
            "chunk_size": args.chunk_size,
            "resume": str(args.resume) if args.resume else None,
            "no_udp": bool(args.no_udp),
            "move_only": bool(getattr(args, "move_only", False)),  # ADR-055
            "episodes_target": int(getattr(args, "episodes", 0)),  # ADR-055
            # ADR-060/061: diagnostics only; training keeps both off by default.
            "wall_escape": bool(getattr(args, "wall_escape", False)),
            "threat_aware": bool(getattr(args, "threat_aware", False)),
        },
    )
    probe = PolicyProbe(
        every=max(1, int(args.probe_every)),
        port=args.probe_port,
        enabled=not args.no_udp and int(args.probe_every) > 0,
    )
    env = TelemetryWrapper(
        WallEscapeActionWrapper(
            DemoAActionWrapper(base, move_only=args.move_only),
            wall_escape=bool(getattr(args, "wall_escape", False)),  # ADR-060
            threat_aware=bool(getattr(args, "threat_aware", False)),  # ADR-061
        ),
        telemetry=telemetry,
        recorder=recorder,
        policy_probe=probe,
    )
    # SB3 will detect this Monitor through the ReconnectWrapper and will not
    # add a second one. It supplies ep_rew_mean / ep_len_mean to TensorBoard.
    env = Monitor(env)
    return ReconnectWrapper(env, max_attempts=args.reconnect_attempts), probe


def resolve_device(requested: str) -> str:
    """Default to CUDA, but degrade explicitly when it is unavailable."""
    requested = str(requested).lower()
    if requested == "cuda" and not th.cuda.is_available():
        print("[train_ppo] CUDA unavailable; falling back to cpu", file=sys.stderr)
        return "cpu"
    return requested


def build_model(args: argparse.Namespace, env: ReconnectWrapper, out: Path, device: str):
    tb_dir = out / "tb"
    tb_dir.mkdir(parents=True, exist_ok=True)

    if args.resume is not None:
        ckpt = Path(args.resume).expanduser()
        if not ckpt.is_file():
            raise SystemExit(f"[train_ppo] --resume checkpoint not found: {ckpt}")
        model = PPO.load(
            str(ckpt),
            env=env,
            device=device,
            tensorboard_log=str(tb_dir),
            verbose=1,
        )
        # ADR-040: ent_coef is a runtime hyperparameter; PPO.load() restores
        # the frozen 0.01 from the old checkpoint, so override it explicitly.
        model.ent_coef = float(args.ent_coef)
        # ADR-035: seeding is explicit on resume; offset by the restored step
        # so a resumed run does not replay the exact same rollout stream.
        set_random_seed(args.seed + int(model.num_timesteps))
        return model

    set_random_seed(args.seed)
    policy_kwargs = dict(
        features_extractor_class=EtgFeaturesExtractor,
        features_extractor_kwargs=dict(features_dim=256),
    )
    hyper = dict(HYPER)
    hyper["ent_coef"] = float(args.ent_coef)  # ADR-040
    return PPO(
        "MultiInputPolicy",
        env,
        seed=args.seed,
        policy_kwargs=policy_kwargs,
        tensorboard_log=str(tb_dir),
        device=device,
        verbose=1,
        **hyper,
    )


def policy_episode_stats(model: PPO) -> tuple[float | None, float | None]:
    """Mean r/l from SB3's recent training episode buffer (not eval episodes)."""
    infos = list(getattr(model, "ep_info_buffer", None) or [])
    if not infos:
        return None, None
    try:
        rew = float(np.mean([float(e["r"]) for e in infos]))
        length = float(np.mean([float(e["l"]) for e in infos]))
    except (KeyError, TypeError, ValueError):
        return None, None
    return rew, length


def evaluate_same_env(
    model: PPO,
    episodes: int,
    mix_deterministic: bool = True,
) -> dict[str, Any]:
    """Run N episodes on the model's own VecEnv; no second TCP client.

    Default mix alternates deterministic and sampled policies so 20 episodes
    give exactly 10 + 10, matching the S3 evaluation contract.
    """
    vec = model.get_env()
    records: list[dict[str, Any]] = []
    for index in range(int(episodes)):
        deterministic = bool(index % 2 == 0) if mix_deterministic else True
        obs = vec.reset()
        total_reward = 0.0
        total_dt = 0.0
        damage = 0.0
        deaths = 0
        steps = 0
        reason = "running"
        move_counts: dict[int, int] = {}
        # ADR-053: requested vs delivered roll counts for the no-roll A/B.
        requested_rolls = 0
        effective_rolls = 0
        roll_disabled = False
        # ADR-051: session-level arena escape evidence. C# reports a monotonic
        # counter; we capture the last observed value in this episode.
        escape_count = -1
        escape_source = "unavailable"
        arena_fixed = False
        for _ in range(MAX_EVAL_STEPS):
            actions, _ = model.predict(obs, deterministic=deterministic)
            # ADR-039: track move-direction entropy per episode so det/smp
            # action collapse is visible without re-reading the JSONL replay.
            try:
                move = int(np.asarray(actions).reshape(-1)[0])
                move_counts[move] = move_counts.get(move, 0) + 1
            except (IndexError, TypeError, ValueError):
                pass
            obs, rewards, dones, infos = vec.step(actions)
            info = infos[0] if isinstance(infos, (list, tuple)) else infos
            total_reward += float(rewards[0])
            total_dt += float(info.get("dt", 0.0))
            damage += float(info.get("damage_taken", 0.0))
            deaths += int(info.get("death_delta", 0))
            requested_rolls += int(info.get("requested_roll", 0))
            effective_rolls += int(info.get("effective_roll", 0))
            roll_disabled = roll_disabled or bool(info.get("roll_disabled", False))
            steps += 1
            # ADR-051: keep the freshest escape evidence for this episode.
            if "escape_count" in info:
                escape_count = int(info.get("escape_count", -1))
                escape_source = str(info.get("escape_source", "unavailable"))
                arena_fixed = bool(info.get("fixed", False))
            if bool(dones[0]):
                reason = str(info.get("episode_reason", "done"))
                break
        else:
            reason = "step_cap"
        move_total = sum(move_counts.values())
        move_entropy = 0.0
        if move_total > 0:
            move_entropy = -sum(
                (c / move_total) * math.log(c / move_total)
                for c in move_counts.values() if c > 0
            )
        records.append(
            {
                "index": index + 1,
                "deterministic": deterministic,
                "steps": steps,
                "reward": round(total_reward, 4),
                "survival_s": round(min(total_dt, 60.0), 3),
                "damage": round(damage, 4),
                "deaths": deaths,
                "reason": reason,
                "move_entropy": round(move_entropy, 4),
                # ADR-053: additive roll A/B evidence (diagnostic only).
                "requested_rolls": requested_rolls,
                "effective_rolls": effective_rolls,
                "roll_disabled": bool(roll_disabled),
                # ADR-051: per-episode arena membership evidence.
                "room_escape_count": escape_count,
                "escape_source": escape_source,
                "fixed": arena_fixed,
            }
        )

    def mean(key: str) -> float:
        return round(sum(r[key] for r in records) / max(len(records), 1), 4)

    def split_stats(deterministic: bool) -> dict[str, float]:
        """ADR-039: det/smp mean+median+min+max, never a mixed mean."""
        values = [r["survival_s"] for r in records if bool(r["deterministic"]) == deterministic]
        entropies = [r["move_entropy"] for r in records if bool(r["deterministic"]) == deterministic]
        if not values:
            return {k: 0.0 for k in ("mean", "median", "min", "max", "entropy")}
        ordered = sorted(values)
        mid = len(ordered) // 2
        median = ordered[mid] if len(ordered) % 2 else round((ordered[mid - 1] + ordered[mid]) / 2.0, 4)
        return {
            "mean": round(sum(values) / len(values), 4),
            "median": median,
            "min": round(ordered[0], 4),
            "max": round(ordered[-1], 4),
            "entropy": round(sum(entropies) / len(entropies), 4) if entropies else 0.0,
        }

    det = split_stats(True)
    smp = split_stats(False)

    return {
        # ADR-040: semantic version of the DemoAActionWrapper roll fallback.
        # v1 = roll-only always move=3; v2 = centre-seeking + wall-aware.
        "wrapper_semantics": "v2",
        "episodes": records,
        "episode_count": len(records),
        "deterministic_count": sum(int(r["deterministic"]) for r in records),
        "sampled_count": sum(int(not r["deterministic"]) for r in records),
        "mean_survival_s": mean("survival_s"),
        "mean_reward": mean("reward"),
        "mean_steps": mean("steps"),
        "mean_damage": mean("damage"),
        "death_rate": round(sum(r["deaths"] for r in records) / max(len(records), 1), 4),
        # ADR-039 det/smp split: pass uses mean; median/min expose a single
        # 55.9s episode inflating the average.
        "det_mean_survival": det["mean"],
        "det_median_survival": det["median"],
        "det_min_survival": det["min"],
        "det_max_survival": det["max"],
        "det_move_entropy": det["entropy"],
        "smp_mean_survival": smp["mean"],
        "smp_median_survival": smp["median"],
        "smp_min_survival": smp["min"],
        "smp_max_survival": smp["max"],
        "smp_move_entropy": smp["entropy"],
        "det_smp_ratio": round(det["mean"] / smp["mean"], 4) if smp["mean"] > 0 else 0.0,
        # ADR-053: additive roll A/B evidence. Not part of any pass gate.
        "requested_roll_count": sum(int(r["requested_rolls"]) for r in records),
        "effective_roll_count": sum(int(r["effective_rolls"]) for r in records),
        "roll_disabled": bool(records and all(r["roll_disabled"] for r in records)),
        # ADR-051: arena-membership gate inputs. Escape evidence is valid only
        # when every episode reported it via the additive C# field.
        "room_escape_count": max(
            (int(r["room_escape_count"]) for r in records), default=-1
        ),
        "escape_source": (
            "additive"
            if records and all(r["escape_source"] == "additive" for r in records)
            else "unavailable"
        ),
        "all_episodes_fixed": bool(records and all(r["fixed"] for r in records)),
        "door_camping_ratio": None,
        "door_camping_basis": "not_applicable_fixed_arena_no_doors",
    }


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"[out] wrote {path}")


def log_snapshot(args: argparse.Namespace, offset: int) -> dict[str, Any]:
    """Reuse the S3-A steady-state classifier with the S3-B timescale."""
    evidence = log_evidence(args.log, offset, args.timescale)
    lines, _ = tail_log(args.log, offset)
    clock_lines = [
        line for line in lines if "[S3-A] decision clock started" in line
    ]
    expected = f"timescale={args.timescale:.2f}"
    evidence["decision_clock_ok"] = any(expected in line for line in clock_lines)
    evidence["decision_clock_lines"] = clock_lines[-3:]
    return evidence


class StopFlagCallback(BaseCallback):
    """ADR-049: stop only for an explicitly supplied, run-scoped flag file.

    Default CLI runs receive ``stop_file=None`` and never inspect any flag, so
    a stale console flag can never stop an external training process.
    """

    CHECK_EVERY = 64  # decisions; negligible overhead, no algorithm change

    def __init__(self, stop_file: Path | None = None, run_id: str | None = None,
                 pid: int | None = None) -> None:
        super().__init__(verbose=0)
        self.stop_file = Path(stop_file).expanduser().resolve() if stop_file else None
        self.run_id = run_id
        self.pid = int(pid) if pid is not None else os.getpid()
        self.stop_requested = False
        self.requested_at: str | None = None
        self._calls = 0

    def _on_step(self) -> bool:
        if self.stop_requested:
            return False
        if self.stop_file is None:
            return True
        self._calls += 1
        if self._calls % self.CHECK_EVERY:
            return True
        if not self.stop_file.is_file():
            return True
        self.stop_requested = True
        try:
            self.requested_at = self.stop_file.read_text(encoding="utf-8").strip() or None
        except OSError:
            self.requested_at = None
        if self.requested_at is None:
            self.requested_at = datetime.now().isoformat(timespec="seconds")
        print(f"[train_ppo] stop flag detected: {self.stop_file}", flush=True)
        return False  # ends learn() early; main() then saves and skips eval

    def record(self, out: Path, ckpt: Path) -> dict[str, Any]:
        """Write train_stop.json beside the run flag; returns the payload."""
        payload: dict[str, Any] = {
            "run_id": self.run_id,
            "pid": self.pid,
            "requested_at": self.requested_at,
            "ckpt": ckpt.name,
            "num_timesteps": int(self.num_timesteps),
            "reason": "console-stop-flag",
        }
        parent = self.stop_file.parent if self.stop_file is not None else out
        parent.mkdir(parents=True, exist_ok=True)
        write_json(parent / "train_stop.json", payload)
        return payload


class EpisodeLimitCallback(BaseCallback):
    """ADR-055: stop a chunk's ``learn()`` after ``limit`` completed episodes.

    Counts Monitor's ``info["episode"]`` marker (emitted once on termination).
    ``counter`` is shared across chunks so the outer loop can track cumulative
    episodes without re-reading TensorBoard. Safe with the game's single env.
    """

    def __init__(self, limit: int, counter: dict[str, int]) -> None:
        super().__init__(verbose=0)
        self.limit = max(1, int(limit))
        self.counter = counter
        self.reached = False

    def _on_step(self) -> bool:
        for info in self.locals.get("infos", []):
            if isinstance(info, dict) and "episode" in info:
                self.counter["done"] += 1
        if self.counter["done"] >= self.limit:
            self.reached = True
            return False
        return True


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--timesteps", type=int, default=100_000,
                    help="additional decisions to train in this invocation")
    ap.add_argument("--episodes", type=int, default=0,
                    help="ADR-055: train until N completed episodes instead of "
                         "--timesteps (0 disables; overrides --timesteps; "
                         "incompatible with --resume)")
    ap.add_argument("--episodes-per-chunk", type=int, default=100,
                    help="ADR-055: checkpoint/eval cadence in episodes when "
                         "--episodes is set (default 100)")
    ap.add_argument("--move-only", action="store_true",
                    help="ADR-055: remove the roll dimension from the policy "
                         "action space ([9,1]); must train from scratch")
    ap.add_argument("--wall-escape", action="store_true",
                    help="ADR-060: diagnostic wall-push remap; default off, "
                         "action space and reward unchanged")
    ap.add_argument("--threat-aware", action="store_true",
                    help="ADR-061: use bullet/enemy risk in wall-escape remap; "
                         "requires --wall-escape, default off")
    ap.add_argument("--out", type=Path, default=ROOT / "artifacts" / "ppo",
                    help="checkpoint / eval / TensorBoard root")
    ap.add_argument("--seed", type=int, default=20261108)
    ap.add_argument("--resume", type=Path, default=None,
                    help="checkpoint .zip to continue from (must exist)")
    ap.add_argument("--record", action="store_true",
                    help="write P1 JSONL sessions under <out>/sessions")
    ap.add_argument("--timescale", type=float, default=2.0,
                    help="expected cfg Time.timeScale; used for log evidence")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--probe-every", type=int, default=10,
                    help="ADR-045: policy probe interval in decision steps (0 disables)")
    ap.add_argument("--probe-port", type=int, default=HEARTBEAT_PORT,
                    help="ADR-045: UDP port for console-presence heartbeat")
    ap.add_argument("--no-udp", action="store_true",
                    help="disable P2 telemetry sends; console is optional")
    ap.add_argument("--device", default="cuda",
                    help="torch device (default cuda; explicit cpu also accepted)")
    ap.add_argument("--chunk-size", type=int, default=50_000)
    ap.add_argument("--eval-episodes", type=int, default=5,
                    help="episodes PER POLICY after each chunk (5 -> 5 det + 5 smp)")
    ap.add_argument("--ent-coef", type=float, default=0.01,
                    help="ADR-040: override HYPER ent_coef (both fresh and --resume)")
    ap.add_argument("--full-eval-every", type=int, default=0,
                    help="run a full 20-episode eval every N added steps; 0 disables")
    ap.add_argument("--reconnect-attempts", type=int, default=3)
    ap.add_argument("--stop-file", type=Path, default=None,
                    help="ADR-049: run-scoped stop flag; default None means "
                         "external CLI runs never check any flag")
    ap.add_argument("--run-id", default=None,
                    help="ADR-049: console run id recorded in train_stop.json")
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG,
                    help="BepInEx log for paused/ts/decision-clock evidence")
    return ap


def main() -> int:
    args = make_parser().parse_args()
    episode_mode = int(getattr(args, "episodes", 0)) > 0
    if args.move_only and not episode_mode:
        raise SystemExit("[train_ppo] ADR-055: --move-only requires --episodes>0 "
                         "(structural [9,1] policy must train from scratch)")
    if args.move_only and args.resume is not None:
        raise SystemExit("[train_ppo] ADR-055: --move-only is incompatible with "
                         "--resume (cannot load a [9,2] checkpoint into [9,1])")
    if episode_mode and args.resume is not None:
        raise SystemExit("[train_ppo] ADR-055: --episodes is from-scratch only "
                         "(no --resume)")
    if not episode_mode and args.timesteps <= 0:
        raise SystemExit("[train_ppo] --timesteps must be positive")
    if int(getattr(args, "episodes_per_chunk", 100)) <= 0:
        raise SystemExit("[train_ppo] --episodes-per-chunk must be positive")
    if args.chunk_size <= 0:
        raise SystemExit("[train_ppo] --chunk-size must be positive")
    if args.timescale <= 0:
        raise SystemExit("[train_ppo] --timescale must be positive")
    if getattr(args, "threat_aware", False) and not getattr(args, "wall_escape", False):
        raise SystemExit("[train_ppo] ADR-061: --threat-aware requires --wall-escape")
    if args.resume is not None and not Path(args.resume).expanduser().is_file():
        raise SystemExit(f"[train_ppo] --resume checkpoint not found: {args.resume}")

    out = Path(args.out).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "tb").mkdir(parents=True, exist_ok=True)
    device = resolve_device(args.device)

    env, probe = build_env(args, out)
    model: PPO | None = None
    interrupted = False
    fatal: str | None = None
    saved_checkpoints: list[str] = []
    eval_history: list[dict[str, Any]] = []
    wrote_100k = False
    wrote_500k = False
    step_before = 0
    target_step = 0
    episode_counter: dict[str, int] = {"done": 0}
    target_episodes = int(args.episodes) if episode_mode else 0
    log_offset = args.log.stat().st_size if args.log.exists() else 0

    try:
        model = build_model(args, env, out, device)
        probe.attach(model)
        step_before = int(model.num_timesteps)
        if episode_mode:
            # ADR-055: budget is a generous step cap only; the real stopping
            # condition is completed episodes. Each episode is ~300 decisions,
            # MAX_EVAL_STEPS is the hard per-episode guard.
            target_step = step_before + target_episodes * MAX_EVAL_STEPS
        else:
            target_step = step_before + int(args.timesteps)
        # ADR-040: resumed runs must NOT overwrite the frozen v1 evidence
        # files; v2 full evals go to s3_eval_v2_<step>.json instead.
        next_full_eval = (
            step_before + int(args.full_eval_every)
            if args.full_eval_every > 0 else 0
        )
        print(
            f"[train_ppo] start_step={step_before} target={target_step} "
            f"chunk={args.chunk_size} timescale={args.timescale:.2f} device={device} "
            f"episode_mode={episode_mode} target_episodes={target_episodes} "
            f"move_only={bool(args.move_only)} "
            f"wall_escape={bool(getattr(args, 'wall_escape', False))}", flush=True
        )

        # ADR-049: callback exists but is inert unless a run-scoped flag is
        # explicitly supplied. External CLI runs therefore never stop.
        stop_cb = StopFlagCallback(args.stop_file, args.run_id)
        while True:
            if episode_mode:
                if episode_counter["done"] >= target_episodes:
                    break
                chunk_limit = min(target_episodes,
                                  episode_counter["done"] + int(args.episodes_per_chunk))
                ep_cb = EpisodeLimitCallback(chunk_limit, episode_counter)
                budget = max(
                    args.chunk_size,
                    (chunk_limit - episode_counter["done"]) * MAX_EVAL_STEPS,
                )
                callbacks = CallbackList([stop_cb, ep_cb])
                print(f"[train_ppo] learn({budget}) episodes "
                      f"{episode_counter['done']}->{chunk_limit} "
                      f"reset_num_timesteps=False", flush=True)
                model.learn(budget, reset_num_timesteps=False, tb_log_name="PPO",
                            callback=callbacks)
            else:
                if int(model.num_timesteps) >= target_step:
                    break
                chunk = min(args.chunk_size, target_step - int(model.num_timesteps))
                print(f"[train_ppo] learn({chunk}) reset_num_timesteps=False", flush=True)
                model.learn(chunk, reset_num_timesteps=False, tb_log_name="PPO",
                            callback=stop_cb)

            current_step = int(model.num_timesteps)
            ckpt = out / f"ckpt_{current_step}.zip"
            model.save(str(ckpt))
            saved_checkpoints.append(ckpt.name)

            if stop_cb.stop_requested:
                # ADR-049: stop skips quick/full eval entirely; the checkpoint
                # uses the real num_timesteps, not a planned chunk boundary.
                stop_payload = stop_cb.record(out, ckpt)
                print(f"[train_ppo] graceful stop; skipped eval; "
                      f"train_stop step={stop_payload['num_timesteps']}", flush=True)
                break

            rew_mean, len_mean = policy_episode_stats(model)
            # ADR-040: 5 det + 5 smp after each chunk (v1 used 3 det + 2 smp).
            quick = evaluate_same_env(model, args.eval_episodes * 2, mix_deterministic=True)
            entry = {
                "step": current_step,
                "ep_rew_mean": rew_mean,
                "ep_len_mean": len_mean,
                "quick_eval": quick,
                "flow": env.stats(),
                "policy_probe": probe.stats(),  # ADR-045: additive evidence
            }
            eval_history.append(entry)
            write_json(out / "eval_history.json", {
                "seed": args.seed,
                "timescale": args.timescale,
                "chunk_size": args.chunk_size,
                "wrapper_semantics": "v2",  # ADR-040
                # ADR-055: episode-mode training metadata; both fields are
                # additive and 0/false for the legacy step-mode runs.
                "move_only": bool(args.move_only),
                "episode_mode": bool(episode_mode),
                "target_episodes": target_episodes,
                "episodes_done": int(episode_counter["done"]),
                "entries": eval_history,
            })

            # ADR-040: a resumed v2 run must not overwrite v1 evidence files.
            if current_step >= 100_000 and not wrote_100k and step_before < 100_000:
                flow_100k = env.stats()
                payload_100k = {
                    "wrapper_semantics": "v2",  # ADR-040
                    # ADR-039: `step` is the absolute model.num_timesteps at
                    # write time, which may be far past 100k after a resume.
                    "label": (
                        "resume-run first chunk; step is absolute "
                        "model.num_timesteps, not the 100k acceptance point"
                        if step_before >= 100_000 else "first chunk crossing 100k"
                    ),
                    "step": current_step,
                    "ep_rew_mean@100k": rew_mean,
                    "ep_len_mean@100k": len_mean,
                    "mean_survival_s": quick["mean_survival_s"],
                    "mean_reward": quick["mean_reward"],
                    "eval_episodes": quick["episodes"],
                    "eval_episode_count": quick["episode_count"],
                    "checkpoint": ckpt.name,
                    "flow": flow_100k,
                    "nonfinite_obs_fields": flow_100k.get("nonfinite_obs_fields", 0),
                }
                payload_100k["pass"] = bool(
                    rew_mean is not None and len_mean is not None
                    and np.isfinite(rew_mean) and np.isfinite(len_mean)
                    and quick["episode_count"] > 0
                    and env.reconnects == 0
                    and payload_100k["nonfinite_obs_fields"] == 0
                )
                write_json(out / "s3_eval_100k.json", payload_100k)
                wrote_100k = True

            if current_step >= 500_000 and not wrote_500k and step_before < 500_000:
                full = evaluate_same_env(model, 20, mix_deterministic=True)
                flow_500k = env.stats()
                payload_500k = {
                    "wrapper_semantics": "v2",  # ADR-040
                    "ckpt": ckpt.name,
                    "step": current_step,
                    "episodes": full["episodes"],
                    "episode_count": full["episode_count"],
                    "deterministic_count": full["deterministic_count"],
                    "sampled_count": full["sampled_count"],
                    "mean_survival_s": full["mean_survival_s"],
                    "mean_reward": full["mean_reward"],
                    "mean_steps": full["mean_steps"],
                    "mean_damage": full["mean_damage"],
                    "death_rate": full["death_rate"],
                    "ep_rew_mean@500k": rew_mean,
                    "ep_len_mean@500k": len_mean,
                    "flow": flow_500k,
                    "nonfinite_obs_fields": flow_500k.get("nonfinite_obs_fields", 0),
                }
                payload_500k["pass"] = bool(
                    full["episode_count"] == 20
                    and full["deterministic_count"] == 10
                    and full["sampled_count"] == 10
                    and full["mean_survival_s"] > 30.0
                    and env.reconnects == 0
                    and payload_500k["nonfinite_obs_fields"] == 0
                )
                write_json(out / "s3_eval_500k.json", payload_500k)
                wrote_500k = True

            # ADR-040: full 20-episode v2 eval every --full-eval-every added
            # steps, written to its own file so v1 evidence is never touched.
            if args.full_eval_every > 0 and current_step >= next_full_eval:
                full_v2 = evaluate_same_env(model, 20, mix_deterministic=True)
                flow_v2 = env.stats()
                payload_v2 = {
                    "wrapper_semantics": "v2",
                    "stage": "S3-C-B-resume",
                    "ckpt": ckpt.name,
                    "step": current_step,
                    "ent_coef": float(args.ent_coef),
                    "episodes": full_v2["episodes"],
                    "episode_count": full_v2["episode_count"],
                    "deterministic_count": full_v2["deterministic_count"],
                    "sampled_count": full_v2["sampled_count"],
                    "mean_survival_s": full_v2["mean_survival_s"],
                    "det_mean_survival": full_v2["det_mean_survival"],
                    "det_median_survival": full_v2["det_median_survival"],
                    "det_min_survival": full_v2["det_min_survival"],
                    "det_max_survival": full_v2["det_max_survival"],
                    "det_move_entropy": full_v2["det_move_entropy"],
                    "smp_mean_survival": full_v2["smp_mean_survival"],
                    "smp_median_survival": full_v2["smp_median_survival"],
                    "smp_min_survival": full_v2["smp_min_survival"],
                    "smp_max_survival": full_v2["smp_max_survival"],
                    "smp_move_entropy": full_v2["smp_move_entropy"],
                    "det_smp_ratio": full_v2["det_smp_ratio"],
                    # ADR-051: arena evidence + door-camping N/A basis.
                    "room_escape_count": full_v2["room_escape_count"],
                    "escape_source": full_v2["escape_source"],
                    "all_episodes_fixed": full_v2["all_episodes_fixed"],
                    "door_camping_ratio": full_v2["door_camping_ratio"],
                    "door_camping_basis": full_v2["door_camping_basis"],
                    "flow": flow_v2,
                    "nonfinite_obs_fields": flow_v2.get("nonfinite_obs_fields", 0),
                }
                payload_v2["s3c_pass"] = bool(
                    payload_v2["episode_count"] == 20
                    and payload_v2["deterministic_count"] == 10
                    and payload_v2["sampled_count"] == 10
                    and payload_v2["smp_mean_survival"] >= 45.0
                    and payload_v2["det_mean_survival"] >= 30.0
                    and payload_v2["det_smp_ratio"] >= 0.75
                    # ADR-051: old DLL (escape_source=unavailable) cannot pass.
                    and full_v2["escape_source"] == "additive"
                    and full_v2["room_escape_count"] == 0
                    and full_v2["all_episodes_fixed"]
                    and flow_v2["reconnects"] == 0
                    and payload_v2["nonfinite_obs_fields"] == 0
                )
                write_json(out / f"s3_eval_v2_{current_step}.json", payload_v2)
                while next_full_eval <= current_step:
                    next_full_eval += args.full_eval_every

        print(f"[train_ppo] target reached: {int(model.num_timesteps)}")
    except KeyboardInterrupt:
        interrupted = True
        print("[train_ppo] KeyboardInterrupt; saving ckpt_interrupt.zip")
        if model is not None:
            ckpt = out / "ckpt_interrupt.zip"
            model.save(str(ckpt))
            saved_checkpoints.append(ckpt.name)
    except Exception as exc:  # keep evidence + env cleanup on any failure
        fatal = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        if model is not None:
            ckpt = out / "ckpt_interrupt.zip"
            model.save(str(ckpt))
            saved_checkpoints.append(ckpt.name)
    finally:
        logs = log_snapshot(args, log_offset)
        flow = env.stats()
        telemetry = None
        recorder = None
        node: Any = env
        while node is not None and telemetry is None:
            if isinstance(node, TelemetryWrapper):
                telemetry, recorder = node.telemetry, node.recorder
                break
            node = getattr(node, "env", None)

        summary = {
            "stage": "S3-C-B-resume",
            "wrapper_semantics": "v2",  # ADR-040
            "ent_coef": float(args.ent_coef),
            "start_step": step_before,
            "target_step": target_step,
            "end_step": int(model.num_timesteps) if model is not None else None,
            "seed": args.seed,
            "device": device,
            "timescale_expected": args.timescale,
            "hyper": HYPER,
            "checkpoints": saved_checkpoints,
            "flow": flow,
            "log": logs,
            "telemetry_sent": telemetry.sent if telemetry is not None else None,
            "telemetry_failed": telemetry.failed if telemetry is not None else None,
            "recorder_steps": recorder.steps_written if recorder is not None else None,
            "interrupted": interrupted,
            "fatal": fatal,
            "s3_eval_100k_written": wrote_100k,
            "s3_eval_500k_written": wrote_500k,
            # ADR-055: episode-mode / move-only evidence in the train summary.
            "move_only": bool(args.move_only),
            "episode_mode": bool(episode_mode),
            "target_episodes": target_episodes,
            "episodes_done": int(episode_counter["done"]),
        }
        summary["pass"] = bool(
            not interrupted and fatal is None
            and (not episode_mode or episode_counter["done"] >= target_episodes)
            and flow["reconnects"] == 0
            and flow.get("nonfinite_obs_fields", 0) == 0
            and logs["paused_ok"] and logs["ts_ok"]
            and logs["decision_clock_ok"]
        )
        write_json(out / "s3b_train_summary.json", summary)
        env.close()

    if interrupted:
        return 130
    return 0 if fatal is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
