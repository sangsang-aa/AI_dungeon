"""ADR-156: replay fixed actions against both observation versions, offline only."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.roll_guide import full_roll_features
from scripts.adr155_tail import (ART, PLAN, PROBE, ROOTS, WALK, choose, inputs, predict,
                                 rp, scale_raw, verify_wire, virtual_wire)

REFERENCE = ART/"adr155_tail/check_20261226_1127/expanded.json"


def compare_start(w, raw, obs, transition, scale):
    """The calibrated legacy velocity is a separate offline comparison only."""
    d = w["direction"]
    if scale != 1.:
        raw = scale_raw(raw, scale)
        x, early = full_roll_features(raw)
    else:
        x, early = obs[:, 68:], np.asarray(transition)
    ref = predict(raw)
    assert np.array_equal(early > 0, [r["flags"]["early"] for r in ref])
    assert np.array_equal(x[1:, 1] > 0, [r["flags"]["late"] for r in ref])
    assert np.max(np.abs(x[1:, 2]-np.array([r["loss"] for r in ref]))) < 1e-6
    assert bool(early[d-1]) == w["flags"]["early"]
    assert bool(x[d, 1]) == w["flags"]["late"]
    assert abs(x[d, 2]-w["loss"]) < 1e-6
    assert bool(obs[d, 67] < np.float32(.2)) == w["flags"]["near"]
    return dict(name=w["name"], step=w["step"], direction=d, phase=w["phase"],
                crossed=w["crossed"], matched=w["matched"], effective=w["effective"],
                near=w["flags"]["near"], old_post=w["flags"]["sample"],
                raw68=float(obs[d, 68]), raw69=float(obs[d, 69]), raw70=float(obs[d, 70]),
                raw_transition=transition[d-1], check68=float(x[d, 0]), check69=float(x[d, 1]),
                check_transition=float(early[d-1]))


def stats(records):
    def group(rows):
        return dict(n=len(rows), raw68=sum(bool(r["raw68"]) for r in rows),
                    check68=sum(bool(r["check68"]) for r in rows),
                    transition=sum(bool(r["check_transition"]) for r in rows),
                    old=sum(r["old_post"] for r in rows),
                    late=sum(bool(r["check69"]) for r in rows),
                    combined=sum(bool(r["check69"] or r["near"]) for r in rows))
    return dict(all=group(records), hit=group([r for r in records if r["phase"] in ("rolling","landing")]),
                clean=group([r for r in records if r["phase"] in ("safe","post") or
                             (r["phase"] == "incomplete" and r["landed"])]),
                safe_cross=group([r for r in records if r["phase"] == "safe" and r["crossed"]
                                  and not r["contact"]]),
                **{key: group([r for r in records if r[key]]) for key in ("crossed","matched","effective")})


def replay(wire, src, rec, kwargs, expected, scale, *, virtual=False, actions=None):
    events = rp.read_rows(wire)
    if virtual:
        virtual_wire(events)
    elif not src:
        verify_wire(events, True)
    original = rp.read_rows(src) if src else None
    if original:
        rp._require_complete_episode(original)
        assert len(original) == rec["steps"]+1
    opts = [{}, dict(roll_window=1)]
    if kwargs.get("shot_velocity"):
        opts.append(dict(roll_window=1, walk_bounds=1))
    clients = [rp.Wire(events) for _ in opts]
    envs = [rp.make_roll_env(client, **option, **kwargs) for client, option in zip(clients, opts)]
    counts, rolls, sent, pending = Counter(), [], [], None
    try:
        for i in range(rec["steps"]+1):
            if not i:
                outputs = [(x, 0., False, False, info) for x, info in (env.reset() for env in envs)]
            else:
                if original:
                    action = original[i]["action"]
                elif actions is not None:
                    action = actions[i-1]
                else:
                    action = choose(raw, old, envs[0].lock)
                sent.append(action)
                outputs = [env.step(action) for env in envs]
            old, reward, done, trunc, before = outputs[0]
            new, _, _, _, after = outputs[1]
            raw = envs[0].last_raw
            assert not trunc and done == (i == rec["steps"])
            if i:
                assert list(action) == [before["effective_move"], before["effective_roll"]]
            if original:
                row = original[i]
                assert np.array_equal(old, row["obs"]) and raw == row["raw"]
                assert (reward, done, before) == (row["reward"], row["terminated"], row["info"])
            assert old.shape == new.shape == (9, 71) and np.array_equal(old[:, :69], new[:, :69])
            assert not new[0, 65:].any()
            transition = after["roll_transition"]
            assert len(transition) == 8 and all(0 <= v <= 1 for v in transition)
            for env, option, value in zip(envs[1:], opts[1:], outputs[1:]):
                assert value[1:4] == outputs[0][1:4] and env.lock == envs[0].lock
                assert raw == env.last_raw
                assert value[4] == dict(before, roll_transition=transition, **option)
                assert np.array_equal(value[0][:, 64:], new[:, 64:])
            if len(outputs) == 3:
                counts["three_versions"] += 1
            counts["frames"] += 1
            changed = (np.abs(old[:, 69:]-new[:, 69:]) > 1e-6).any(axis=0)
            counts["changed69"] += int(changed[0])
            counts["changed70"] += int(changed[1])
            counts["changed"] += int(changed.any())
            counts["transition"] += int(any(transition))
            if not done and not raw["player"]["rolling"]:
                counts["free"] += 1
                counts["free_changed"] += int(changed.any())
            if expected is not None:
                assert bool(before.get("roll_started")) == (i in expected)
                if i in expected:
                    w = expected[i]
                    assert action[0] == w["direction"] and pending is not None
                    rolls.append(dict(pending, landed=w["land"] is not None, contact=w["contact"] is not None))
                pending = None
                if i+1 in expected:
                    pending = compare_start(expected[i+1], raw, new, transition, scale)
            counts["effective"] += int(before.get("effective_dodge", False))
            counts["starts"] += int(before.get("roll_started", False))
        for client in clients:
            client.finish()
    finally:
        for env in envs:
            env.close()
    assert counts["effective"] == rec["effective"]
    if expected is not None:
        assert counts["starts"] == len(rolls) == len(expected)
    return dict(counts), rolls, sent


def run(group):
    audit = rp.load_json(REFERENCE)
    episodes, records, hashes = {}, {}, {}
    def digest(path):
        name = str(path.relative_to(ART))
        hashes[name] = rp.sha256(path)
        if name in audit["sources"]:
            assert hashes[name] == audit["sources"][name]
        return hashes[name]

    digest(REFERENCE)
    if group == "152":
        path = ROOTS["153"].parent/"historical_final.json"
        digest(path)
        history = rp.load_json(path)["results"]
    else:
        path = WALK/("149.json" if group == "149" else group+"_final.json")
        digest(path)
        verified = rp.load_json(path)["sources"]
    for name, wire, src, rec, kwargs in inputs("153" if group == "152" else group):
        scale = audit["scale"] if src else 1.
        actions = None
        if group == "152":
            file, = (PROBE/name).glob("*/summary.json")
            digest(file)
            wire = file.with_name("wire.jsonl")
            old = rp.load_json(file)
            rec = history[name]["summary"]
            assert digest(wire) == old["wire"] == rec["wire"]
            kwargs["horizon"] = PLAN[name][2]
            counts, _, actions = replay(wire, None, old, dict(kwargs, shot_velocity=0), None, 1.)
            episodes["original/"+name] = counts
            key = "virtual152"
        else:
            assert digest(wire) == verified[str(wire.relative_to(ART))]
            if src:
                digest(src)
            if group == "147":
                digest(ROOTS[group]/(name+".json"))
                key = "check147"
            elif group == "149":
                digest(ROOTS[group]/"progress.json")
                key = "calibration" if name == "due/train01" else "train" if "/train" in name else "frozen"
            else:
                digest(wire.with_name("summary.json"))
                key = "wire153"
        expected = {r["step"]: r for r in audit["rolls"][key] if r["name"] == name}
        counts, rows, _ = replay(wire, src, rec, kwargs, expected, scale,
                                 virtual=group == "152", actions=actions)
        episodes[key+"/"+name] = counts
        records.setdefault(key, []).extend(rows)
        print(group, key, name, counts, flush=True)
    summary = {k: stats(rows) for k, rows in records.items()}
    for k, s in summary.items():
        assert s["all"]["n"] == audit["summary"][k]["n"]
        for g in ("hit", "clean", "safe_cross", "effective"):
            old = audit["summary"][k]["warnings"][g]
            for item, original in (("n", "n"), ("late", "late"), ("transition", "early"),
                                   ("old", "sample"), ("combined", "combined")):
                assert s[g][item] == old[original], (k, g, item)
    files = [Path(__file__).resolve(), *[rp.ROOT/p for p in audit["scripts"]]]
    return dict(group=group, sources=hashes, episodes=episodes, summary=summary, rolls=records,
                scripts={str(p.relative_to(rp.ROOT)): rp.sha256(p) for p in files})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=("147", "149", "152", "153"))
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve())
                                   for p in [*ROOTS.values(), WALK, PROBE, REFERENCE.parent]):
        parser.error("Choose a new file outside the input folders")
    rp.save_new_json(args.output, run(args.group))
