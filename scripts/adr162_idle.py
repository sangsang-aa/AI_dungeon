"""ADR-162. Offline idle-roll fee counterfactuals, with actions and values fixed."""
import argparse
from collections import Counter
from math import fsum
from pathlib import Path

import numpy as np

from scripts.adr158_potential import (ART, DIGEST, LAMBDA, REF, ROOTS, contribution,
                                      episode, gae, inputs, rp)

# fixed slots except *_reuse, unlimited exemptions except C_one
ARMS = ("A", "B", "C", "B_reuse", "C_reuse", "C_one", "C_due")


def fees(events, cfg, arm):
    """Return net fees by launch. Reuse consumes a slot only when a fee is kept."""
    assert arm in ARMS
    slots = cfg["idle_roll_max_count"] if cfg["bonus"] else 0
    waived = 0
    result = []
    for e in events:
        fee = 0.
        if slots > 0 and e["idle_candidate"]:
            exempt = (arm != "A" and e["crossed"] and (arm.startswith("B") or e["clean"])
                      and (arm != "C_one" or not waived))
            if exempt:
                waived += 1
            else:
                fee = cfg["idle_roll_penalty"]
            if not exempt or not arm.endswith("_reuse"):
                slots -= 1
        result.append(fee)
    return result


def compare(rows, buffer, events, cfg):
    """C_due keeps the original debit and refunds at the inclusive deadline."""
    baseline = gae(rows, buffer)
    totals = {}
    for arm in ARMS:
        rewards = np.array(buffer, dtype=float)
        expected = np.zeros(len(rows))
        net = fees(events, cfg, arm)
        for e, fee in zip(events, net, strict=True):
            delta = e["idle"] - fee
            if arm == "A":
                assert delta == 0
            step = e["step"]
            at = e["end"] if arm == "C_due" and delta else step
            if delta:
                assert step <= at < len(rows)
                rewards[at] += delta
                expected[1:at+1] += delta * LAMBDA**np.arange(at-1, -1, -1)
            e[arm] = dict(fee=fee, change=delta, at=at if delta else None,
                          own=contribution(delta, at, step), next=contribution(delta, at, e["again"]))
        adv = gae(rows, rewards)
        error = float(np.max(np.abs(adv-baseline-expected)))
        total = fsum(rewards)
        assert error < 1e-9
        assert abs(total-fsum(buffer)-fsum(e["idle"] for e in events)+fsum(net)) < 1e-9
        for e in events:
            i = e["step"]
            e[arm].update(adv=float(adv[i]), delta_adv=float(adv[i]-baseline[i]))
        totals[arm] = dict(buffer=total, fee=fsum(net), error=error)
    assert abs(totals["C"]["buffer"]-totals["C_due"]["buffer"]) < 1e-9
    return totals


def replay(rows, name, rec, cfg, preset, history):
    assert rec["guide_trace"]["native"] == rec["steps"] == len(rows)-1 and not rec["p_guide"]
    assert rec["training"] == cfg["bonus"] and cfg["independent_settlement"]
    assert (cfg["idle_roll_penalty"], cfg["idle_roll_max_count"]) == (.005, 200)
    config = rp.preset_config(preset)
    buffer, transfers = rp.training_rewards(rows, config, train=rec["training"], bonus=cfg["bonus"],
                                            trace=["native"]*rec["steps"])
    assert transfers == rec.get("credit_transfers", [])
    rolls, wall = episode(rows, name, cfg)
    assert len(rolls) == rec["starts"] == len(history) == len({w["roll_id"] for w in rolls})
    fixed = [0.] + [r["reward"]-r["info"]["applied_bonus"] for r in rows[1:]]
    events = []
    for w, ref in zip(rolls, history, strict=True):
        assert all(w[k] == ref[k] for k in w)
        e = {k: w[k] for k in ("name", "roll_id", "step", "direction", "vulnerable", "incoming",
             "idle_candidate", "crossed", "effective", "clean", "hit", "contact", "land", "end", "again")}
        end = e["end"]
        e.update(terminal=end is not None and rows[end]["terminated"], idle=w["score"]["idle"],
                 effective_paid=w["effective_paid"], settlements=rows[e["step"]]["info"]["roll_settlements"])
        assert e["clean"] == (e["vulnerable"] and end is not None and not e["terminal"]
                              and e["hit"] is None and e["contact"] is None)
        if w["effective_paid"]:
            fixed[e["step"] if config.credit_at_launch else end] += w["effective_paid"]
        events.append(e)
    np.testing.assert_allclose(fixed, buffer, atol=1e-12, rtol=0)
    totals = compare(rows, buffer, events, cfg)
    return events, dict(preset=preset, totals=totals, frames=len(rows), wall=wall, transfers=transfers,
                        slots=cfg["idle_roll_max_count"], candidates=sum(e["idle_candidate"] for e in events))


def summarize(events):
    def stats(batch):
        def arm_stats(arm):
            return dict(fees=sum(e[arm]["fee"] > 0 for e in batch),
                        debit=fsum(e[arm]["fee"] for e in batch),
                        waived=sum(e[arm]["change"] > 0 for e in batch),
                        shifted=sum(e[arm]["change"] < 0 for e in batch),
                        own=fsum(e[arm]["own"] for e in batch), next=fsum(e[arm]["next"] for e in batch),
                        positive=sum(e[arm]["adv"] > 0 for e in batch),
                        flips=sum((e[arm]["adv"] > 0) != (e["A"]["adv"] > 0) for e in batch))
        return dict(n=len(batch), hit=sum(e["hit"] is not None for e in batch),
                    contact=sum(e["contact"] is not None for e in batch),
                    incomplete=sum(e["end"] is None for e in batch), terminal=sum(e["terminal"] for e in batch),
                    again=sum(e["again"] is not None for e in batch),
                    same_step=sum(bool(e["settlements"]) for e in batch),
                    arms={k: arm_stats(k) for k in ARMS})
    idle = [e for e in events if e["idle_candidate"]]
    cross = [e for e in idle if e["crossed"]]
    return dict(all=stats(events), idle=stats(idle), missed=stats([e for e in idle if not e["crossed"]]),
                crossed=stats(cross), clean_cross=stats([e for e in cross if e["clean"]]),
                unsafe_cross=stats([e for e in cross if not e["clean"]]),
                effective=stats([e for e in events if e["effective"]]))


def diagnose(rolls):
    """Probe-only evidence. Keep IDs within each roll and count mixed cases once."""
    cases = []
    for w in rolls:
        assert not any(w["score"].values()) and not w["effective_paid"]
        if not (w["idle_candidate"] and w["crossed"]):
            continue
        shots = w["probe"]["shots"]
        assert shots and [s["id"] for s in shots] == sorted(set(w["probe"]["crossed_ids"]))
        for s in shots:
            assert s["category"] in ("later", "miss", "missing")
            assert (s["eta"] is not None and s["eta"] > .4) if s["category"] == "later" else s["eta"] is None
        earliest = min((s["eta"] for s in shots if s["category"] == "later"), default=None)
        case = {k: w[k] for k in ("name", "step", "roll_id", "clean", "hit", "contact", "end")}
        case.update(shots=shots, earliest=earliest, categories=sorted({s["category"] for s in shots}))
        cases.append(case)
    clean = [c for c in cases if c["clean"]]
    return dict(starts=len(rolls), candidates=sum(w["idle_candidate"] for w in rolls), cases=cases,
                crossed=len(cases), clean=len(clean), clean_later=sum(c["earliest"] is not None for c in clean),
                clean_shots=dict(Counter(s["category"] for c in clean for s in c["shots"])),
                clean_patterns=dict(Counter("+".join(c["categories"]) for c in clean)))


def run():
    assert rp.PARAMS["gamma"] == 1 and rp.PARAMS["gae_lambda"] == LAMBDA
    assert rp.sha256(REF) == DIGEST
    old = rp.load_json(REF)
    sources = {**old["sources"], str(REF.relative_to(ART)): DIGEST}
    scripts = old["scripts"].copy()
    for root, manifest in ((ART, sources), (rp.ROOT, scripts)):
        for key, digest in manifest.items():
            assert rp.sha256(root/key) == digest, key
    for path in (Path(__file__).resolve(), rp.ROOT/"scripts/adr158_potential.py"):
        scripts[str(path.relative_to(rp.ROOT))] = rp.sha256(path)
    episodes, batches = {}, {"147": [], "149": [], "frozen": []}
    for group in ("147", "149"):
        for name, _, src, rec, cfg in inputs(group):
            assert str(src.relative_to(ART)) in sources
            batch = group if rec["training"] else "frozen"
            preset = "adr147_"+name.split("/")[0] if group == "147" else (
                "adr148_mix" if name.startswith("launch/") else "adr147_mix")
            history = [w for w in old["rolls"][batch] if w["name"] == name]
            key = group+"/"+name
            events, episodes[key] = replay(rp.read_rows(src), name, rec, cfg, preset, history)
            batches[batch].extend(events)
            print(key, len(events), flush=True)
    assert len(episodes) == 20 and [len(v) for v in batches.values()] == [412, 1454, 242]
    summary = {k: summarize(v) for k, v in batches.items()}
    training = summary["training"] = summarize(batches["147"]+batches["149"])
    assert all(not a["debit"] for a in summary["frozen"]["all"]["arms"].values())
    arms = training["all"]["arms"]
    assert arms["A"]["fees"] == 1642 and abs(arms["A"]["debit"]-8.21) < 1e-12
    assert (arms["B"]["waived"], arms["C"]["waived"]) == (10, 6)
    assert all(not a["waived"] for a in training["missed"]["arms"].values())
    probes = {key: diagnose(old["rolls"][key]) for key in ("original152", "virtual152", "wire153")}
    combined = diagnose(old["rolls"]["virtual152"]+old["rolls"]["wire153"])
    assert [combined[k] for k in ("starts", "crossed", "clean", "clean_later")] == [53, 10, 9, 7]
    print(arms)
    return dict(sources=sources, scripts=scripts, episodes=episodes, rolls=batches, summary=summary,
                probes=probes)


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
