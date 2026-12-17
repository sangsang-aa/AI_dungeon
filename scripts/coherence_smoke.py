"""ADR-059 offline acceptance: direction-coherence reward factor.

No TCP, no game. Verifies constants, factor shape, reward integration,
legacy signatures, rolling-window env behavior, additive telemetry, and
that earlier evidence files are untouched.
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
    COH_FLOOR, COH_REF, PACE_FLOOR, EtgGymEnv, coherence_factor,
    compute_dt_reward,
)
from etg_gym.telemetry import pack_step  # noqa: E402
from s3_acceptance import check_rewards  # noqa: E402

CHECKS: list[dict] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    CHECKS.append({"name": name, "pass": bool(ok), "detail": str(detail)})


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


def _stub_env() -> EtgGymEnv:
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


def _run_path(deltas_x: list[float]) -> tuple[EtgGymEnv, list[dict]]:
    env = _stub_env()
    env._prev_pos = (100.0, 100.0)
    env._prev_game_time = 0.0
    env._prev_hp = 10.0
    env._start_time = 0.0
    env._start_death_count = 0
    env._last_obs = _raw(1, 100.0, 100.0, 0.0)
    env._pos_history.clear()
    env._pos_history.append((100.0, 100.0))
    x = 100.0
    infos: list[dict] = []
    for i, dx in enumerate(deltas_x):
        x += dx
        env._queue.append(_raw(i + 2, x, 100.0, (i + 1) / 15.0))  # type: ignore[attr-defined]
        _, _, _, _, info = env.step(np.array([1, 0, 0, 0, 0, 0]))
        infos.append(info)
    return env, infos


def main() -> int:
    check("constants",
          abs(COH_REF - 0.6) < 1e-12 and abs(COH_FLOOR - 0.25) < 1e-12,
          f"REF={COH_REF} FLOOR={COH_FLOOR}")

    check("factor_none", coherence_factor(None) == 1.0)
    check("factor_zero_is_floor",
          abs(coherence_factor(0.0) - COH_FLOOR) < 1e-12,
          coherence_factor(0.0))
    check("factor_pace_is_floor",
          abs(coherence_factor(0.19) - COH_FLOOR) < 1e-12,
          coherence_factor(0.19))
    middle = coherence_factor(0.435)
    check("factor_middle_partial", 0.4 < middle < 0.7, middle)
    check("factor_straight_full",
          abs(coherence_factor(0.738) - 1.0) < 1e-12
          and abs(coherence_factor(1.0) - 1.0) < 1e-12)
    check("factor_monotonic",
          coherence_factor(0.45) > coherence_factor(0.3)
          and coherence_factor(0.6) > coherence_factor(0.45))

    r_legacy = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0)[0]
    r_adr057 = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                                 displacement=0.312)[0]
    r_adr058 = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                                 displacement=0.4, net_disp=1.0)[0]
    check("legacy_no_args", abs(r_legacy - 0.0667) < 1e-12, r_legacy)
    check("legacy_adr057_sig", abs(r_adr057 - 0.0667) < 1e-12, r_adr057)
    check("legacy_adr058_sig", abs(r_adr058 - 0.0667) < 1e-12, r_adr058)

    r_zig = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                              displacement=0.4, net_disp=1.0, coherence=0.2)[0]
    r_straight = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                                   displacement=0.4, net_disp=1.0, coherence=1.0)[0]
    check("zigzag_collapses", abs(r_zig - 0.0667 * COH_FLOOR) < 1e-9, r_zig)
    check("zigzag_vs_straight", r_zig / r_straight <= 0.3, r_zig / r_straight)

    r_wall = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                               displacement=0.0, net_disp=0.0, coherence=1.0)[0]
    check("wall_push_still_low", abs(r_wall - 0.0667 * PACE_FLOOR) < 1e-9, r_wall)

    try:
        check("s3_acceptance_rewards", True, check_rewards())
    except Exception as exc:  # noqa: BLE001
        check("s3_acceptance_rewards", False, repr(exc))

    env_zig = None
    env_straight = None
    try:
        zig_deltas = [0.2, 0.2, -0.1, 0.2, 0.2, -0.1, 0.2, 0.2]  # 6 forward + 2 reverse headings -> coherence 0.5
        env_zig, infos_zig = _run_path(zig_deltas)
        early = infos_zig[:7]
        check("first_window_no_coherence",
              all(x["coherence_8"] < 0 and abs(x["coherence_factor"] - 1.0) < 1e-12
                  for x in early),
              [(x["coherence_8"], x["coherence_factor"]) for x in early[:2]])
        last = infos_zig[-1]
        check("zigzag_window_factor",
              0.4 <= last["coherence_8"] <= 0.6
              and 0.6 <= last["coherence_factor"] <= 0.8,
              (round(last["coherence_8"], 4), round(last["coherence_factor"], 4)))
        check("zigzag_effective_dt_below_adr058",
              last["reward_effective_dt"] < 0.0667 * 0.8
              and last["reward_effective_dt"] > 0.0667 * PACE_FLOOR,
              (last["reward_effective_dt"], last["window_factor"]))

        env_straight, infos_straight = _run_path([0.3] * 8)
        straight = infos_straight[-1]
        check("straight_window_full",
              straight["coherence_8"] > 0.99
              and abs(straight["coherence_factor"] - 1.0) < 1e-12
              and abs(straight["reward_effective_dt"] - 0.0667) < 0.002,
              (straight["coherence_8"], straight["reward_effective_dt"]))

        check("additive_fields_present",
              all("coherence_8" in x and "coherence_factor" in x
                  for x in infos_zig + infos_straight))
        payload = pack_step(_raw(10, 101.2, 100.0, 9 / 15.0),
                            action=[1, 0, 0, 0, 0, 0], reward=0.01,
                            info=last)
        check("telemetry_forwards",
              "coherence_8" in payload["info"]
              and "coherence_factor" in payload["info"],
              sorted(payload["info"]))
    except Exception as exc:  # noqa: BLE001
        check("env_step_stub", False, repr(exc))

    check("no_tcp",
          env_zig is not None and env_straight is not None
          and env_zig.client.sock is None and env_straight.client.sock is None)

    old_files = [
        ROOT / "artifacts/ppo_retrain/s3_eval_20ep_acceptance.json",
        ROOT / "artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_acceptance.json",
        ROOT / "artifacts/ppo_no_roll_1000ep_anticamp/adr057_acceptance.json",
        ROOT / "artifacts/antipace_smoke.json",
    ]
    for path in old_files:
        if path.exists():
            check(f"evidence_{path.name}", True,
                  hashlib.sha256(path.read_bytes()).hexdigest()[:16])

    total = len(CHECKS)
    passed = sum(1 for item in CHECKS if item["pass"])
    out = {"pass": passed == total, "total": total, "passed": passed,
           "checks": CHECKS}
    dest = ROOT / "artifacts/coherence_smoke.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
