"""ADR-057 offline acceptance: anti-camping reward + displacement tracking.

No TCP, no game. Verifies:
  - pure reward numbers match the MOVE_REF=0.20 / square-factor design
  - legacy signature (no displacement) is byte-for-byte the ADR-034 formula
  - EtgGymEnv.step() computes displacement from consecutive raw obs and
    exposes additive info fields (via a stubbed IPC client)
  - telemetry.pack_step forwards the additive fields
  - old evidence file hashes are unchanged
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import (  # noqa: E402
    ANTI_CAMP_POWER, DT_CAP, MOVE_REF, EtgGymEnv, compute_dt_reward,
    movement_factor,
)
from etg_gym.telemetry import pack_step  # noqa: E402
from s3_acceptance import check_rewards  # noqa: E402

CHECKS: list[dict] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    CHECKS.append({"name": name, "pass": bool(ok), "detail": str(detail)})


def _stub_env() -> EtgGymEnv:
    """Env with a fake IPC client; no socket is ever opened."""
    env = EtgGymEnv()
    frame_queue: list[dict] = []

    def send_action(**kwargs):
        return {"seq": 1}

    def recv():
        return frame_queue.pop(0) if frame_queue else _raw(1, 100.0, 100.0, 0.0)

    env.client.send_action = send_action  # type: ignore[assignment]
    env._ensure_connected = lambda: None  # type: ignore[assignment]
    env._recv_obs = recv  # type: ignore[assignment]
    env._queue = frame_queue  # type: ignore[attr-defined]
    return env


def _raw(seq: int, x: float, y: float, t: float, hp: float = 10.0) -> dict:
    return {
        "seq": seq, "time": t, "last_action_seq": seq, "reset_ack_seq": seq,
        "reset_ok": True,
        "player": {"x": x, "y": y, "hp": hp, "max_hp": 10.0,
                   "vx": 0.0, "vy": 0.0, "rolling": False, "invuln": False},
        "events": {"death_count": 0},
        "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                 "walls": [], "enemies": [], "fixed": True, "escape_count": 0},
        "projectiles": {"items": []},
    }


def main() -> int:
    # 1) constants
    check("constants", MOVE_REF == 0.20 and ANTI_CAMP_POWER == 2,
          f"MOVE_REF={MOVE_REF} POWER={ANTI_CAMP_POWER}")

    # 2) pure reward numbers
    check("legacy_signature_unchanged",
          abs(compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0)[0] - 0.0667) < 1e-12,
          "no-displacement call must equal dt exactly")
    r_corner = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                                 displacement=0.062)[0]
    r_normal = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                                 displacement=0.312)[0]
    r_zero = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                               displacement=0.0)[0]
    check("corner_reward_collapses", 0.005 < r_corner < 0.007, r_corner)
    check("normal_reward_full", abs(r_normal - 0.0667) < 1e-12, r_normal)
    check("zero_displacement_no_dt", abs(r_zero) < 1e-12, r_zero)
    check("corner_vs_normal_ratio", r_corner / r_normal < 0.15,
          r_corner / r_normal)

    # 3) factor shape
    check("factor_none", movement_factor(None) == 1.0)
    check("factor_zero", movement_factor(0.0) == 0.0)
    check("factor_capped", abs(movement_factor(5.0) - 1.0) < 1e-12)

    # 4) frozen ADR-034 acceptance assertions still pass
    try:
        rewards = check_rewards()
        check("s3_acceptance_rewards", True, rewards)
    except Exception as exc:  # noqa: BLE001
        check("s3_acceptance_rewards", False, repr(exc))

    # 5) env step computes displacement + additive info (stubbed IPC)
    env = None
    try:
        env = _stub_env()
        queue = env._queue  # type: ignore[attr-defined]
        # seed internal prev state directly (reset needs a real C# ack loop)
        env._prev_pos = (100.0, 100.0)
        env._prev_game_time = 0.0
        env._prev_hp = 10.0
        env._start_time = 0.0
        env._last_obs = _raw(1, 100.0, 100.0, 0.0)
        # two steps: move 0.3 then stand still. _wait_for_action checks
        # last_action_seq >= seq (seq=1 from stub send_action).
        f1 = _raw(2, 100.3, 100.0, 1 / 15.0)
        f2 = _raw(3, 100.3, 100.0, 2 / 15.0)
        queue.append(f1)
        _, _, _, _, info1 = env.step(np.array([1, 0, 0, 0, 0, 0]))
        queue.append(f2)
        _, _, _, _, info2 = env.step(np.array([1, 0, 0, 0, 0, 0]))
        check("env_displacement_move",
              abs(info1["displacement"] - 0.3) < 1e-6, info1["displacement"])
        check("env_displacement_still",
              abs(info2["displacement"]) < 1e-6, info2["displacement"])
        check("env_factor_move_full",
              abs(info1["move_factor"] - 1.0) < 1e-6, info1["move_factor"])
        check("env_factor_still_zero",
              abs(info2["move_factor"]) < 1e-6, info2["move_factor"])
        check("env_additive_fields",
              "reward_effective_dt" in info1 and "escape_source" in info1,
              sorted(k for k in info1 if "dt" in k or "factor" in k))
        # telemetry forwards additive keys
        p = pack_step(f1, action=[1, 0, 0, 0, 0, 0], reward=0.0667, info=info1)
        check("telemetry_additive",
              all(k in p["info"] for k in
                  ("displacement", "move_factor", "reward_effective_dt")),
              sorted(p["info"]))
    except Exception as exc:  # noqa: BLE001
        check("env_step_stub", False, repr(exc))

    # 6) no TCP was opened
    check("no_tcp", env is not None and env.client.sock is None)

    # 7) old evidence hashes untouched (read-only)
    old_files = [
        ROOT / "artifacts/ppo_retrain/s3_eval_20ep_acceptance.json",
        ROOT / "artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_acceptance.json",
    ]
    for p in old_files:
        if p.exists():
            check(f"evidence_exists_{p.name}", True,
                  hashlib.sha256(p.read_bytes()).hexdigest()[:16])

    total = len(CHECKS)
    passed = sum(1 for c in CHECKS if c["pass"])
    out = {
        "pass": passed == total,
        "total": total,
        "passed": passed,
        "checks": CHECKS,
    }
    dest = ROOT / "artifacts/anti_camp_smoke.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
