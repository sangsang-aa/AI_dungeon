"""Reconcile fixed-room ablations with their replays, optionally including ADR-087."""
import argparse
import hashlib
from itertools import groupby
from collections import Counter
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "artifacts"
OUT = ROOT / "adr086_ablation"


def stop_counts(rows):
    """Count HP drops on seven consecutive stop commands including the current one."""
    counts = Counter()
    streak = 0
    previous_hp = rows[0]["player"]["hp"]
    for row in rows:
        streak = streak + 1 if row["action"][0] == 0 else 0
        hp = row["player"]["hp"]
        counts["steps"] += 1
        counts["stopped"] += int(streak > 0)
        counts["long_stop_steps"] += int(streak >= 7)
        counts["drops"] += int(hp < previous_hp)
        counts["long_stop_drops"] += int(streak >= 7 and hp < previous_hp)
        previous_hp = hp
    return counts


def stop_lengths(paths):
    lengths = []
    total = 0
    for path in paths:
        with path.open(encoding="utf8") as stream:
            actions = (json.loads(line)["action"][0] for line in stream)
            for action, group in groupby(actions):
                size = sum(1 for _ in group)
                total += size
                if action == 0:
                    lengths.append(size)
    return dict(count=len(lengths), per_100=100 * len(lengths) / total,
                median=statistics.median(lengths) if lengths else None,
                mean=statistics.mean(lengths) if lengths else None,
                at_least_seven=sum(n >= 7 for n in lengths))


def summarize(folder, name):
    report = json.loads((folder / "eval.json").read_text(encoding="utf8"))
    assert report["nonfinite"] == report["reconnects"] == 0
    tempered = name == "temperature"
    if tempered:
        checkpoint = ROOT / "adr085_mpc_human/ppo.zip"
        assert report["checkpoint_sha256"] == hashlib.sha256(checkpoint.read_bytes()).hexdigest()
        assert report["variant"] == "ppo" and report["predictive"] and report["fixed_penalty"]
        assert report["temperature"] == .55 and report["seed"] == 20261221
    elif name != "ppo":
        assert report["variant"] == name and report["predictive"] == (name != "control")
    if name == "learned":
        assert report["fixed_penalty"] is False and report["seed"] == 20261221
        offline = json.loads((folder / "offline.json").read_text(encoding="utf8"))
        baseline = json.loads((ROOT / "adr085_mpc_human/offline.json").read_text(encoding="utf8"))
        assert offline["sessions"] == baseline["sessions"] and offline["seed"] == report["seed"]
        assert offline["predictive"] and not offline["fixed_penalty"]
        assert offline["training_pairs"] == 8594
        assert offline["learned"]["steps"] == 4367 and offline["learned"]["changes"] == 753
    paths = sorted((folder / report["session"]).glob("episode_*.jsonl"))
    assert len(paths) == len(report["episodes"]) == 20
    stops = {True: Counter(), False: Counter()}
    for i, (p, ep) in enumerate(zip(paths, report["episodes"]), 1):
        assert ep["index"] == i and ep["deterministic"] == (not tempered and bool(i % 2))
        with p.open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
        assert len(rows) == ep["steps"] and rows[-1]["info"]["episode_reason"] == ep["reason"]
        assert ep["reason"] in ("timeout", "death")
        assert all(r["episode"] == i and r["info"]["fixed"] and r["info"]["escape_count"] == 0
                   and r["action"][0] in range(9) and r["action"][1] == 0
                   and not r["player"]["rolling"] and not r["info"]["effective_roll"] for r in rows)
        assert sum(a["action"] != b["action"] for a,b in zip(rows,rows[1:])) == ep["switches"]
        stops[ep["deterministic"]].update(stop_counts(rows))
        if tempered:
            assert all(0 <= r["info"]["dt"] <= .2 for r in rows)
            duration = sum(r["info"]["dt"] for r in rows)
            assert round(min(60., duration), 3) == ep["survival_s"]
            assert sum(r["info"]["damage_taken"] for r in rows) == ep["damage"]
            assert all(r["info"]["episode_reason"] == "running" for r in rows[:-1])
        if name == "learned" or tempered:
            hp = [3.] + [r["player"]["hp"] for r in rows]
            assert sum(max(0., a-b) for a,b in zip(hp,hp[1:])) == ep["damage"]
    result = {}
    for det, key in ((True, "det"), (False, "sampled")):
        group = [r for r in report["episodes"] if r["deterministic"] == det]
        if tempered and det:
            assert not group
            continue
        times = [r["survival_s"] for r in group]
        hz = sum(r["switches"] for r in group) / sum(times)
        result[key] = dict(mean=statistics.mean(times), median=statistics.median(times),
                           mean_damage=statistics.mean(r["damage"] for r in group),
                           success=sum(r["reason"] == "timeout" for r in group),
                           switches_s=hz)
        assert result[key] == report[key]
        result[key]["gap_to_human"] = abs(hz - 3.05)
        result[key]["stops"] = stops[det]
        result[key]["long_stop_ratio"] = stops[det]["long_stop_steps"] / stops[det]["steps"]
    return result


def compare_temperature(folder):
    baseline = summarize(ROOT / "adr085_mpc_human", "ppo")
    run = summarize(folder, "temperature")["sampled"]
    passed = run["success"] == 20 and all(
        run["gap_to_human"] < group["gap_to_human"]
        and abs(run["long_stop_ratio"] - .069) < abs(group["long_stop_ratio"] - .069)
        for group in baseline.values())
    report = json.loads((folder / "eval.json").read_text(encoding="utf8"))
    human = sorted((ROOT / "adr065_human_teleop/sessions").glob("*/episode_*.jsonl"))
    assert len(human) == 15
    return dict(baseline=baseline, temperature=run, passed=passed,
                human_stops=stop_lengths(human),
                model_stops=stop_lengths((folder / report["session"]).glob("episode_*.jsonl")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--learned-risk", type=Path, help="ADR-087 output directory")
    modes.add_argument("--temperature-run", type=Path, help="ADR-088 output directory")
    args = parser.parse_args()
    if args.temperature_run:
        print(json.dumps(compare_temperature(args.temperature_run)))
        raise SystemExit
    summary = {k: summarize(OUT / k if k != "ppo" else ROOT / "adr085_mpc_human", k)
               for k in ("mpc", "control", "ppo")}
    if args.learned_risk:
        summary["learned"] = summarize(args.learned_risk, "learned")
        human = Counter()
        files = sorted((ROOT / "adr065_human_teleop/sessions").glob("*/episode_*.jsonl"))
        assert len(files) == 15
        for path in files:
            with path.open(encoding="utf8") as stream:
                human.update(stop_counts([json.loads(line) for line in stream]))
        summary["human"] = human
    print(json.dumps(summary))
