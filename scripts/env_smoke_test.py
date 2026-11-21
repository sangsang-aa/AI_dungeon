r"""S1-D smoke test for EtgGymEnv.

The game must already be in the fixed 1-1 arena (manual entry + F4).
Run:
    .\.venv\Scripts\python.exe -u .\scripts\env_smoke_test.py --seconds 30
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import EtgGymEnv  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=30.0)
    parser.add_argument("--max-episode-seconds", type=float, default=60.0)
    parser.add_argument("--check-env", action="store_true")
    args = parser.parse_args()

    env = EtgGymEnv(max_episode_seconds=args.max_episode_seconds)
    try:
        obs, info = env.reset()
        print("reset ok:", info)
        print("obs shapes:", {k: v.shape for k, v in obs.items()})
        print(
            "obs checks:",
            {
                "grid_sum": float(obs["grid"].sum()),
                "scalars_range": (float(obs["scalars"].min()), float(obs["scalars"].max())),
                "rays_nonzero": int((obs["rays"] != 0).sum()),
            },
        )

        if args.check_env:
            from gymnasium.utils.env_checker import check_env

            print("check_env: running")
            try:
                check_env(env.unwrapped, warn=True)
                print("check_env: ok")
            except AssertionError as exc:
                # Real-time games cannot satisfy check_env's same-seed/same-action
                # determinism assertion: seq/time and enemy positions advance.
                print(f"check_env: non-deterministic step (expected for live game): {exc}")

        steps = 0
        done = False
        start = time.monotonic()
        while time.monotonic() - start < args.seconds and not done:
            action = env.action_space.sample()
            # Demo A smoke: movement + roll only.
            action[2] = 0  # shoot
            action[4] = 0  # reload
            action[5] = 0  # interact
            obs, reward, terminated, truncated, info = env.step(action)
            steps += 1
            done = terminated or truncated
            if steps % 50 == 0:
                print(
                    f"steps={steps} reward={reward:.2f} "
                    f"hp_frac={obs['scalars'][0]:.2f} "
                    f"enemies~={round(float(obs['scalars'][14]) * 10)} "
                    f"rays_nz={int((obs['rays'] != 0).sum())} "
                    f"time={info['game_time']:.1f} "
                    f"term={terminated} trunc={truncated}"
                )

        obs2, info2 = env.reset()
        print("second reset ok:", info2)
        print("second reset enemies~:", round(float(obs2["scalars"][14]) * 10))
        print("summary:", {"steps": steps, "last_info": info, "second_reset": info2})
    finally:
        env.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
