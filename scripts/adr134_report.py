"""Check the complete ADR-134 schedule and summarize the fixed final policy."""
import argparse
from collections import Counter
import json
from pathlib import Path

if __package__:
    from . import adr134_long as run
else:
    import adr134_long as run


def stats(games):
    out = run.summarize(games)
    out.update(no_damage=sum(g["damage"] == 0 for g in games),
               flags=dict(Counter(f for g in games for f in g["flags"])),
               max_wall=max(g["wall"]["peak"] for g in games),
               max_dominant=max(g["dominant"] for g in games))
    for k in ("hits", "stop_hits", "long_steps", "stops", "changes"):
        out[k] = sum(g[k] for g in games)
    for k in ("moves", "blocked", "idle", "blocked_hits"):
        out[k] = sum(g["wall"][k] for g in games)
    for k in ("risk", "late"):
        out[k] = {field: sum(g["groups"][k][field] for g in games)
                  for field in ("steps", "runs", "held", "moved")}
    return out


def report(root):
    plan = list(run.plan())
    games = run.committed(root)
    assert len(games) == len(plan) == 628
    summary = run.progress(games)
    assert summary == run.p.load(root / "progress.json")
    setup = run.p.load(root / "setup.json")
    assert setup.pop("schedule") == list(map(list, plan))
    train, frozen, retries = [], {}, {}
    for k, g in games.items():
        if g["rejected"]:
            retries[k] = len(g["rejected"])
        if g["training"]:
            train.append(g)
            n = len(train)
            if n % 16 == 0:
                batch = run.p.load(root / f"batch{n:03d}.json")
                assert batch == dict(batch=run.summarize(train[-16:]), checkpoint=k+".zip",
                                     sha256=g["sha256"], heldout=g.get("heldout"))
        else:
            assert g["frozen"] == train[-1]["sha256"] and "update" not in g
            group = k.split("_")[0].rstrip("0123456789") + "_" + k.split("_")[1]
            frozen.setdefault(group, []).append(g)
    assert len(train) == 512 and {k: len(v) for k, v in frozen.items()} == {
        "stage_det": 8, "stage_sampled": 8, "final_det": 50, "final_sampled": 50}
    return dict(setup=setup, passed=summary["passed"], sha256=train[-1]["sha256"],
                adam_steps=summary["adam_steps"], retries=retries,
                max_kl=max(g["update"]["kl"] for g in train),
                max_base_kl=max(g["update"]["base_kl"] for g in train),
                training=stats(train), evaluations={k: stats(v) for k, v in frozen.items()},
                blocks={str(i): dict(stats(train[i-64:i]), heldout=train[i-1]["heldout"])
                        for i in range(64, 513, 64)})


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    result = report(args.root)
    if args.out:
        run.write(args.out, result)
    else:
        print(json.dumps(result, indent=2, allow_nan=False))
