"""ADR-158. Compare potential payments on fixed, native historical actions only."""
import argparse
from math import fsum
from pathlib import Path

import numpy as np

from scripts.adr157_timing import ART, ROOTS, episode, inputs, rp

REF = ART/"adr157_timing/check_20261226_1150/final.json"
DIGEST = "83da4c3617dba70241eac4f7d7cc369528288823860055072e7ed3bfb721b121"
ARMS = ("A", "B", "C")
LAMBDA = .95


def allocate(rolls, cfg, *, confirmed):
    """Only native records. For C the budget is spent in settlement order."""
    paid = {}
    for w in rolls:
        rid = w["roll_id"]
        assert rid > 0 and rid not in paid
        paid[rid] = 0.
    if not cfg["bonus"]:
        return paid
    candidates = rolls
    if confirmed:
        candidates = sorted((w for w in rolls if w["effective"]), key=lambda w: w["end"])
    left = cfg["cross_potential_max_paid"]
    for w in candidates:
        amount = cfg["cross_potential_bonus"] * w["post"]["factor"]
        if left and w["eligible"] and amount > 1e-6:
            paid[w["roll_id"]] = amount
            left -= 1
    return paid


def contribution(amount, step, target):
    """One payment's direct change in unnormalized GAE at one action."""
    if not amount or target is None or target > step:
        return 0.
    return amount * LAMBDA**(step-target)


def ledger(rolls, cfg, backfill):
    immediate = allocate(rolls, cfg, confirmed=False)
    confirmed = allocate(rolls, cfg, confirmed=True)
    events = []
    for w in rolls:
        rid, i, end, again = (w[k] for k in ("roll_id", "step", "end", "again"))
        assert immediate[rid] == w["score"]["post"]
        assert w["effective"] == (w["clean"] and w["matched"])
        if w["effective"]:
            assert end is not None and end > i and w["crossed"] and not (w["contact"] or w["hit"])
        a, c, real = immediate[rid], confirmed[rid], w["effective_paid"]
        real_at = (i if backfill else end) if real else None
        event = {key: w[key] for key in ("name", "step", "roll_id", "direction", "land", "end",
                 "again", "crossed", "matched", "effective", "eligible", "hit", "contact", "clean")}
        event.update(idle=w["score"]["idle"], effective_paid=real, effective_at=real_at,
                     effective_own=contribution(real, real_at, i),
                     effective_next=contribution(real, real_at, again),
                     c_due_own=contribution(c, end, i), c_due_next=contribution(c, end, again),
                     c_launch_own=c, c_launch_next=contribution(c, i, again))
        for arm, amount, receipt, at in (("A", a, i, i), ("B", 0., None, None),
                                         ("C", c, end, i if backfill else end)):
            event[arm] = dict(amount=amount, receipt=receipt if amount else None,
                              at=at if amount else None, own=contribution(amount, at, i),
                              next=contribution(amount, at, again))
        events.append(event)
    return events


def gae(rows, rewards):
    assert len(rows) == len(rewards) and rewards[0] == 0
    result = np.zeros(len(rows))
    ret = value = 0.
    for i in range(len(rows)-1, 0, -1):
        ret = rewards[i] + (1-LAMBDA)*value + LAMBDA*ret
        value = rows[i]["value"]
        result[i] = ret-value
    assert np.isfinite(result).all()
    return result


def compare(rows, buffer, events):
    """Keep survival, fees and the original effective-credit timeline fixed."""
    raw = np.array([r["reward"] for r in rows], dtype=float)
    old = np.array(buffer, dtype=float)
    cp = np.array([0.] + [r["info"]["cross_potential_bonus"] for r in rows[1:]])
    base = gae(rows, old-cp)
    totals = {}
    for arm in ARMS:
        receipts, amounts = raw-cp, old-cp
        expected = np.zeros(len(rows))
        for w in events:
            p = w[arm]
            if p["amount"]:
                j = p["at"]
                receipts[p["receipt"]] += p["amount"]
                amounts[j] += p["amount"]
                expected[1:j+1] += p["amount"] * LAMBDA**np.arange(j-1, -1, -1)
        if arm == "A":
            np.testing.assert_allclose(receipts, raw, rtol=0, atol=1e-12)
            np.testing.assert_allclose(amounts, old, rtol=0, atol=1e-12)
        adv = gae(rows, amounts)
        error = float(np.max(np.abs(adv-base-expected)))
        assert error < 1e-9 and abs(fsum(receipts)-fsum(amounts)) < 1e-9
        totals[arm] = dict(receipt=fsum(receipts), buffer=fsum(amounts), error=error)
        for w in events:
            i = w["step"]
            other = []
            for origin in events:
                p = origin[arm]
                if not p["amount"] or origin is w:
                    continue
                gain = contribution(p["amount"], p["at"], i)
                if gain:
                    other.append(dict(launch=origin["step"], at=p["at"], gain=gain))
            total = fsum(x["gain"] for x in other)
            assert abs(expected[i]-w[arm]["own"]-total) < 1e-9
            w[arm].update(adv=float(adv[i]), delta=float(adv[i]-base[i]),
                          other=total, origins=other)
    return totals


def summarize(events):
    def stats(group, arm):
        paid = [w for w in group if w[arm]["amount"]]
        return dict(n=len(group), paid=len(paid), cp=fsum(w[arm]["amount"] for w in paid),
                    effective_bonus=fsum(w["effective_paid"] for w in group),
                    combined=fsum(w["effective_paid"]+w[arm]["amount"] for w in group),
                    full=sum(w["effective_paid"]+w[arm]["amount"] == 1. for w in group),
                    own=fsum(w[arm]["own"] for w in group), next=fsum(w[arm]["next"] for w in group),
                    other=fsum(w[arm]["other"] for w in group),
                    other_over_01=sum(w[arm]["other"] > .01 for w in group),
                    positive=sum(w[arm]["adv"] > 0 for w in group),
                    flip_vs_B=sum(w[arm]["adv"] > 0 >= w["B"]["adv"] for w in group))
    groups = dict(all=events, missed=[w for w in events if not w["crossed"]],
                  unmatched=[w for w in events if w["crossed"] and not w["matched"]],
                  vetoed=[w for w in events if w["matched"] and not w["effective"]],
                  incomplete=[w for w in events if w["end"] is None],
                  idle=[w for w in events if w["idle"]],
                  **{k: [w for w in events if w[k]] for k in ("effective", "contact", "hit")})
    return {k: {arm: stats(v, arm) for arm in ARMS} for k, v in groups.items()}


def replay(rows, name, rec, cfg, preset, history):
    assert rec["guide_trace"]["native"] == rec["steps"] == len(rows)-1 and not rec["p_guide"]
    assert cfg["bonus"] == rec["training"] and cfg["independent_settlement"]
    assert (cfg["cross_potential_bonus"], cfg["cross_potential_max_paid"]) == (.5, 10)
    assert cfg["effective_bonus"] == .5 and cfg["effective_max_paid"] is None
    config = rp.preset_config(preset)
    rewards, transfers = rp.training_rewards(rows, config, train=rec["training"], bonus=cfg["bonus"],
                                             trace=["native"]*rec["steps"])
    assert transfers == rec.get("credit_transfers", [])
    rolls, wall = episode(rows, name, cfg)
    assert len(rolls) == rec["starts"] == len(history)
    for w, ref in zip(rolls, history, strict=True):
        assert all(w[k] == ref[k] for k in w)
    events = ledger(rolls, cfg, config.credit_at_launch)
    # Verify the effective component independently, even when its receipt overlaps a new launch.
    fixed = [0.] + [r["reward"]-r["info"]["applied_bonus"] for r in rows[1:]]
    for w in events:
        if w["effective_paid"]:
            fixed[w["effective_at"]] += w["effective_paid"]
    np.testing.assert_allclose(fixed, rewards, rtol=0, atol=1e-12)
    totals = compare(rows, rewards, events)
    return events, dict(totals=totals, frames=len(rows), wall=wall,
                        idle=fsum(w["idle"] for w in events), preset=preset, transfers=transfers,
                        all_rolls=summarize(events)["all"])


def run():
    assert rp.PARAMS["gamma"] == 1 and rp.PARAMS["gae_lambda"] == LAMBDA
    assert rp.sha256(REF) == DIGEST
    old = rp.load_json(REF)
    sources = {str(REF.relative_to(ART)): DIGEST}
    scripts = old["scripts"].copy()
    for key, digest in scripts.items():
        assert rp.sha256(rp.ROOT/key) == digest, key
    scripts[str(Path(__file__).resolve().relative_to(rp.ROOT))] = rp.sha256(Path(__file__))
    episodes, batches = {}, {"147": [], "149": [], "frozen": []}
    for group in ("147", "149"):
        for name, _, src, rec, cfg in inputs(group):
            meta = ROOTS[group]/(name+".json" if group == "147" else "progress.json")
            for path in (meta, src):
                key = str(path.relative_to(ART))
                sources[key] = rp.sha256(path)
                assert sources[key] == old["sources"][key], key
            batch = group if rec["training"] else "frozen"
            preset = "adr147_"+name.split("/")[0] if group == "147" else (
                "adr148_mix" if name.startswith("launch/") else "adr147_mix")
            history = [w for w in old["rolls"][batch] if w["name"] == name]
            key = group+"/"+name
            events, episodes[key] = replay(rp.read_rows(src), name, rec, cfg, preset, history)
            batches[batch].extend(events)
            print(key, len(events), flush=True)
    assert [len(v) for v in batches.values()] == [412, 1454, 242]
    training = batches["147"]+batches["149"]
    summary = {k: summarize(v) for k, v in batches.items()}
    summary["training"] = summarize(training)
    assert all(not p["combined"] for p in summary["frozen"]["all"].values())
    for key, count in (("original152", 35), ("virtual152", 35), ("wire153", 18)):
        assert len(old["rolls"][key]) == count
        assert all(not any(w["score"].values()) and not w["effective_paid"] for w in old["rolls"][key])
    for key in ("missed", "hit", "contact", "unmatched", "vetoed", "incomplete"):
        assert not summary["training"][key]["C"]["paid"]
    print(summary["training"]["all"])
    return dict(sources=sources, scripts=scripts, summary=summary, episodes=episodes, rolls=batches)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or any(args.output.resolve().is_relative_to(p.resolve())
                                   for p in [*ROOTS.values(), REF.parent]):
        parser.error("Choose a new file outside the inputs")
    rp.save_new_json(args.output, run())
