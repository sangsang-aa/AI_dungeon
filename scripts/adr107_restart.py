"""Offline ranking and fixed-path probabilities at every long-stop near contact."""
import hashlib
import json

import numpy as np
import torch

if __package__:
    from .adr102_coverage import ROOT, FOLDER, describe, fixed_trace
    from .adr103_temperature import (DIGEST, SOURCE, PPO, distribution_check, read_rows,
                                     schedule, temperature, verify_episode, verify_wire)
else:
    from adr102_coverage import ROOT, FOLDER, describe, fixed_trace
    from adr103_temperature import (DIGEST, SOURCE, PPO, distribution_check, read_rows,
                                    schedule, temperature, verify_episode, verify_wire)

from etg_gym.mpc import paths, threat_gaps


def ranking(logp, action, safe):
    """Rank individual actions separately from the combined probability of moving."""
    p = np.exp(logp)
    best = int(logp[1:].argmax() + 1)
    return dict(probabilities=p.tolist(), move=float(p[1:].sum()),
                safe_move=float(p[safe].sum()), top=int(logp.argmax()), best_move=best,
                stop_margin=float(logp[0] - logp[best]),
                action_rank=1 + int((logp > logp[action]).sum()))


def stop_paths(log_stop, action, start, indices):
    """Use zero-based decision indices. A sampled exit ends the observed path."""
    last = indices[-1]
    assert start <= indices[0] and (action[start:last] == 0).all()
    end = last + int(action[last] == 0)

    def product(lo, hi):
        return float(np.exp(log_stop[lo:hi].sum()))

    windows = []
    for block in np.split(indices, np.flatnonzero(np.diff(indices) != 1) + 1):
        lo, hi = map(int, (block[0], block[-1]))
        windows.append(dict(first=lo+1, last=hi+1, hold_given_entry=product(lo, hi+1)))
    return dict(observed_stops=int(end-start), all_observed_stops=product(start, end),
                windows=windows, reach=[product(start, i) for i in indices],
                through=[product(start, i+1) for i in indices])


def contact(raw):
    _, curve = paths(raw)
    b, e = threat_gaps(raw, curve)
    safe = np.flatnonzero(np.minimum(b, e)[1:].min(-1).max(-1) > 0) + 1
    sources = [kind for kind, gap in (("bullet", b), ("enemy", e))
               if gap[0, 0, :3].min() <= 0]
    assert sources and len(safe) and not raw["player"]["invuln"]
    return sources, safe


def segments(rows, d, logs):
    action, age = d["action"], d["age"]
    eligible = np.flatnonzero((age >= 6) & d["near"])
    starts = eligible - age[eligible]
    top = logs["1.0"].argmax(1)
    result = []
    for start in np.unique(starts):
        indices = eligible[starts == start]
        last = int(indices[-1])
        # Both sampled exits occur at the final alert. The det tape ends on a hit.
        assert action[last] != 0 or last == len(action)-1
        mismatch = np.flatnonzero(top[start:last+1] != action[start:last+1])
        events = []
        for i in indices:
            raw = rows[i]["raw"]
            sources, safe = contact(raw)
            a = int(action[i])
            follow = action[i:i+6]
            after = rows[i+1]
            delta = [after["raw"]["player"][k] - raw["player"][k] for k in ("x", "y")]
            events.append(dict(step=int(i+1), obs_seq=raw["seq"], prior_stops=int(age[i]),
                               remaining_s=rows[i]["info"]["remaining_s"],
                               terminal=after["terminated"], displacement=delta,
                               stop_features=rows[i]["obs"][0][:5],
                               action=a, sources=sources, safe_moves=safe.tolist(),
                               following_actions=follow.tolist(), damage=float(d["loss"][i]),
                               damage_in_recorded_window=float(d["loss"][i:i+6].sum()),
                               scores={k: ranking(v[i], a, safe) for k, v in logs.items()}))
        result.append(dict(start=int(start+1), last=last+1, exit_observed=bool(action[last]),
                           first_mismatch=int(start+mismatch[0]+1) if len(mismatch) else None,
                           events=events, paths={k: stop_paths(v[:, 0], action, start, indices)
                                                 for k, v in logs.items()}))
    return result


@torch.no_grad()
def audit():
    torch.set_num_threads(1)
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
    model = PPO.load(SOURCE, device="cpu")
    p = model.policy
    p.set_training_mode(False)
    p.requires_grad_(False)
    assert model.num_timesteps == 3491 and not p.pi_features_extractor.fixed_penalty
    weights = {k: v.clone() for k, v in p.state_dict().items()}
    folder = ROOT / "artifacts/adr106_startup/live"
    reference = json.loads((ROOT / "docs/30-reports/adr106-live.json").read_text(encoding="utf8"))
    assert reference["model"] == DIGEST
    episodes = {}
    for name, seed, t in [("det", None, 1.), *schedule()]:
        det = name == "det"
        rows = read_rows((FOLDER if det else folder) / (name + ".jsonl"))
        if det:
            assert len(rows) == 383 and not verify_wire(FOLDER / "det.wire.jsonl", rows)["pending_events"]
            fixed_trace(rows, model)
        else:
            with temperature(p, t):
                stats, _ = verify_episode(folder, name, model, seed)
            assert stats["steps"] == reference["timings"][name]["valid_steps"]
        x, d = describe(rows)
        check = distribution_check(p, x, rows, t)
        logits = p.get_distribution(x).distribution.logits.double()
        logs = {}
        for temp in (1., .55):
            lp = (logits/temp).log_softmax(-1).numpy()
            with temperature(p, temp):
                greedy, _ = model.predict(x.numpy(), deterministic=True)
            np.testing.assert_array_equal(greedy, lp.argmax(1))
            np.testing.assert_array_equal(greedy, logits.argmax(1).numpy())
            logs[str(temp)] = lp
        episodes[name] = dict(steps=len(x), sampling_temperature=None if det else t,
                              checks=check, segments=segments(rows, d, logs))
    det_run, = episodes["det"]["segments"]
    assert len(det_run["events"]) == 6 and not det_run["exit_observed"]
    assert [e["step"] for e in det_run["events"] if e["damage"]] == [358, 382]
    sampled = [s for name, s in episodes.items() if name != "det"]
    assert sum(s["steps"] for s in sampled) == 6600
    covered = [s for s in sampled if s["segments"]]
    assert len(covered) == 2
    for s in covered:
        run, = s["segments"]
        assert s["sampling_temperature"] == .55 and run["exit_observed"] and len(run["events"]) == 1
    assert all(torch.equal(v, weights[k]) for k, v in p.state_dict().items())
    assert hashlib.sha256(SOURCE.read_bytes()).hexdigest() == DIGEST
    return dict(model=DIGEST, episodes=episodes)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    print(json.dumps(audit(), indent=2, allow_nan=False))
