"""ADR-157. Offline roll attribution. Never issue a game command or change reward logic."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.dodge import LANDING_CHECK
from etg_gym.roll_credit_audit import audit_windows
from etg_gym.mpc import RADIUS
from etg_gym.roll_guide import (CP_SUB_T, CP_T_GRID, CP_W_TIME, OVERLAP_R, T_INV,
                                bullet_roll_features, cross_potential_factor, threat_bullets)
from etg_gym.roll_prediction import DIR, DISTANCES, HIGH, LOW, TIMES
from scripts.adr150_roll_risk import swept, vel, xy
from scripts.adr152_audit import candidate, entry_time, vector, window_clean
from scripts.adr155_tail import ART, PLAN, PROBE, ROOTS, inputs, probe_episode, rp, wired
from scripts.adr156_probe import verify_geometry

PRIOR = ART/"adr156_window/check_20261226_1138"


def window(rows, i, stop):
    """Track the current roll through landing and the inclusive deadline ACK."""
    land = next((j for j in range(i, stop) if not rows[j]["raw"]["player"]["rolling"]), None)
    end = None
    if land is not None:
        deadline = rows[land]["raw"]["time"] + LANDING_CHECK
        end = next((j for j in range(land, len(rows))
                    if rows[j]["raw"]["time"] >= deadline-1e-9), None)
    last = end if end is not None else len(rows)-1
    contact = next((j for j in range(i, last+1) if rows[j]["raw"]["events"]["roll"]["contact"]), None)
    hit = next((j for j in range(i, last+1) if rows[j]["info"]["damage_taken"]), None)
    clean = bool(end is not None and not rows[end]["terminated"] and contact is None and hit is None
                 and rows[i]["raw"]["events"]["roll"]["vulnerable"])
    assert clean == window_clean(rows, i, stop)
    t0 = rows[i-1]["raw"]["time"]
    return dict(land=land, end=end, again=stop if stop <= last else None,
                land_s=None if land is None else rows[land]["raw"]["time"]-t0,
                end_s=None if end is None else rows[end]["raw"]["time"]-t0,
                hit=hit, contact=contact, clean=clean)


def endpoint(raw, direction):
    room = raw["room"]
    origin = np.array([room["base_x"], room["base_y"]])
    pos = np.array([raw["player"]["x"], raw["player"]["y"]])
    return pos, np.clip(pos-origin+DIR[direction]*DISTANCES[-1], LOW, HIGH)+origin


def potential(raw, direction):
    pos, end = endpoint(raw, direction)
    # Independently decompose the existing formula to distinguish loss of a threat
    # from a zero safety multiplier. Keep indices local to this input frame.
    tb = threat_bullets(raw)
    items = raw["projectiles"]["items"]
    base = np.array([raw["room"]["base_x"], raw["room"]["base_y"]])
    def path(times):
        dist = np.interp(times, TIMES, DISTANCES)
        return np.clip(pos-base + DIR[direction]*dist[:, None], LOW, HIGH)+base

    p = path(CP_SUB_T)
    excess = {}
    for idx in tb:
        b = items[idx]
        relative = p-xy(b)-CP_SUB_T[:, None]*vel(b)
        excess[idx] = swept(relative[:-1], relative[1:]).min()-OVERLAP_R-b["radius"]
    nearest = min(excess, key=excess.get) if tb else None
    cross = float(np.clip(1-excess[nearest]/.35, 0, 1)) if tb else 0.
    full = path(CP_T_GRID)
    peak, reason = 0., None
    for kind, objects, width in (("bullet", items, .75), ("enemy", raw["room"]["enemies"], 1.1)):
        for index, obj in enumerate(objects):
            gap = np.linalg.norm(full-xy(obj)-CP_T_GRID[:, None]*vel(obj), axis=1)
            gap -= RADIUS + (obj["radius"] if kind == "bullet" else obj.get("radius") or .38)
            risk = np.clip(1-gap/width, 0, 1)*CP_W_TIME
            if kind == "bullet":
                risk[CP_T_GRID <= T_INV+1e-9] = 0
            k = int(risk.argmax())
            if risk[k] > peak:
                peak = float(risk[k])
                reason = dict(kind=kind, index=index, seconds=float(CP_T_GRID[k]))
    safe = max(0., 1.-peak/.5)
    factor = cross_potential_factor(raw, direction)
    assert abs(factor-cross*safe) < 1e-8
    return dict(threats=tb, pos=pos.tolist(), end=end.tolist(), nearest=nearest,
                cross=cross, safe=safe, peak=reason,
                col68=float(bullet_roll_features(raw)[direction, 0]),
                factor=factor)


def compare(before, after, direction):
    pre, post = potential(before, direction), potential(after, direction)
    return dict(pre=pre, post=post, dt=after["time"]-before["time"],
                moved=float(np.linalg.norm(np.subtract(post["pos"], pre["pos"]))),
                shift=float(np.linalg.norm(np.subtract(post["end"], pre["end"]))))


def payment(w, cfg, counters):
    """Separate per-episode budgets for real post-step and hypothetical pre-step scores."""
    paid = dict(idle=0., pre=0., post=0.)
    if not cfg["bonus"] or not w["vulnerable"]:
        return paid
    if not w["incoming"]:
        if counters["idle"] < cfg["idle_roll_max_count"]:
            paid["idle"] = cfg["idle_roll_penalty"]
            counters["idle"] += 1
    else:
        for k in ("pre", "post"):
            amount = cfg["cross_potential_bonus"] * w[k]["factor"]
            if amount > 1e-6 and counters[k] < cfg["cross_potential_max_paid"]:
                paid[k] = amount
                counters[k] += 1
    return paid


def label(eta, present):
    if not present:
        return "missing"
    if eta is None:
        return "miss"
    return "incoming" if eta <= .4 else "later"


def ids(raw):
    shots = raw["shot_probe"]["current"]["shots"]
    assert len(shots) == len(raw["projectiles"]["items"])
    return [s["id"] for s in shots]


def probe_detail(rows, i, stop, direction, legacy):
    before, after = rows[i-1]["raw"], rows[i]["raw"]
    launch = after["shot_probe"]["launch"]
    player = launch["player"]
    t0 = before["shot_probe"]["current"]["time"]
    t1 = after["shot_probe"]["current"]["time"]
    assert t0 <= launch["time"] <= t1
    incoming = set(launch["incoming"])
    table = {s["id"]: s for s in launch["shots"]}
    assert len(table) == len(launch["shots"])
    eta = {sid: entry_time(player, s["box"], vector(s, "nominal") if legacy else candidate(s))
           for sid, s in table.items()}
    assert incoming == {sid for sid, t in eta.items() if label(t, True) == "incoming"}
    predicted = verify_geometry(before)[direction]
    first, seen = {}, {}
    for j in range(i-1, stop):
        raw = rows[j]["raw"]
        for sid in ids(raw):
            seen.setdefault(sid, j)
        if j >= i:
            for sid in raw["shot_probe"]["crossed"]:
                first.setdefault(sid, j)
            assert set(first) == set(raw["shot_probe"]["crossed"])
    crossed = set(first)
    assert bool(incoming & crossed) == rows[stop-1]["raw"]["events"]["roll"]["matched"]
    def threat_ids(raw):
        values = ids(raw)
        return sorted(values[idx] for idx in threat_bullets(raw))
    return dict(predicted=predicted, incoming_ids=sorted(incoming), crossed_ids=sorted(crossed),
                pre_ids=threat_ids(before), post_ids=threat_ids(after), launch_t=launch["time"],
                to_launch=launch["time"]-t0, to_receipt=t1-launch["time"],
                launch_pos=player[0], decision_t=t0, receipt_t=t1,
                shots=[dict(id=sid, category=label(eta.get(sid), sid in table), eta=eta.get(sid),
                            first_seen=seen.get(sid), first_cross=first[sid],
                            at_decision=seen.get(sid) == i-1,
                            cross_ack_s=rows[first[sid]]["raw"]["shot_probe"]["current"]["time"]-launch["time"])
                       for sid in sorted(crossed)])


def episode(rows, name, cfg, *, probe=False, legacy=False, reference=None):
    starts = [i for i, r in enumerate(rows[1:], 1) if r["info"]["roll_started"]]
    settled = {s["roll_id"]: (j, s["credit"]) for j, row in enumerate(rows[1:], 1)
               for s in row["info"]["roll_settlements"]}
    expected = {s["step"] for s in audit_windows(rows) if s["clean"]}
    counts, results = Counter(), []
    for i, stop in zip(starts, starts[1:]+[len(rows)]):
        before, after = rows[i-1]["raw"], rows[i]["raw"]
        direction, button = rows[i]["action"]
        assert button and not before["player"]["rolling"] and rows[i]["info"]["effective_move"] == direction
        launch = after["events"]["roll"]
        ev = rows[stop-1]["raw"]["events"]["roll"]
        assert ev["id"] == launch["id"]
        w = dict(name=name, step=i, direction=direction, roll_id=ev["id"],
                 vulnerable=launch["vulnerable"], incoming=launch["threats"],
                 crossed=ev["crossed"], matched=ev["matched"], effective=i in expected,
                 **window(rows, i, stop), **compare(before, after, direction))
        w["idle_candidate"] = w["vulnerable"] and not w["incoming"]
        w["eligible"] = w["vulnerable"] and bool(w["incoming"])
        w["score"] = payment(w, cfg, counts)
        if "obs" in rows[i-1]:
            assert w["pre"]["col68"] == rows[i-1]["obs"][direction][68]
        assert w["effective"] == (w["clean"] and w["matched"])
        w["effective_paid"] = 0.
        if w["effective"]:
            due, credit = settled.pop(ev["id"])
            assert due == w["end"] and credit == cfg["effective_bonus"]
            w["effective_paid"] = credit if cfg["bonus"] else 0.
        if probe:
            p = probe_detail(rows, i, stop, direction, legacy)
            w["probe"] = p
            for key, frame in (("pre", before), ("post", after)):
                idx = w[key]["nearest"]
                w[key]["shot_id"] = ids(frame)[idx] if idx is not None else None
            assert bool(p["predicted"]) == bool(w["pre"]["col68"])
            assert bool(p["crossed_ids"]) == w["crossed"] and len(p["incoming_ids"]) == w["incoming"]
            if reference is not None:
                ref = reference[i]
                assert p["predicted"] == ref["predicted"] and p["incoming_ids"] == ref["incoming"]
                assert p["crossed_ids"] == ref["crossed"] and w["effective"] == ref["effective"]
        results.append(w)
    assert not settled
    by_step = {w["step"]: w for w in results}
    wall = 0.
    for i, row in enumerate(rows[1:], 1):
        info = row["info"]
        paid = by_step.get(i, {}).get("score", {})
        cp, idle = paid.get("post", 0.), paid.get("idle", 0.)
        assert cp == info.get("cross_potential_bonus", 0.) and idle == info.get("idle_roll_penalty", 0.)
        real = sum(s["credit"] for s in info["roll_settlements"]) if cfg["bonus"] else 0.
        assert real == info["applied_bonus"]
        if probe:
            assert not (cfg["bonus"] or cp or idle or real or info.get("wall_pin_penalty"))
            continue
        raw = row["raw"]
        x = raw["player"]["x"]-raw["room"]["base_x"]
        y = raw["player"]["y"]-raw["room"]["base_y"]
        pinned = info["episode_reason"] != "death" and 0 <= info["displacement"] < .05 and min(x, y, 20-x, 20-y) < 2.2
        fee = cfg["wall_pin_rate"]*info["credited_dt"] if cfg["bonus"] and pinned else 0.
        assert fee == info["wall_pin_penalty"]
        wall += fee
        assert row["reward"] == info["survival_reward"]+real-(fee+idle)+cp
    return results, wall


def summarize(records):
    def stats(batch):
        out = dict(n=len(batch))
        for key in ("crossed", "matched", "effective", "idle_candidate", "eligible", "contact", "hit", "clean"):
            out[key] = sum(bool(w[key]) for w in batch)
        for key in ("pre", "post"):
            out[key+"_positive"] = sum(w[key]["factor"] > 2e-6 for w in batch)
            out[key+"_eligible"] = sum(w["eligible"] and w[key]["factor"] > 2e-6 for w in batch)
        for key in ("pre", "post", "idle"):
            out[key+"_count"] = sum(bool(w["score"][key]) for w in batch)
            out[key+"_amount"] = sum(w["score"][key] for w in batch)
        out["effective_paid"] = sum(w["effective_paid"] for w in batch)
        return out
    groups = {k: [w for w in records if w[k]] for k in ("eligible", "effective", "crossed", "matched")}
    groups.update(all=records, idle_cross=[w for w in records if w["idle_candidate"] and w["crossed"]],
                  idle_clean_cross=[w for w in records if w["idle_candidate"] and w["crossed"] and w["clean"]])
    for k in ("pre", "post"):
        groups[k+"_positive"] = [w for w in records if w["eligible"] and w[k]["factor"] > 2e-6]
    return {k: stats(v) for k, v in groups.items()}


def run():
    sources, groups, episodes = {}, {}, {}
    def digest(path):
        key = str(path.relative_to(ART))
        sources[key] = rp.sha256(path)
        return sources[key]
    def read(path):
        digest(path)
        return rp.load_json(path)

    refs = read(PRIOR/"probe.json")["results"]
    misses = read(PRIOR/"misses.json")["records"]
    for group in ("147", "149"):
        old = read(PRIOR/(group+".json"))
        for name, _, src, rec, cfg in inputs(group):
            digest(ROOTS[group]/(name+".json" if group == "147" else "progress.json"))
            assert digest(src) == old["sources"][str(src.relative_to(ART))]
            assert rec["guide_trace"]["native"] == rec["steps"] and not rec["p_guide"]
            rows = rp.read_rows(src)
            rp._require_complete_episode(rows)
            result, wall = episode(rows, name, cfg)
            assert len(result) == rec["starts"] and sum(w["effective"] for w in result) == rec["effective"]
            preset = "adr147_"+name.split("/")[0] if group == "147" else (
                "adr148_mix" if name.startswith("launch/") else "adr147_mix")
            _, transfers = rp.training_rewards(rows, rp.preset_config(preset), train=rec["training"],
                                               bonus=rec["bonus_enabled"], trace=["native"]*rec["steps"])
            assert transfers == rec.get("credit_transfers", [])
            for w in result:
                w["transferred"] = any(t["launch"] == w["step"] for t in transfers)
                w["old_miss"] = any((m["group"], m["name"], m["step"]) == (group, name, w["step"])
                                    for m in misses)
            key = group if rec["training"] else "frozen"
            groups.setdefault(key, []).extend(result)
            episodes[group+"/"+name] = dict(wall=wall, transfers=transfers, frames=len(rows))
            print(group, name, len(result), flush=True)
            del rows
    histories = read(ROOTS["153"].parent/"historical_final.json")["results"]
    for name, wire, _, rec, cfg in inputs("153"):
        file, = (PROBE/name).glob("*/summary.json")
        digest(file)
        digest(wire.with_name("summary.json"))
        old = file.with_name("wire.jsonl")
        assert digest(wire) == rec["wire"] and digest(old) == histories[name]["summary"]["wire"]
        original, _ = probe_episode(file.parent, name, False)
        revised = wired(old, histories[name]["summary"], dict(cfg, horizon=PLAN[name][2]), original)
        for key, rows in (("original152", original), ("virtual152", revised), ("wire153", wired(wire, rec, cfg))):
            reference = None if key == "original152" else {
                w["step"]: w for w in refs[key]["rows"] if w["name"] == name}
            result, _ = episode(rows, name, cfg, probe=True, legacy=key=="original152", reference=reference)
            groups.setdefault(key, []).extend(result)
            episodes[key+"/"+name] = dict(frames=len(rows))
            print(key, name, len(result), flush=True)
    assert {k: len(v) for k, v in groups.items()} == dict(
        {"147": 412, "149": 1454}, frozen=242, original152=35, virtual152=35, wire153=18)
    assert sum(w.get("old_miss", False) for v in groups.values() for w in v) == 4
    for old, new in zip(groups["original152"], groups["virtual152"], strict=True):
        assert all(old[k] == new[k] for k in ("name","step","direction","clean","crossed","hit","contact"))
        assert old["probe"]["crossed_ids"] == new["probe"]["crossed_ids"]
    files = [Path(__file__).resolve(), *[rp.ROOT/"scripts"/p for p in
             ("adr150_roll_risk.py", "adr152_audit.py", "adr152_probe.py", "adr153_velocity.py", "adr154_walk.py",
              "adr155_tail.py", "adr156_probe.py")], *[rp.ROOT/"python/etg_gym"/p for p in
             ("roll_credit_audit.py", "roll_env.py", "roll_ppo.py", "roll_guide.py", "mpc.py",
              "roll_prediction.py", "dodge.py")]]
    return dict(sources=sources, scripts={str(p.relative_to(rp.ROOT)): rp.sha256(p) for p in files},
                summary={k: summarize(v) for k, v in groups.items()}, episodes=episodes, rolls=groups)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve())
                                   for p in [*ROOTS.values(), PRIOR, PROBE]):
        parser.error("Choose a new output file outside the input directories")
    rp.save_new_json(args.output, run())
