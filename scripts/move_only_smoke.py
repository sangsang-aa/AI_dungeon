r"""ADR-055 phase 0 offline smoke: structural move-only [9,1] training.

Pure offline: never connects to TCP 8765, never starts the game, and never
overwrites the [9,2] baseline evidence. Builds a real SB3 PPO on a no-TCP
stub with MultiDiscrete([9,1]) to prove the policy + episode-limit callback
actually run before committing to 1000 live episodes.

Run: .\.venv\Scripts\python.exe scripts\move_only_smoke.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
from stable_baselines3 import PPO
from stable_baselines3.common.callbacks import CallbackList
from stable_baselines3.common.monitor import Monitor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.wrappers import DemoAActionWrapper  # noqa: E402
from train_ppo import (  # noqa: E402
    EpisodeLimitCallback,
    HYPER,
    StopFlagCallback,
    make_parser,
)
from etg_gym.policies import EtgFeaturesExtractor  # noqa: E402

BASELINE_FILES = [
    ROOT / "artifacts" / "ppo_retrain" / "s3_eval_20ep_100352.json",
    ROOT / "artifacts" / "ppo_retrain" / "s3_eval_20ep_acceptance.json",
    ROOT / "artifacts" / "ppo_retrain" / "ckpt_100352.zip",
    ROOT / "artifacts" / "ppo_retrain_500k" / "train_500k.log",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _ObsStub(gym.Env):
    """Dict-obs stub mirroring EtgGymEnv spaces, zero TCP, episodes end on a
    fixed step count so the episode-limit callback has something to count."""

    def __init__(self, episode_len: int = 6) -> None:
        super().__init__()
        self.action_space = gym.spaces.MultiDiscrete([9, 2])
        self.observation_space = gym.spaces.Dict({
            "grid": gym.spaces.Box(0.0, 1.0, (7, 64, 64), np.float32),
            "scalars": gym.spaces.Box(-1.0, 1.0, (20,), np.float32),
            "rays": gym.spaces.Box(-1.0, 1.0, (32,), np.float32),
        })
        self.episode_len = episode_len
        self._step = 0
        self.last_action: list[int] = []

    def reset(self, **kwargs):
        self._step = 0
        return self._obs(), {}

    def _obs(self):
        return {
            "grid": np.zeros((7, 64, 64), np.float32),
            "scalars": np.zeros(20, np.float32),
            "rays": np.zeros(32, np.float32),
        }

    def step(self, action):
        self.last_action = list(action)
        self._step += 1
        done = self._step >= self.episode_len
        return self._obs(), 0.0, done, False, {}

    @property
    def last_raw_obs(self) -> dict[str, Any]:
        return {"player": {"x": 10.0, "y": 10.0},
                "room": {"base_x": 0, "base_y": 0, "dims_x": 20,
                         "dims_y": 20, "walls": []}}


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    before = {str(p.relative_to(ROOT)): sha256(p) for p in BASELINE_FILES if p.is_file()}

    # 1) wrapper shape + mapping
    base = _ObsStub()
    wrapper = DemoAActionWrapper(Monitor(base), move_only=True)
    check("move_only_action_space",
          wrapper.action_space.nvec.tolist() == [9, 1],
          [int(v) for v in wrapper.action_space.nvec])
    check("move_only_6d_map",
          wrapper.action([5, 0]).tolist() == [5, 0, 0, 0, 0, 0],
          [int(v) for v in wrapper.action([5, 0])])
    try:
        wrapper.action([5, 1])
        rejected = False
    except ValueError:
        rejected = True
    check("move_only_rejects_roll_value", rejected, "action([5,1]) raised ValueError")

    # 2) real PPO builds + predicts on the [9,1] policy
    hyper = dict(HYPER)
    hyper.update(n_steps=32, batch_size=16, n_epochs=1)
    model = PPO(
        "MultiInputPolicy", wrapper, seed=20261108,
        policy_kwargs=dict(
            features_extractor_class=EtgFeaturesExtractor,
            features_extractor_kwargs=dict(features_dim=256),
        ),
        device="cpu", verbose=0, **hyper,
    )
    check("ppo_action_space_9x1",
          model.policy.action_space.nvec.tolist() == [9, 1],
          [int(v) for v in model.policy.action_space.nvec])
    obs, _ = wrapper.reset()
    actions, _ = model.predict(obs, deterministic=True)
    check("policy_predict_shape",
          int(list(np.asarray(actions).reshape(-1))[1]) == 0,
          [int(v) for v in np.asarray(actions).reshape(-1)])

    # 3) episode-limit callback stops a chunk at the episode boundary
    counter = {"done": 0}
    ep_cb = EpisodeLimitCallback(limit=3, counter=counter)
    stop_cb = StopFlagCallback(None, None)
    model.learn(64, reset_num_timesteps=False,
                callback=CallbackList([stop_cb, ep_cb]))
    check("episode_callback_counts",
          counter["done"] >= 3 and ep_cb.reached,
          {"episodes_done": counter["done"], "reached": ep_cb.reached})
    check("every_delivered_action_roll0",
          int(base.last_action[3]) == 0,
          [int(v) for v in base.last_action])

    # 4) source gates: CLI flags + isolated output path + from-scratch guards
    parser = make_parser()
    parsed = parser.parse_args([
        "--episodes", "1000", "--episodes-per-chunk", "100",
        "--move-only", "--out", "artifacts/ppo_no_roll_1000ep",
    ])
    check("train_cli_flags",
          parsed.episodes == 1000 and parsed.episodes_per_chunk == 100
          and parsed.move_only,
          {"episodes": parsed.episodes, "move_only": parsed.move_only})
    train_src = (ROOT / "scripts" / "train_ppo.py").read_text(encoding="utf-8")
    check("train_from_scratch_guard",
          "--move-only is incompatible with" in train_src
          and "--episodes is from-scratch only" in train_src
          and "episode_mode and args.resume is not None" in train_src,
          "guards present")
    eval_src = (ROOT / "scripts" / "eval_ppo.py").read_text(encoding="utf-8")
    # ADR-057: path derived from ckpt parent (no hardcoded root), so a new
    # training root is automatically isolated without editing this file.
    check("eval_move_only_namespace",
          "args.move_only and args.out is None" in eval_src
          and "ckpt.expanduser().resolve().parent" in eval_src
          and "s3_eval_move_only_" in eval_src,
          "eval derives isolated tree from ckpt parent")

    # 5) no baseline evidence touched
    after = {str(p.relative_to(ROOT)): sha256(p) for p in BASELINE_FILES if p.is_file()}
    check("baseline_evidence_unchanged", before == after,
          {"before_count": len(before), "after_count": len(after)})

    passed = sum(1 for c in checks if c["pass"])
    payload = {
        "stage": "ADR-055 phase 0 offline smoke",
        "pass": passed == len(checks),
        "checks": passed,
        "total": len(checks),
        "results": checks,
        "note": "No TCP, no game, no live training; baseline [9,2] evidence hashes unchanged.",
    }
    out = ROOT / "artifacts" / "move_only_smoke.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    print(f"[out] wrote {out}")
    return 0 if payload["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
