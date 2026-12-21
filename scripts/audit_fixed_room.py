"""Reproduce the 2026-12-21 fixed-room audit from archived runs, offline."""
import json
import math
import statistics as stats
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.bc_data import reconstruct_raw
from etg_gym.obs import V4_PLAYER_RADIUS, bullet_eta
from etg_gym.rule_bot import RuleBot

ART = ROOT / "artifacts"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def geometric_test(player, bullet):
    """Compare ETA <= 0.5 with a stationary circle and linear projectile."""
    x, y = player["x"], player["y"]
    vx, vy = bullet["vx"], bullet["vy"]
    dx, dy = bullet["x"] - x, bullet["y"] - y
    radius = bullet["radius"]
    eta = bullet_eta(bullet["x"], bullet["y"], vx, vy, radius, x, y)
    t = -(dx * vx + dy * vy) / max(1e-12, vx * vx + vy * vy)
    t = min(0.5, max(0, t))
    intersects = math.hypot(dx + t * vx, dy + t * vy) <= radius + V4_PLAYER_RADIUS
    return eta <= 0.5, intersects


def replay(folder, teacher):
    files = sorted(folder.rglob("episode_*.jsonl"))
    counts = Counter()
    gaps = []
    for path in files:
        with path.open(encoding="utf-8-sig") as stream:
            rows = [json.loads(line) for line in stream]
        assert all(r["type"] == "step" and r["info"]["fixed"] for r in rows)
        assert all(r["action"][1] == 0 and not r["player"]["rolling"] for r in rows)
        assert rows[-1]["info"]["episode_reason"] == "timeout"
        counts["steps"] += len(rows)
        bot = RuleBot()
        for r, nxt in zip(rows, rows[1:]):
            assert r["episode"] == nxt["episode"] and r["seq"] < nxt["seq"]
            dt = nxt["t"] - r["t"]
            gaps.append(dt)
            counts["effective_ms"] += 1000 * nxt["info"]["reward_effective_dt"]
            counts["pairs"] += 1
            counts["switches"] += r["action"][0] != nxt["action"][0]
            counts["time_saturated"] += r["t"] >= 60
            p = r["player"]
            if teacher:
                predicted = bot.select(reconstruct_raw(r))
                counts["same_match"] += predicted == r["action"][0]
                counts["next_match"] += predicted == nxt["action"][0]
            else:
                vx, vy = p["vx"], p["vy"]
                direction = (2 - round(math.atan2(vy, vx) * 4 / math.pi)) % 8 + 1
                if math.hypot(vx, vy) < 0.20:
                    direction = 0
                current = r["info"]["human_move"]
                future = nxt["info"]["human_move"]
                counts["velocity_same"] += direction == current
                counts["velocity_next"] += direction == future
                counts["velocity_next_on_switch"] += current != future and direction == future
            for b in r["projectiles"]:
                urgent, hit = geometric_test(p, b)
                counts["eta_alerts"] += urgent
                counts["alert_without_intersection"] += urgent and not hit
                counts["missed_intersection"] += not urgent and hit
    assert len(files) == (20 if teacher else 15)
    return dict(episodes=len(files), median_dt=round(stats.median(gaps), 4),
                effective_fraction=round(counts.pop("effective_ms") / (1000 * sum(gaps)), 5),
                switches_per_s=round(counts["switches"] / sum(gaps), 4), **counts)


def evaluate(path):
    episodes = read_json(path)["episodes"]
    assert len(episodes) == 20
    result = {}
    for det in (True, False):
        runs = [r for r in episodes if r["deterministic"] == det]
        assert len(runs) == 10
        pairs = [(a, b) for a in runs for b in runs if a["survival_s"] < b["survival_s"]]
        inversions = [(a, b) for a, b in pairs if a["reward"] > b["reward"]]
        part = dict(median_s=round(stats.median(r["survival_s"] for r in runs), 4),
                    deaths=sum(r["deaths"] for r in runs), pairs=len(pairs),
                    reward_inversions=len(inversions))
        if inversions:
            example = max(inversions, key=lambda ab: ab[1]["survival_s"] - ab[0]["survival_s"])
            part["largest_gap"] = [[r[k] for k in ("index", "survival_s", "reward", "damage")]
                                   for r in example]
        result["det" if det else "sampled"] = part
    return result


def policy_probe(names=("adr081_threat_obs_v4", "adr082_enemy_threat_obs_v41")):
    """Score archived policies on the same observations, without taking actions."""
    import numpy as np
    import torch

    sys.path.insert(0, str(ROOT / "scripts"))
    from bc_train import BCPolicy, make_obs_space
    from etg_gym.history import HistoryBuffer
    from etg_gym.obs import pack_obs
    from etg_gym.threat import ThreatTracker

    torch.set_num_threads(4)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    scores = {}
    for name in names:
        meta = torch.load(ART / name / "bc_policy.pt", map_location="cpu", weights_only=True)
        space = make_obs_space(meta["scalar_dim"], grid_channels=meta["grid_channels"],
                               rays_dim=meta["rays_dim"])
        model = BCPolicy(space, n_actions=9, features_dim=meta["features_dim"])
        model.load_state_dict(meta["state_dict"])
        model.to(device).eval()
        scores[name] = {}
        for kind, folder in (("human", "adr065_human_teleop/sessions"),
                             ("rule", "adr071_rule_bot/sessions/eval_20ep")):
            counts = Counter()
            for path in sorted((ART / folder).rglob("episode_*.jsonl")):
                history = HistoryBuffer(meta["history_k"])
                tracker = ThreatTracker()
                with path.open(encoding="utf-8-sig") as stream:
                    rows = [json.loads(line) for line in stream]
                moves = np.array([r["action"][0] for r in rows])
                predictions = []
                with torch.inference_mode():
                    for start in range(0, len(rows), 128):
                        batch = []
                        for row in rows[start:start + 128]:
                            obs = pack_obs(reconstruct_raw(row), version=meta["obs_version"])
                            batch.append(history.push(tracker.push(obs)))
                        inputs = {k: torch.as_tensor(np.stack([o[k] for o in batch]),
                                                     device=device, dtype=torch.float32)
                                  for k in batch[0]}
                        predictions.extend(model(inputs).argmax(1).cpu().tolist())
                # Skip initial padding and final row, which lacks a subsequent action.
                previous = moves[meta["history_k"] - 1:-1]
                actual = moves[meta["history_k"]:]
                pred = np.asarray(predictions)[meta["history_k"] - 1:-1]
                change = previous != actual
                counts["pairs"] += len(change)
                counts["same_match"] += int((pred == previous).sum())
                counts["next_match"] += int((pred == actual).sum())
                counts["changes"] += int(change.sum())
                counts["repeat_on_change"] += int(((pred == previous) & change).sum())
                counts["next_on_change"] += int(((pred == actual) & change).sum())
            scores[name][kind] = dict(counts)
    return scores


def main():
    report = {"human": replay(ART / "adr065_human_teleop/sessions", False),
              "rule": replay(ART / "adr071_rule_bot/sessions/eval_20ep", True),
              "ppo": evaluate(ART / "ppo_no_roll_1000ep_coherence/s3_eval_final_20ep.json")}
    for name in ("adr081_threat_obs_v4", "adr082_enemy_threat_obs_v41"):
        d = ART / name
        train = read_json(d / "bc_train_evidence.json")
        cfg = train["data_cleaning"]
        assert cfg["bot_only"] and cfg["bot_steps"] == report["rule"]["steps"]
        assert cfg["bot_steps"] + cfg["bot_relabel_steps"] == train["dataset"]["n_steps"]
        report[name] = dict(evaluate(d / "bc_eval_20ep.json"),
                            bot_steps=cfg["bot_steps"], relabeled=cfg["bot_relabel_steps"])
    if "--policies" in sys.argv:
        report["policies"] = policy_probe()
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
