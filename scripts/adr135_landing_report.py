"""Compare fixed arena roll geometry and the 65/68-column initial policies."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from . import adr135_ppo as joint
    from .adr135_directed_report import audit
    from .adr135_coverage_report import separation
    from .adr135_timing import read, xy, forecast
else:
    import adr135_ppo as joint
    from adr135_directed_report import audit
    from adr135_coverage_report import separation
    from adr135_timing import read, xy, forecast

from etg_gym.roll_prediction import PROFILE, SCALE, geometry, roll_features

p = joint.p


def trajectory(raw, direction, profile):
    curves, near, _, _ = forecast(raw, profile)
    landing = curves[direction, -1]
    room = raw["room"]
    enemies = np.array([[e[k]-room["base_"+k]+e["v"+k]*profile["time"] for k in "xy"]
                        for e in room["enemies"]])
    distances = [np.linalg.norm(landing-xy(raw)), np.linalg.norm(enemies-landing, axis=1).min(),
                 near[direction]]
    actual = geometry(raw)[direction-1]
    np.testing.assert_allclose(actual, distances, atol=.002, rtol=0)
    return landing, actual


def check_cases(source, profile):
    result = []
    for name, step in (("pair11_p01", 214), ("pair13_p01", 585)):
        g = p.load(source/(name+".json"))
        rows = p.read_rows(source/name/str(len(g["rejected"]))/(name+".jsonl"))
        assert rows[step]["info"]["roll_started"] and rows[step]["action"][0]
        landed = next(i for i in range(step+1, len(rows)) if not rows[i]["raw"]["player"]["rolling"])
        assert rows[landed]["raw"]["events"]["roll"]["contact"]
        _, est = trajectory(rows[step-1]["raw"], rows[step]["action"][0], profile)
        result.append(dict(game=name, step=step, estimate=est.round(4).tolist(),
                           actual_min=min(separation(r["raw"]) for r in rows[step-1:landed+1]),
                           actual_end=separation(rows[landed]["raw"])))
    return result


def analyze(root, profile, model, reference, landing):
    steps = 0
    errors, events, examples = [], [], []
    for name, rows in read(root):
        obs = np.array([r["obs"] for r in rows[:-1]], np.float32)
        steps += len(obs)
        geo = np.stack([roll_features(r["raw"]) for r in rows[:-1]])
        if landing:
            np.testing.assert_array_equal(geo, obs[..., 65:])
        else:
            assert obs.shape[1:] == (9, 65)
        x = torch.from_numpy(np.concatenate((obs[..., :65], geo), axis=2))
        for mix in (True, False):
            a, _ = joint.probabilities(reference.policy, x[..., :65], mix)
            b, conditional = joint.probabilities(model.policy, x, mix)
            errors.append(float((a-b).abs().max()))
            assert errors[-1] < 2e-6
            assert (conditional[:, 1:, 1] - .01).abs().max() < 1e-7
        for r in audit(rows):
            i, direction = r["step"], r["move"]
            before = rows[i-1]["raw"]
            point, geom = trajectory(before, direction, profile)
            np.testing.assert_allclose(geo[i-1, direction]*SCALE, geom, atol=1e-5)
            start = dict(game=name, step=i, direction=direction, prediction=geom.round(4).tolist())
            if not r["landed"]:
                examples.append(dict(start, outcome="incomplete"))
                continue
            end = i+r["steps"]-1
            last = rows[end]["raw"]
            actual_min = min(separation(row["raw"]) for row in rows[i-1:end+1])
            error = float(np.linalg.norm(xy(last)-point))
            events.append(dict(error=error, actual=actual_min, estimated=float(geom[2]),
                               landing=float(geom[1]), end=separation(last)))
            if (r["hit"] or r["contact"] or last["events"]["roll"]["matched"]
                    or r["distance"] < 2.7 or (actual_min < 2) != (geom[2] < 2)):
                examples.append(dict(start, outcome=last["events"]["roll"], hit=r["hit"],
                                     actual=[r["distance"], separation(last), actual_min]))
    return dict(steps=steps, completed=len(events), max_move_error=max(errors),
                near=sum(e["actual"] < 2 for e in events),
                detected=sum(e["actual"] < 2 and e["estimated"] < 2 for e in events),
                false_alarm=sum(e["actual"] >= 2 and e["estimated"] < 2 for e in events),
                endpoint_error=np.percentile([e["error"] for e in events], [50, 90, 100]).tolist(),
                enemy_distance_mae=float(np.mean([abs(e["landing"]-e["end"]) for e in events])),
                examples=examples)


def report(root, reference, source):
    profile = p.load(reference/"timing.json")["profile"]
    model, bc, setup = joint.initialize(directed=True, landing=True)
    old, _, previous = joint.initialize(directed=True)
    try:
        config, prior = [p.load(r/"setup.json") for r in (root, reference)]
        assert config["schedule"] == prior["schedule"] and len(config["schedule"]) == 16
        assert config["setups"]["p01"] == setup and prior["setups"]["p01"] == previous
        assert setup["landing_profile"] == PROFILE
        runs = [analyze(r, profile, model, old, r == root) for r in (reference, root)]
        bc.check()
        assert not model.policy.optimizer.state and not old.policy.optimizer.state
        return dict(previous=runs[0], new=runs[1], historical_contacts=check_cases(source, profile))
    finally:
        old.env.close()
        model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "reference", "source"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    data = report(args.root, args.reference, args.source)
    if args.out:
        joint.prior.write(args.out, data)
    for label in ("previous", "new"):
        data[label].pop("examples")
    print(json.dumps(data, indent=2, allow_nan=False))
