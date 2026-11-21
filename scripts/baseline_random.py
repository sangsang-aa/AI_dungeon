r"""S2 random-policy baseline: 10 episodes, reward v1, JSON summary.

Run:
    .\.venv\Scripts\python.exe -u .\scripts\baseline_random.py --episodes 10
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import EtgGymEnv  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--episodes", type=int, default=10)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--max-episode-seconds", type=float, default=60.0)
    parser.add_argument("--wall-seconds", type=float, default=90.0)
    parser.add_argument(
        "--out", default=str(ROOT / "artifacts" / "s2_baseline_random.json")
    )
    args = parser.parse_args()

    random.seed(args.seed)
    env = EtgGymEnv(max_episode_seconds=args.max_episode_seconds)
    env.action_space.seed(args.seed)
    episodes: list[dict] = []
    try:
        for episode in range(1, args.episodes + 1):
            obs, reset_info = env.reset()
            start_time = float(reset_info["game_time"])
            start_death = int(reset_info["death_count"])
            total_reward = 0.0
            damage = 0.0
            steps = 0
            reason = "running"
            wall_start = time.monotonic()
            last_info = reset_info
            while time.monotonic() - wall_start < args.wall_seconds:
                action = env.action_space.sample()
                # Demo A: movement + roll only.
                action[2] = 0  # shoot
                action[4] = 0  # reload
                action[5] = 0  # interact
                obs, reward, terminated, truncated, info = env.step(action)
                total_reward += float(reward)
                damage += float(info.get("damage_taken", 0.0))
                steps += 1
                last_info = info
                reason = str(info.get("episode_reason", reason))
                if terminated or truncated:
                    break
            survival = float(last_info["game_time"]) - start_time
            deaths = int(last_info["death_count"]) - start_death
            row = {
                "episode": episode,
                "steps": steps,
                "reward": total_reward,
                "survival_s": survival,
                "damage_taken": damage,
                "deaths": deaths,
                "reason": reason,
            }
            episodes.append(row)
            print(json.dumps(row, ensure_ascii=False))
    finally:
        env.close()

    summary = {
        "episodes": len(episodes),
        "mean_reward": statistics.fmean(e["reward"] for e in episodes),
        "mean_survival_s": statistics.fmean(e["survival_s"] for e in episodes),
        "mean_damage": statistics.fmean(e["damage_taken"] for e in episodes),
        "mean_steps": statistics.fmean(e["steps"] for e in episodes),
        "deaths": sum(e["deaths"] for e in episodes),
        "reasons": {r: sum(1 for e in episodes if e["reason"] == r) for r in sorted({e["reason"] for e in episodes})},
    }
    payload = {"config": vars(args), "episodes": episodes, "summary": summary}
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print("summary:", json.dumps(summary, ensure_ascii=False))
    print("wrote:", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
