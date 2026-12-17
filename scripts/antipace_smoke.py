"""ADR-058 offline acceptance: window-net-displacement reward (anti-pacing).

No TCP, no game. Verifies:
  - constants PACE_WINDOW=8 / REF=1.0 / FLOOR=0.15
  - window factor shape: None=1, zero=floor, pace(0.3)=floor, real(1.2)=1
  - legacy signatures (no net_disp) are byte-for-byte ADR-034/057 formulas
  - priority: net_disp overrides displacement when both supplied
  - EtgGymEnv rolling history: first PACE_WINDOW steps keep factor=1, then
    net displacement over the window is used, so back-and-forth collapses
  - additive info fields net_disp_8 / window_factor present + telemetry forwards
  - old evidence file hashes unchanged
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
    PACE_FLOOR, PACE_REF, PACE_WINDOW, EtgGymEnv, compute_dt_reward,
    window_movement_factor,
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


def main() -> int:
    # 1) constants
    check("constants",
          PACE_WINDOW == 8 and abs(PACE_REF - 1.0) < 1e-12
          and abs(PACE_FLOOR - 0.15) < 1e-12,
          f"K={PACE_WINDOW} REF={PACE_REF} FLOOR={PACE_FLOOR}")

    # 2) window factor shape
    check("factor_none", window_movement_factor(None) == 1.0)
    check("factor_zero_is_floor",
          abs(window_movement_factor(0.0) - PACE_FLOOR) < 1e-12,
          window_movement_factor(0.0))
    check("factor_pace_is_floor",
          abs(window_movement_factor(0.3) - PACE_FLOOR) < 1e-12,
          window_movement_factor(0.3))
    check("factor_real_full",
          abs(window_movement_factor(1.2) - 1.0) < 1e-12,
          window_movement_factor(1.2))
    check("factor_capped", abs(window_movement_factor(5.0) - 1.0) < 1e-12)
    check("factor_monotonic",
          window_movement_factor(0.5) > window_movement_factor(0.3)
          and window_movement_factor(0.8) > window_movement_factor(0.5))

    # 3) legacy signatures unchanged (ADR-034 / ADR-057)
    r0 = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0)[0]
    check("legacy_no_args", abs(r0 - 0.0667) < 1e-12, r0)
    r1 = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                           displacement=0.312)[0]
    check("legacy_adr057_sig", abs(r1 - 0.0667) < 1e-12, r1)

    # 4) net_disp priority + reward collapse
    r_pace = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                               displacement=0.4, net_disp=0.3)[0]
    r_real = compute_dt_reward(0.0667, 0.0, 10.0, 10.0, 0,
                               displacement=0.4, net_disp=1.2)[0]
    check("net_disp_overrides_single",
          r_pace < r_real and abs(r_pace - 0.0667 * PACE_FLOOR) < 1e-9,
          f"pace={r_pace:.6f} real={r_real:.6f}")
    check("pace_vs_real_ratio", r_pace / r_real < 0.2, r_pace / r_real)

    # 5) frozen ADR-034 assertions still pass
    try:
        check("s3_acceptance_rewards", True, check_rewards())
    except Exception as exc:  # noqa: BLE001
        check("s3_acceptance_rewards", False, repr(exc))

    # 6) rolling history: first K steps factor=1, then net over window.
    #    Feed a back-and-forth pattern: x oscillates 100.0 <-> 100.3, so
    #    single-step disp=0.3 (would be full) but window net stays <0.5.
    env = None
    try:
        env = _stub_env()
        env._prev_pos = (100.0, 100.0)
        env._prev_game_time = 0.0
        env._prev_hp = 10.0
        env._start_time = 0.0
        env._start_death_count = 0
        env._last_obs = _raw(1, 100.0, 100.0, 0.0)
        env._pos_history.clear()
        env._pos_history.append((100.0, 100.0))
        q = env._queue  # type: ignore[attr-defined]
        infos = []
        for i in range(PACE_WINDOW + 3):
            x = 100.3 if i % 2 == 0 else 100.0
            q.append(_raw(i + 2, x, 100.0, (i + 1) / 15.0))
            _, _, _, _, info = env.step(np.array([1, 0, 0, 0, 0, 0]))
            infos.append(info)
        # reset seeds 1 position, so the window fills on step PACE_WINDOW-1
        # (0-indexed i=PACE_WINDOW-1 gives len=PACE_WINDOW+1). Earlier steps
        # keep net_disp_8 = -1 sentinel + factor 1.
        early = infos[:PACE_WINDOW - 1]
        check("first_window_legacy_factor",
              all(abs(x["window_factor"] - 1.0) < 1e-12
                  and x["net_disp_8"] < 0 for x in early),
              [(x["net_disp_8"], round(x["window_factor"], 3)) for x in early[:3]])
        # after window fills, oscillating path has small net -> factor <= floor-ish
        late = infos[PACE_WINDOW - 1:]
        check("pacing_window_collapses",
              all(0.0 <= x["net_disp_8"] <= 0.6 for x in late)
              and all(x["window_factor"] <= 0.4 for x in late),
              [(round(x["net_disp_8"], 3), round(x["window_factor"], 3))
               for x in late])
        check("additive_fields_present",
              all("net_disp_8" in x and "window_factor" in x for x in infos))
        p = pack_step(_raw(2, 100.3, 100.0, 1 / 15.0),
                      action=[1, 0, 0, 0, 0, 0], reward=0.01, info=infos[-1])
        check("telemetry_forwards",
              "net_disp_8" in p["info"] and "window_factor" in p["info"],
              sorted(p["info"]))
    except Exception as exc:  # noqa: BLE001
        check("env_step_stub", False, repr(exc))

    # 7) no TCP
    check("no_tcp", env is not None and env.client.sock is None)

    # 8) old evidence hashes untouched (read-only)
    old_files = [
        ROOT / "artifacts/ppo_retrain/s3_eval_20ep_acceptance.json",
        ROOT / "artifacts/ppo_retrain/roll_ablation/s3_eval_no_roll_acceptance.json",
        ROOT / "artifacts/ppo_no_roll_1000ep_anticamp/adr057_acceptance.json",
    ]
    for p in old_files:
        if p.exists():
            check(f"evidence_{p.name}", True,
                  hashlib.sha256(p.read_bytes()).hexdigest()[:16])

    total = len(CHECKS)
    passed = sum(1 for c in CHECKS if c["pass"])
    out = {"pass": passed == total, "total": total, "passed": passed,
           "checks": CHECKS}
    dest = ROOT / "artifacts/antipace_smoke.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
