r"""ADR-067 stage 3: 20-episode frozen evaluation of a BC checkpoint.

Mirrors the S3 eval contract (20 episodes = 10 deterministic + 10 sampled,
frozen split) using the same wrapper chain as ``eval_ppo.py`` with
``--move-only``: ``TelemetryWrapper(DemoAActionWrapper(EtgGymEnv))``.
Deterministic action = argmax logits; sampled action = categorical sample.

Pre-registered BC gate (ADR-067): frozen split + det_median >= 30s + arena
integrity (additive escape=0, fixed, 0 reconnects, 0 non-finite obs).
No training / reward / obs / action-space changes.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.bc_data import (  # noqa: E402
    N_ACTIONS,
    VELOCITY_SCALAR_COLS,
    compute_bc_verdict,
)
from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.history import HistoryBuffer  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.threat import ThreatTracker  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper, TelemetryWrapper  # noqa: E402

from bc_train import BCPolicy, make_obs_space  # noqa: E402
from bc_train import resolve_device as resolve_bc_device  # noqa: E402
from eval_ppo import probe_game  # noqa: E402
from train_ppo import MAX_EVAL_STEPS, ReconnectWrapper  # noqa: E402


def load_policy(ckpt: Path, device: torch.device) -> tuple[BCPolicy, dict[str, Any]]:
    payload = torch.load(str(ckpt), map_location=device, weights_only=False)
    obs_version = str(payload.get("obs_version", "v2"))
    if obs_version in ("v3", "v4", "v4.1"):
        default_grid = 4
        default_rays = {"v3": 80, "v4": 104, "v4.1": 112}[obs_version]
    else:
        default_grid, default_rays = 7, 32
    obs_space = make_obs_space(
        int(payload.get("scalar_dim", 20)),
        grid_channels=int(payload.get("grid_channels", default_grid)),
        rays_dim=int(payload.get("rays_dim", default_rays)),
    )
    model = BCPolicy(
        obs_space,
        n_actions=int(payload.get("n_actions", N_ACTIONS)),
        features_dim=int(payload.get("features_dim", 256)),
    ).to(device)
    model.load_state_dict(payload["state_dict"])
    model.eval()
    return model, payload


def act(model: BCPolicy, obs: dict[str, np.ndarray], deterministic: bool,
        device: torch.device) -> int:
    inp = {
        key: torch.as_tensor(np.asarray(obs[key], dtype=np.float32)).unsqueeze(0).to(device)
        for key in ("grid", "scalars", "rays")
    }
    with torch.no_grad():
        logits = model(inp)
    if deterministic:
        return int(logits.argmax(dim=1).item())
    probs = torch.softmax(logits, dim=1)
    return int(torch.multinomial(probs, num_samples=1).item())


def build_env(args: argparse.Namespace, obs_version: str = "v2") -> ReconnectWrapper:
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout,
                     obs_version=obs_version)
    telemetry = Telemetry(enabled=not args.no_udp, port=args.udp_port, run_kind="eval")
    record_root = (
        Path(args.record_root).expanduser()
        if getattr(args, "record_root", None) is not None
        else ROOT / "artifacts" / "adr067_bc" / "sessions"
    )
    recorder = SessionRecorder(
        enabled=bool(args.record),
        run_kind="eval",
        root=record_root,
        flush_every=100,
        meta={
            "stage": "ADR-067-bc-eval",
            "policy": "bc",
            "move_only": True,
            "roll_disabled": True,
        },
    )
    env = TelemetryWrapper(
        DemoAActionWrapper(base, roll_enabled=False, move_only=True),
        telemetry=telemetry,
        recorder=recorder,
    )
    return ReconnectWrapper(env, max_attempts=3)


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ckpt", required=True, type=Path, help="bc_policy.pt path")
    ap.add_argument("--episodes", type=int, default=20,
                    help="20 by default = 10 deterministic + 10 sampled (frozen split)")
    ap.add_argument("--deterministic", action="store_true",
                    help="diagnostic: force every episode deterministic")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--no-udp", action="store_true")
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--record-root", type=Path, default=None)
    ap.add_argument("--device", default="auto", help="auto | cuda | cpu")
    return ap


def main() -> int:
    args = make_parser().parse_args()
    if args.episodes <= 0:
        raise SystemExit("[eval_bc] --episodes must be positive")
    ckpt = args.ckpt.expanduser()
    if not ckpt.is_file():
        raise SystemExit(f"[eval_bc] checkpoint not found: {ckpt}")
    if not probe_game(args):
        return 2

    # ADR-081 fix: train_ppo.resolve_device() returns the raw string (so
    # "--device auto" crashed torch.load); BC uses the torch.device variant.
    device = resolve_bc_device(args.device)
    model, meta = load_policy(ckpt, device)
    obs_version = str(meta.get("obs_version", "v2"))
    if obs_version == "v3" and bool(meta.get("mask_velocity", False)):
        raise SystemExit("[eval_bc] ADR-075: v3 checkpoints must not use mask_velocity")
    env = build_env(args, obs_version=obs_version)
    records: list[dict[str, Any]] = []
    prev_action_feature = bool(meta.get("prev_action_feature", False))
    mask_velocity = bool(meta.get("mask_velocity", False))
    history_k = int(meta.get("history_k", 0))
    if history_k and obs_version not in ("v3", "v4", "v4.1"):
        raise SystemExit("[eval_bc] ADR-079/081/082: history_k requires obs_version v3/v4/v4.1")
    if history_k and (mask_velocity or prev_action_feature):
        raise SystemExit("[eval_bc] ADR-079: history_k incompatible with "
                         "mask_velocity/prev_action_feature")
    history = HistoryBuffer(history_k) if history_k else None
    threat_features = bool(meta.get("threat_features", False))
    if threat_features and obs_version not in ("v4", "v4.1"):
        raise SystemExit("[eval_bc] ADR-081/082: threat_features requires obs_version v4/v4.1")
    if threat_features and mask_velocity:
        raise SystemExit("[eval_bc] ADR-081: threat_features incompatible with mask_velocity")
    tracker = ThreatTracker() if threat_features else None
    try:
        for index in range(int(args.episodes)):
            deterministic = bool(index % 2 == 0) if not args.deterministic else True
            obs, info = env.reset()
            if history is not None:
                history.reset()
            if tracker is not None:
                tracker.reset()
            prev_onehot = np.zeros(N_ACTIONS, dtype=np.float32)
            total_reward = 0.0
            total_dt = 0.0
            damage = 0.0
            deaths = 0
            steps = 0
            reason = "running"
            move_counts: dict[int, int] = {}
            requested_rolls = 0
            effective_rolls = 0
            roll_disabled = False
            escape_count = -1
            escape_source = "unavailable"
            arena_fixed = False
            for _ in range(MAX_EVAL_STEPS):
                # ADR-072: mask player velocity columns when the checkpoint was
                # trained with --mask-velocity (same transform as training).
                if threat_features:
                    tracked = tracker.push(obs)
                    model_obs = history.push(tracked) if history is not None else tracked
                elif history is not None:
                    model_obs = history.push(obs)
                elif mask_velocity or prev_action_feature:
                    scalars = np.asarray(obs["scalars"], dtype=np.float32).copy()
                    if mask_velocity:
                        for col in VELOCITY_SCALAR_COLS:
                            if 0 <= col < scalars.shape[-1]:
                                scalars[col] = 0.0
                    if prev_action_feature:
                        scalars = np.concatenate([scalars, prev_onehot])
                    model_obs = {
                        "grid": obs["grid"],
                        "scalars": scalars,
                        "rays": obs["rays"],
                    }
                else:
                    model_obs = obs
                move = act(model, model_obs, deterministic, device)
                if prev_action_feature:
                    prev_onehot = np.zeros(N_ACTIONS, dtype=np.float32)
                    prev_onehot[move] = 1.0
                move_counts[move] = move_counts.get(move, 0) + 1
                obs, rewards, terminated, truncated, info = env.step(
                    np.array([move, 0], dtype=np.int64)
                )
                total_reward += float(rewards)
                total_dt += float(info.get("dt", 0.0))
                damage += float(info.get("damage_taken", 0.0))
                deaths += int(info.get("death_delta", 0))
                requested_rolls += int(info.get("requested_roll", 0))
                effective_rolls += int(info.get("effective_roll", 0))
                roll_disabled = roll_disabled or bool(info.get("roll_disabled", False))
                steps += 1
                if "escape_count" in info:
                    escape_count = int(info.get("escape_count", -1))
                    escape_source = str(info.get("escape_source", "unavailable"))
                    arena_fixed = bool(info.get("fixed", False))
                if bool(terminated) or bool(truncated):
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
            records.append({
                "index": index + 1,
                "deterministic": deterministic,
                "steps": steps,
                "reward": round(total_reward, 4),
                "survival_s": round(min(total_dt, 60.0), 3),
                "damage": round(damage, 4),
                "deaths": deaths,
                "reason": reason,
                "move_entropy": round(move_entropy, 4),
                "move_counts": {str(k): int(v) for k, v in sorted(move_counts.items())},
                "requested_rolls": requested_rolls,
                "effective_rolls": effective_rolls,
                "roll_disabled": bool(roll_disabled),
                "room_escape_count": escape_count,
                "escape_source": escape_source,
                "fixed": arena_fixed,
            })
            print(
                f"[eval_bc] episode {index + 1:2d} det={deterministic} "
                f"survival={records[-1]['survival_s']:.3f}s reason={reason} "
                f"damage={damage:.2f} moves={len(move_counts)}"
            )
    finally:
        flow = env.stats()
        env.close()

    def mean(key: str) -> float:
        return round(sum(r[key] for r in records) / max(len(records), 1), 4)

    def split_stats(deterministic: bool) -> dict[str, float]:
        values = [r["survival_s"] for r in records if r["deterministic"] == deterministic]
        entropies = [r["move_entropy"] for r in records if r["deterministic"] == deterministic]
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
    payload: dict[str, Any] = {
        "ckpt": str(ckpt),
        "policy": "bc",
        "wrapper_semantics": "v2",
        "move_only": True,
        "roll_disabled": True,
        "episode_count": len(records),
        "deterministic_count": sum(int(r["deterministic"]) for r in records),
        "sampled_count": sum(int(not r["deterministic"]) for r in records),
        "episodes": records,
        "mean_survival_s": mean("survival_s"),
        "mean_reward": mean("reward"),
        "mean_steps": mean("steps"),
        "mean_damage": mean("damage"),
        "death_rate": round(sum(r["deaths"] for r in records) / max(len(records), 1), 4),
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
        "requested_roll_count": sum(int(r["requested_rolls"]) for r in records),
        "effective_roll_count": sum(int(r["effective_rolls"]) for r in records),
        "room_escape_count": max((int(r["room_escape_count"]) for r in records), default=-1),
        "escape_source": (
            "additive"
            if records and all(r["escape_source"] == "additive" for r in records)
            else "unavailable"
        ),
        "all_episodes_fixed": bool(records and all(r["fixed"] for r in records)),
        "flow": flow,
        "nonfinite_obs_fields": flow.get("nonfinite_obs_fields", 0),
        "frozen_split": bool(
            len(records) == 20
            and sum(int(r["deterministic"]) for r in records) == 10
            and sum(int(not r["deterministic"]) for r in records) == 10
        ),
        "bc_gate_rule": "frozen_split + det_median >= 30s + additive escape=0 + all_fixed + 0 reconnects + 0 nonfinite",
        "obs_version": obs_version,
        "model_meta": {k: meta.get(k) for k in (
            "final_epochs", "train_steps", "train_episodes", "features_dim",
            "scalar_dim", "obs_version", "grid_channels", "rays_dim",
            "history_k", "threat_features", "prev_action_feature",
            "idle_weight", "relabel_warmup_idle",
            "mask_velocity", "bot_only", "bot_steps", "bot_relabel_steps",
        )},
    }
    verdict = compute_bc_verdict(payload)
    payload["bc_gate_checks"] = verdict["checks"]
    payload["bc_pass"] = verdict["pass"]

    if args.out is None:
        args.out = ROOT / "artifacts" / "adr067_bc" / f"bc_eval_{ckpt.stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"[eval_bc] det_median={payload['det_median_survival']} det_mean={payload['det_mean_survival']} "
        f"smp_mean={payload['smp_mean_survival']} death_rate={payload['death_rate']} "
        f"frozen_split={payload['frozen_split']} bc_pass={payload['bc_pass']}"
    )
    print(f"[out] wrote {out}")
    return 0 if payload["bc_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
