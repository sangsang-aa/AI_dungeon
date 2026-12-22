"""Offline temperature calibration on cleaned human states, with one held-out check."""
import argparse
import json

import numpy as np
import torch

if __package__:
    from .adr103_temperature import temperature
    from .adr119_human_behavior import (REPORTS, ROOT, clear, excluded_pairs, heldout, human_events,
                                        load, measure, move, paths, prepare, read_rows, reconstruct_raw, sha, threat_gaps)
else:
    from adr103_temperature import temperature
    from adr119_human_behavior import (REPORTS, ROOT, clear, excluded_pairs, heldout, human_events,
                                       load, measure, move, paths, prepare, read_rows, reconstruct_raw, sha, threat_gaps)

GRID = tuple(i/100 for i in range(10, 151, 5))
PRIMARY = ("keep_moving", "stay", "start_risk", "feasible_risk")


def build(data, batches, reference):
    """Rebuild the clock using original times, including the excluded wait."""
    features, pairs, events, games, valid = [], [], [], [], []
    for batch in batches:
        session = data["sessions"][batch-1]
        records, (x, prev, target) = heldout(session, data["files"])
        offset = 0
        for number, rows in enumerate(records, 1):
            skip = excluded_pairs(session, number, list(map(move, rows)))
            kept = human_events(rows, skip)
            games.append((f"{session}/episode_{number:04d}.jsonl", move(rows[skip]), kept))
            for i, e in enumerate(kept, skip):
                row = rows[i]
                pairs.append((batch, number, row["seq"], move(row), e["action"]))
                j = offset+i
                assert (prev[j].item(), target[j].item()) == pairs[-1][-2:]
                clock = 1-(row["t"]-rows[0]["t"])/60
                assert 0 <= clock <= 1
                features.append(torch.cat((x[j], torch.full((9, 1), clock)), 1))
                ok = np.zeros(9, dtype=bool)
                if e["risk"]:
                    raw = reconstruct_raw(row)
                    gaps = np.minimum(*threat_gaps(raw, paths(raw)[1]))
                    ok[1:] = gaps[1:].min(-1).max(-1) > 0
                    assert ok.any() and ok[e["action"]] == (e["label"] == "escape")
                valid.append(ok)
            events.extend(kept)
            offset += len(rows)-1
        assert offset == len(x)
    assert measure(games) == reference
    x = torch.stack(features)
    if batches == (1, 2):
        path = ROOT / "artifacts/adr110_clean_bc/train.npz"
        assert sha(path) == data["train_sha256"] and len(pairs) == 8388
        with np.load(path, allow_pickle=False) as saved:
            np.testing.assert_array_equal(pairs, np.column_stack([saved[k] for k in ("source", "prev", "target")]))
            np.testing.assert_array_equal(x[:, :, :16].numpy(), saved["obs"])
    else:
        assert batches == (3,) and len(pairs) == 4367
    batch, _, _, prev, target = np.array(pairs).T
    return x, batch, target, metrics(prev, target, events, np.array(valid))


def metrics(prev, target, events, feasible):
    free = np.array([clear(e) for e in events])
    risk = np.array([e["risk"] for e in events])
    near = np.array([e["urgent"] and e["prior"] >= 6 for e in events])
    assert np.array_equal(feasible.any(1), risk) and not feasible[:, 0].any()
    moving = free & (prev != 0)
    waiting = risk & (prev == 0)
    directions = np.arange(9)
    stop = np.broadcast_to(directions == 0, feasible.shape)
    return dict(keep_moving=(moving, directions == prev[:, None]),
                stay=(free & (prev == 0), stop), start_risk=(waiting, ~stop),
                feasible_risk=(risk, feasible), feasible_starts=(waiting & (target != 0), feasible),
                urgent_start=(near, ~stop), moving_to_stop=(moving, stop))


def rates(prob, masks, subset=None):
    values = {}
    for key, (mask, choices) in masks.items():
        selected = mask if subset is None else mask & subset
        if not selected.any():
            values[key] = None
        else:
            values[key] = round(float((prob[selected]*choices[selected]).sum()/selected.sum()*100), 6)
    return values


def score(t, values, human, base):
    errors = [abs(values[k]-human[k]) for k in PRIMARY]
    delta = round(values["feasible_starts"]-base["feasible_starts"], 6)
    return dict(t=t, rates=values, worst_pp=round(max(errors), 6),
                mean_pp=round(float(np.mean(errors)), 6), close=max(errors) <= 5,
                feasible_starts_delta_pp=delta, regressed=delta < -2)


def select(rows):
    return min(rows, key=lambda r: (r["worst_pp"], r["mean_pp"], round(abs(r["t"]-1), 8), r["t"]))


def heldout_grid(chosen):
    return (1.,) if chosen == 1. else (1., chosen)


@torch.no_grad()
def evaluate(policy, dataset, grid):
    x, batch, target, masks = dataset
    original = policy.get_distribution(x).distribution.logits.clone()
    values = policy.predict_values(x).clone()
    best = original.argmax(1)
    human = np.eye(9)[target]
    probs = {}
    max_error = 0.
    for t in grid:
        with temperature(policy, t):
            dist = policy.get_distribution(x).distribution
            p = dist.probs.double()
            expected = (original.double()/t).softmax(1)
            error = (p-expected).abs().max().item()
            max_error = max(error, max_error)
            assert error < 2e-6 and torch.isfinite(p).all()
            assert torch.equal(dist.logits.argmax(1), best)
            assert torch.equal(values, policy.predict_values(x))
            torch.testing.assert_close(p.sum(1), torch.ones_like(p[:, 0]), rtol=0, atol=5e-7)
            probs[t] = p.numpy()
    assert torch.equal(policy.get_distribution(x).distribution.logits, original)
    ref = rates(human, masks)
    base = rates(probs[1.], masks)
    rows = [score(t, rates(probs[t], masks), ref, base) for t in grid]
    top = score(None, rates(np.eye(9)[best.numpy()], masks), ref, base)
    result = dict(n=len(x), denominators={k: int(m.sum()) for k, (m, _) in masks.items()},
                  human=ref, top=top, grid=rows, max_probability_error=round(max_error, 10))
    if set(batch) == {1, 2}:
        chosen = select(rows)
        result.update(candidate=chosen, close_count=sum(r["close"] for r in rows))
        result["by_batch"] = {}
        for b in (1, 2):
            result["by_batch"][str(b)] = dict(
                denominators={k: int((m & (batch == b)).sum()) for k, (m, _) in masks.items()},
                human=rates(human, masks, batch == b), base=rates(probs[1.], masks, batch == b),
                candidate=rates(probs[chosen["t"]], masks, batch == b))
    return result


def verify_reference(result, ref):
    original = result["grid"][0]
    assert original["t"] == 1
    checks = dict(keep_moving=("clear_moving", "repeat"), stay=("clear_still", "stop"),
                  moving_to_stop=("clear_moving", "stop"), feasible_risk=("risk", "clear"),
                  feasible_starts=("risk_starts", "clear"), start_risk=("risk_still", "stop"))
    for k, (group, field) in checks.items():
        item = ref[group]
        assert item["n"] == result["denominators"][k]
        for prefix, row in (("human", result["human"]), ("top", result["top"]["rates"]),
                            ("expected", original["rates"])):
            value = 100*item[prefix+"_"+field]/item["n"]
            assert abs(row[k]-(100-value if k == "start_risk" else value)) < .001


@torch.no_grad()
def failure_check(policy, t):
    """Post-selection diagnostic only. Use the observation before each failed action."""
    path = ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert sha(path) == load(REPORTS / "adr118-behavior.json")["det_sha256"]
    rows = read_rows(path)
    events = load(REPORTS / "adr115-stop.json")["events"]
    x = torch.tensor([rows[e["step"]-1]["obs"] for e in events], dtype=torch.float32)
    result = []
    for temp in heldout_grid(t):
        with temperature(policy, temp):
            probs = policy.get_distribution(x).distribution.probs.numpy()
        values = []
        for e, p in zip(events, probs, strict=True):
            i = e["step"]
            assert rows[i]["action"] == p.argmax() == 0
            if temp == 1.:
                assert abs(p[0]-e["ppo_stop"]) < 1e-6
            raw = rows[i-1]["raw"]
            gaps = np.minimum(*threat_gaps(raw, paths(raw)[1]))
            safe = gaps[1:].min(-1).max(-1) > 0
            values.append(dict(step=i, near=e["near"], stop=round(float(p[0]), 6),
                               feasible=round(float(p[1:][safe].sum()), 6)))
        result.append(dict(t=temp, decisions=values))
    return result


def audit():
    model, digest = prepare()
    weights = {k: v.clone() for k, v in model.policy.state_dict().items()}
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    ref = load(REPORTS / "adr119-human-behavior.json")
    assert digest == ref["checkpoint"] and data["train_sha256"] == ref["train_sha256"]
    training = evaluate(model.policy, build(data, (1, 2), ref["training"]), GRID)
    t = training["candidate"]["t"]
    print("Selected on training records", training["candidate"], flush=True)
    test = evaluate(model.policy, build(data, (3,), ref["heldout"]), heldout_grid(t))
    assert "candidate" not in test
    verify_reference(test, ref["same_states"])
    diagnostic = failure_check(model.policy, t)
    assert all(torch.equal(v, weights[k]) for k, v in model.policy.state_dict().items())
    return dict(checkpoint=digest, train_sha256=data["train_sha256"], training=training,
                heldout=test, failure_check=diagnostic)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit()
    out = REPORTS / "adr120-temperature.json"
    if args.write:
        out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(out) == result
    print("Held out", result["heldout"])
