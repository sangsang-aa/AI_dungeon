"""Audit pre-hit observations, never using a vanished projectile as evidence of safety."""
from collections import Counter
import argparse
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from etg_gym.bc_data import reconstruct_raw
from etg_gym.mpc import paths, threat_gaps, stop_guard


def forecast(row):
    raw = reconstruct_raw(row)
    _, curves = paths(raw)
    bullets, bodies = threat_gaps(raw, curves)
    gap = np.minimum(bullets, bodies)
    assert np.isfinite(gap).all()
    return dict(bullet=float(bullets[0, 0].min()), body=float(bodies[0, 0].min()),
                best_move=float(gap[1:].min(axis=-1).max()),
                best_after_stop=float(gap[0].min(axis=-1).max()))


def audit(folder, expected):
    report = json.loads((folder / "eval.json").read_text(encoding="utf8"))
    files = sorted((folder / report["session"]).glob("episode_*.jsonl"))
    assert len(files) == len(report["episodes"]) == expected
    assert report["temperature"] == .55 and report["fixed_penalty"] and report["predictive"]
    assert report["nonfinite"] == report["reconnects"] == 0
    steps, hits, events = Counter(), Counter(), []
    interventions = switches = 0
    redirects = []
    for idx, (file, ep) in enumerate(zip(files, report["episodes"]), 1):
        with file.open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
        assert len(rows) == ep["steps"] and rows[-1]["info"]["episode_reason"] == ep["reason"]
        hp, damage, streak = 3., 0., 0
        duration = changes = 0
        for i, row in enumerate(rows):
            move, roll = row["action"]
            info = row["info"]
            assert idx == ep["index"] == row["episode"] and move in range(9) and not roll
            assert info["fixed"] and not info["escape_count"] and not info["effective_roll"]
            assert len(row["enemies"]) == 3 and all(e["radius"] > 0 for e in row["enemies"])
            assert not i or row["seq"] > rows[i-1]["seq"]
            if report.get("stop_guard"):
                proposed = info["proposed_move"]
                if proposed != move:
                    assert proposed == 0 and move != 0
                    interventions += 1
                # The first action lacks a preceding observation in step-only logs.
                if proposed != move and i > 0:
                    prev = rows[i-1]
                    raw = reconstruct_raw(prev)
                    # Replays round positions to three decimals, so report discrepancies.
                    bullets, bodies = threat_gaps(raw, paths(raw)[1])
                    redirects.append(dict(episode=idx, step=i+1, move=move,
                                          matched=move in stop_guard(raw),
                                          bullet=bool(bullets[0, 0, :3].min() <= 0),
                                          body=bool(bodies[0, 0, :3].min() <= 0)))
            duration += info["dt"]
            changes += int(i > 0 and rows[i-1]["action"][0] != move)
            streak = streak + 1 if move == 0 else 0
            key = "move" if move else "long" if streak >= 7 else "short"
            steps[key] += 1
            loss = info["damage_taken"]
            assert loss == max(0., hp - row["player"]["hp"])
            hp = row["player"]["hp"]
            if loss:
                hits[key] += 1
                damage += loss
                events.append(dict(episode=idx, step=i+1, streak=streak, loss=loss,
                                   redirected=info.get("proposed_move", move) != move,
                                   recent=any(r["info"].get("proposed_move", r["action"][0])
                                              != r["action"][0] for r in rows[max(i-2, 0):i+1]),
                                   before=[forecast(rows[i-k]) for k in range(1, min(i, 3)+1)]))
        assert damage == ep["damage"]
        assert changes == ep["switches"] and round(min(duration, 60.), 3) == ep["survival_s"]
        switches += changes
    windows = []
    for k in range(1, 4):
        # Only compare actions when the entire observed interval was stopped.
        samples = [e["before"][k-1] for e in events if e["streak"] >= k and len(e["before"]) >= k]
        windows.append(dict(k=k, stops=len(samples), bullet=sum(s["bullet"] <= 0 for s in samples),
                            body=sum(s["body"] <= 0 for s in samples),
                            danger=sum(s["body"] < 1.1 for s in samples),
                            choice=sum(min(s["bullet"], s["body"]) <= 0 < s["best_move"]
                                       for s in samples),
                            late=sum(min(s["bullet"], s["body"]) <= 0 < s["best_after_stop"]
                                     for s in samples)))
    assert report["seed"] == 20261221
    assert report["checkpoint_sha256"] == "fa5391e029223ed33f010f110486dc19404c1d2ee3c127e458235f0265922a92"
    seconds = sum(e["survival_s"] for e in report["episodes"])
    success = sum(e["reason"] == "timeout" for e in report["episodes"])
    damage = sum(e["loss"] for e in events)
    assert success == report["sampled"]["success"] and damage / expected == report["sampled"]["mean_damage"]
    assert switches / seconds == report["sampled"]["switches_s"]
    return dict(steps=steps, hits=hits, windows=windows, events=events, redirects=redirects,
                redirected_hits=sum(e["redirected"] for e in events),
                recent_hits=sum(e["recent"] for e in events),
                matched=sum(r["matched"] for r in redirects),
                bullet=sum(r["bullet"] for r in redirects), body=sum(r["body"] for r in redirects),
                interventions=interventions, success=success, damage=damage, switches_s=switches/seconds)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--events", action="store_true")
    parser.add_argument("--guard", type=Path, help="Verify a guarded evaluation folder")
    parser.add_argument("--episodes", type=int, default=20)
    args = parser.parse_args()
    groups = [(ROOT / "artifacts" / "adr088_temperature", 20),
              (ROOT / "artifacts" / "adr088_temperature_demo5", 5)]
    if args.guard:
        groups = [(args.guard, args.episodes)]
    for folder, n in groups:
        result = audit(folder, n)
        if args.guard:
            assert result["interventions"] > 0
        if not args.events:
            del result["events"]
            del result["redirects"]
        print(json.dumps({folder.name: result}, allow_nan=False))
