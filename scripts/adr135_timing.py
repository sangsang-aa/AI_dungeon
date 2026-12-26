"""Read-only ADR-135 roll geometry, reward and timing audit. No game or training."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr135_ppo as joint
    from .adr135_directed_report import audit
    from .adr135_coverage_report import separation
else:
    import adr135_ppo as joint
    from adr135_directed_report import audit
    from adr135_coverage_report import separation

from etg_gym.mpc import DIR, RADIUS, SPEED, TIMES, paths, threat_gaps
from etg_gym.dodge import LANDING_CHECK

p = joint.p
GRID = np.linspace(0., 1., 21)


def read(root):
    setup = p.load(root/"setup.json")
    assert not setup["updates"] and not setup["bonus"]
    for name, rate, seed in setup["schedule"]:
        g = p.load(root/(name+".json"))
        assert (g["seed"], g["rate"]) == (seed, rate) and not g["training"]
        rows = p.read_rows(root/name/str(len(g["rejected"]))/(name+".jsonl"))
        assert len(rows) == g["steps"]+1 and rows[-1]["terminated"]
        yield name, rows


def xy(raw):
    return np.array([raw["player"][k] - raw["room"]["base_"+k] for k in "xy"])


def calibrate(source):
    """Use only the earlier frozen batch to estimate bounds and a typical free roll."""
    curves, durations, bounds, protected, exposed = [], [], [], [], []
    for _, rows in read(source):
        pos = np.stack([xy(r["raw"]) for r in rows])
        bounds.append([pos.min(0), pos.max(0)])
        for i, r in enumerate(rows):
            if not i:
                continue
            info = r["info"]
            if info["roll_started"]:
                start = i
            if not info["roll_direction_locked"] or r["raw"]["player"]["rolling"]:
                continue
            seg = rows[start:i+1]
            e = r["raw"]["events"]["roll"]
            if (not e["vulnerable"] or e["contact"] or seg[0]["info"]["roll_direction_locked"]
                    or any(s["info"]["damage_taken"] for s in seg)):
                continue
            times = np.array([s["raw"]["time"]-rows[start-1]["raw"]["time"] for s in seg])
            first = next((j for j, s in enumerate(seg) if not s["raw"]["player"]["invuln"]), None)
            if first is None or first == 0:
                continue
            protected.append(times[first-1])
            exposed.append(times[first])
            durations.append(times[-1])
            delta = pos[start:i+1] - pos[start-1]
            projected = delta @ DIR[info["effective_move"]]
            curves.append(np.interp(GRID, np.r_[0., times/times[-1]], np.r_[0., projected]))
    lo = np.min(np.asarray(bounds)[:, 0], axis=0)
    hi = np.max(np.asarray(bounds)[:, 1], axis=0)
    return dict(low=lo.round(4).tolist(), high=hi.round(4).tolist(), n=len(curves),
                time=round(float(np.median(durations)), 4),
                protected=round(float(np.median(protected)), 4),
                exposed=round(float(np.median(exposed)), 4),
                distance=np.median(curves, axis=0).round(5).tolist())


def swept(curves, times, raw, items):
    """Minimum relative centre distance per direction, entity and time interval."""
    pos = np.array([[e[k]-raw["room"]["base_"+k] for k in "xy"] for e in items])
    vel = np.array([[e["v"+k] for k in "xy"] for e in items])
    relative = curves[:, None] - (pos[:, None] + times[:, None]*vel[:, None])
    start, delta = relative[:, :, :-1], np.diff(relative, axis=2)
    fraction = (-(start*delta).sum(-1) / np.maximum(1e-12, (delta*delta).sum(-1))).clip(0, 1)
    return np.linalg.norm(start+fraction[..., None]*delta, axis=-1)


def forecast(raw, profile):
    """Evaluate all eight directions from just the previous observation."""
    times = GRID * profile["time"]
    t = np.unique(np.append(times, profile["protected"]))
    curves = xy(raw) + DIR[:, None] * np.interp(t, times, profile["distance"])[:, None]
    curves = curves.clip(profile["low"], profile["high"])
    enemy = swept(curves, t, raw, raw["room"]["enemies"]).min(axis=(1, 2))
    bullets = raw["projectiles"]["items"]
    early = np.zeros(9, bool)
    predicted = False
    if bullets:
        radii = np.array([RADIUS+b["radius"] for b in bullets])
        stay = np.repeat(xy(raw)[None, None], 2, axis=1)
        incoming = swept(stay, np.array([0., .4]), raw, bullets)[0, :, 0] <= radii
        predicted = bool(incoming.any())
        if predicted:
            last = np.searchsorted(t, profile["protected"], side="right")
            d = swept(curves[:, :last], t[:last], raw, bullets).min(-1)
            early = ((d <= radii) & incoming).any(1)
            early[0] = False
    return curves, enemy, predicted, early


def nearest_bullet(raw):
    player = raw["player"]
    return min((round(float(np.hypot(b["x"]-player["x"], b["y"]-player["y"])), 3)
                for b in raw["projectiles"]["items"]), default=None)


def inspect_roll(rows, name, event, profile, probs):
    i = event["step"]
    end = i+event["steps"]-1 if event["landed"] else len(rows)-1
    before = rows[i-1]["raw"]
    seg = rows[i:end+1]
    final = rows[end]["raw"]
    evidence = final["events"]["roll"]
    m = event["move"]
    curves, enemy, predicted, early = forecast(before, profile)
    _, walk = paths(before)
    walk_min = float(np.min(swept(walk[m:m+1, m], TIMES, before, before["room"]["enemies"])))
    def elapsed(r):
        return round(r["raw"]["time"] - before["time"], 4)
    hurt = next((k for k, r in enumerate(seg, i) if r["info"]["damage_taken"]), None)
    phase = None
    if hurt is not None:
        phase = ("start" if hurt == i else "landing" if event["landed"] and hurt == end else "rolling")
    window = []
    if event["landed"]:
        for r in rows[end+1:]:
            if r["info"]["roll_started"]:
                break
            window.append(r)
            if r["raw"]["time"] - final["time"] >= LANDING_CHECK - 1e-9:
                break
    # The tracker waits for the first response at/after 200 ms. Report the
    # sampled delay rather than claiming the hit occurred inside exactly 200 ms.
    post = [round(r["raw"]["time"]-final["time"], 4) for r in window if r["info"]["damage_taken"]]
    complete = bool(window and window[-1]["raw"]["time"]-final["time"] >= LANDING_CHECK-1e-9)
    exposed = next((elapsed(r) for r in seg if not r["raw"]["player"]["invuln"]
                    and r["raw"]["player"]["rolling"]), None) if evidence["vulnerable"] else None
    out = dict(event, game=name, threats=evidence["threats"], vulnerable=evidence["vulnerable"],
               crossed=evidence["crossed"], matched=evidence["matched"], exposed=exposed,
               hit_step=hurt, hit_phase=phase, hit_delay=elapsed(rows[hurt]) if hurt else None,
               pre_hit_invuln=rows[hurt-1]["raw"]["player"]["invuln"] if hurt else None,
               pre_hit_bullet=nearest_bullet(rows[hurt-1]["raw"]) if hurt else None,
               start_bullet=nearest_bullet(before), start_enemy=round(separation(before), 3),
               minimum_enemy=round(min(separation(r["raw"]) for r in [rows[i-1], *seg]), 3),
               walk_min=round(walk_min, 4), predicted_min=round(float(enemy[m]), 4),
               predicted_threat=predicted, early_dirs=np.flatnonzero(early).tolist(),
               early_mass=round(float(probs[early].sum()), 7),
               early_given_move=round(float(probs[early].sum()/probs[1:].sum()), 7),
               early_away_dirs=np.flatnonzero(early & (enemy >= 2)).tolist(),
               post_complete=complete, post_hits=post,
               effective=any(r["info"]["effective_dodge"] for r in window))
    if event["landed"]:
        # Isolate the effect of speed from the different planning horizons.
        straight = (xy(before) + DIR[m] * SPEED * event["duration"]).clip(
            profile["low"], profile["high"])
        out.update(landing_enemy=round(separation(final), 3),
                   error=round(float(np.linalg.norm(xy(final)-curves[m, -1])), 4),
                   same_time_walk=round(float(np.linalg.norm(straight-xy(before))), 4),
                   added_distance=round(float(event["distance"]-np.linalg.norm(straight-xy(before))), 4),
                   walk_offset=round(float(np.linalg.norm(xy(final)-walk[m, m, -1])), 4))
    return out


def stop_records(name, rows, prob):
    streak = 0
    hits = []
    for i, row in enumerate(rows[1:], 1):
        streak = streak+1 if row["info"]["effective_move"] == 0 else 0
        if streak < 7 or not row["info"]["damage_taken"]:
            continue
        frames = []
        for j in range(i-streak, i):
            raw = rows[j]["raw"]
            bullet, enemy = threat_gaps(raw, paths(raw)[1])
            if bullet[0, 0].min() <= 0 or enemy[0, 0].min() <= 0:
                feasible = np.minimum(bullet, enemy)[1:].min(-1).max(-1) > 0
                frames.append(dict(lead=round(row["raw"]["time"]-raw["time"], 4),
                                   step=j+1, walk_options=int(feasible.sum()),
                                   invuln=raw["player"]["invuln"], stop=round(float(prob[j, 0]), 4)))
        prev = rows[i-1]["raw"]
        hits.append(dict(game=name, step=i, streak=streak, bullet=nearest_bullet(prev),
                         enemy=round(separation(prev), 3), warnings=frames))
    return hits


def summary(events, stops):
    completed = [e for e in events if e["landed"]]
    threats = [e for e in events if e["threats"]]
    short = [e for e in completed if e["distance"] < 2.7]
    near = [e for e in completed if e["minimum_enemy"] < 2]
    def stats(k):
        vals = [e[k] for e in completed if e[k] is not None]
        return np.percentile(vals, [0, 50, 90, 100]).round(4).tolist() if vals else []
    def confusion(key):
        return dict(predicted=sum(e[key] < 2 for e in completed),
                    found=sum(e[key] < 2 for e in near), actual=len(near))
    return dict(n=len(events), landed=len(completed), threats=len(threats),
                crossed=sum(e["crossed"] for e in events), matched=sum(e["matched"] for e in events),
                hit=sum(e["hit"] for e in events), contact=sum(e["contact"] for e in events),
                threatened_hit=sum(e["hit"] for e in threats),
                threatened_safe=sum(not e["hit"] and not e["post_hits"] and e["post_complete"]
                                    for e in threats),
                threatened_alternatives=sum(bool(e["early_dirs"]) for e in threats),
                threatened_predicted=sum(e["predicted_threat"] for e in threats),
                threatened_away=sum(bool(e["early_away_dirs"]) for e in threats),
                threatened_early_given_move=round(sum(e["early_given_move"] for e in threats), 6),
                threatened_early_mass=round(sum(e["early_mass"] for e in threats), 6),
                threatened_chosen=sum(e["move"] in e["early_dirs"] for e in threats),
                short=len(short), post_complete=sum(e["post_complete"] for e in events),
                post_hit=sum(bool(e["post_hits"]) for e in events),
                closer=sum(e["landing_enemy"] < e["start_enemy"] for e in completed),
                landed_near=sum(e["landing_enemy"] < 2 for e in completed),
                effective=sum(e["effective"] for e in events),
                fully_observed_no_loss=sum(e["post_complete"] and not e["post_hits"] and not e["hit"]
                                           for e in completed),
                near_hit=sum(e["hit"] or bool(e["post_hits"]) for e in near),
                bonus_totals={str(b): sum(b for e in events if e["effective"]) for b in (.02, .05, .10)},
                exposed=stats("exposed"), distance=stats("distance"), time=stats("duration"),
                walk_offset=stats("walk_offset"), error=stats("error"),
                added_distance=stats("added_distance"), same_time_walk=stats("same_time_walk"),
                walk=confusion("walk_min"), roll=confusion("predicted_min"),
                stops=len(stops), warned=sum(bool(s["warnings"]) for s in stops))


def opportunities(rows, prob, profile, out):
    """Hold the visited states fixed. Compare direction mass, not realised outcomes."""
    for i, row in enumerate(rows[:-1]):
        raw = row["raw"]
        if raw["player"]["rolling"] or raw["player"]["invuln"] or not raw["projectiles"]["items"]:
            continue
        _, enemy, threat, early = forecast(raw, profile)
        if not threat:
            continue
        out["predicted"] += 1
        if not early.any():
            continue
        out["early"] += 1
        out["selected"] += int(early[rows[i+1]["action"][0]])
        out["movement_mass"] += float(prob[i, early].sum())
        away = early & (enemy >= 2.)
        if away.any():
            out["away"] += 1
            out["away_mass"] += float(prob[i, away].sum())


def check_scripted(profile):
    """Independent scripted approaches, including near misses and confirmed crossings."""
    counts = dict(n=0, matched=0, predicted=0, both=0, effective=0, effective_found=0)
    for stamp in joint.PROBES:
        folder = p.ROOT/"artifacts/adr135_dodge"/("20261223_"+stamp)
        for rows, g in zip(p.read_rows(folder/"session.jsonl"), p.load(folder/"summary.json")["results"],
                           strict=True):
            for i, row in enumerate(rows[1:], 1):
                if not row["sent"][1]:
                    continue
                _, _, _, early = forecast(rows[i-1]["raw"], profile)
                prediction = bool(early[row["sent"][0]])
                counts["n"] += 1
                counts["matched"] += g["matched"]
                counts["predicted"] += prediction
                counts["both"] += prediction and g["matched"]
                counts["effective"] += g["effective"]
                counts["effective_found"] += prediction and g["effective"]
    return counts


@torch.no_grad()
def report(source, root):
    if source.resolve() == root.resolve():
        raise ValueError("Calibration and evaluation require separate sessions")
    profile = calibrate(source)
    model, bc, setup = joint.initialize(directed=True)
    events, stops = [], []
    coverage = dict(predicted=0, early=0, selected=0, movement_mass=0., away=0, away_mass=0.)
    try:
        assert setup == p.load(root/"setup.json")["setups"]["p01"]
        for name, rows in read(root):
            obs = torch.tensor([r["obs"] for r in rows[:-1]])
            move, roll = joint.probabilities(model.policy, obs, True)
            torch.testing.assert_close(roll[:, 1], torch.full_like(roll[:, 1], .01), rtol=0, atol=1e-7)
            prob = move.numpy()
            opportunities(rows, prob, profile, coverage)
            for event in audit(rows):
                events.append(inspect_roll(rows, name, event, profile, prob[event["step"]-1]))
            stops.extend(stop_records(name, rows, prob))
            assert not any(r["info"]["candidate_bonus"] or r["info"]["applied_bonus"] for r in rows[1:])
        bc.check()
        assert not model.num_timesteps and not model.policy.optimizer.state
    finally:
        model.env.close()
    counts = summary(events, stops)
    expected = p.load(root/"report.json")["new"]
    for a, b in (("n", "starts"), ("hit", "roll_hits"), ("contact", "contacts"),
                 ("effective", "effective"), ("stops", "long_hits"), ("crossed", "crossed")):
        assert counts[a] == expected[b]
    assert counts["threats"] == expected["directed"]["threatened"]
    coverage["expected_rolls"] = coverage["movement_mass"]*setup["roll_prior"]
    coverage["expected_away"] = coverage["away_mass"]*setup["roll_prior"]
    return dict(profile=profile, counts=counts, coverage=coverage, scripted=check_scripted(profile),
                events=events, stops=stops)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = report(args.source, args.root)
    if args.out:
        joint.prior.write(args.out, result)
    print(json.dumps({k: result[k] for k in ("profile", "counts", "coverage", "scripted")},
                     indent=2, allow_nan=False))
