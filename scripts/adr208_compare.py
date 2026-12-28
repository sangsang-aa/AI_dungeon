"""Offline matched comparison of circle and collider predictions against body callbacks."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path

import numpy as np

from etg_gym.body_collision import _paths, _pairs, segments, predict, LANDING_START
from etg_gym.mpc import RADIUS
from scripts.adr205_body import box_values
from scripts.adr208_body import plan, PLUGIN, validate_snapshot, read, sha, check, d


def first_circle(t, delta, radius):
    """Earliest point at or within radius, including initial overlap and tangency."""
    start = delta[:-1]
    change = np.diff(delta, axis=0)
    aa = (change * change).sum(axis=1)
    bb = (start * change).sum(axis=1)
    cc = (start * start).sum(axis=1) - radius**2
    disc = bb**2 - aa * cc
    u = np.divide(-bb - np.sqrt(np.maximum(disc, 0)), aa,
                  where=(aa > 0) & (disc >= 0), out=np.full_like(aa, np.inf, dtype=float))
    u = np.where(cc <= 0, 0., u)
    hit = np.flatnonzero((u >= 0) & (u <= 1))
    if not hit.size:
        return math.inf
    k = hit[0]
    return float(t[k] + u[k]*(t[k+1]-t[k]))


def forecasts(raw, action):
    """Both shapes use the same motion, wall crossings and decision timestamp."""
    p = raw["player"]
    t, path = _paths(raw)
    boxes = predict(raw, per_enemy=True)
    check(boxes is not None, "missing decision boxes")
    for e, box in zip(raw["room"]["enemies"], boxes, strict=True):
        xy = [e["x"]-p["x"], e["y"]-p["y"]]
        delta = xy + t[:,None]*[e["vx"], e["vy"]] - path[action]
        yield e, first_circle(t, delta, RADIUS+e["radius"]), float(box.first_contact[action])


def penetrates(raw, action, duration):
    """Exploratory only. Ignore tangent-only contact, keep simultaneous interior overlap."""
    times, paths = _paths(raw)
    t = np.r_[times[times < duration], duration]
    path = np.column_stack([np.interp(t, times, axis) for axis in paths[action].T])
    owners = set()
    for owner, diff, half, velocity in _pairs(raw):
        rel = diff + t[:,None]*velocity - path
        gap, _ = segments(rel[:-1], rel[1:], half)
        if gap.min() < 0:
            owners.add(owner)
    return owners


def box_match(obj, observed, center):
    c, h = box_values(observed)
    offset = c - center
    matches = []
    for i, box in enumerate(obj["body"]):
        if box["layer"] == observed["layer"] and box["enabled"] and not box["trigger"]:
            prior, half = box_values(box)
            if np.allclose(half, h, atol=.0001, rtol=0):
                matches.append(dict(slot=i, drift=(offset-(prior-obj["body_center"])).tolist()))
    return dict(layer=observed["layer"], size=observed["size"], offset=offset.tolist(), candidates=matches)


def match(raw, enemy, event):
    p = box_match(raw["player"], event["player_box"], event["player_center"])
    e = box_match(enemy, event["source_box"], event["enemy_center"])
    pairs = [[x["slot"], y["slot"]] for x in p["candidates"] for y in e["candidates"]
             if [x["slot"], y["slot"]] in enemy["body_pairs"]]
    a, ha = box_values(event["player_box"])
    b, hb = box_values(event["source_box"])
    return dict(player=p, enemy=e, eligible=pairs, gap=float(np.max(abs(a-b)-ha-hb)))


def contacts(data, frames):
    by_command = defaultdict(list)
    for incident in data["incidents"]:
        q = incident["seq"]
        losses = {v["call"]:v["amount"] for v in incident["losses"]}
        for ev in incident["events"]:
            if ev["kind"] != "contact":
                continue
            uid = ev["source"]["actor"]
            by_command[ev["action"], uid].append((q, ev, losses.get(ev["call"], 0.)))
            check(ev["action"] <= frames[q]["last_action_seq"], "future command")
    return by_command


def windows(trace):
    """The lock keeps the preceding roll's motion, never launch a new walk from a locked command."""
    group = []
    for step in trace:
        if step[3] is not None:
            if group:
                yield group
            group = []
        else:
            check(group and group[0][1] >= 9, "orphan lock")
        group.append(step)
    if group:
        yield group


def ms(x):
    return round(1000*x, 3) if math.isfinite(x) else None


def analyze(folder):
    accepted = read(folder/"accepted.json")
    check(sha(folder/"wire.jsonl") == accepted["wire"], "changed wire")
    data = read(folder/"live.json")
    frames = {}
    waiting = 0
    with (folder/"wire.jsonl").open(encoding="utf8") as stream:
        for line in stream:
            item = json.loads(line)
            if item["kind"] == "recv":
                raw = item["raw"]
                validate_snapshot(raw)
                if raw["seq"] < accepted["first"]:
                    check(item["status"] == "reset", "unexpected pre-episode step")
                    waiting += 1
                    continue
                frames[raw["seq"]] = raw
    check(list(frames) == list(range(accepted["first"], accepted["last"]+1))
          and len(frames) == accepted["steps"] + 1, "unexpected reset or dropped frame")
    events = contacts(data, frames)
    counts = Counter(frames=len(frames), reset_wait=waiting)
    episodes, active = [], {}
    previous_hp = 3
    for q, frame in frames.items():
        p = frame["player"]
        for e in frame["room"]["enemies"]:
            uid = e["body_id"]
            counts["empty_pairs"] += int(not e["body_pairs"])
            counts["enemy_frames"] += 1
            if math.hypot(p["x"]-e["x"],p["y"]-e["y"]) <= 2:
                if uid not in active:
                    active[uid] = dict(trial=folder.name, actor=uid, start=q, loss=0., callbacks=0)
                    episodes.append(active[uid])
                active[uid]["end"] = q
                active[uid]["loss"] += previous_hp-p["hp"]
                active[uid]["callbacks"] += sum(ev["kind"] == "contact" and ev["source"]["actor"] == uid
                                               for ev in frame["damage_probe"]["events"])
            else:
                active.pop(uid, None)
        previous_hp = p["hp"]
    rows, details = [], []
    for group in windows(data["trace"]):
        q, action = group[0][:2]
        prior = frames[q-1]
        end = frames[group[-1][0]]
        start = prior["time"]
        duration = end["time"] - start
        check(0 < duration <= .940001, "window outside modeled horizon")
        cmds = [frames[step[0]]["last_action_seq"] for step in group]
        counts["locked_steps"] += len(cmds)-1
        phase = "roll" if action >= 9 else "walk" if action else "stop"
        counts[phase] += 1
        for i, (e, circle, rect) in enumerate(forecasts(prior, action)):
            uid = e["body_id"]
            hits = [item for cmd in cmds for item in events.pop((cmd,uid), [])]
            # Do not adjust the scoring horizon based on when the callback was received.
            check(all(ev["time"]-start <= duration+1e-6 for _,ev,_ in hits),
                  "late event outside command group, review separately")
            row = dict(trial=folder.name, seq=q-1, actor=uid, phase=phase, action=action,
                       duration_ms=ms(duration), callbacks=len(hits),
                       loss=sum(v for _,_,v in hits), pairs=len(e["body_pairs"]),
                       circle=circle <= duration+1e-9, rect=rect <= duration+1e-9,
                       circle_ms=ms(circle), rect_ms=ms(rect))
            row["interior"] = row["rect"] and i in penetrates(prior, action, duration)
            rows.append(row)
            for ack, ev, loss in hits:
                lead = ev["time"]-start
                check(lead >= 0, "event before decision")
                details.append(dict(row, ack=ack, event_action=ev["action"],
                    ack_action=frames[ack]["last_action_seq"], locked=ev["action"] != cmds[0],
                    rolling=ev["rolling"], landing=bool(phase=="roll" and lead>=LANDING_START),
                    event_loss=loss, lead_ms=ms(lead), geometry=match(prior, e, ev)))
    check(not events, "unmatched contacts")
    return rows, details, episodes, counts


def metrics(rows):
    result = dict(windows=len(rows), positives=sum(r["callbacks"] > 0 for r in rows))
    for key in ("circle", "rect", "interior"):
        tp = sum(r[key] and r["callbacks"] > 0 for r in rows)
        fp = sum(r[key] and not r["callbacks"] for r in rows)
        result[key] = dict(tp=tp, fn=result["positives"]-tp, fp=fp,
                           tn=len(rows)-result["positives"]-fp)
    return result


def by_decision(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["trial"], row["seq"]].append(row)
    result = []
    for group in groups.values():
        check(len({r["actor"] for r in group}) == len(group) == 3, "incomplete decision")
        result.append(dict(callbacks=sum(r["callbacks"] for r in group),
                           **{k:any(r[k] for r in group) for k in ("circle", "rect", "interior")}))
    return result


def audit(root, out):
    setup = read(root/"setup.json")
    check(setup["plan"] == plan() and setup["model"] == d.DIGEST and setup["dll"] == PLUGIN, "wrong setup")
    counts = Counter()
    rows, details, near = [], [], []
    for case in setup["plan"]:
        r, events, clips, n = analyze(root/case["name"])
        rows.extend(r)
        details.extend(events)
        near.extend(clips)
        counts.update(n)
    report = read(root/"report.json")
    check(len(details) == report["counts"].get("contact",0) and
          counts["frames"] == report["steps"] + report["episodes"], "coverage mismatch")
    summary = dict(counts=dict(counts), overall=metrics(rows), by_decision=metrics(by_decision(rows)),
                   by_action={k:metrics([r for r in rows if r["phase"]==k]) for k in ("stop","walk","roll")},
                   near=len(near), near_unhurt_no_contact=sum(not v["loss"] and not v["callbacks"] for v in near),
                   contact_loss=sum(r["event_loss"] for r in details),
                   late_receipts=sum(r["event_action"] != r["ack_action"] for r in details))
    out.mkdir(parents=True, exist_ok=False)
    d.save(out/"summary.json", summary)
    d.save(out/"contacts.json", details)
    d.save(out/"near.json", near)
    d.save(out/"warnings.json", [r for r in rows if r["callbacks"] or r["circle"] or r["rect"]])
    print(json.dumps(summary,indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    audit(args.root, args.out)
