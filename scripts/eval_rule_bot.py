r"""ADR-071: 20-episode frozen evaluation of the deterministic RuleBot.

Same frozen split and gate as the BC eval (``eval_bc.py``): 20 episodes =
10 "det" + 10 "smp" slots; the RuleBot is deterministic, so both slots run
the same policy (sampled slot is only a schema placeholder, noted in output).
Wrapper chain: TelemetryWrapper(DemoAActionWrapper(EtgGymEnv, move_only=True)).

Gate: frozen_split + det_median >= 30s + additive escape=0 + all_fixed +
0 reconnects + 0 non-finite obs (reuses ``compute_bc_verdict``).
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

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.bc_data import compute_bc_verdict  # noqa: E402
from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.rule_bot import (  # noqa: E402
    BULLET_HORIZON,
    DANGER_RADIUS,
    RuleBot,
    STEP_LOOKAHEAD,
)
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper, TelemetryWrapper  # noqa: E402

from eval_ppo import probe_game  # noqa: E402
from train_ppo import MAX_EVAL_STEPS, ReconnectWrapper  # noqa: E402


def build_env(args: argparse.Namespace) -> ReconnectWrapper:
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout)
    record_root = (
        Path(args.record_root).expanduser()
        if getattr(args, "record_root", None) is not None
        else ROOT / "artifacts" / "adr071_rule_bot" / "sessions" / "eval_20ep"
    )
    recorder = SessionRecorder(
        enabled=bool(args.record),
        run_kind="eval",
        root=record_root,
        flush_every=100,
        meta={
            "stage": "ADR-071-rule-bot-eval",
            "policy": "rule_bot",
            "move_only": True,
            "roll_disabled": True,
        },
    )
    env = TelemetryWrapper(
        DemoAActionWrapper(base, roll_enabled=False, move_only=True),
        telemetry=Telemetry(enabled=False),
        recorder=recorder,
    )
    return ReconnectWrapper(env, max_attempts=3)


def _raw_obs(env: Any) -> dict[str, Any] | None:
    """Walk the wrapper chain (ReconnectWrapper -> TelemetryWrapper -> ...)."""
    node = env
    seen: set[int] = set()
    while node is not None and id(node) not in seen:
        seen.add(id(node))
        raw = getattr(node, "last_raw_obs", None)
        if isinstance(raw, dict):
            return raw
        node = getattr(node, "env", None)
    return None


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--episodes", type=int, default=20)
    ap.add_argument("--out", type=Path,
                    default=ROOT / "artifacts" / "adr071_rule_bot" / "bot_eval_20ep.json")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--record", action="store_true")
    ap.add_argument("--record-root", type=Path, default=None)
    return ap


def main() -> int:
    args = make_parser().parse_args()
    if args.episodes <= 0:
        raise SystemExit("[eval_rule_bot] --episodes must be positive")
    if not probe_game(args):
        return 2

    env = build_env(args)
    bot = RuleBot()
    records: list[dict[str, Any]] = []
    try:
        for index in range(int(args.episodes)):
            deterministic = bool(index % 2 == 0)
            obs, info = env.reset()
            bot.reset()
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
                raw = _raw_obs(env)
                move = bot.select(raw)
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
                f"[eval_rule_bot] episode {index + 1:2d} slot={'det' if deterministic else 'smp'} "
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
        "ckpt": None,
        "policy": "rule_bot",
        "wrapper_semantics": "v2",
        "move_only": True,
        "roll_disabled": True,
        "note": "RuleBot is deterministic; the 'smp' slots run the same deterministic policy "
                "(schema-compatible frozen split).",
        "bot_config": {
            "step_lookahead": STEP_LOOKAHEAD,
            "danger_radius": DANGER_RADIUS,
            "bullet_horizon": BULLET_HORIZON,
        },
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
    }
    verdict = compute_bc_verdict(payload)
    payload["bc_gate_checks"] = verdict["checks"]
    payload["bc_pass"] = verdict["pass"]
    payload["bot_pass"] = verdict["pass"]

    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"[eval_rule_bot] det_median={payload['det_median_survival']} "
        f"mean={payload['mean_survival_s']} death_rate={payload['death_rate']} "
        f"frozen_split={payload['frozen_split']} bot_pass={payload['bot_pass']}"
    )
    print(f"[out] wrote {out}")
    return 0 if payload["bot_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
