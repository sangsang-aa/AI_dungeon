"""Frozen upper bound on deterministic rolling when the total roll mass is fixed."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from etg_gym.roll_loop import DirectionLoop, rp
from scripts.adr154_walk import inputs
from scripts.adr152_probe import verify_wire


@torch.no_grad()
def inspect(loop, observations, locks, candidates=None):
    x = torch.tensor(np.asarray(observations), dtype=torch.float32)
    base = loop.base(x, locks, False)
    joint = base.joint()
    free = torch.tensor(locks) == 0
    best = joint[:, :, 0].amax(1)
    roll = joint[:, :, 1].sum(1)
    actual = base.mode()[:, 1].bool()
    assert not (actual & (roll < best)).any()
    candidate = None if candidates is None else sum(int(b and d in g) for (d,b),g in zip(base.mode().tolist(), candidates, strict=True))
    return dict(candidate=candidate, steps=len(x), free=int(free.sum()), blocked=int((free & (roll < best)).sum()),
                ties=int((free & (roll == best)).sum()), feasible=int((free & (roll > best)).sum()),
                actual=int(actual.sum()), expected=float(roll.sum()))


def run(folder):
    sources, groups = {}, {}
    def record(path):
        sources[str(path.relative_to(rp.ROOT))] = rp.sha256(path)
    record(Path(__file__).resolve())
    for filename in ("adr154_walk.py", "adr152_probe.py"):
        record(rp.ROOT/"scripts"/filename)
    loop = DirectionLoop("original")
    for arm in ("original", "distance"):
        path = folder/arm/"det/episode.jsonl"
        record(path)
        rows = rp.read_rows(path)
        groups[arm] = inspect(loop, [r["obs"] for r in rows[:-1]], [r["lock"] for r in rows[1:]])
    for name, path, _, rec, opts in inputs("153"):
        record(path)
        record(path.with_name("summary.json"))
        events = rp.read_rows(path)
        actions = [[e["request"]["move"], e["request"]["roll"]] for e in events
                   if e["kind"] == "send" and not e["request"]["reset"]]
        wire = verify_wire(events, True)
        env = rp.make_roll_env(wire, **opts, walk_bounds=1, roll_window=1)
        observations, locks = [], []
        try:
            obs, _ = env.reset()
            for i, a in enumerate(actions, 1):
                observations.append(obs)
                locks.append(env.lock)
                obs, _, done, trunc, _ = env.step(a)
                assert not trunc and done == (i == rec["steps"])
            wire.finish()
        finally:
            env.close()
        groups[name] = inspect(loop, observations, locks)
    ref = rp.ROOT/"artifacts/adr159_exploration/check_20261226_1245/final.json"
    record(ref)
    assert rp.sha256(ref) == "e80a78d0a37e4af69d6c70abfdbbac9b06d9bd4717e266d464ff09916afddd0e"
    data = rp.load_json(ref)
    sets = {"opportunity": [], "turn": []}
    for group in ("147", "149"):
        for name, _, src, rec, _ in inputs(group):
            if not rec["training"]:
                continue
            record(src)
            rel = str(src.relative_to(rp.ROOT))
            assert sources[rel] == data["sources"][rel]
            frames = {f["step"]-1: f for f in data["frames"]["147_149"]
                      if f["episode"] == group+"/"+name and f["good"]}
            with src.open(encoding="utf8") as stream:
                for i, line in enumerate(stream):
                    if i in frames:
                        row, f = json.loads(line), frames[i]
                        assert not row["raw"]["player"]["rolling"]
                        item = row["obs"], f["good"]
                        sets["opportunity"].append(item)
                        if f["previous"] and f["previous"] not in f["good"]:
                            sets["turn"].append(item)
    for key, items in sets.items():
        obs, good = zip(*items)
        groups[key] = inspect(loop, obs, [0]*len(obs), good)
    assert len(sets["turn"]) == 377 and len(sets["opportunity"]) == 495
    print(groups)
    rp.save_new_json(folder/"gate.json", dict(sources=sources, groups=groups))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if not __debug__ or not args.folder.resolve().is_relative_to((rp.ROOT/"artifacts/adr164_loop").resolve()):
        parser.error("Use an ADR-164 evidence directory with assertions enabled")
    run(args.folder.resolve())
