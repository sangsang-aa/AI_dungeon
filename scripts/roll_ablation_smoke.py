r"""ADR-053 phase 0 offline smoke: roll-off A/B plumbing.

Pure offline: creates an EtgGymEnv object but never connects to TCP 8765,
never starts the game/training, and never overwrites baseline evidence.

Run: .\.venv\Scripts\python.exe scripts\roll_ablation_smoke.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.telemetry import pack_step  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper  # noqa: E402
from stable_baselines3 import PPO  # noqa: E402
from stable_baselines3.common.monitor import Monitor  # noqa: E402

from eval_ppo import make_parser  # noqa: E402
from train_ppo import evaluate_same_env  # noqa: E402

BASELINE_FILES = [
    ROOT / "artifacts" / "ppo_retrain" / "s3_eval_20ep_100352.json",
    ROOT / "artifacts" / "ppo_retrain" / "s3_eval_20ep_acceptance.json",
    ROOT / "artifacts" / "ppo_retrain" / "ckpt_100352.zip",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _StubStepEnv(gym.Env):
    """No-TCP gym stub: step never talks to the game."""

    def __init__(self) -> None:
        super().__init__()
        self.action_space = gym.spaces.MultiDiscrete([9, 2])
        self.observation_space = gym.spaces.Box(low=0.0, high=1.0,
                                                shape=(1,), dtype=np.float32)

    def reset(self):
        return None, {}

    def step(self, action):
        self.last_action = list(action)
        return None, 0.0, False, False, {}

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        return {"player": {"x": 10.0, "y": 10.0},
                "room": {"base_x": 0, "base_y": 0, "dims_x": 20,
                         "dims_y": 20, "walls": []}}


class _StubVec:
    """Minimal VecEnv stand-in for the roll-evidence aggregator."""

    def reset(self):
        return None

    def step(self, actions):
        return (
            None,
            [0.0],
            [True],
            [{"requested_roll": 1, "effective_roll": 0, "roll_disabled": True,
              "escape_count": 0, "escape_source": "additive", "fixed": True,
              "episode_reason": "death", "dt": 0.0667, "damage_taken": 0.0,
              "death_delta": 1}],
        )


class _StubModel:
    def __init__(self) -> None:
        self.vec = _StubVec()

    def predict(self, obs, deterministic=False):
        return np.array([5, 1]), None

    def get_env(self):
        return self.vec


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    before = {str(p.relative_to(ROOT)): sha256(p) for p in BASELINE_FILES if p.is_file()}
    check("baseline_evidence_present", len(before) == len(BASELINE_FILES),
          {"files": sorted(before)})

    base = EtgGymEnv()
    on = DemoAActionWrapper(base)
    off = DemoAActionWrapper(base, roll_enabled=False)
    check("action_space_unchanged",
          on.action_space.nvec.tolist() == [9, 2] == off.action_space.nvec.tolist(),
          {"on": on.action_space.nvec.tolist(), "off": off.action_space.nvec.tolist()})

    on_out = on.action([5, 1]).tolist()
    off_out = off.action([5, 1]).tolist()
    check("roll_on_default_unchanged", on_out == [5, 0, 0, 1, 0, 0], on_out)
    check("roll_off_delivered_zero", off_out == [5, 0, 0, 0, 0, 0], off_out)

    step_stub = _StubStepEnv()
    _, _, _, _, info = DemoAActionWrapper(step_stub, roll_enabled=False).step([5, 1])
    check("additive_roll_info",
          info.get("requested_roll") == 1 and info.get("effective_roll") == 0
          and info.get("roll_disabled") is True
          and step_stub.last_action == [5, 0, 0, 0, 0, 0],
          {k: info.get(k) for k in ("requested_roll", "effective_roll", "roll_disabled")})

    roll_payload = pack_step(
        {"player": {}, "room": {}}, action=[5, 1],
        info={"episode_reason": "running", "death_count": 0,
              "requested_roll": 1, "effective_roll": 0, "roll_disabled": True},
    )
    old_payload = pack_step(
        {"player": {}, "room": {}}, action=[5, 0],
        info={"episode_reason": "running", "death_count": 0},
    )
    check("telemetry_roll_info_additive",
          roll_payload["info"].get("requested_roll") == 1
          and roll_payload["info"].get("effective_roll") == 0
          and roll_payload["info"].get("roll_disabled") is True,
          roll_payload["info"])
    check("telemetry_old_info_unchanged",
          set(old_payload["info"]) == {"episode_reason", "death_count"},
          old_payload["info"])

    env = Monitor(DemoAActionWrapper(EtgGymEnv(), roll_enabled=False))
    model = PPO.load(str(ROOT / "artifacts" / "ppo_retrain" / "ckpt_100352.zip"),
                     env=env, device="cpu", verbose=0)
    check("old_ckpt_loads_with_roll_off",
          int(model.num_timesteps) == 100352
          and model.policy.action_space.nvec.tolist() == [9, 2],
          {"num_timesteps": int(model.num_timesteps),
           "action_nvec": model.policy.action_space.nvec.tolist()})

    # No EtgGymEnv instance created above may have opened a socket.
    check("no_tcp_connection",
          all(e.client.sock is None for e in (base, env.env.env)),
          "all EtgGymEnv sockets are None")

    parser = make_parser()
    parsed = parser.parse_args(["--ckpt", "ckpt.zip", "--no-roll", "--record"])
    check("eval_no_roll_flag", parsed.no_roll and parsed.record,
          {"no_roll": parsed.no_roll, "record": parsed.record})

    aggregated = evaluate_same_env(_StubModel(), 1, mix_deterministic=False)
    check("roll_evidence_aggregation",
          aggregated["requested_roll_count"] == 1
          and aggregated["effective_roll_count"] == 0
          and aggregated["roll_disabled"] is True,
          {k: aggregated[k] for k in ("requested_roll_count", "effective_roll_count",
                                      "roll_disabled")})

    eval_src = (ROOT / "scripts" / "eval_ppo.py").read_text(encoding="utf-8")
    check("ablation_output_namespace",
          "roll_ablation" in eval_src and "s3_eval_no_roll_" in eval_src,
          "eval_ppo.py writes to artifacts/ppo_retrain/roll_ablation/")

    after = {str(p.relative_to(ROOT)): sha256(p) for p in BASELINE_FILES if p.is_file()}
    check("baseline_evidence_unchanged", before == after,
          {"before": before, "after": after})

    passed = sum(1 for c in checks if c["pass"])
    payload = {
        "stage": "ADR-053 phase 0 offline smoke",
        "pass": passed == len(checks),
        "checks": passed,
        "total": len(checks),
        "results": checks,
        "note": "No TCP, no game, no training; baseline ckpt/eval hashes verified unchanged.",
    }
    out = ROOT / "artifacts" / "roll_ablation_smoke.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"[out] wrote {out}")
    return 0 if payload["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
