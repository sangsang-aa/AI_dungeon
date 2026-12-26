"""Rebuild walking forecasts from complete local episodes. No live client or policy."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from etg_gym.mpc import DIR, DT, SPEED, WALL_BAND, paths
from etg_gym.roll_prediction import LOW, HIGH
from scripts.adr151_physics import describe
from scripts.adr152_probe import PLAN, choose, rp, verify_wire


ART = rp.ROOT/"artifacts"
ROOTS = {
    "147": ART/"adr147_settlement/check_20261225_1941/paired",
    "149": ART/"adr149_paired/pair_20261225_2025/run",
    "153": ART/"adr153_velocity/check_20261226_0906/run",
}
ALLOWED = {j+k for j in (0, 16, 32, 48) for k in (0, 1, 2, 3, 4, 9, 10, 11)}


def inputs(group):
    root = ROOTS[group]
    if group == "153":
        for name in ("kin", "red", "mixed"):
            roster = PLAN[name][0]
            summary, = (root/name).glob("*/summary.json")
            rec = rp.load_json(summary)
            wire = summary.with_name("wire.jsonl")
            assert rp.sha256(wire) == rec["wire"]
            yield name, wire, None, rec, dict(roster=roster, horizon=15., bonus=False,
                independent_settlement=True, bullet_geometry=True, shot_velocity=1,
                effective_bonus=.5, effective_max_paid=None)
        return
    if group == "147":
        games = {arm: {name: rp.load_json(root/arm/(name+".json")) for name in ("train01", "train02")}
                 for arm in ("base", "mix")}
    else:
        games = rp.load_json(root/"progress.json")
    for arm, batch in games.items():
        preset = "adr147_"+arm if group == "147" else ("adr147_mix" if arm == "due" else "adr148_mix")
        cfg = rp.preset_config(preset)
        for name, rec in batch.items():
            assert not rec["p_guide"]
            src = root/arm/name/str(len(rec["rejected"]))/(name+".jsonl")
            yield arm+"/"+name, src.with_suffix(".wire.jsonl"), src, rec, rp._env_kwargs(cfg, rec["bonus_enabled"])


def summary(pairs):
    old, new = np.asarray(pairs).T
    return dict(legacy=describe(old), pilot=describe(new),
                better=int((old > new+1e-6).sum()), worse=int((new > old+1e-6).sum()))


def add_pair(pairs, key, actual, old, new):
    pair = [float(np.linalg.norm(actual-x)) for x in (old, new)]
    pairs[key].append(pair)
    return pair


def motion(name, data, pairs, counts, regressions):
    positions, times, actions, rolling, deaths = map(np.asarray, zip(*data))
    for i, pos in enumerate(positions[:-1]):
        if rolling[i] or i+2 >= len(data) or deaths[i+1:i+3].any():
            continue
        d, button = actions[i+1]
        if button or not np.array_equal(actions[i+2], actions[i+1]) or rolling[i+1:i+3].any():
            continue
        target = pos+DIR[d]*SPEED*(2*DT)
        old, new = np.clip(target, 1.35, 18.65), np.clip(target, LOW, HIGH)
        diff = not np.allclose(old, new, atol=.001, rtol=0)
        scope = "wall" if np.minimum(pos-LOW, HIGH-pos).min() <= WALL_BAND+1e-6 else "inside"
        key = "different" if diff else "same"
        if d == 0:
            add_pair(pairs, "stop_"+key, positions[i+2], old, new)
            continue
        actual = positions[i+2]
        a, b = add_pair(pairs, "two_"+key, actual, old, new)
        add_pair(pairs, "start_"+scope, actual, old, new)
        if diff:
            counts["improved"] += int(a > b)
            counts["worse"] += int(a < b)
            if b > a:
                regressions.append(dict(episode=name, step=i+1, direction=int(d), pos=pos.tolist(),
                                        actual=actual.tolist(), legacy=a, pilot=b))
        timed = pos+DIR[d]*SPEED*(times[i+2]-times[i])
        add_pair(pairs, "elapsed_"+key, actual, np.clip(timed, 1.35, 18.65), np.clip(timed, LOW, HIGH))
        if i+6 >= len(data) or deaths[i+3:i+7].any() or rolling[i+3:i+7].any():
            continue
        e, button = actions[i+3]
        if button or e == d or not (actions[i+3:i+7] == actions[i+3]).all():
            continue
        second = DIR[e]*SPEED*(4*DT)
        x, y = np.clip(old+second, 1.35, 18.65), np.clip(new+second, LOW, HIGH)
        turn = "same" if np.allclose(x, y, atol=.001, rtol=0) else "different"
        add_pair(pairs, "turn_"+turn, positions[i+6], x, y)


def replay(name, wire, src, rec, kwargs, counts, pairs, regressions, columns):
    expected = rp.read_rows(src) if src else None
    if expected:
        rp._require_complete_episode(expected)
        assert len(expected) == rec["steps"]+1
    events = rp.read_rows(wire)
    if src is None:
        verify_wire(events, True)  # Validate and strip only the diagnostic request key.
    clients = [rp.Wire(events), rp.Wire(events)]
    envs = [rp.make_roll_env(client, walk_bounds=v, **kwargs) for v, client in enumerate(clients)]
    history, data = [], []
    local = Counter()
    try:
        (old, before), (new, after) = [env.reset() for env in envs]
        action, reward, done = [0, 0], 0., False
        for i in range(rec["steps"]+1):
            if i:
                action = expected[i]["action"] if expected else choose(envs[0].last_raw, old, envs[0].lock)
                old, reward, done, trunc, before = envs[0].step(action)
                new, score, terminal, cut, after = envs[1].step(action)
                assert not trunc and not cut and done == terminal and reward == score
                assert done == (i == rec["steps"])
                assert action[0] == before["effective_move"] and action[1] == before["effective_roll"]
            raw = envs[0].last_raw
            assert raw == envs[1].last_raw and envs[0].lock == envs[1].lock
            assert after == dict(before, walk_bounds=1)
            if expected:
                row = expected[i]
                assert np.array_equal(old, row["obs"]) and raw == row["raw"]
                assert reward == row["reward"] and before == row["info"] and done == row["terminated"]
            assert old.shape == new.shape == (9, 71)
            history.append(new[:, :16])
            for lag, offset in ((1, 16), (3, 32), (6, 48)):
                assert np.array_equal(new[:, offset:offset+16], history[i]-history[max(0, i-lag)])
            delta = (abs(new-old) > 1e-6).any(axis=0)
            changed = set(map(int, np.flatnonzero(delta)))
            assert changed <= ALLOWED and np.array_equal(old[:, 64:], new[:, 64:])
            columns.update(changed)
            p, room = raw["player"], raw["room"]
            pos = np.array([p["x"]-room["base_x"], p["y"]-room["base_y"]])
            data.append((pos, raw["time"], action, p["rolling"], before["death_delta"]))
            local["frames"] += 1
            local["changed"] += int(bool(changed))
            if done:
                continue
            _, curve = paths(raw, walk_bounds=1)
            assert (curve[:, :, 0] == pos.astype("f")).all()
            assert np.allclose(curve[0, 0], pos, rtol=0, atol=.001)
            assert np.allclose(curve[:, 0, 2], np.clip(pos+DIR*SPEED*(2*DT), LOW, HIGH), atol=2e-6, rtol=0)
            edge = np.minimum(pos-LOW, HIGH-pos).min()
            assert abs(new[0, 9]-np.clip(WALL_BAND-edge, 0, WALL_BAND)) < 2e-6
            shifted = np.linalg.norm(pos-np.clip(pos, 1.35, 18.65)) > .001
            key = "locked" if p["rolling"] else "free"
            local[key] += 1
            local[key+"_shifted"] += int(shifted)
            local[key+"_changed"] += int(bool(changed))
            local["history_only"] += int(bool(changed) and not delta[:16].any())
            local["unseen_by_old_wall_band"] += int(edge < WALL_BAND-1e-6 and min(*pos, *(20-pos)) >= 2.2)
            local["old_band_only"] += int(edge > WALL_BAND+1e-6 and min(*pos, *(20-pos)) < 2.2)
        for client in clients:
            client.finish()
    finally:
        for env in envs:
            env.close()
    counts.update(local)
    motion(name, data, pairs, counts, regressions)
    print(name, dict(local), flush=True)
    return dict(local)


def run(group):
    pairs, counts, columns = defaultdict(list), Counter(), Counter()
    episodes, sources, regressions = {}, {}, []
    for name, wire, src, rec, kwargs in inputs(group):
        for p in (wire, src):
            if p:
                sources[str(p.relative_to(ART))] = rp.sha256(p)
        episodes[name] = replay(name, wire, src, rec, kwargs, counts, pairs, regressions, columns)
    assert len(episodes) == {"147": 4, "149": 16, "153": 3}[group]
    if group == "149":
        assert (counts["frames"], counts["improved"], counts["worse"]) == (37790, 1222, 5)
    refs = {p.name: rp.sha256(p) for p in [Path(__file__), *[rp.ROOT/"python/etg_gym"/f for f in
            ("mpc.py", "roll_env.py", "roll_prediction.py")]]}
    return dict(group=group, sources=sources, scripts=refs, episodes=episodes, counts=dict(counts),
                columns=dict(columns), errors={k: summary(v) for k, v in pairs.items()},
                regressions=regressions)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=ROOTS)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve()) for p in ROOTS.values()):
        parser.error("Choose a new output outside the input folders")
    result = run(args.group)
    rp.save_new_json(args.output, result)
    print("PASS", args.group, result["counts"])
