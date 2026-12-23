"""Compare the fixed final checkpoint with initialization on identical inputs."""
import argparse
import json
from pathlib import Path

import torch

if __package__:
    from .adr131_behavior import feasible, p, expand
else:
    from adr131_behavior import feasible, p, expand


@torch.no_grad()
def audit(root):
    torch.set_num_threads(1)
    result = p.load(root / "summary.json")
    path = root / "train08.zip"
    assert p.sha(path) == result["frozen"] == result["games"]["train08"]["sha256"]
    model = p.PPO.load(path, device="cpu")
    bc = p.FrozenBC()
    assert bc.digest == result["setup"]["bc"]
    data = p.load(p.REPORTS / "adr110-clean-bc.json")["data"]
    demos, (obs, prev, target) = p.heldout(data["sessions"][2], data["files"])
    lengths = [len(g)-1 for g in demos]
    clock = torch.tensor([1-(r["t"]-g[0]["t"])/60 for g in demos for r in g[:-1]])
    x = expand(torch.cat([obs, clock[:, None, None].expand(-1, 9, 1)], -1), lengths)
    def probs(x):
        original = bc.bc.policy.get_distribution(x[..., :16]).distribution.probs
        trained = model.policy.get_distribution(x).distribution.probs
        masked = x.clone()
        masked[..., 16:-1] = 0
        return original, trained, model.policy.get_distribution(masked).distribution.probs

    mask = (prev != 0) & (target == prev)
    a, b, m = [prob.argmax(1) == 0 for prob in probs(x)]
    out = {k: result[k] for k in ("training", "human", "frozen", "human_pass", "short_pass",
                                  "passed", "formal_started", "error")}
    out["maintain"] = []
    for group, initial, final, masked in zip(*(v.split(lengths) for v in (mask, a, b, m)), strict=True):
        out["maintain"].append(dict(n=int(group.sum()), before=int((group & initial).sum()),
            after=int((group & final).sum()), masked=int((group & masked).sum()),
            added=int((group & ~initial & final).sum()), removed=int((group & initial & ~final).sum())))
    for k, key in (("initial", "before"), ("final", "after")):
        assert sum(g[key] for g in out["maintain"]) == result["human"][k]["maintain"]["stop"]
    out["games"] = {}
    for name, g in result["games"].items():
        record = {k: g[k] for k in ("steps", "seconds", "damage", "stops", "long_steps", "long_hits",
                                     "max_dt_ms", "events", "wall", "behavior_flags")}
        if "update" in g:
            u = g["update"]
            record.update({k: u[k] for k in ("kl", "base_kl", "optimizer_steps", "epochs", "lr")})
        out["games"][name] = record

    def compare(rows, indices):
        x = torch.tensor([rows[i-1]["obs"] for i in indices])
        init, final, masked = probs(x)
        records = []
        for j, i in enumerate(indices):
            raw = rows[i-1]["raw"]
            safe = feasible(raw)
            records.append(dict(step=i, actual=rows[i]["action"], damage=rows[i]["info"]["damage_taken"],
                                contact=p.stop_contact(raw), safe=safe,
                                top=[int(q[j].argmax()) for q in (init, final, masked)],
                                stop=[float(q[j, 0]) for q in (init, final, masked)]))
        return records

    out["train08"] = compare(p.read_rows(root / "train08/0/train08.jsonl"), range(119, 125))
    out["adr131"] = compare(p.read_rows(root.parent / "adr131_extra01/formal_det07.jsonl"),
                            [86, 87, 88, 178, 179, 180])
    out["adr132"] = {}
    for name, pair in p.load(p.REPORTS / "adr132-coverage.json")["pairs"].items():
        indices = [e["step"] for e in pair["mix"]["events"]]
        if indices:
            out["adr132"][name] = compare(p.read_rows(
                root.parent / f"adr132_live/{name}_mix/0/{name}_mix.jsonl"), indices)
    bc.check()
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("path", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    results = audit(args.root)
    if args.write:
        with args.path.open("x", encoding="utf8") as f:
            json.dump(results, f, indent=2, allow_nan=False)
            f.write("\n")
    else:
        assert results == p.load(args.path)
    print(results["maintain"])
    for group in (results["train08"], results["adr131"], results["adr132"]["pair13"]):
        for row in group:
            print(row["step"], row["top"], row["stop"], row["safe"], row["contact"])
