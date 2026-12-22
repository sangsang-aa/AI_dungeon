"""Audit actual PPO minibatch advantages on the accepted training tapes only."""
import argparse
from io import BytesIO
import json
from pathlib import Path

import numpy as np

if __package__:
    from .adr100_episodes import build_buffer
    from .adr102_coverage import hit_component, normalize, scores, signal
    from .adr131_behavior import feasible
    from .adr131_temporal_ppo import initialize, p, plan, verify_checkpoint
else:
    from adr100_episodes import build_buffer
    from adr102_coverage import hit_component, normalize, scores, signal
    from adr131_behavior import feasible
    from adr131_temporal_ppo import initialize, p, plan, verify_checkpoint


def trace_update(model, buf, ref):
    raw = buf.advantages[:, 0].copy()
    seen = np.zeros(len(raw), dtype=int)
    z = np.full((len(raw), model.n_epochs), np.nan)
    original = buf._get_samples

    def record(indices, *args, **kwargs):
        batch = original(indices, *args, **kwargs)
        np.testing.assert_array_equal(raw[indices], batch.advantages.numpy())
        z[indices, seen[indices]] = normalize(batch.advantages).numpy()
        seen[indices] += 1
        return batch

    buf._get_samples = record
    try:
        update = p.optimize(model, buf, BytesIO(), ref)
    finally:
        del buf._get_samples
    assert (seen == 3).all() and np.isfinite(z).all()
    return raw, z, update


def audit(folder):
    model, ref, setup = initialize()
    summary = p.load(folder / "summary.json")
    assert summary["setup"] == setup and summary["training"]["episodes"] == 64
    records = []
    for name, _, _, train in plan():
        if not train:
            break
        stats = summary["games"][name]
        origin = folder.parent / summary["sources"].get(name, folder.name)
        ckpt = origin / (name+".zip")
        assert p.sha(ckpt) == stats["sha256"]
        if name == "train54":
            origin = folder.parent / summary["wall_from"]
        rows = p.read_rows(origin / (name+".jsonl"))
        x, d = p.describe(rows)
        buf, error = build_buffer(model, rows)
        assert error == stats["gae_error"]
        before = scores(model, x)["p"]
        d["adv"], d["z"], update = trace_update(model, buf, ref)
        assert update == stats["update"]
        verify_checkpoint(model, ckpt)
        d["delta"] = scores(model, x)["p"] - before
        d["direct"] = hit_component(d["loss"])
        d["dt"] = np.array([r["info"]["dt"] for r in rows[1:]])
        d["options"] = np.array([len(feasible(r["raw"])) if risk else 0
                                 for r, risk in zip(rows, d["risk"])])
        records.append(d)
    model.env.close()
    d = {k: np.concatenate([r[k] for r in records]) for k in records[0]}
    assert len(d["adv"]) == summary["training"]["steps"]
    held, risk = d["action"] == 0, d["risk"]
    masks = dict(all=risk, imminent=d["near"], later=risk & ~d["near"],
                 short_dt=risk & (d["dt"] <= .1), long_dt=risk & (d["dt"] > .1),
                 few=risk & (d["options"] <= 4), many=risk & (d["options"] > 4),
                 long=risk & (d["age"] >= 6), long_near=d["near"] & (d["age"] >= 6),
                 damaged=risk & (d["loss"] > 0), no_damage=risk & (d["loss"] == 0))
    return {label: dict(stop=signal(d, mask & held), move=signal(d, mask & ~held))
            for label, mask in masks.items()}


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--save", type=Path)
    args = parser.parse_args()
    result = audit(args.folder)
    if args.save:
        p.save_json(args.save, result)
    else:
        assert result == p.load(p.REPORTS / "adr131-signal.json")
        print(json.dumps(result["all"], indent=2))
