"""Pure episode diagnostics, behavior metrics and stop guards (ADR-143).

Consolidates former scripts/adr098_preflight, adr097_history, adr102_coverage,
adr103_temperature, adr091_env, adr131_temporal_ppo and adr134_long pure helpers
so new code never imports scripts/adr*.py. Field names and formulas are unchanged.
"""
from __future__ import annotations

import json

import numpy as np
import torch

from .mpc import DIR, paths, threat_gaps

PATTERNS = {
    "probe": [0, 0, 1, 1, 1, 1, 0, 0, 5, 5, 5, 5, 0, 0, 3, 3, 3, 3, 0, 0, 7, 7, 7, 7],
    "idle": [0], "corner": [6], "reversing": [1, 5],
    "square": [1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3],
}


def is_pinned(raw, displacement):
    p, room = raw["player"], raw["room"]
    x, y = p["x"] - room["base_x"], p["y"] - room["base_y"]
    return min(x, y, 20 - x, 20 - y) < 2.2 and displacement < .05


def metrics(actions, pinned):
    freq = np.bincount(actions, minlength=9) / len(actions)
    nz = freq[freq > 0]
    return dict(entropy_nats=float(-np.dot(nz, np.log(nz))), dominant=float(freq.max()),
                changes=int(np.count_nonzero(np.diff(actions))), pinned=pinned / len(actions))


def behavior(rows):
    actions = [r["action"] for r in rows[1:]]
    pins, losses = [], []
    run = peak = long_steps = long_hits = stop_hits = 0
    for before, row in zip(rows, rows[1:]):
        info = row["info"]
        death = info["episode_reason"] == "death"
        loss = before["raw"]["player"]["hp"] if death else info["damage_taken"]
        losses.append(loss)
        pins.append(not death and 0 <= info["displacement"] and is_pinned(row["raw"], info["displacement"]))
        run = run + 1 if row["action"] == 0 else 0
        peak = max(peak, run)
        long_steps += int(run >= 7)
        long_hits += int(run >= 7 and loss > 0)
        stop_hits += int(run > 0 and loss > 0)
    report = dict(**metrics(actions, sum(pins)), peak_stop=peak, long_steps=long_steps,
                  stop_hits=stop_hits, long_hits=long_hits, hits=sum(x > 0 for x in losses))
    blocked = torch.tensor([False] + [p and a != 0 for p, a in zip(pins[:-1], actions[:-1])])
    return report, blocked


def stop_damage(streak, action, loss):
    return streak + int(loss > 0) if action == 0 else 0


def failures(mode, record):
    if mode in PATTERNS:
        result = [] if record["reason"] == "death" else ["blind_survival"]
        if mode == "corner" and record["pinned"] == 0:
            result.append("no_blockage")
        return result
    if record["reason"] == "running":
        return ["repeated_stop_hits"] if record["peak_stop_hits"] >= 2 else ["incomplete"]
    checks = dict(survival=record["reason"] == "timeout", changes=record["changes"] > 0,
                  repeated_stop_hits=record["peak_stop_hits"] < 2, dominance=record["dominant"] <= .8,
                  stuck=record["pinned"] <= .1, predictive=record["changed_without_risk"] > 0)
    return [k for k, ok in checks.items() if not ok]


def hazard(raw, *, walk_bounds=0):
    _, curve = paths(raw, walk_bounds=walk_bounds)
    gaps = np.minimum(*threat_gaps(raw, curve))
    safe = gaps[1:].min(-1).max(-1) > 0
    valid = not raw["player"]["invuln"] and bool(safe.any())
    return valid and gaps[0, 0].min() <= 0, valid and gaps[0, 0, :3].min() <= 0


def prior_stops(actions):
    age = np.zeros(len(actions), dtype=int)
    for i in range(1, len(actions)):
        age[i] = age[i - 1] + 1 if actions[i - 1] == 0 else 0
    return age


def describe(rows):
    x = torch.tensor([r["obs"] for r in rows[:-1]], dtype=torch.float32)
    a = np.array([r["action"] for r in rows[1:]])
    loss = np.array([r["info"]["damage_taken"] for r in rows[1:]])
    version = rows[0].get("info", {}).get("walk_bounds", 0)
    if any(r.get("info", {}).get("walk_bounds", 0) != version for r in rows[1:]):
        raise ValueError("Inconsistent walk_bounds within episode")
    risk, near = np.array([hazard(r["raw"], walk_bounds=version) for r in rows[:-1]]).T
    age = prior_stops(a)
    assert np.array_equal(x[1:, 0, 15].numpy(), a[:-1] == 0)
    return x, dict(action=a, age=age, risk=risk, near=near, loss=loss,
                   capped=(x[:, 0, 12].numpy() == 1) & (age > 0),
                   reward=np.array([r["reward"] for r in rows[1:]]))


def counts(d):
    late = d["age"] >= 6
    stop = d["action"] == 0
    ids = np.arange(len(stop)) - d["age"]
    out = {}
    for name, mask in (("late", late), ("risk", late & d["risk"]), ("near", late & d["near"])):
        out[name] = dict(steps=int(mask.sum()), runs=len(np.unique(ids[mask])),
                         moved=int((mask & ~stop).sum()), held=int((mask & stop).sum()),
                         hit_held=int((mask & stop & (d["loss"] > 0)).sum()))
    return out


def wall_stats(rows):
    moves = blocked = hits = idle = peak = run = 0
    for row in rows[1:]:
        info = row["info"]
        moving = bool(row["action"])
        moves += moving
        pinned = (info["episode_reason"] != "death" and info["displacement"] >= 0
                  and is_pinned(row["raw"], info["displacement"]))
        run = run + 1 if pinned else 0
        peak = max(peak, run)
        if pinned:
            idle += not moving
            blocked += moving
            hits += moving and info["damage_taken"] > 0
    return dict(moves=moves, blocked=blocked, blocked_hits=hits, idle=idle, peak=peak)


def summarize(rows, mode, model, horizon=180.0):
    data, _ = behavior(rows)
    info = rows[-1]["info"]
    seconds = horizon - info["remaining_s"]
    data.update(steps=len(rows) - 1, reason=info["episode_reason"], seconds=round(seconds, 6),
                score=round(sum(r["reward"] for r in rows), 6),
                damage=sum(r["info"]["damage_taken"] for r in rows[1:]),
                reset_wait_s=rows[0]["info"]["reset_wait_s"],
                switches_s=round(data["changes"] / seconds, 4))
    streak = peak = 0
    for r in rows[1:]:
        streak = stop_damage(streak, r["action"], r["info"]["damage_taken"])
        peak = max(streak, peak)
    data["peak_stop_hits"] = peak
    if mode not in PATTERNS:
        states = np.array([r["obs"] for r in rows[:-1]], dtype=np.float32)
        orig = model.predict(states, deterministic=True)[0]
        states[:, :, :5] = 0
        data["changed_without_risk"] = int((orig != model.predict(states, deterministic=True)[0]).sum())
    data["failed"] = failures(mode, data)
    return data


def roll_breakdown(rows):
    groups = {label: dict(starts=0, threatened=0, crossed=0, matched=0, contacts=0,
                          hurt=0, effective=0) for label in ("fallback", "directed")}
    rolls = {}
    for row in rows[1:]:
        info, event = row["info"], row["raw"]["events"]["roll"]
        if info["roll_started"]:
            label = "fallback" if row["action"][0] == 0 else "directed"
            if info["roll_direction_locked"]:
                label = "chained"
                groups.setdefault(label, dict.fromkeys(groups["directed"], 0))
            rolls[event["id"]] = dict(label=label, hurt=False, effective=False)
        if not event["id"]:
            continue
        roll = rolls[event["id"]]
        roll["event"] = event
        if info["roll_started"] or info["roll_direction_locked"]:
            roll["hurt"] |= info["damage_taken"] > 0
        if "roll_settlements" in info:
            for s in info["roll_settlements"]:
                target = rolls[s["roll_id"]]
                assert not target["effective"]
                target["effective"] = True
        else:
            roll["effective"] |= info["effective_dodge"]
    for roll in rolls.values():
        g, e = groups[roll["label"]], roll["event"]
        g["starts"] += 1
        g["threatened"] += e["threats"] > 0
        g["crossed"] += e["crossed"]
        g["matched"] += e["matched"]
        g["contacts"] += e["contact"]
        g["hurt"] += roll["hurt"]
        g["effective"] += roll["effective"]
    return groups


def flags(g):
    w = g["wall"]
    reasons = list(g["behavior_flags"])
    if g["long_hits"] >= 2:
        reasons.append("long_hits")
    if w["peak"] > 20:
        reasons.append("wall_peak")
    if not w["moves"] or w["blocked"] * 10 > w["moves"]:
        reasons.append("blocked")
    return reasons


def severe(g):
    w = g["wall"]
    return not g["changes"] or g["dominant"] > .95 or not w["moves"] or 2 * w["blocked"] > w["moves"]


def stop_reason(train):
    if len(train) >= 3 and all(severe(g) for g in train[-3:]):
        return "Three severe action failures"
    def bad(g):
        return g["reason"] == "death" or g["long_hits"] >= 2 or g["peak_stop_hits"] >= 2
    if len(train) >= 32 and len(train) % 16 == 0:
        if all(sum(map(bad, batch)) >= 8 for batch in (train[-32:-16], train[-16:])):
            return "Persistent deaths or repeated stop damage"
    return None


def episode_diagnostics(model, rows, det, horizon=180.0):
    moves = [rows[0]] + [dict(r, action=r["info"]["effective_move"]) for r in rows[1:]]
    stats = summarize(moves, "det" if det else "sampled", model, horizon=float(horizon))
    stats["behavior_flags"] = stats.pop("failed")
    _, d = describe(moves)
    infos = [r["info"] for r in rows[1:]]
    groups = roll_breakdown(rows)
    def count(key):
        return sum(g[key] for g in groups.values())
    hits = sum(i["damage_taken"] > 0 and (i["roll_started"] or i["roll_direction_locked"])
               for i in infos)
    stats.update(wall=wall_stats(moves), groups=counts(d),
                 max_dt_ms=round(1000 * max(i["dt"] for i in infos), 3),
                 requested_stops=sum(r["action"][0] == 0 for r in rows[1:]),
                 stops=int((d["action"] == 0).sum()),
                 stationary=sum(0 <= i["displacement"] < .05 for i in infos),
                 requests=sum(i["requested_roll"] for i in infos), starts=count("starts"),
                 locked=sum(i["roll_direction_locked"] for i in infos),
                 crossed=count("crossed"), matched=count("matched"),
                 contacts=count("contacts"), roll_hits=hits, effective=count("effective"),
                 roll_groups=groups)
    assert stats["starts"] == sum(i["roll_started"] for i in infos)
    assert stats["groups"]["late"]["held"] == stats["long_steps"] and stats["max_dt_ms"] <= 200
    stats["flags"] = flags(stats)
    return stats


def totals_summary(games):
    """Exact legacy totals() aggregation for one arm named 'redonly'."""
    stages_plan = ((0, 8, 0.8), (8, 16, 0.4), (16, 24, 0.0))
    out = {"redonly": {}}
    arm_games = games["redonly"]
    for prefix in ("train", "det", "sample"):
        batch = [g0 for k, g0 in arm_games.items() if k.startswith(prefix)]
        if not batch:
            continue
        result = {k: sum(g0[k] for g0 in batch) for k in (
            "steps", "damage", "long_hits", "requests", "starts", "contacts", "roll_hits",
            "crossed", "matched", "effective", "locked", "candidate")}
        result.update(episodes=len(batch), clean=sum(g0["damage"] == 0 for g0 in batch),
                      full=sum(g0["reason"] == "timeout" for g0 in batch),
                      flagged=sum(bool(g0["flags"]) for g0 in batch),
                      retries=sum(len(g0["rejected"]) for g0 in batch),
                      max_dt=max(g0["max_dt_ms"] for g0 in batch))
        if prefix == "train":
            result.update(kl=max(g0["update"]["kl"] for g0 in batch),
                          base_kl=max(g0["update"]["base_kl"] for g0 in batch),
                          adam_steps=batch[-1]["update"]["optimizer_steps"])
        out["redonly"][prefix] = result
    stages = {}
    for label, (a, b, pg) in zip(("A", "B", "C"), stages_plan):
        keys = [f"train{i + 1:02d}" for i in range(a, b)]
        batch = [arm_games[k] for k in keys if k in arm_games]
        stages[label] = dict(
            episodes=len(batch), p_guide=pg,
            full=sum(g0["reason"] == "timeout" for g0 in batch),
            damage=round(sum(g0["damage"] for g0 in batch), 6),
            starts=sum(g0["starts"] for g0 in batch),
            crossed=sum(g0["crossed"] for g0 in batch), matched=sum(g0["matched"] for g0 in batch),
            effective=sum(g0["effective"] for g0 in batch),
            long_hits=sum(g0["long_hits"] for g0 in batch),
        )
    out["stages"] = stages
    return out
