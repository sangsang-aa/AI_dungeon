"""Compare deterministic decoders on frozen observations, without a live environment."""
import argparse
import json

import numpy as np
import torch

if __package__:
    from .adr120_temperature import PRIMARY, REPORTS, ROOT, build, load, prepare, rates, read_rows, sha
else:
    from adr120_temperature import PRIMARY, REPORTS, ROOT, build, load, prepare, rates, read_rows, sha


def decode(logits):
    """Choose by total movement mass. No labels or feasibility input."""
    assert logits.ndim == 2 and logits.shape[1] == 9 and torch.isfinite(logits).all()
    x = logits.double()
    p = x.softmax(1)
    mass = p[:, 1:].sum(1, keepdim=True)
    conditional = x[:, 1:].softmax(1)
    joint = torch.cat([p[:, :1], mass * conditional], 1)
    error = float((joint-p).abs().max())
    assert error < 1e-6
    action = torch.where(mass[:, 0] > p[:, 0], x[:, 1:].argmax(1)+1, 0)
    return action.numpy(), error


def review(action, target, masks):
    waiting = masks["start_risk"][0]
    starts = waiting & (target != 0)
    holds = waiting & (target == 0)
    values = rates(np.eye(9)[action], masks)
    return dict(rates=values, exact=int((action == target).sum()),
                missed=int((action[starts] == 0).sum()),
                same_start_direction=int((action[starts] == target[starts]).sum()),
                moved_while_human_waited=int((action[holds] != 0).sum()))


def compare(policy, dataset, reference):
    x, _, target, masks = dataset
    logits = policy.get_distribution(x).distribution.logits
    flat = logits.argmax(1).numpy()
    grouped, error = decode(logits)
    changed = flat != grouped
    assert (flat[changed] == 0).all()
    human = rates(np.eye(9)[target], masks)
    baseline = review(flat, target, masks)
    candidate = review(grouped, target, masks)
    assert baseline["rates"] == reference["top"]["rates"] and human == reference["human"]
    counts = {k: int(m.sum()) for k, (m, _) in masks.items()}
    assert counts == reference["denominators"]
    return dict(n=len(target), denominators=counts, human=human, flat=baseline, grouped=candidate,
                changed=int(changed.sum()), gained=int((changed & (grouped == target)).sum()),
                lost=int((changed & (target == 0)).sum()), max_error=error,
                close=all(abs(candidate["rates"][k]-human[k]) <= 5 for k in PRIMARY))


def failures(policy, records):
    path = ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert sha(path) == load(REPORTS / "adr118-behavior.json")["det_sha256"]
    rows = read_rows(path)
    x = torch.tensor([rows[r["step"]-1]["obs"] for r in records], dtype=torch.float32)
    logits = policy.get_distribution(x).distribution.logits
    actions, error = decode(logits)
    assert (logits.argmax(1) == 0).all()
    result = []
    for r, stop, action in zip(records, logits.double().softmax(1)[:, 0], actions, strict=True):
        assert abs(float(stop)-r["ppo"]["stop_p"]) < 1e-6
        assert not action or action == r["ppo"]["move"]
        result.append(dict(step=r["step"], stop=round(float(stop), 6), grouped=int(action),
                           feasible=r["feasible"], chose_feasible=bool(action in r["feasible"])))
    return dict(max_error=error, decisions=result)


@torch.no_grad()
def audit():
    model, digest = prepare()
    weights = {k: v.clone() for k, v in model.policy.state_dict().items()}
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    ref = load(REPORTS / "adr119-human-behavior.json")
    base = load(REPORTS / "adr120-temperature.json")
    scores = load(REPORTS / "adr121-action-scores.json")
    assert digest == ref["checkpoint"] == base["checkpoint"] == scores["ppo"]
    assert data["train_sha256"] == ref["train_sha256"] == base["train_sha256"]
    result = dict(checkpoint=digest, train_sha256=data["train_sha256"])
    for name, batches in (("training", (1, 2)), ("heldout", (3,))):
        dataset = build(data, batches, ref[name])
        result[name] = compare(model.policy, dataset, base[name])
        print(name, result[name])
    result["failures"] = failures(model.policy, scores["failure"])
    assert all(torch.equal(v, weights[k]) for k, v in model.policy.state_dict().items())
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit()
    out = REPORTS / "adr122-grouped-actions.json"
    if args.write:
        out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(out) == result
