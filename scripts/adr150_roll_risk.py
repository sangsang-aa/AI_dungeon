"""ADR-150: audit recorded rolls at decision time, without playing or updating."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.mpc import DIR
from etg_gym.roll_guide import OVERLAP_R, POST_MAX_T, bullet_roll_features
from etg_gym.roll_prediction import DISTANCES, DURATION, HIGH, LOW, TIMES, roll_features


def xy(item):
    return np.array([item["x"], item["y"]])


def vel(item):
    return np.array([item["vx"], item["vy"]])


def swept(a, b):
    """Closest distance to the origin on each relative segment."""
    delta = b - a
    t = -(a * delta).sum(-1) / np.maximum((delta * delta).sum(-1), 1e-12)
    return np.linalg.norm(a + np.clip(t, 0, 1)[..., None] * delta, axis=-1)


def late_risks(raw):
    # Sample all calibration knots, including both ends and the split itself.
    room = raw["room"]
    base = np.array([room["base_x"], room["base_y"]])
    ts = np.unique(np.r_[.4, TIMES[TIMES > .4], POST_MAX_T])
    assert ts[-1] == DURATION
    distances = np.interp(ts, TIMES, DISTANCES)
    path = np.clip(xy(raw["player"]) - base + DIR[1:, None] * distances[:, None], LOW, HIGH)
    items = raw["projectiles"]["items"]
    if not items:
        return np.zeros((8, 2), bool)
    future = np.array([xy(b) - base + ts[:, None] * vel(b) for b in items])
    rel = path[:, None] - future
    radius = np.array([OVERLAP_R + b["radius"] for b in items])
    overlap = (swept(rel[:, :, :-1], rel[:, :, 1:]) <= radius[:, None]).any(axis=1)
    return np.column_stack([overlap[:, ts[1:] <= POST_MAX_T].any(axis=1),
                            overlap[:, ts[1:] > POST_MAX_T].any(axis=1)])


def warnings(before):
    raw = before["raw"]
    obs = np.asarray(before["obs"])
    assert obs.shape == (9, 71)
    np.testing.assert_array_equal(obs[:, 65:68], roll_features(raw))
    np.testing.assert_array_equal(obs[:, 68:71], bullet_roll_features(raw))
    mid, end = late_risks(raw).T
    post = obs[1:, 69] > 0
    near = obs[1:, 67] < np.float32(.2)
    return dict(post=post, near=near, land=obs[1:, 66] < np.float32(.2),
                mid=mid, end=end, late=mid | end, existing=post | near,
                revised=mid | end | near)


def hit_evidence(start, previous, current):
    """Retrospective only. No projectile identifiers or exact damage source."""
    elapsed = previous["time"] - start["time"]
    dt = current["time"] - previous["time"]
    assert elapsed >= 0 and 0 < dt <= .200001
    candidates = []
    for i, b in enumerate(previous["projectiles"]["items"]):
        a = xy(b) - xy(previous["player"])
        z = xy(b) + dt * vel(b) - xy(current["player"])
        distance = float(swept(a, z))
        if distance <= OVERLAP_R + b["radius"]:
            matches = [j for j, old in enumerate(start["projectiles"]["items"])
                       if np.linalg.norm(vel(b) - vel(old)) <= .1
                       and np.linalg.norm(xy(b) - xy(old) - elapsed * vel(old)) <= .5]
            candidates.append(dict(index=i, distance=distance, matches=matches))
    if not candidates:
        tag = "none"
    elif len(candidates) > 1 or len(candidates[0]["matches"]) > 1:
        tag = "ambiguous"
    else:
        tag = "consistent" if candidates[0]["matches"] else "unmatched"
    return dict(tag=tag, candidates=candidates)


def roll_window(rows, i):
    row = rows[i]
    assert row["info"]["roll_started"] and not row["info"]["roll_direction_locked"]
    direction, button = row["action"]
    assert button == 1 and 1 <= direction <= 8
    start = rows[i-1]["raw"]
    assert not start["player"]["rolling"]
    ev = row["raw"]["events"]["roll"]
    group = "threat" if ev["threats"] else ("idle" if ev["vulnerable"] else "other")
    contact = hit = land = None
    for j in range(i, len(rows)):
        r = rows[j]
        raw, info = r["raw"], r["info"]
        event = raw["events"]["roll"]
        assert event["id"] == ev["id"] and info["effective_move"] == direction
        if j > i:
            assert info["roll_direction_locked"] and not info["roll_started"]
            assert r["action"] == [direction, 0]
        if event["contact"] and contact is None:
            contact = j
        if info["damage_taken"]:
            assert hit is None, "Multiple hit receipts in one roll"
            hit = j
        if not raw["player"]["rolling"]:
            land = j
            break

    def elapsed(k):
        return None if k is None else round(rows[k]["raw"]["time"] - start["time"], 6)

    result = dict(step=i, direction=direction, group=group, vulnerable=ev["vulnerable"],
                  roll_id=ev["id"], last=j, land=land, contact=contact, hit=hit,
                  hit_s=elapsed(hit), land_s=elapsed(land), contact_s=elapsed(contact),
                  start_time=start["time"], hit_delay=None if hit is None else hit-i,
                  outcome=("simultaneous" if i == hit else "hit") if hit else
                          ("clean" if land else "censored"))
    if hit:
        result["evidence"] = hit_evidence(start, rows[hit-1]["raw"], rows[hit]["raw"])
    return result


@torch.no_grad()
def episode(rows, rec, model):
    starts = [i for i, r in enumerate(rows[1:], 1) if r["info"]["roll_started"]]
    assert len(starts) == rec["starts"] and len(rows) == 1 + rec["steps"]
    x = torch.tensor(np.asarray([rows[i-1]["obs"] for i in starts], np.float32))
    move, roll = rp.probabilities(model.policy, x, rec["training"])
    p, q = move.numpy()[:, 1:], roll.numpy()[:, 1:, 1]
    results = []
    for k, i in enumerate(starts):
        w = roll_window(rows, i)
        mask = warnings(rows[i-1])
        d = w["direction"] - 1
        err = abs(np.log(p[k, d] * q[k, d]) - rows[i]["logp"])
        assert err < .001, (i, err)
        w.update(arm=rec["arm"], logp_error=float(err), move=p[k].tolist(), button=q[k].tolist(),
                 flags={key: bool(v[d]) for key, v in mask.items()},
                 masks={key: v.tolist() for key, v in mask.items()},
                 features=rows[i-1]["obs"][d+1][65:71])
        results.append(w)
    assert sum(w["last"] - w["step"] for w in results) == rec["locked"]
    assert sum(w["hit"] is not None for w in results) == rec["roll_hits"]
    for key in ("threat", "idle"):
        assert sum(w["group"] == key for w in results) == rec[key]
    return results


def profile(batch, key):
    valid = [w for w in batch if w["outcome"] in ("hit", "clean")]
    hits = [w for w in valid if w["hit"]]
    controls = [w for w in valid if not w["hit"]]

    def flagged(group):
        return sum(w["flags"][key] for w in group)

    # Each case gets equal weight. Allow the same control to serve multiple cases.
    rates = []
    for h in hits:
        peers = [c for c in controls if (c["arm"], c["name"], c["group"]) ==
                 (h["arm"], h["name"], h["group"])]
        if peers:
            rates.append((int(h["flags"][key]), flagged(peers) / len(peers)))
    return dict(hit=flagged(hits), clean=flagged(controls), cases=len(hits), controls=len(controls),
                matched=len(rates), matched_rates=np.mean(rates, axis=0).tolist() if rates else None)


def response(batch, key):
    # Conditional comparisons only on observed start states with both types of direction.
    pairs = []
    for w in batch:
        risk = np.array(w["masks"][key])
        if risk.any() and not risk.all():
            p, q = np.array(w["move"]), np.array(w["button"])
            pairs.append([[float(v[risk].mean()), float(v[~risk].mean())] for v in (p, q, p*q)])
    return dict(states=len(pairs), move_button_joint=np.mean(pairs, axis=0).tolist() if pairs else None)


def summarize(batch):
    hits = [w for w in batch if w["outcome"] == "hit"]
    return dict(n=len(batch), outcomes=dict(Counter(w["outcome"] for w in batch)),
                evidence=dict(Counter(w["evidence"]["tag"] for w in hits)),
                contact_same=sum(w["contact"] == w["hit"] for w in hits),
                contact_prior=sum(w["contact"] is not None and w["contact"] < w["hit"] for w in hits),
                alternatives={k: sum(w["flags"][k] and not all(w["masks"][k]) for w in hits)
                              for k in ("post", "existing", "revised")},
                profiles={k: profile(batch, k) for k in batch[0]["flags"]},
                response={k: response(batch, k) for k in ("post", "near", "late", "existing")})


def run(root):
    torch.set_num_threads(1)
    games = rp.load_json(root / "progress.json")
    setup = rp.load_json(root / "setup.json")
    cfg = rp.preset_config("adr147_mix")
    base, _ = rp.build_initial_model(cfg)
    records, hashes = [], {}
    try:
        assert set(games) == {"due", "launch"}
        for arm, games_arm in games.items():
            assert setup["arms"][arm]["init_sha256"] == cfg.init_sha256
            assert set(games_arm) == {f"train{i:02}" for i in range(1, 7)} | {"det1", "sample1"}
            for name, rec in games_arm.items():
                assert rec["arm"] == arm and rec["training"] == name.startswith("train")
                path = root / arm / name / str(len(rec["rejected"])) / (name + ".jsonl")
                hashes[str(path.relative_to(root))] = rp.sha256(path)
                prev = int(name[-2:]) - 1 if rec["training"] else 6
                model = base
                if prev:
                    checkpoint = root / arm / f"train{prev:02}.zip"
                    digest = rp.sha256(checkpoint)
                    assert digest == games_arm[checkpoint.stem]["sha256"]
                    hashes[str(checkpoint.relative_to(root))] = digest
                    model = rp.load_roll_weights(checkpoint, base, freeze=True)
                try:
                    rolls = episode(rp.read_rows(path), rec, model)
                    records.extend(dict(name=name, **w) for w in rolls)
                finally:
                    if model is not base:
                        model.env.close()
    finally:
        base.env.close()
    training = [w for w in records if w["name"].startswith("train")]
    assert len(training) == 1454 and sum(bool(w["hit"]) for w in training) == 38
    groups = dict(train=training)
    for key in ("idle", "threat", "other"):
        groups[key] = [w for w in training if w["group"] == key]
    for key in ("due", "launch"):
        groups[key] = [w for w in training if w["arm"] == key]
        for name in ("det1", "sample1"):
            groups[key+"_"+name] = [w for w in records if w["arm"] == key and w["name"] == name]
    return dict(source=hashes, script=rp.sha256(Path(__file__)), max_error=max(w["logp_error"] for w in records),
                stats={k: summarize(v) for k, v in groups.items()}, rolls=records)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(args.root.resolve()) or args.output.exists():
        parser.error("Choose a new output file outside the source run")
    result = run(args.root)
    rp.save_new_json(args.output, result)
    print("Verified", len(result["rolls"]), "rolls", result["stats"]["train"])
