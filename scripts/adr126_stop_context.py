"""Classify proposed stops and observed stops separately, using pre-action data."""
import argparse
from collections import Counter
from itertools import groupby
import json

import torch

if __package__:
    from .adr118_behavior import classify, decisions, paths, threat_gaps
    from .adr119_human_behavior import REPORTS, ROOT, heldout, load, prepare, read_rows, reconstruct_raw, sha
    from .adr124_keyframe_bc import PPO
else:
    from adr118_behavior import classify, decisions, paths, threat_gaps
    from adr119_human_behavior import REPORTS, ROOT, heldout, load, prepare, read_rows, reconstruct_raw, sha
    from adr124_keyframe_bc import PPO


def hit_runs():
    tape = ROOT / "artifacts/adr115_ppo/formal/det01.jsonl"
    assert sha(tape) == load(REPORTS / "adr118-behavior.json")["det_sha256"]
    events = list(decisions(read_rows(tape)))
    runs = []
    for i, hit in enumerate(events):
        if not hit["hit"]:
            continue
        start = i-hit["prior"]
        assert start > 0 and events[start-1]["action"] and not hit["action"]
        segment = events[start:i+1]
        assert all(not e["action"] for e in segment)
        spans = []
        for label, group in groupby(segment, key=lambda e: e["label"]):
            steps = [e["step"] for e in group]
            spans.append(dict(label=label, first=steps[0], last=steps[-1]))
        runs.append(dict(first=segment[0]["step"], hit=hit["step"], spans=spans,
                         first_risk=next(e["step"] for e in segment if e["risk"])))
    assert [(r["first"], r["hit"]) for r in runs] == [(117, 143), (588, 596)]
    return runs


@torch.no_grad()
def audit():
    model, digest = prepare()
    assert digest == load(REPORTS / "adr115-stop.json")["checkpoint"]
    ref = load(REPORTS / "adr125-balanced-bc.json")
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    games, (x, prev, target) = heldout(data["sessions"][2], data["files"])
    rows = [r for game in games for r in game[:-1]]
    keep = (prev != 0) & (prev == target)
    human = (prev != 0) & (target == 0)
    assert len(rows) == len(x) == 4367 and keep.sum() == 2635 and human.sum() == 234
    masks = {"human_stop": human}
    for name, filename in (("control", "adr111_paired_bc/zero_bc.zip"),
                           ("pooled", "adr124_keyframe_bc/keyframe_bc.zip"),
                           ("trial", "adr125_balanced_bc/balanced_bc.zip")):
        path = ROOT / "artifacts" / filename
        assert sha(path) == ref["sha256"][name]
        policy = PPO.load(path, device="cpu").policy
        action = policy.get_distribution(x).distribution.logits.argmax(1)
        masks[name] = keep & (action == 0)
        assert masks[name].sum() == ref["metrics"][name]["groups"]["hold_move"]["predicted_stop"]
    times = [1-(r["t"]-game[0]["t"])/60 for game in games for r in game[:-1]]
    clock = torch.tensor(times, dtype=torch.float32)[:, None, None].expand(-1, 9, 1)
    pred = model.policy.get_distribution(torch.cat((x, clock), -1)).distribution.logits.argmax(1)
    assert int((pred == target).sum()) == 2975
    masks["ppo"] = keep & (pred == 0)
    masks["added"] = masks["trial"] & ~masks["control"]
    assert int(masks["added"].sum()) == ref["paired"]["control"]["moving"]["lost"]
    counts = {name: Counter() for name in masks}
    for i in torch.where(torch.stack(list(masks.values())).any(0))[0].tolist():
        raw = reconstruct_raw(rows[i])
        bullet, enemy = threat_gaps(raw, paths(raw)[1])
        label = classify(bullet, enemy, raw["player"]["invuln"], int(prev[i]), 0)[0]
        for name, mask in masks.items():
            if mask[i]:
                counts[name][label] += 1
    assert all(sum(c.values()) == int(masks[k].sum()) for k, c in counts.items())
    return dict(heldout=counts, deterministic_hits=hit_runs())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = audit()
    out = REPORTS / "adr126-stop-context.json"
    if args.write:
        out.write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    assert load(out) == result
    print(result)
