"""Reconcile fixed-room ablation results with all three sets of replays."""
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "artifacts"
OUT = ROOT / "adr086_ablation"


def summarize(folder, name):
    report = json.loads((folder / "eval.json").read_text(encoding="utf8"))
    assert report["nonfinite"] == report["reconnects"] == 0
    if name != "ppo":
        assert report["variant"] == name and report["predictive"] == (name == "mpc")
    paths = sorted((folder / report["session"]).glob("episode_*.jsonl"))
    assert len(paths) == len(report["episodes"]) == 20
    for i, (p, ep) in enumerate(zip(paths, report["episodes"]), 1):
        assert ep["index"] == i and ep["deterministic"] == bool(i % 2)
        with p.open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
        assert len(rows) == ep["steps"] and rows[-1]["info"]["episode_reason"] == ep["reason"]
        assert ep["reason"] in ("timeout", "death")
        assert all(r["episode"] == i and r["info"]["fixed"] and r["info"]["escape_count"] == 0
                   and r["action"][1] == 0 for r in rows)
        assert sum(a["action"] != b["action"] for a,b in zip(rows,rows[1:])) == ep["switches"]
    result = {}
    for det, key in ((True, "det"), (False, "sampled")):
        group = [r for r in report["episodes"] if r["deterministic"] == det]
        times = [r["survival_s"] for r in group]
        hz = sum(r["switches"] for r in group) / sum(times)
        result[key] = dict(mean=statistics.mean(times), median=statistics.median(times),
                           mean_damage=statistics.mean(r["damage"] for r in group),
                           success=sum(r["reason"] == "timeout" for r in group),
                           switches_s=hz)
        assert result[key] == report[key]
        result[key]["gap_to_human"] = abs(hz - 3.05)
    return result


if __name__ == "__main__":
    summary = {k: summarize(OUT / k if k != "ppo" else ROOT / "adr085_mpc_human", k)
               for k in ("mpc", "control", "ppo")}
    print(json.dumps(summary))
