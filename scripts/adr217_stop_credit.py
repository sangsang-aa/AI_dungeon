"""Read-only ADR-215 attribution. Never connect to the game or optimize a policy."""
from collections import Counter
from hashlib import sha256
from math import exp, isclose
from statistics import median
from pathlib import Path
import json

import torch

from scripts.adr190_train import gae
from scripts.adr215_distance_ppo import BOOST, debit, source_distance
from scripts.adr216_stop_context import ROOT, classify, nearest, walk_options

OUT = Path("artifacts/adr217_stop_credit")


def read(p):
    return json.loads(p.read_bytes())


def check(test, context):
    if not test:
        raise ValueError(context)


def normalize(values):
    x = torch.tensor(values, dtype=torch.float32)
    return ((x - x.mean()) / (x.std() + 1.e-8)).tolist()


def episode(arm, phase, number):
    path = ROOT / arm / phase / f"{number:02}"
    meta = read(path / "accepted.json")
    row = meta["row"]
    folder = path / str(meta["attempt"])

    def load(file, key):
        data = (folder / file).read_bytes()
        check(sha256(data).hexdigest() == row[key], (path, file))
        return data

    live = json.loads(load("live.json", "record"))
    frames = {f["seq"]: f for line in load("wire.jsonl", "wire").splitlines()
              if (p := json.loads(line))["kind"] == "recv"
              and (f := p["raw"])["seq"] >= row["first"]}
    check(not row["death"] and len(frames) == row["steps"] + 1
          and len(live["trace"]) == row["steps"], path)
    credit = read(path / "credit.json")
    check(credit["boost"] == (BOOST[arm] if phase == "train" else 0.), path)
    receipts = {e["seq"]: e["losses"] for e in live["incidents"] if e["losses"]}
    actions, hits = [], []
    for expected, (seq, a, reward, decision) in enumerate(live["trace"], row["first"]+1):
        before, after = frames[seq-1], frames[seq]
        check(expected == seq, (path, seq))
        if decision is not None:
            group = classify(before)
            mode = "stop" if not a else "roll" if a >= 9 else "walk"
            if mode == "walk" and group and group.startswith("near"):
                mode = "away" if a in walk_options(before) else "other_walk"
            actions.append(dict(arm=arm, episode=number, seq=seq-1, t=before["time"],
                                a=a, mode=mode, group=group, distance=nearest(before),
                                v=decision[0], prob=exp(decision[1]), reward=0., extra=0.))
        cur = actions[-1]
        check(decision is not None or cur["a"] >= 9, (path, seq, "lock"))
        cur["reward"] += reward
        cur["end"] = seq
        losses = receipts.pop(seq, [])
        check(isclose(before["player"]["hp"] - after["player"]["hp"],
                      sum(x["amount"] for x in losses), abs_tol=1e-7), (path, seq))
        if losses:
            extra, _ = debit(before, losses, BOOST[arm])
            cur["extra"] += extra
            hits.append(dict(receipt=seq, time=after["time"], index=len(actions)-1,
                             mode=cur["mode"], extra=extra, damage=sum(x["amount"] for x in losses),
                             sources=[source_distance(before, x.get("source")) for x in losses]))
    check(not receipts and len(actions) == row["decisions"]
          and sum(h["damage"] for h in hits) == row["damage"]
          and abs(sum(r["reward"] for r in actions) - 6 + row["damage"]) < 1e-5, path)
    check(phase != "train" or abs(sum(r["extra"] for r in actions)
          - credit["sums"].get("extra", 0.)) < 1e-7, path)
    weighted = [dict(r, reward=r["reward"]+r["extra"]) for r in actions]
    rolls = {r["start"]: r for r in credit["rolls"]}
    for i, (r, (base, _), (paid, _)) in enumerate(zip(actions, gae(actions), gae(weighted), strict=True)):
        r.update(raw=paid, base=base)
        effect = sum(h["extra"] * .97**(h["index"]-i) for h in hits if h["index"] >= i)
        check(abs(paid - base - effect) < 1.e-7, (path, i, "GAE"))
        if r["a"] >= 9:
            roll = rolls.pop(r["seq"])
            actual = paid if phase == "train" else base
            check(roll["end"] == r["end"] and roll["a"] == r["a"]
                  and abs(roll["advantage"]-actual) < 1.e-6, (path, i, "roll"))
    check(not rolls, path)
    return meta, actions, hits


def trace_hits(actions, hits):
    for h in hits:
        j = h["index"]
        k = j
        while k >= 0 and actions[k]["a"] == 0:
            k -= 1
        h["ending_stops"] = j-k
        h["prior"] = []
        for i in range(j, -1, -1):
            r = actions[i]
            if h["time"] - r["t"] > 1.000001:
                break
            if r["group"] and r["group"].startswith("near"):
                h["prior"].append(dict(r, lag=j-i, continuous=i>k,
                                       this_delta=h["extra"] * .97**(j-i)))
        h["prior"].reverse()


def stats(rows):
    def med(values):
        return round(median(values), 5) if values else None

    return dict(n=len(rows), episodes=len({(r["arm"], r["episode"]) for r in rows}),
                negative=sum(r["z"] < 0 for r in rows),
                original_negative=sum(r["z0"] < 0 for r in rows),
                flips=sum(r["z0"] >= 0 > r["z"] for r in rows),
                reverse=sum(r["z"] >= 0 > r["z0"] for r in rows),
                z=med([r["z"] for r in rows]), z0=med([r["z0"] for r in rows]),
                prob=med([r["prob"] for r in rows]),
                raw_delta=med([r["raw"]-r["base"] for r in rows]))


def summarize(rows, hits):
    near = [r for r in rows if r["group"] and r["group"].startswith("near")]
    paid = [h for h in hits if h["extra"] < 0]
    injury = {r["seq"]: r for h in hits for r in h["prior"] if r["a"] == 0}
    paid_stops = {r["seq"]: r for h in paid for r in h["prior"] if r["a"] == 0}
    rest = [r for r in near if r["a"] == 0 and r["seq"] not in injury]
    return dict(decisions=len(rows), hits=len(hits), paid=len(paid),
                paid_modes=dict(Counter(h["mode"] for h in paid)),
                paid_after_stop=sum(any(not r["a"] for r in h["prior"]) for h in paid),
                near_modes={m: stats([r for r in near if r["mode"] == m])
                            for m in ("stop", "away", "other_walk", "roll")},
                near_hurt=stats(list(injury.values())), near_paid=stats(list(paid_stops.values())),
                near_rest=stats(rest),
                quiet=stats([r for r in rows if r["group"] == "far_quiet" and r["a"] == 0]))


def run():
    torch.set_num_threads(1)
    reference = {r["seq"]: r for r in read(ROOT.parent/"normalized_rolls.json")}
    result = dict(train={}, eval={}, batches=0)
    pooled, events = [], []
    for arm in "ABC":
        rows, hits = [], []
        for b in range(16):
            saved = read(ROOT/arm/f"update{b+1:02}.json")["stats"]
            batch = [episode(arm, "train", i) for i in range(b*4, b*4+4)]
            flat = [r for _, actions, _ in batch for r in actions]
            check(len(flat) == saved["decisions"] and saved["boost"] == BOOST[arm]
                  and [m["row"] for m, _, _ in batch] == saved["episodes"]
                  and all(m["source"] == saved["source"] for m, _, _ in batch), (arm, b))
            z, z0 = [normalize([r[key] for r in flat]) for key in ("raw", "base")]
            for r, after, before in zip(flat, z, z0, strict=True):
                r.update(z=after, z0=before, batch=b+1)
                if r["seq"] in reference:
                    old = reference.pop(r["seq"])
                    check(r["a"] >= 9 and abs(old["normalized"]-after) < 1e-5
                          and abs(old["raw"]-r["raw"]) < 1e-6, (arm, r["seq"]))
            for _, actions, losses in batch:
                trace_hits(actions, losses)
                hits.extend(losses)
            rows.extend(flat)
            result["batches"] += 1
        summary = summarize(rows, hits)
        print(arm, summary, flush=True)
        result["train"][arm] = dict(summary=summary, hits=hits,
                                   near=[r for r in rows if r["group"] and r["group"].startswith("near")])
        if arm != "A":
            pooled.extend(rows)
            events.extend(hits)
        evaluation = []
        for i in range(12):
            _, actions, losses = episode(arm, "eval", i)
            trace_hits(actions, losses)
            evaluation.extend(losses)
        result["eval"][arm] = evaluation
    check(not reference and result["batches"] == 48, "incomplete replay")
    result["BC_arms"] = summarize(pooled, events)
    print("B+C", result["BC_arms"])
    OUT.mkdir(exist_ok=True)
    target = OUT/"report.json"
    if target.exists():
        check(read(target) == result, "changed evidence")
    else:
        target.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf8")


if __name__ == "__main__":
    run()
