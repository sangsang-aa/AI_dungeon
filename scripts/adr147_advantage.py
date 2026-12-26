"""Measure each recovered bonus separately at the launch and next launch, without training."""
import argparse
from pathlib import Path

import numpy as np

from etg_gym import roll_ppo as rp
from etg_gym.roll_credit_audit import audit_windows


def measure():
    cfg = rp.preset_config("adr147_base")
    model, _ = rp.build_initial_model(cfg)
    result = []
    try:
        for label, base, numbers in (
            ("adr144", (rp.ROOT / rp.PRESETS["adr145"].init_from).parent, range(17, 25)),
            ("adr145", (rp.ROOT / cfg.init_from).parent, range(1, 17)),
            ("adr146", rp.ROOT / "artifacts/adr146_cross_potential/train_20261225_163116/redonly",
             range(1, 14)),
        ):
            for number in numbers:
                name = f"train{number:02}"
                rows = rp.read_rows(base / name / "0" / (name + ".jsonl"))
                missed = [e for e in audit_windows(rows) if e["clean"] and not e["recorded"]]
                if not missed:
                    continue
                locks = [r["info"]["effective_move"] if r["info"]["roll_direction_locked"] else 0
                         for r in rows[1:]]
                original, _ = rp.build_buffer(model, rows, locks)
                for e in missed:
                    i, j, end = e["step"], e["next_start"], e["end"]
                    assert i < j <= end and not locks[i-1] and not locks[j-1]
                    changed = rows.copy()
                    changed[end] = dict(rows[end], reward=rows[end]["reward"] + cfg.effective_bonus)
                    alternative, _ = rp.build_buffer(model, changed, locks)
                    delta = (alternative.advantages - original.advantages).ravel()
                    diff = [float(delta[t-1]) for t in (i, j)]
                    expected = [cfg.effective_bonus * (model.gamma * model.gae_lambda)**(end-t)
                                for t in (i, j)]
                    np.testing.assert_allclose(diff, expected, atol=2e-5, rtol=0)
                    next_roll = rows[j]["raw"]["events"]["roll"]
                    result.append(dict(run=label, name=name, start=i, following=j, paid=end,
                                       start_gain=diff[0], following_gain=diff[1],
                                       following_threats=next_roll["threats"],
                                       following_vulnerable=next_roll["vulnerable"]))
        assert len(result) == 22
        return result
    finally:
        model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    results = measure()
    rp.save_new_json(args.output, results)
    for key in ("start_gain", "following_gain"):
        values = [r[key] for r in results]
        print(key, min(values), np.mean(values), max(values))
    print("Following vulnerable, no threats:",
          sum(r["following_vulnerable"] and not r["following_threats"] for r in results))
