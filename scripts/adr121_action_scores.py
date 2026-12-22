"""Read-only: compare the stop logit against feasible and other movement logits."""
import argparse
from collections import Counter
import json

import numpy as np
import torch

if __package__:
    from .adr108_scores import GROUPS, attribute
    from .adr113_watch import FrozenBC
    from .adr118_behavior import decisions
    from .adr120_temperature import ROOT, REPORTS, build, load, paths, prepare, read_rows, sha, threat_gaps
else:
    from adr108_scores import GROUPS, attribute
    from adr113_watch import FrozenBC
    from adr118_behavior import decisions
    from adr120_temperature import ROOT, REPORTS, build, load, paths, prepare, read_rows, sha, threat_gaps


# For a stationary previous command these two columns coincide. Switch them
# together so that no hybrid identifies a stop while denying the repeated input.
JOINT = {k: v for k, v in GROUPS.items() if k not in ("same", "stop_id")}
JOINT["repeat_stop"] = [5, 7]


def ranking(logits, safe):
    """Action 0 is separate. Empty groups have no best action or margin."""
    assert logits.shape == safe.shape == (9,) and not safe[0] and safe.dtype == torch.bool
    assert torch.isfinite(logits).all()
    probs = logits.double().softmax(0)
    move = int(logits[1:].argmax())+1
    top = int(logits.argmax())
    result = dict(top=top, move=move, move_ok=bool(safe[move]), stop_p=float(probs[0]))
    for name, mask in (("safe", safe), ("other", ~safe & (torch.arange(9) != 0))):
        best = int(logits.masked_fill(~mask, -torch.inf).argmax()) if mask.any() else None
        result[name] = dict(best=best, probability=float(probs[mask].sum()),
                            gap=float(logits[0]-logits[best]) if best is not None else None)
    assert abs(sum(result[k]["probability"] for k in ("safe", "other"))+result["stop_p"]-1) < 1e-8
    return result


def explain(policy, x, logits, raw, fixed):
    """One fixed feasible comparator for both models, even if their rankings differ."""
    i = torch.arange(len(x))
    assert (fixed > 0).all()
    move = x[i, fixed]
    assert torch.equal(move[:, 12:], x[:, 0, 12:])
    parts = attribute(policy.pi_features_extractor.score, move, x[:, 0], JOINT)
    gap = (logits[:, 0]-logits[i, fixed]).double()
    head = gap - (raw[:, 0]-raw[i, fixed]).double()
    risk = sum(parts[k] for k in ("best_cost", "hold_cost", "immediate", "mean_cost", "risky_share"))
    terms = dict(risk=risk, repeat_stop=parts["repeat_stop"], heading=parts["heading"],
                 position=parts["geometry"]+parts["proximity"], head=head)
    error = (sum(terms.values())-gap).abs()
    assert error.max() < 1e-5
    return [dict(direction=int(fixed[j]), gap=float(gap[j]), error=float(error[j]),
                 terms={k: float(v[j]) for k, v in terms.items()},
                 details={k: float(v[j]) for k, v in parts.items()}) for j in range(len(x))]


def compare(policies, x, safe):
    assert x.shape[1:] == (9, 17) and safe.shape == x.shape[:2]
    assert torch.all(x[:, :, 5] == x[:, :, 7]) and torch.all(x[:, :, 15] == 1)
    records = [dict(feasible=torch.where(mask)[0].tolist()) for mask in safe]
    valid = safe.any(1)
    for key in ("ppo", "bc"):
        policy = policies[key]
        obs = x if key == "ppo" else x[..., :16]
        ext = policy.pi_features_extractor
        assert not ext.fixed_penalty
        raw = ext(obs)
        logits = policy.action_net(raw)
        torch.testing.assert_close(logits.log_softmax(1), policy.get_distribution(obs).distribution.logits,
                                   rtol=0, atol=1e-5)
        for r, logit, mask, shared in zip(records, logits, safe, raw, strict=True):
            r[key] = dict(ranking(logit, mask), shared_top=int(shared.argmax()))
        if key == "ppo":
            fixed = logits[valid].masked_fill(~safe[valid], -torch.inf).argmax(1)
            assert safe[valid][torch.arange(len(fixed)), fixed].all()
        if valid.any():
            parts = explain(policy, obs[valid], logits[valid], raw[valid], fixed)
            for j, part in zip(torch.where(valid)[0].tolist(), parts, strict=True):
                records[j][key]["fixed"] = part
    return records


def aggregate(records):
    assert records and all(r["feasible"] for r in records)
    result = dict(n=len(records), top_changed=sum(r["bc"]["top"] != r["ppo"]["top"] for r in records))
    for model in ("bc", "ppo"):
        group = [r[model] for r in records]
        def category(a, r):
            return "stop" if not a else "feasible" if a in r["feasible"] else "other"
        outcomes = Counter(category(r[model]["top"], r) for r in records)
        result[model] = dict(top=dict(outcomes), best_move_feasible=sum(g["move_ok"] for g in group),
                             stopped_but_move_feasible=sum(g["top"] == 0 and g["move_ok"] for g in group),
                             stopped_but_safe_mass_higher=sum(g["top"] == 0 and g["safe"]["probability"] > g["stop_p"]
                                                             for g in group),
                             exact=sum(r[model]["top"] == r.get("target") for r in records),
                             shared_stop=sum(g["shared_top"] == 0 for g in group),
                             mean_stop_p=float(np.mean([g["stop_p"] for g in group])),
                             mean_safe_p=float(np.mean([g["safe"]["probability"] for g in group])),
                             mean_fixed_gap=float(np.mean([g["fixed"]["gap"] for g in group])))
    result["both_stop"] = sum(r["bc"]["top"] == r["ppo"]["top"] == 0 for r in records)
    stop = [r for r in records if r["ppo"]["top"] == 0]
    for name, subset in (("ppo_stop", stop), ("ppo_move", [r for r in records if r["ppo"]["top"]])):
        if subset:
            terms = [r["ppo"]["fixed"]["terms"] for r in subset]
            result[name] = dict(n=len(terms), risk_favors_move=sum(t["risk"] < 0 for t in terms),
                                shared_stop=sum(r["ppo"]["shared_top"] == 0 for r in subset),
                                means={k: float(np.mean([t[k] for t in terms])) for k in terms[0]})
    return result


def human(policies, data, batches, ref):
    x, _, target, masks = build(data, batches, ref)
    idx = np.flatnonzero(masks["start_risk"][0])
    safe = torch.from_numpy(masks["feasible_risk"][1][idx])
    records = compare(policies, x[idx], safe)
    for i, r in zip(idx, records, strict=True):
        r.update(pair=int(i), target=int(target[i]))
    starts = [r for r in records if r["target"]]
    holds = [r for r in records if not r["target"]]
    assert (len(records), len(starts)) == ((227, 112) if batches == (1, 2) else (55, 31))
    summary = dict(starts=aggregate(starts), holds=aggregate(holds))
    if batches == (3,):
        assert summary["starts"]["ppo"]["top"] == dict(stop=12, feasible=19)
        assert summary["starts"]["ppo"]["exact"] == 10
    return summary, records


def failure(policies):
    path = ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert sha(path) == load(REPORTS / "adr118-behavior.json")["det_sha256"]
    ref = load(REPORTS / "adr115-stop.json")
    rows = read_rows(path)
    events = list(decisions(rows))
    steps, inputs, masks = [], [], []
    for run, hit in zip(ref["hit_runs"], (143, 596), strict=True):
        for step in range(run["first"]+1, hit+1):
            e = events[step-1]
            assert e["action"] == 0 and e["prior"] == step-run["first"]
            if not e["risk"] and not e["hit"]:
                continue
            before = rows[step-1]
            raw = before["raw"]
            gaps = np.minimum(*threat_gaps(raw, paths(raw)[1]))
            mask = np.r_[False, gaps[1:].min(-1).max(-1) > 0]
            assert bool(mask.any()) == e["risk"]
            masks.append(mask)
            inputs.append(before["obs"])
            steps.append(dict(step=step, prior=e["prior"], hit=e["hit"], urgent=e["urgent"]))
    x = torch.tensor(inputs, dtype=torch.float32)
    records = compare(policies, x, torch.from_numpy(np.array(masks)))
    for i, (r, details) in enumerate(zip(records, steps, strict=True)):
        r.update(details, risk_inputs={str(j): x[i, j, :5].tolist() for j in range(9)})
    by_step = {r["step"]: r for r in records}
    assert [r["step"] for r in records if r["hit"]] == [143, 596]
    assert [r["step"] for r in records if r["urgent"] and r["prior"] >= 6] == [141, 142, 143, 594, 595]
    for event in ref["events"]:
        r = by_step[event["step"]]
        for key in policies:
            assert r[key]["top"] == event[key]
            assert abs(r[key]["stop_p"]-event[key+"_stop"]) < 1e-6
    assert not by_step[596]["feasible"]
    return records


@torch.no_grad()
def audit():
    model, digest = prepare()
    bc = FrozenBC()
    policies = dict(ppo=model.policy, bc=bc.bc.policy)
    initial = {k: v.clone() for k, v in model.policy.state_dict().items()}
    ref = load(REPORTS / "adr119-human-behavior.json")
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    assert digest == ref["checkpoint"] and data["train_sha256"] == ref["train_sha256"]
    result = dict(ppo=digest, bc=bc.digest, failure=failure(policies))
    all_rows = list(result["failure"])
    for name, batches in (("training", (1, 2)), ("heldout", (3,))):
        summary, records = human(policies, data, batches, ref[name])
        result[name] = summary
        all_rows.extend(records)
        result[name]["columns"] = ["pair", "target", "feasible", "bc", "ppo"]
        result[name]["model_columns"] = ["top", "best_feasible", "best_other", "stop_minus_feasible",
                                         "stop_minus_other", "stop_p", "feasible_p", "other_p"]
        result[name]["pairs"] = [[r["pair"], r["target"], r["feasible"], compact(r["bc"]), compact(r["ppo"])]
                                 for r in records]
    result["max_error"] = max(r[k]["fixed"]["error"] for r in all_rows if r["feasible"] for k in policies)
    bc.check()
    assert all(torch.equal(v, initial[k]) for k, v in model.policy.state_dict().items())
    return result


def compact(g):
    safe, other = g["safe"], g["other"]
    values = (safe["gap"], other["gap"], g["stop_p"], safe["probability"], other["probability"])
    return [g["top"], safe["best"], other["best"], *(None if v is None else round(v, 6) for v in values)]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit()
    path = REPORTS / "adr121-action-scores.json"
    if args.write:
        path.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(path) == result
    print("Reconstructed margins, max error", result["max_error"])
