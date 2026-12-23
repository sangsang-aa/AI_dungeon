"""Group verified ADR-132 decisions by elapsed time before the action."""
import argparse
from pathlib import Path
import json
import torch

if __package__:
    from .adr131_behavior import feasible, p
else:
    from adr131_behavior import feasible, p


def prior_ms(rows, event):
    start, step = event["start"], event["step"]
    assert 1 <= start <= step-6 < step < len(rows)
    assert start == 1 or rows[start-1]["action"]
    assert all(r["action"] == 0 for r in rows[start:step])
    assert rows[step]["action"] == event["action"]
    return round(1000*(rows[step-1]["raw"]["time"] - rows[start-1]["raw"]["time"]))


@torch.no_grad()
def decision(bc, mode, rows, event):
    step = event["step"]
    before = rows[step-1]
    raw = before["raw"]
    safe = feasible(raw)
    x = torch.tensor([before["obs"]], dtype=torch.float32)
    prob = bc.bc.policy.get_distribution(x[..., :16]).distribution.logits[0].double().softmax(-1)
    q = prob if mode == "base" else .25*prob + .75*prob.pow(6)/prob.pow(6).sum()
    action = event["action"]
    assert abs(float(q[action].log())-rows[step]["logp"]) < 1e-5
    return dict(event, prior_ms=prior_ms(rows, event), contact=p.stop_contact(raw), top=int(prob.argmax()),
                feasible=action in safe, base_stop=float(prob[0]), sampled_stop=float(q[0]),
                sampled_feasible=float(q[safe].sum()))


def report(root):
    data = json.loads((root / "summary.json").read_text(encoding="utf8"))
    torch.set_num_threads(1)
    bc = p.FrozenBC()
    assert bc.digest == data["setup"]["bc"]
    games = data["games"]
    out = {k: data[k] for k in ("human", "paired", "complete", "eligible")}
    out["rejected"] = [dict(name=r["name"], attempt=r["attempt"]) for r in data["rejected"]]
    out["stopped_at"] = data.get("stopped_at")
    out["error"] = data.get("error")
    out["pairs"] = {}
    for name, g in games.items():
        pair, mode = name.split("_")
        if any(pair+"_"+m not in games for m in ("base", "mix")):
            out["unpaired"] = dict(name=name, seconds=g["seconds"], damage=g["damage"], wall=g["wall"])
            continue
        paths = [p for p in (root / name).glob("*/"+name+".jsonl")
                 if not (p.parent / "failure.json").exists()]
        assert len(paths) == 1
        with paths[0].open(encoding="utf8") as f:
            rows = [json.loads(line) for line in f]
        assert len(rows) == g["steps"]+1 and rows[-1]["terminated"]
        events = [decision(bc, mode, rows, e) for e in g["events"]]
        out["pairs"].setdefault(pair, {})[mode] = dict(
            seed=g["seed"], seconds=g["seconds"], steps=g["steps"], damage=g["damage"],
            long_steps=g["long_steps"], long_hits=g["long_hits"], median_ms=g["median_ms"],
            runs=g["groups"]["near"]["runs"], events=events)
    for mode, group in out["paired"].items():
        items = [(pair, e) for pair, modes in out["pairs"].items() for e in modes[mode]["events"]
                 if e["prior_ms"] >= 750]
        group["prior_750ms"] = dict(steps=len(items), games=len({k for k, _ in items}),
                                    runs=len({(k, e["start"]) for k, e in items}),
                                    held=sum(e["action"] == 0 for _, e in items),
                                    hits=sum(e["hit"] for _, e in items))
    diff = [pair["mix"]["runs"]-pair["base"]["runs"] for pair in out["pairs"].values()]
    out["pairs_more_equal_fewer_runs"] = [sum(d > 0 for d in diff), diff.count(0), sum(d < 0 for d in diff)]
    bc.check()
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    dest = parser.add_mutually_exclusive_group(required=True)
    dest.add_argument("--write", type=Path)
    dest.add_argument("--verify", type=Path)
    args = parser.parse_args()
    result = report(args.root)
    if args.write:
        with args.write.open("x", encoding="utf8") as f:
            json.dump(result, f, indent=2, allow_nan=False)
            f.write("\n")
    else:
        assert result == json.loads(args.verify.read_text(encoding="utf8"))
    print(result["paired"], result["pairs_more_equal_fewer_runs"], "eligible", result["eligible"])
