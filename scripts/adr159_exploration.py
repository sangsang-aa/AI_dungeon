"""Offline projectile-input interventions and pre-action count bonuses. No optimization."""
import argparse
from collections import Counter, defaultdict
from math import fsum, sqrt
from pathlib import Path

import numpy as np
import torch

from etg_gym.mpc import DIR, features
from etg_gym.roll_credit_audit import candidate_mask
from etg_gym.roll_guide import THREAT_HALF, bullet_roll_features, threat_bullets
from scripts.adr146_direction_credit import BASE, CFG
from scripts.adr152_audit import entry_time
from scripts.adr154_walk import ART, ROOTS, inputs, rp

PRIOR = ART/"adr158_potential/check_20261226_1208/final.json"
HASH = "0cd9407448d9d88a5ac84e4bf44f226bcf2840356131ff45ac4db07247da7e2a"
COLS = [0, 1, 2, 3, 4, 11]
VIEWS = ("original", "no_walk_bullets", "no_roll_bullets", "no_bullets")
LABELS = ("stop", "toward", "away", "side")
BETA = .01


def bearing(velocity):
    v = np.asarray(velocity, float)
    assert np.linalg.norm(v) > 0
    dot = -DIR @ v / np.linalg.norm(v)
    return ["stop"] + ["toward" if x >= .5 else "away" if x <= -.5 else "side" for x in dot[1:]]


def context(raw):
    p = raw["player"]
    incoming = []
    for idx in threat_bullets(raw):
        b = raw["projectiles"]["items"][idx]
        v = np.array([b["vx"], b["vy"]])
        t = entry_time(([p["x"], p["y"]], 2*THREAT_HALF),
                       ([b["x"], b["y"]], [2*b["radius"]]*2), v)
        assert t is not None and t <= .4+1e-9
        incoming.append((t, idx, v))
    if not incoming:
        return None, 0, ["stop"] + [str(i) for i in range(1, 9)]
    t, _, v = min(incoming)
    return t, len(incoming), bearing(v)


def count_key(frame, obs, direction, button, fine):
    assert 0 <= direction <= 8 and (direction or not button)
    eta = frame["eta"]
    phase = "none" if eta is None else ("early" if eta <= .2 else "late")
    key = (phase, frame["n"] > 1, frame["axis"][direction], int(button))
    if fine and direction:
        key += (bool(min(obs[direction, 66:68]) < .1), bool(obs[direction, 70] > .2))
    return key


def visit(frame, obs, counts, fine):
    """All alternatives read the same pre-action snapshot. Only the chosen action increments."""
    def read(d, b):
        return count_key(frame, obs, d, b, fine)
    chosen = read(*frame["action"])
    visits = counts[chosen]
    candidates = {d: counts[read(d, 1)] for d in frame["good"]}
    counts[chosen] += 1
    return dict(key=list(chosen), prior=visits, bonus=BETA/sqrt(1+visits), candidates=candidates)


def intervention(rows, index, cache):
    """Recreate current and lagged movement columns, leaving the recorded actions unchanged."""
    obs = np.asarray(rows[index]["obs"], np.float32)
    assert obs.shape == (9, 71)

    def movement(j):
        if j not in cache:
            raw = rows[j]["raw"]
            # Columns affected by bullets are independent of previous move and age.
            actual = features(raw, 0, 0.)[:, COLS]
            saved = np.asarray(rows[j]["obs"], np.float32)[:, :16].copy()
            np.testing.assert_array_equal(saved[:, COLS], actual)
            empty = dict(raw, projectiles=dict(raw["projectiles"], items=[]))
            removed = saved.copy()
            removed[:, COLS] = features(empty, 0, 0.)[:, COLS]
            cache[j] = (saved, removed)
        return cache[j]

    pairs = [movement(max(index-lag, 0)) for lag in (0, *rp.LAGS)]
    def temporal(col):
        current, *history = [pair[col] for pair in pairs]
        return np.column_stack([current, *(current-old for old in history)])
    np.testing.assert_array_equal(temporal(0), obs[:, :64])
    raw = rows[index]["raw"]
    np.testing.assert_array_equal(bullet_roll_features(raw), obs[:, 68:])
    geom = bullet_roll_features(dict(raw, projectiles=dict(raw["projectiles"], items=[])))
    np.testing.assert_array_equal(geom[:, 2], obs[:, 70])
    variants = np.stack([obs]*4)
    variants[[1, 3], :, :64] = temporal(1)
    variants[[2, 3], :, 68:] = geom
    return variants


def predict(model, obs, mix):
    x = torch.from_numpy(np.asarray(obs, np.float32))
    move, roll = rp.probabilities(model.policy, x, mix)
    m, q = move.numpy(), roll[:, :, 1].numpy()
    q[:, 0] = 0.
    np.testing.assert_allclose(m.sum(axis=1), 1., atol=1e-10)
    return m, q


def analyse(rows, key, model, mix, reference, counters):
    rp._require_complete_episode(rows)
    starts = {w["step"]: w for w in reference}
    again = {w["again"] for w in reference if w["again"] is not None}
    frames, probes, cache = [], [], {}
    for i, row in enumerate(rows[1:], 1):
        before = rows[i-1]
        raw = before["raw"]
        p = raw["player"]
        assert row["info"]["roll_direction_locked"] == p["rolling"]
        if p["rolling"] or p["invuln"] or p["dodge_cd"] > 0:
            continue
        eta, n, axis = context(raw)
        good = [d for d, flag in enumerate(candidate_mask(raw)) if flag] if n else []
        d, button = row["action"]
        frame = dict(episode=key, step=i, eta=eta, n=n, axis=axis, good=good,
                     action=[d, button], started=row["info"]["roll_started"])
        if n:
            frame["previous"] = int(np.argmax(np.asarray(before["obs"])[:, 5]))
            assert frame["previous"] == (before["info"]["effective_move"] if i > 1 else 0)
            probes.append(intervention(rows, i-1, cache))
        if counters is not None:
            obs = np.asarray(before["obs"], np.float32)
            for mode in ("coarse", "fine"):
                frame[mode] = visit(frame, obs, counters[mode], mode == "fine")
            assert frame["started"] == (i in starts)
            w = starts.get(i, {})
            frame.update(idle=w.get("idle", 0.), effective=w.get("effective", False),
                         crossed=w.get("crossed", False), repeat=i in again,
                         hit=w.get("hit"), contact=w.get("contact"))
        frames.append(frame)
    actions = np.asarray([f["action"] for f in frames])
    x = [rows[f["step"]-1]["obs"] for f in frames]
    m, q = predict(model, x, mix)
    ix = np.arange(len(frames)), actions[:, 0]
    prob = m[ix]*np.where(actions[:, 1], q[ix], 1-q[ix])
    stored = [rows[f["step"]]["logp"] for f in frames]
    err = float(np.max(np.abs(np.log(prob)-stored)))
    assert err < 1e-3, (key, err)
    for f, value, move, roll in zip(frames, prob, m, q, strict=True):
        f.update(prob=float(value), candidate_joint=[float(move[d]*roll[d]) for d in f["good"]])
    return frames, probes, err


def direction_summary(frames, m, q):
    masks = {label: np.array([[a == label for a in f["axis"]] for f in frames]) for label in LABELS}
    masks["candidate"] = np.array([[d in f["good"] for d in range(9)] for f in frames])
    assert np.all(sum(masks[k] for k in LABELS) == 1)
    out = {}
    for label, mask in masks.items():
        mass = (m*mask).sum(axis=1)
        joint = (m*q*mask).sum(axis=1)
        sizes = mask.sum(axis=1)
        base = m[:, 0] if label == "stop" else (1-m[:, 0])*sizes/8
        out[label] = dict(move=float(mass.mean()), joint=float(joint.mean()),
                          moving_share=float(mass.sum()/(1-m[:, 0]).sum()) if label != "stop" else None,
                          conditional=float(joint.sum()/mass.sum()) if mass.sum() else None,
                          per_direction=float(mass.sum()/sizes.sum()) if sizes.sum() else None,
                          uniform=float(base.mean()))
    return out


def rotate_history(x, turns):
    """Rotate the previous-action indicators, including their temporal differences."""
    y = x.copy()
    for start in (5, 21, 37, 53):
        y[:, 1:, start:start+2] = np.roll(x[:, 1:, start:start+2], turns, axis=1)
    return y


def history_control(frames, variants, model):
    result = {}
    for index, label in ((0, "original"), (3, "no_bullets")):
        x = variants[:, index]
        m, q = predict(model, x, False)
        mixed = [predict(model, rotate_history(x, k), False) for k in range(8)]
        mean_m = np.mean([a for a, _ in mixed], axis=0)
        mean_joint = np.mean([a*b for a, b in mixed], axis=0)
        result[label] = direction_summary(frames, mean_m, mean_joint/mean_m)
        result[label]["strata"] = {}
        for kind, predicate in (("stop", lambda f: f["previous"] == 0),
                                ("same", lambda f: f["previous"] in f["good"]),
                                ("other", lambda f: f["previous"] and f["previous"] not in f["good"])):
            idx = [i for i, f in enumerate(frames) if predicate(f)]
            if idx:
                group = [frames[i] for i in idx]
                result[label]["strata"][kind] = dict(
                    n=len(idx), actual=direction_summary(group, m[idx], q[idx])["candidate"],
                    rotated=direction_summary(group, mean_m[idx], mean_joint[idx]/mean_m[idx])["candidate"])
    return result


def evaluate(frames, variants, model, label_model):
    result = {}
    for subset, use in (("threat", lambda f: True), ("single", lambda f: f["n"] == 1),
                        ("opportunity", lambda f: bool(f["good"]))):
        idx = [i for i, f in enumerate(frames) if use(f)]
        selected = [frames[i] for i in idx]
        result[subset] = dict(n=len(idx))
        if subset == "opportunity":
            result[subset]["history"] = history_control(selected, variants[idx], model)
        compare = {}
        for which, label in enumerate((*VIEWS, "sharp")):
            m, q = predict(model, variants[idx, which % 4], label == "sharp")
            result[subset][label] = direction_summary(selected, m, q)
            if label in ("original", "no_bullets"):
                compare[label] = m
        diff = compare["no_bullets"]-compare["original"]
        mask = np.array([[x == "toward" for x in f["axis"]] for f in selected])
        delta = (diff*mask).sum(axis=1)
        episodes = defaultdict(list)
        for j, f in enumerate(selected):
            episodes[f["episode"]].append(float(delta[j]))
            if subset == "threat":
                f.setdefault("toward_delta", {})[label_model] = float(delta[j])
        result[subset].update(rose=int((delta > 1e-6).sum()), fell=int((delta < -1e-6).sum()),
                              median=float(np.median(delta)),
                              episode_delta={k: fsum(v)/len(v) for k, v in episodes.items()})
    return result


def coverage(frames, mode):
    def stats(batch):
        bonuses = [f[mode]["bonus"] for f in batch]
        return dict(n=len(batch), total=fsum(bonuses), mean=fsum(bonuses)/len(batch) if batch else None,
                    first=sum(f[mode]["prior"] == 0 for f in batch),
                    low=sum(f["prob"] < .01 for f in batch),
                    offset=sum(bool(f["idle"]) and f[mode]["bonus"] >= f["idle"] for f in batch))
    def slices(batch):
        groups = dict(all=batch, stop=[f for f in batch if f["action"][0] == 0],
                      walk=[f for f in batch if f["action"][0] and not f["action"][1]],
                      roll=[f for f in batch if f["action"][1]],
                      candidate=[f for f in batch if f["action"][1] and f["action"][0] in f["good"]],
                      toward_roll=[f for f in batch if f["action"][1] and f["axis"][f["action"][0]] == "toward"],
                      failed_request=[f for f in batch if f["action"][1] and not f["started"]])
        groups.update({k: [f for f in batch if f[k]] for k in
                       ("started", "idle", "effective", "crossed", "repeat", "hit", "contact")})
        return {k: stats(v) for k, v in groups.items()}
    alternatives = [(p, f[mode]["candidates"][d], d == f["action"][0] and bool(f["action"][1]))
                    for f in frames for d, p in zip(f["good"], f["candidate_joint"], strict=True)]
    def candidates(items):
        return dict(n=len(items), first=sum(n == 0 for _, n, _ in items),
                    sampled=sum(hit for _, _, hit in items),
                    expected=fsum(p for p, _, _ in items),
                    expected_bonus=fsum(p*BETA/sqrt(1+n) for p, n, _ in items))
    return dict(all=slices(frames), threat=slices([f for f in frames if f["n"]]),
                alternatives=candidates(alternatives),
                rare=candidates([row for row in alternatives if row[0] < .01]))


def selections(frames):
    out = {}
    for label, batch in (("threat", frames), ("opportunity", [f for f in frames if f["good"]])):
        axes = Counter(f["axis"][f["action"][0]] for f in batch)
        candidates = Counter(f["axis"][d] for f in batch for d in f["good"])
        out[label] = dict(n=len(batch), sampled=dict(axes), candidates=dict(candidates),
                          chosen=sum(f["action"][0] in f["good"] for f in batch),
                          rolls=sum(f["action"][1] for f in batch),
                          good_roll=sum(f["action"][1] for f in batch if f["action"][0] in f["good"]))
    return out


def run():
    sources = {}
    def check(path, expected=None):
        key = str(path.relative_to(rp.ROOT))
        if key not in sources:
            sources[key] = rp.sha256(path)
        if expected:
            assert sources[key] == expected, key
        return path

    prior = rp.load_json(check(PRIOR, HASH))
    init, bc = rp.build_roll_model(CFG)
    check(rp.BC_REFERENCE)
    check(rp.BC_SOURCE, bc.digest)
    cfg145 = rp.preset_config("adr145")
    files = dict(ADR144=check(rp.ROOT/cfg145.init_from, cfg145.init_sha256),
                 ADR145=check(rp.ROOT/CFG.init_from, CFG.init_sha256))
    episodes, counts = {}, defaultdict(lambda: dict(coarse=Counter(), fine=Counter()))
    groups = {"146": [], "147_149": []}
    probes = {k: [] for k in groups}

    def collect(group, name, src, rec, weights, mix):
        key = group+"/"+name
        batch = "146" if group == "146" else "147_149"
        if group == "146":
            check(src)
            ref, counter = [], None
        else:
            meta = ROOTS[group]/(name+".json" if group == "147" else "progress.json")
            for path in (src, meta):
                check(path, prior["sources"][str(path.relative_to(ART))])
            ref = [w for w in prior["rolls"][group] if w["name"] == name]
            assert len(ref) == rec["starts"]
            counter = counts[name.split("/")[0]]
        assert rec["training"] and rec["guide_trace"]["native"] == rec["steps"] and not rec["p_guide"]
        rows = rp.read_rows(src)
        assert len(rows)-1 == rec["steps"]
        model = rp.load_roll_weights(weights, init, freeze=True)
        try:
            frames, views, err = analyse(rows, key, model, mix, ref, counter)
        finally:
            model.env.close()
        groups[batch].extend(frames)
        probes[batch].extend(views)
        episodes[key] = dict(steps=len(rows)-1, ready=len(frames), threats=len(views), error=err,
                             mix=mix, weights=str(weights.relative_to(rp.ROOT)))
        print(key, len(frames), len(views), err, flush=True)

    weights = files["ADR145"]
    for i in range(1, 14):
        name = f"train{i:02}"
        rec = rp.load_json(check(BASE/(name+".json")))
        assert not rec["rejected"]
        collect("146", name, BASE/name/"0"/(name+".jsonl"), rec, weights, True)
        weights = check(BASE/(name+".zip"), rec["sha256"])
    files["ADR146"] = weights
    for group in ("147", "149"):
        for name, _, src, rec, _ in inputs(group):
            if not rec["training"]:
                continue
            arm, game = name.split("/")
            label = "ADR149_"+arm
            if group == "147" or game == "train01":
                weights = files["ADR145"]
            else:
                weights = files[label]
                assert int(weights.stem[-2:])+1 == int(game[-2:])
            collect(group, name, src, rec, weights, arm != "base")
            if group == "149":
                files[label] = check(ROOTS[group]/(name+".zip"), rec["sha256"])
    assert len(episodes) == 29 and len(groups["146"]) == 16195
    assert all(files["ADR149_"+a].stem == "train06" for a in ("due", "launch"))
    summary = {}
    for k, batch in groups.items():
        frames = [f for f in batch if f["n"]]
        variants = np.stack(probes[k])
        assert len(frames) == len(variants)
        actual = selections(frames)
        if k == "146":
            c = actual["opportunity"]
            assert (len(frames), c["n"], sum(c["candidates"].values()),
                    c["chosen"], c["good_roll"]) == (649, 409, 558, 12, 8)
        fixed = {"BC": evaluate(frames, variants, init, "BC")}
        for label, path in files.items():
            model = rp.load_roll_weights(path, init, freeze=True)
            try:
                fixed[label] = evaluate(frames, variants, model, label)
            finally:
                model.env.close()
        summary[k] = dict(ready=len(batch), actual=actual, fixed=fixed)
    bc.check()
    init.env.close()
    sample = groups["147_149"]
    assert len(sample) == sum(sum(x["coarse"].values()) for x in counts.values())
    stats = {mode: coverage(sample, mode) for mode in ("coarse", "fine")}
    scripts = [Path(__file__).resolve(), *[rp.ROOT/"scripts"/f for f in
               ("adr146_direction_credit.py", "adr152_audit.py", "adr154_walk.py")],
               *[rp.ROOT/"python/etg_gym"/f for f in ("roll_ppo.py", "roll_env.py", "temporal.py",
                 "mpc.py", "directed.py", "roll_credit_audit.py", "roll_guide.py", "roll_prediction.py")]]
    return dict(sources=sources, scripts={str(p.relative_to(rp.ROOT)): rp.sha256(p) for p in scripts},
                episodes=episodes, summary=summary, counts=stats, frames=groups)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve())
                                   for p in [*ROOTS.values(), PRIOR.parent, BASE.parent]):
        parser.error("Choose a new file outside the inputs")
    rp.save_new_json(args.output, run())
