"""Audit button edges, actual movement and paired frozen outcomes frame by frame."""
import argparse
import json
from math import hypot
from pathlib import Path
from statistics import median

if __package__:
    from . import adr135_coverage as run
else:
    import adr135_coverage as run

from etg_gym.mpc import DIR


def audit(rows):
    lock = 0
    starts = []
    for i, r in enumerate(rows[1:], 1):
        raw, prev, info = r["raw"], rows[i-1]["raw"], r["info"]
        move, press = r["action"]
        assert move == info["effective_move"] and press == info["effective_roll"]
        assert bool(lock) == info["roll_direction_locked"] == prev["player"]["rolling"]
        assert not lock or (move == lock and not press)
        assert raw["events"]["roll"]["id"] - prev["events"]["roll"]["id"] == press
        assert bool(press) == info["roll_started"]
        if press:
            assert 1 <= move <= 8 and not lock and raw["player"]["rolling"]
            assert i == 1 or rows[i-1]["action"][1] == 0
            starts.append(dict(step=i, move=move, landed=False, hit=False, contact=False))
            origin = prev
            lock = move
        if lock:
            event = starts[-1]
            event.update(hit=event["hit"] or info["damage_taken"] > 0,
                         contact=raw["events"]["roll"]["contact"])
            if not raw["player"]["rolling"] and info["episode_reason"] != "death":
                dx, dy = (raw["player"][k]-origin["player"][k] for k in ("x", "y"))
                vx, vy = map(float, DIR[lock])
                event.update(landed=True, steps=i-event["step"]+1,
                             duration=round(raw["time"]-origin["time"], 4),
                             distance=round(hypot(dx, dy), 4), forward=round(dx*vx+dy*vy, 4))
                lock = 0
        else:
            assert not raw["player"]["rolling"]
    return starts


def report(root, baseline):
    games, prior, starts = {}, {}, []
    setup = run.p.load(root/"setup.json")
    old = run.p.load(baseline/"setup.json")
    assert setup["setups"]["p01"] == dict(old["setups"]["p01"], directed=True)
    assert setup["updates"] == old["updates"] == 0 and not setup["bonus"] and not old["bonus"]
    for name, rate, seed in run.plan():
        if rate != "p01":
            continue
        g = run.p.load(root/(name+".json"))
        b = run.p.load(baseline/(name+".json"))
        assert g["seed"] == b["seed"] == seed and not g["training"] and not b["training"]
        rows = run.p.read_rows(root/name/str(len(g["rejected"]))/(name+".jsonl"))
        assert len(rows) == g["steps"]+1 and rows[-1]["terminated"]
        events = audit(rows)
        assert len(events) == g["requests"] == g["starts"]
        starts.extend(dict(e, game=name) for e in events)
        games[name], prior[name] = g, b
    completed = [e for e in starts if e["landed"]]
    def spread(key):
        v = [e[key] for e in completed]
        return [min(v), median(v), max(v)] if v else []
    delta = [g["damage"] - prior[k]["damage"] for k, g in games.items()]
    totals = run.summarize(games)
    assert totals == run.p.load(root/"progress.json")
    return dict(new=totals["p01"], previous=run.summarize(prior)["p01"],
                damage_lower=sum(v < 0 for v in delta), damage_higher=sum(v > 0 for v in delta),
                damage_tied=delta.count(0), completed=len(completed),
                duration=spread("duration"), distance=spread("distance"), forward=spread("forward"),
                incomplete=[e for e in starts if not e["landed"]],
                short_or_reverse=[e for e in completed if e["forward"] < 1],
                under_half_distance=[e for e in completed if e["distance"] < 2.7],
                flags={k: g["flags"] for k, g in games.items() if g["flags"]},
                rejected={k: g["rejected"] for k, g in games.items() if g["rejected"]},
                joint_error=max(g["joint_error"] for g in games.values()),
                gae_error=max(g["gae_error"] for g in games.values()))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = report(args.root, args.baseline)
    if args.out:
        run.joint.prior.write(args.out, data)
    print(json.dumps(data, indent=2, allow_nan=False))
