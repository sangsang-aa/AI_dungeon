"""ADR-155: decision-frame forecasts and retrospective landing-window evidence only."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.dodge import LANDING_CHECK
from etg_gym.roll_credit_audit import audit_windows
from etg_gym.roll_guide import MIN_LAND_ENEMY_D, OVERLAP_R, POST_MAX_T, T_INV, bullet_roll_features
from etg_gym.roll_prediction import DIR, DISTANCES, DURATION, HIGH, LOW, TIMES, roll_features
from scripts.adr150_roll_risk import hit_evidence, roll_window, swept, vel, xy
from scripts.adr150_velocity import onset, scale_raw
from scripts.adr152_probe import PLAN, episode as probe_episode
from scripts.adr153_velocity import virtual_wire
from scripts.adr154_walk import ART, ROOTS, choose, inputs, rp, verify_wire


REF = ART/"adr150_roll_risk/check_20261226_0821"
WALK = ART/"adr154_walk/check_20261226_0925"
PROBE = ART/"adr152_probe/check_20261226_0845/run"
CUTS = np.array([T_INV, .4, POST_MAX_T, DURATION, DURATION + LANDING_CHECK])


def sweep_windows(path, ts, objects, base, radii):
    """Minimum signed clearance on each closed interval, no look-ahead in the inputs."""
    if not objects:
        return None
    future = np.array([xy(b)-base+ts[:, None]*vel(b) for b in objects])
    rel = path[:, None] - future
    separation = swept(rel[:, :, :-1], rel[:, :, 1:]) - radii[None, :, None]
    indices = np.searchsorted(ts, CUTS)
    assert np.array_equal(ts[indices], CUTS)
    return np.column_stack([separation[:, :, i:j].min(axis=(1, 2))
                            for i, j in zip(indices, indices[1:])])


def predict(raw):
    """Only the decision frame is allowed here. Assume stop after nominal landing."""
    obs = roll_features(raw)
    old = bullet_roll_features(raw)
    room = raw["room"]
    base = np.array([room["base_x"], room["base_y"]])
    pos = xy(raw["player"])-base
    ts = np.unique(np.r_[TIMES, CUTS])
    dist = np.interp(ts, TIMES, DISTANCES)
    path = np.clip(pos + DIR[1:, None]*dist[:, None], LOW, HIGH)
    shots = raw["projectiles"]["items"]
    clear = sweep_windows(path, ts, shots, base, np.array([b["radius"]+OVERLAP_R for b in shots]))
    enemy = sweep_windows(path, ts, room["enemies"], base, np.zeros(len(room["enemies"])))
    early, mid, tail, held = (clear <= 0).T if shots else np.zeros((4, 8), bool)
    near = obs[1:, 2] < np.float32(.2)
    late = mid | tail
    close = obs[1:, 2]*10 < MIN_LAND_ENEMY_D
    close_late = enemy[:, 1:3].min(axis=1) < MIN_LAND_ENEMY_D
    flags = dict(sample=old[1:, 1] > 0, swept25=early | mid, early=early, mid=mid,
                 tail=tail, late=late, held=held, extended=late | held, near=near,
                 landing_near=obs[1:, 1] < np.float32(.2), held_near=enemy[:, -1] < 2,
                 baseline=(old[1:, 1] > 0) | near, partial=mid | near, combined=late | near,
                 plus=late | near | held, all_risks=late | near | held | (enemy[:, -1] < 2),
                 close=close, close_late=close_late, close_land=obs[1:, 1]*10 < MIN_LAND_ENEMY_D,
                 tight=late | close, tight_late=late | close_late)
    end = path[:, -1]+base
    loss = np.clip(1-np.linalg.norm(end-xy(raw["player"]), axis=1)/DISTANCES[-1], 0, 1)
    return [dict(flags={k: bool(v[d]) for k, v in flags.items()},
                 clearance=clear[d].tolist() if shots else None, enemy=enemy[d].tolist(),
                 min_enemy=float(obs[d+1, 2]*10), land_enemy=float(obs[d+1, 1]*10),
                 endpoint=end[d].tolist(), loss=float(loss[d]), old_loss=float(old[d+1, 2]))
            for d in range(8)]


def follow(rows, w):
    """Keep first damage, completeness and overlap separate, even on the deadline ACK."""
    i, land, last = w["step"], w["land"], w["last"]
    def time(j):
        return rows[j]["raw"]["time"]
    def first(begin, end, test):
        return next((k for k in range(begin, end+1) if test(rows[k])), None)
    def seconds(j):
        return round(time(j)-time(i-1), 6) if j is not None else None

    end = None
    if land is not None:
        end = first(land, len(rows)-1, lambda r: r["raw"]["time"] >= time(land)+LANDING_CHECK-1e-9)
    stop = end if end is not None else len(rows)-1
    again = first(last+1, stop, lambda r: r["info"]["roll_started"])
    post = first(last+1, stop, lambda r: r["info"]["damage_taken"])
    if w["hit"] is not None:
        phase = "launch" if w["hit"] == i else "landing" if w["hit"] == land else "rolling"
    elif post is not None:
        phase = "post"
    elif end is None or rows[end]["terminated"]:
        phase = "incomplete"
    else:
        phase = "safe"
    clear = prev = None
    if w["vulnerable"] and w["outcome"] == "clean" and w["contact"] is None:
        j = first(i, land, lambda r: not r["raw"]["player"]["invuln"])
        if j is not None:
            clear = seconds(j)
            if j > i:
                prev = seconds(j-1)
    mode = "incomplete"
    if land is not None:
        until = min(stop, post or stop)
        if again is not None and again <= until:
            mode = "reroll"
        else:
            mode = "move" if any(r["action"][0] for r in rows[land+1:until+1]) else "stop"
    return dict(phase=phase, end=end, deadline_s=seconds(end), post=post, post_s=seconds(post),
                again=again, mode=mode, first_clear=clear, last_protected=prev)


def episode(rows, scale, prior):
    paid = {w["step"] for w in audit_windows(rows) if w["clean"]}
    frames = [r["raw"] for r in rows]
    results = []
    for i, row in enumerate(rows[1:], 1):
        if not row["info"]["roll_started"]:
            continue
        w = roll_window(rows, i)
        w.pop("evidence", None)
        w.update(follow(rows, w), effective=i in paid)
        ev = frames[w["last"]]["events"]["roll"]
        w.update(crossed=ev["crossed"], matched=ev["matched"])
        assert not w["effective"] or w["phase"] == "safe"
        before = frames[i-1]
        original = bullet_roll_features(before)
        if "obs" in rows[i-1]:
            np.testing.assert_array_equal(np.asarray(rows[i-1]["obs"])[:, 65:71],
                                          np.c_[roll_features(before), original])
        raw = scale_raw(before, scale) if scale != 1 else before
        d = w["direction"]
        p = predict(raw)[d-1]
        w.update(p)
        f = w["flags"]
        f["raw"] = bool(original[d, 1])
        if prior is not None:
            orig = prior[i]
            assert (w["outcome"], w["effective"]) == (orig["outcome"], orig["effective"])
            for k, key in (("raw", "old"), ("sample", "post"), ("mid", "mid"),
                           ("tail", "end"), ("near", "near")):
                assert f[k] == orig[key], (i, k, f[k], orig[key])
        land = w["land"]
        if land is not None and w["outcome"] == "clean" and w["contact"] is None:
            actual = xy(frames[land]["player"])
            w["endpoint_error"] = float(np.linalg.norm(actual-w["endpoint"]))
            travel = np.linalg.norm(actual-xy(before["player"]))
            w["actual_loss"] = float(np.clip(1-travel/DISTANCES[-1], 0, 1))
        j = w["hit"] or w["post"]
        if j is not None:
            w["death"] = bool(rows[j]["info"]["death_delta"])
            if not w["death"]:
                evidence = hit_evidence(raw, scale_raw(frames[j-1], scale), frames[j])
                for c in evidence["candidates"]:
                    b = frames[j-1]["projectiles"]["items"][c["index"]]
                    c["first_offset"] = onset(frames, i-1, j-1, b)
                    if "shot_probe" in before:
                        def ids(k):
                            return [s["id"] for s in frames[k]["shot_probe"]["current"]["shots"]]
                        sid = ids(j-1)[c["index"]]
                        c.update(shot_id=sid, visible=sid in ids(i-1),
                                 first_id_offset=next(k-i+1 for k in range(i-1, j) if sid in ids(k)))
                w["evidence"] = evidence
        results.append(w)
    assert sum(r["effective"] for r in results) == len(paid)
    return results


def summarize(batch):
    def subset(*phases):
        return [r for r in batch if r["phase"] in phases]
    def counts(records):
        return dict(n=len(records), **{k: sum(r["flags"][k] for r in records)
                                        for k in batch[0]["flags"]})
    def distribution(values):
        if not values:
            return None
        return dict(n=len(values), p10_p50_p90=np.percentile(values, [10, 50, 90]).tolist())
    valid = [r for r in batch if r["outcome"] in ("hit", "clean")]
    groups = dict(hit=subset("rolling", "landing"), clean=[r for r in valid if not r["hit"]],
                  safe=subset("safe"), post=subset("post"), landing=subset("landing"),
                  contact=[r for r in valid if r["contact"]], effective=[r for r in valid if r["effective"]],
                  safe_cross=[r for r in subset("safe") if r["crossed"] and not r["contact"]])
    for phase in ("safe", "post"):
        for mode in ("stop", "move", "reroll"):
            groups[phase+"_"+mode] = [r for r in subset(phase) if r["mode"] == mode]
    def dist(key):
        return distribution([r[key] for r in batch if r.get(key) is not None])
    def mae(key):
        return distribution([abs(r[key]-r["actual_loss"]) for r in batch if "actual_loss" in r])
    receipts = [(r["name"], r["hit"] or r["post"]) for r in batch if r["hit"] or r["post"]]
    return dict(n=len(batch), phases=dict(Counter(r["phase"] for r in batch)),
                distinct_hits=len(set(receipts)), repeated_windows=len(receipts)-len(set(receipts)),
                warnings={k: counts(v) for k, v in groups.items()}, first_clear=dist("first_clear"),
                last_protected=dist("last_protected"), land=dist("land_s"), end=dist("deadline_s"),
                endpoint=dist("endpoint_error"), old_loss_error=mae("old_loss"), loss_error=mae("loss"))


def wired(wire, rec, kwargs, original=None):
    client = verify_wire(rp.read_rows(wire), True) if original is None else virtual_wire(rp.read_rows(wire))
    env = rp.make_roll_env(client, **kwargs)
    rows = []
    try:
        obs, info = env.reset()
        action, done = None, False
        for i in range(rec["steps"]+1):
            if i:
                action = choose(env.last_raw, obs, env.lock) if original is None else original[i]["action"]
                obs, reward, done, trunc, info = env.step(action)
                assert not trunc and reward == info["survival_reward"]
            assert done == (i == rec["steps"])
            if original is not None:
                assert env.last_raw["frame"] == original[i]["raw"]["frame"]
                if i:
                    assert reward == original[i]["info"]["survival_reward"]
            rows.append(dict(raw=env.last_raw, obs=obs.copy(), action=action, info=info, terminated=done))
        client.finish()
    finally:
        env.close()
    return rows


def run():
    sources, batches = {}, {}
    def digest(path):
        h = rp.sha256(path)
        sources[str(path.relative_to(ART))] = h
        return h
    ref = REF/"velocity_final.json"
    digest(ref)
    previous = rp.load_json(ref)
    assert previous["source"] == digest(REF/"report.json")
    for group, file in (("149", "149.json"), ("147", "147_final.json"), ("153", "153_final.json")):
        digest(WALK/file)
        hashes = rp.load_json(WALK/file)["sources"]
        for name, wire, src, rec, kwargs in inputs(group):
            assert digest(src or wire) == hashes[str((src or wire).relative_to(ART))]
            prior = None
            if group == "149":
                prior = {r["step"]: r for r in previous["rolls"] if r["arm"]+"/"+r["name"] == name}
                key = "calibration" if name == "due/train01" else "train" if "/train" in name else "frozen"
                digest(ROOTS[group]/"progress.json")
            elif group == "147":
                key = "check147"
                digest(ROOTS[group]/(name+".json"))
            else:
                key = "wire153"
                digest(wire.with_name("summary.json"))
            if src:
                assert kwargs["roster"] == rec["roster"] == 3
                rows = rp.read_rows(src)
                rp._require_complete_episode(rows)
            else:
                rows = wired(wire, rec, kwargs)
            assert len(rows) == rec["steps"]+1
            records = episode(rows, previous["scale"] if src else 1., prior)
            assert sum(r["effective"] for r in records) == rec["effective"]
            if src:
                assert len(records) == rec["starts"]
            if prior is not None:
                assert len(records) == len(prior)
            batches.setdefault(key, []).extend(dict(name=name, **w) for w in records)
            print(group, name, len(records), flush=True)
            del rows
    assert sum(len(batches[k]) for k in ("calibration", "train", "frozen")) == 1696
    assert len(batches["wire153"]) == 18
    check = ROOTS["153"].parent/"historical_final.json"
    digest(check)
    histories = rp.load_json(check)["results"]
    for name, _, _, _, kwargs in inputs("153"):
        path, = (PROBE/name).glob("*/summary.json")
        digest(path)
        rec = histories[name]["summary"]
        wire = path.with_name("wire.jsonl")
        assert digest(wire) == rec["wire"]
        original, _ = probe_episode(path.parent, name, False)
        rows = wired(wire, rec, dict(kwargs, horizon=PLAN[name][2]), original)
        records = episode(rows, 1., None)
        assert [w["step"] for w in records if w["effective"]] == [
            e["step"] for e in histories[name]["events"] if e["effective"]]
        assert len(records) == len(histories[name]["events"])
        batches.setdefault("virtual152", []).extend(dict(name=name, **w) for w in records)
        print("152", name, len(records), flush=True)
    files = [Path(__file__).resolve(), *[rp.ROOT/"scripts"/f for f in
             ("adr154_walk.py", "adr150_roll_risk.py", "adr150_velocity.py", "adr152_probe.py",
              "adr153_velocity.py", "adr152_audit.py")],
             *[rp.ROOT/"python/etg_gym"/f for f in ("roll_prediction.py", "roll_guide.py",
               "roll_env.py", "roll_credit_audit.py", "dodge.py", "mpc.py", "roll_ppo.py")]]
    return dict(sources=sources, scripts={str(p.relative_to(rp.ROOT)): rp.sha256(p) for p in files},
                scale=previous["scale"], cuts=CUTS.tolist(),
                summary={k: summarize(v) for k, v in batches.items()}, rolls=batches)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve())
                                   for p in [*ROOTS.values(), REF, WALK, PROBE]):
        parser.error("Choose a new file outside the evidence folders")
    rp.save_new_json(args.output, run())
