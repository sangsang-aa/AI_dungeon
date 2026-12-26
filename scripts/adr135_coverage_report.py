"""Read-only analysis of paired frozen roll exploration."""
import argparse
import json
from math import hypot
from pathlib import Path
from statistics import median

if __package__:
    from . import adr135_coverage as run
else:
    import adr135_coverage as run


def separation(raw):
    p = raw["player"]
    return min(hypot(e["x"]-p["x"], e["y"]-p["y"]) for e in raw["room"]["enemies"])


def rolls(rows):
    events = []
    for i, r in enumerate(rows[1:], 1):
        info = r["info"]
        e = r["raw"]["events"]["roll"]
        if info["roll_started"]:
            before = rows[i-1]["raw"]
            label = "fallback" if not r["action"][0] else "directed"
            events.append(dict(step=i, source="chained" if info["roll_direction_locked"] else label,
                               direction=info["effective_move"], start_distance=separation(before),
                               landing_distance=None, min_distance=separation(before), hurt=False,
                               loss=0., lag=None, advantage=0., later_hit=False))
        if not e["id"]:
            continue
        assert len(events) == e["id"]
        event = events[-1]
        event.update(e)
        if info["roll_started"] or info["roll_direction_locked"]:
            event["loss"] += info["damage_taken"]
            event["hurt"] |= info["damage_taken"] > 0
            if info["episode_reason"] != "death":
                distance = separation(r["raw"])
                event["min_distance"] = min(event["min_distance"], distance)
                if not r["raw"]["player"]["rolling"]:
                    event.update(landing_distance=distance, landed_at=r["raw"]["time"])
        elif (info["damage_taken"] and "landed_at" in event
              and r["raw"]["time"]-event["landed_at"] <= .2+1e-9):
            event["later_hit"] = True
        if info["effective_dodge"]:
            assert event["matched"] and not event["contact"] and not event["hurt"]
            event["lag"] = i - event["step"]
            event["advantage"] = info["candidate_bonus"] * run.joint.PARAMS["gae_lambda"]**event["lag"]
        assert info["applied_bonus"] == 0 and r["reward"] == info["survival_reward"]
    return events


def group(events):
    def middle(values):
        return round(median(values), 3) if values else None
    completed = [e for e in events if e["landing_distance"] is not None]
    return dict(n=len(events), hurt=sum(e["hurt"] for e in events),
                threatened=sum(e["threats"] > 0 for e in events),
                vulnerable=sum(e["vulnerable"] for e in events),
                cross=sum(e["crossed"] for e in events), matched=sum(e["matched"] for e in events),
                effective=sum(e["lag"] is not None for e in events),
                contacts=sum(e["contact"] for e in events), loss=sum(e["loss"] for e in events),
                later_hit=sum(e["later_hit"] for e in events),
                completed=len(completed), start=middle([e["start_distance"] for e in completed]),
                minimum=middle([e["min_distance"] for e in completed]),
                landing=middle([e["landing_distance"] for e in completed]),
                closer=sum(e["landing_distance"] < e["start_distance"] for e in completed),
                below_two=sum(e["min_distance"] < 2 for e in completed))


def distance_bins(events):
    """Compare like initial distances with no predicted bullet and no prior protection."""
    result = {}
    for source in ("fallback", "directed"):
        selected = [e for e in events if e["source"] == source and e["vulnerable"] and not e["threats"]]
        result[source] = []
        for low, high in ((0, 4), (4, 6), (6, 8), (8, float("inf"))):
            bucket = [e for e in selected if low <= e["start_distance"] < high]
            result[source].append(dict(from_tiles=low, n=len(bucket), hurt=sum(e["hurt"] for e in bucket)))
    return result


def report(root):
    games, all_events = {}, []
    for name, rate, seed in run.plan():
        g = run.p.load(root/(name+".json"))
        assert (g["rate"], g["seed"]) == (rate, seed)
        assert not g["training"] and not g["bonus_enabled"] and g["mixed_movement"]
        rows = run.p.read_rows(root/name/str(len(g["rejected"]))/(name+".jsonl"))
        assert len(rows) == g["steps"]+1 and rows[-1]["terminated"]
        events = rolls(rows)
        assert len(events) == g["starts"] and sum(e["lag"] is not None for e in events) == g["effective"]
        for e in events:
            e.update(game=name, rate=rate)
        for label, counted in g["roll_groups"].items():
            observed = group([e for e in events if e["source"] == label])
            assert all(observed[k] == counted[k] for k in
                       ("hurt", "contacts", "matched", "effective", "threatened"))
            assert observed["n"] == counted["starts"] and observed["cross"] == counted["crossed"]
        games[name] = g
        all_events.extend(events)
    totals = run.summarize(games)
    assert totals == run.p.load(root/"progress.json")
    pairs = {}
    for k in ("damage", "starts", "roll_hits", "effective"):
        diff = [games[f"pair{i:02d}_p02"][k]-games[f"pair{i:02d}_p01"][k] for i in range(1, run.PAIRS+1)]
        pairs[k] = dict(increased=sum(d > 0 for d in diff), decreased=sum(d < 0 for d in diff),
                        tied=diff.count(0), mean_difference=sum(diff)/len(diff))
    return dict(totals=totals, p02_minus_p01=pairs, unprotected_no_threat=distance_bins(all_events),
                sources={s: group([e for e in all_events if e["source"] == s])
                         for s in ("fallback", "directed", "chained")},
                flagged={n: g["flags"] for n, g in games.items() if g["flags"]},
                rejected={n: g["rejected"] for n, g in games.items() if g["rejected"]},
                max_joint_error=max(g["joint_error"] for g in games.values()),
                max_gae_error=max(g["gae_error"] for g in games.values()),
                successes=[e for e in all_events if e["lag"] is not None])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = report(args.root)
    if args.out:
        run.joint.prior.write(args.out, result)
    print(json.dumps(result, indent=2, allow_nan=False))
