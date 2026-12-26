"""Separate fixed three-seed coverage probe. Never overwrite the four-arm results."""
import argparse
from pathlib import Path

import numpy as np
import torch

from scripts.adr166_frozen import FrozenLoop, require, rp

SEEDS = (16604, 16605, 16606)


def frozen(seed):
    require(seed in SEEDS, "Unscheduled seed")
    loop = FrozenLoop("distance")
    loop.seed = seed
    loop.setup.update(coverage_script=rp.sha256(Path(__file__)), coverage_seeds=list(SEEDS))
    return loop


@torch.no_grad()
def coverage(loop, folder):
    record = loop.audit(folder)
    require(record == rp.load_json(folder/"accepted.json"), "Different episode")
    rows = rp.read_rows(folder/"episode.jsonl")
    x = torch.from_numpy(np.asarray([r["obs"] for r in rows[:-1]], dtype=np.float32))
    locks = [r["lock"] for r in rows[1:]]
    free = torch.tensor(locks) == 0
    hint = x[:, 1:, 68] > 0
    base = loop.base(x, locks, True)
    dist = loop.trial.distribution(loop.learner.head, x, base, training=True)
    changed = free & ((dist.roll.exp()-base.roll.exp()).abs().amax(1) > 1e-10)
    require(int(changed.sum()) == record["stats"]["modified"], "Different coverage")
    require(torch.equal(base.walk, dist.walk) and torch.allclose(base.branch, dist.branch, atol=1e-12, rtol=0),
            "Gate or walk changed")
    changes = []
    for i in changed.nonzero().flatten().tolist():
        row = rows[i+1]
        move, roll = row["action"]
        changes.append(dict(step=i+1, action=row["action"], started=row["info"]["roll_started"],
                            selected_hint=bool(roll and hint[i, move-1]),
                            base_mass=float(base.roll[i].exp()[hint[i]].sum()),
                            distance_mass=float(dist.roll[i].exp()[hint[i]].sum()),
                            roll_prob=float(dist.branch[i, 1].exp())))
    return dict(hints=int(hint.any(1).sum()), unlocked_hints=int((free & hint.any(1)).sum()),
                changes=changes, starts=sum(c["started"] for c in changes), updates=0)


def run(root, live):
    if live is not None:
        loop = frozen(live)
        folder = root/str(live)
        for seed in SEEDS[:SEEDS.index(live)]:
            require((root/str(seed)/"accepted.json").is_file(), "Missing preceding episode")
        result = loop.run(folder)
        print(live, {k: v for k, v in result["stats"].items() if k not in ("rolls", "transfers")})
        return
    results = {str(seed): coverage(frozen(seed), root/str(seed)) for seed in SEEDS}
    import json
    print(json.dumps(results, allow_nan=False, indent=2))
    require(any(v["changes"] for v in results.values()), "Incomplete supplemental coverage")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--live", type=int, choices=SEEDS)
    action.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not __debug__ or not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr166_frozen").resolve()):
        parser.error("Require assertions and an ADR-166 output folder")
    run(args.output.resolve(), args.live)
