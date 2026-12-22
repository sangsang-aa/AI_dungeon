"""Leave-one-episode-out diagnostics. No policy updates or live game connection."""
import argparse
from collections import Counter
import json
from math import hypot

import numpy as np
import torch
from torch.nn import functional as F

if __package__:
    from .adr119_human_behavior import (REPORTS, ROOT, SESSIONS, clear, excluded_pairs, human_events,
                                        load, measure, move, read_rows, sha, validate)
else:
    from adr119_human_behavior import (REPORTS, ROOT, SESSIONS, clear, excluded_pairs, human_events,
                                       load, measure, move, read_rows, sha, validate)


SEED = 20261221
HORIZON = 6
BIN_MS = 200
BINS = 15


def velocity(p):
    return p["vx"], p["vy"]


def distance(a, b):
    return hypot(a["x"]-b["x"], a["y"]-b["y"])


def new_bullets(before, after):
    """Constant velocity is unique per frame in these recordings. Check position too."""
    old = {velocity(p): p for p in before["projectiles"]}
    assert len(old) == len(before["projectiles"])
    assert len(set(map(velocity, after["projectiles"]))) == len(after["projectiles"])
    dt = after["t"]-before["t"]
    assert dt > 0
    fresh, residuals = [], []
    for p in after["projectiles"]:
        a = old.get(velocity(p))
        if a is None:
            fresh.append(p)
            continue
        error = hypot(p["x"]-a["x"]-dt*a["vx"], p["y"]-a["y"]-dt*a["vy"])
        if error > .5:
            fresh.append(p)
        else:
            residuals.append(error)
    return fresh, residuals


def source(bullet, enemies):
    """Conservative nearest-center proxy, not a game-provided owner."""
    ranked = sorted((distance(bullet, e), i) for i, e in enumerate(enemies))
    if ranked[0][0] > 2.2 or ranked[1][0]-ranked[0][0] < .4:
        return None
    return ranked[0][1]


def timeline(rows):
    """Start with no emission history. Bullets already visible at row zero are not births."""
    n = len(rows)
    births = np.zeros(n, dtype=int)
    recent = np.zeros((n, BINS), dtype=np.float32)
    ages = np.zeros((n, 3, BINS+1), dtype=np.float32)
    enemies = np.empty((n, 3, 4), dtype=np.float32)
    seen, last, intervals = [], [None]*3, []
    stats, errors, steps = Counter(), [], []
    for i, r in enumerate(rows):
        # The recordings have millisecond precision. Keep bin edges exact.
        now, slots = round(r["t"]*1000), r["enemies"]
        assert len(slots) == 3
        for j, e in enumerate(slots):
            enemies[i, j] = ((e["x"]-r["player"]["x"])/10, (e["y"]-r["player"]["y"])/10,
                             e["vx"]/3, e["vy"]/3)
        if i:
            before = rows[i-1]
            steps.extend(distance(a, b) for a, b in zip(before["enemies"], slots, strict=True))
            fresh, residuals = new_bullets(before, r)
            errors.extend(residuals)
            births[i] = len(fresh)
            stats["new"] += len(fresh)
            stats["visible"] += len(r["projectiles"])
            stats["not_in_net_increase"] += len(fresh)-max(0, len(r["projectiles"])-len(before["projectiles"]))
            owners = []
            for p in fresh:
                seen.append(now)
                owner = source(p, slots)
                if owner is None:
                    stats["ambiguous"] += 1
                else:
                    owners.append(owner)
            stats["same_slot_extra"] += len(owners)-len(set(owners))
            for j in set(owners):
                if last[j] is not None:
                    intervals.append((now-last[j])/1000)
                last[j] = now
        seen = [t for t in seen if now-t < BINS*BIN_MS]
        for t in seen:
            recent[i, (now-t)//BIN_MS] += 1
        for j, t in enumerate(last):
            ages[i, j, BINS if t is None else min(BINS, (now-t)//BIN_MS)] = 1
    assert stats["visible"] == stats["new"]+len(errors)
    return (births, enemies.reshape(n, -1), recent, ages.reshape(n, -1),
            stats, errors, steps, intervals)


def future(births, horizon=HORIZON):
    """One label per pair. Exclude the current row and mark incomplete tails -1."""
    result = np.full(len(births)-1, -1, dtype=int)
    total = np.cumsum(births)
    result[:max(0, len(births)-horizon)] = total[horizon:] > total[:-horizon]
    return result


def inputs(x, prev, enemy, recent, ages):
    """Run separately per episode. Replicate first available row at the left edge."""
    flat = x.reshape(len(x), -1)
    def lag(k):
        return np.maximum(0, np.arange(len(x))-k)

    onehot = np.eye(9, dtype=np.float32)[prev]
    action = np.column_stack([onehot[lag(k)] for k in range(7)] + [x[:, 0, 12]])
    history = np.column_stack([flat] + [flat-flat[lag(k)] for k in (1, 3, 6)])
    positions = np.column_stack((history, enemy))
    timing = np.column_stack((positions, recent))
    short = np.column_stack((positions, recent[:, :2]))
    return dict(actions=action, current=flat, history=history, enemies=positions,
                timing=timing, slots=np.column_stack((timing, ages)),
                short=short, count=np.column_stack((short, recent[:, 2:].sum(axis=1))),
                history_timing=np.column_stack((history, recent)))


def collect():
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    path = ROOT / "artifacts/adr110_clean_bc/train.npz"
    assert sha(path) == data["train_sha256"]
    with np.load(path, allow_pickle=False) as z:
        x, prev, target, ids = (z[k] for k in ("obs", "prev", "target", "source"))
    games, samples, risk, free, labels, empty = [], [], [], [], [], []
    stats, errors, steps, intervals, dt = Counter(), [], [], [], []
    speeds = []
    offset = 0
    for batch, session in enumerate(data["sessions"][:2], 1):
        for number in range(1, 6):
            key = f"{session}/episode_{number:04d}.jsonl"
            assert sha(SESSIONS / key) == data["files"][key]
            rows = read_rows(SESSIONS / key)
            validate(rows)
            skip = excluded_pairs(session, number, list(map(move, rows)))
            events = human_events(rows, skip)
            rows = rows[skip:]
            games.append((key, move(rows[0]), events))
            s = slice(offset, offset+len(events))
            np.testing.assert_array_equal(ids[s], [(batch, number, r["seq"]) for r in rows[:-1]])
            np.testing.assert_array_equal(prev[s], [move(r) for r in rows[:-1]])
            np.testing.assert_array_equal(target[s], [move(r) for r in rows[1:]])
            births, enemy, recent, ages, counts, err, jumps, gaps = timeline(rows)
            speeds.extend(hypot(*velocity(p)) for r in rows for p in r["projectiles"])
            samples.append(inputs(x[s], prev[s], enemy[:-1], recent[:-1], ages[:-1]))
            risk.extend(e["risk"] for e in events)
            free.extend(clear(e) for e in events)
            labels.extend(future(births))
            empty.extend(not r["projectiles"] for r in rows[:-1])
            stats.update(counts)
            errors.extend(err)
            steps.extend(jumps)
            intervals.extend(gaps)
            dt.extend(b["t"]-a["t"] for a, b in zip(rows, rows[HORIZON:]))
            offset += len(events)
    assert offset == len(x) == 8388 and max(steps) < .25
    # Plugin serializes each component to three decimals.
    np.testing.assert_allclose(speeds, 8., rtol=0, atol=hypot(.0005, .0005))
    assert measure(games) == load(REPORTS / "adr119-human-behavior.json")["training"]
    game = (ids[:, 0]-1)*5 + ids[:, 1]
    risk, free, labels, empty = map(np.array, (risk, free, labels, empty))
    assert (risk & (prev == 0)).sum() == 227 and (labels < 0).sum() == 50
    assert (risk & (prev == 0) & (target != 0)).sum() == 112
    info = dict(train_sha256=data["train_sha256"], counts=stats, matched=len(errors),
                speed_range=[min(speeds), max(speeds)],
                max_enemy_step=round(max(steps), 6), residual_p99_max=np.percentile(errors, [99, 100]).round(5).tolist(),
                six_step_seconds=np.percentile(dt, [10, 50, 90]).round(4).tolist(),
                estimated_intervals=len(intervals), under_one_second=sum(t < 1 for t in intervals),
                interval_quartiles=np.percentile(intervals, [25, 50, 75]).round(4).tolist())
    design = {k: np.vstack([s[k] for s in samples]) for k in samples[0]}
    return info, design, game, prev, target, risk, free, labels, empty


def fit_predict(x, y, train, test):
    """Ridge logistic probe. Inputs already use bounded game units. No label balancing."""
    a, b = x[train], y[train]
    coef = torch.zeros(a.shape[1]+1, requires_grad=True)
    optimizer = torch.optim.LBFGS([coef], max_iter=40, line_search_fn="strong_wolfe")

    def closure():
        optimizer.zero_grad()
        loss = F.binary_cross_entropy_with_logits(a @ coef[1:] + coef[0], b) + .0005*coef[1:].square().sum()
        loss.backward()
        return loss

    optimizer.step(closure)
    with torch.no_grad():
        return torch.sigmoid(x[test] @ coef[1:] + coef[0]).numpy()


def auc(y, p):
    pos, neg = p[y == 1], p[y == 0]
    if not len(pos) or not len(neg):
        return None
    d = pos[:, None]-neg[None, :]
    return float(((d > 0).sum()+.5*(d == 0).sum())/d.size)


def summarize(y, game, subset, preds):
    result = dict(n=int(subset.sum()), positives=int(y[subset].sum()), models={})
    # Keep the original six contrasts intact when adding exploratory controls.
    references = dict(current="actions", history="current", enemies="history",
                      timing="enemies", slots="timing", short="enemies",
                      count="short", history_timing="history")
    by_game = {}
    for name, p in preds.items():
        scores, briers = [], []
        for g in range(1, 11):
            m = (game == g) & subset
            scores.append(auc(y[m], p[m]))
            if m.any():
                briers.append(float(np.mean((p[m]-y[m])**2)))
        valid = [v for v in scores if v is not None]
        reference = references.get(name)
        by_game[name] = scores
        wins = None if reference is None else sum(
            a > b for a, b in zip(scores, by_game[reference]) if a is not None)
        result["models"][name] = dict(auc=round(float(np.mean(valid)), 6) if valid else None,
                                      brier=round(float(np.mean(briers)), 6) if briers else None,
                                      reference=reference, wins=wins, valid=len(valid),
                                      auc_by_game=[round(v, 6) if v is not None else None for v in scores])
    return result


def audit():
    torch.set_num_threads(1)
    torch.manual_seed(SEED)
    info, design, game, prev, target, risk, free, labels, empty = collect()
    result = dict(seed=SEED, data=info, dimensions={k: x.shape[1] for k, x in design.items()})
    for task, y, use, subsets in (
        ("start", (target != 0).astype(int), prev == 0, dict(risk=risk, clear=free)),
        ("brake", (target == 0).astype(int), prev != 0, dict(risk=risk, clear=free)),
        ("shot", labels, labels >= 0, dict(empty=empty))):
        preds = {}
        for name, x in design.items():
            tx, ty = torch.from_numpy(x).float(), torch.from_numpy(y).float()
            p = np.full(len(y), np.nan)
            for g in range(1, 11):
                train, test = use & (game != g), use & (game == g)
                assert not np.isin(game[test], game[train]).any()
                p[test] = fit_predict(tx, ty, train, test)
            assert np.isfinite(p[use]).all() and np.isnan(p[~use]).all()
            preds[name] = p
        result[task] = {key: summarize(y, game, use & m, preds)
                        for key, m in dict(all=use, **subsets).items()}
        for key, group in result[task].items():
            print(task, key, group["n"], group["positives"],
                  [(k, v["auc"], v["wins"]) for k, v in group["models"].items()], flush=True)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit()
    path = REPORTS / "adr129-shot-history.json"
    if args.write:
        path.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(path) == result
    print(result["data"])
