"""Paired evaluation only. Offline verification unless --live is requested."""
import argparse
from collections import Counter
from contextlib import contextmanager
import json
from pathlib import Path

import torch

from scripts import adr211_explore as e
from scripts.adr210_init import check, confirm, read, sha, t
from scripts.adr216_stop_context import classify, nearest
from scripts.adr218_retreat import ROOT, retreat, PILOT_LOW, PILOT_HIGH

MODEL = ROOT / "A/update16.pt"
IDS = (0, 5, 6, 9, 8, 11)
ORDERS = ("base assist", "assist base", "assist base", "base assist", "base assist", "assist base")


@contextmanager
def control(enabled):
    original = t.decision

    def choose(net, raw, previous, button, rng):
        check(rng is None, "evaluation only")
        choice = original(net, raw, previous, button, rng)
        chosen = choice["a"]
        candidate = retreat(raw, chosen, free=True)
        choice["proposal"] = chosen
        choice["candidate"] = candidate
        choice["seq"] = raw["seq"]
        if enabled and candidate != chosen:
            check(chosen == 0 and 1 <= candidate <= 8, "unexpected override")
            choice["a"] = candidate
            choice["proposal_logp"] = choice["logp"]
            choice["logp"] = 0.0  # deterministic controller, no PPO updates
        return choice

    t.decision = choose
    try:
        yield
    finally:
        t.decision = original


def audit(home, row, choices, enabled):
    folder = home / str(read(home/"accepted.json")["attempt"])
    live = read(folder/"live.json")
    with (folder/"wire.jsonl").open(encoding="utf8") as fp:
        frames = {f["seq"]: f for line in fp if (p := json.loads(line))["kind"] == "recv"
                  and (f := p["raw"])["seq"] >= row["first"]}
    counts = Counter()
    cases, hits = [], []
    ci, last, last_walk = 0, -1e10, None
    for seq, a, _, decision in live["trace"]:
        f, after = frames[seq-1], frames[seq]
        player, room, now = f["player"], f["room"], f["time"]
        dt = after["time"] - now
        if player["hp"] > after["player"]["hp"]:
            hits.append(after["time"])
        margin = min(min(player[k]-room["base_"+k]-PILOT_LOW[j],
                         PILOT_HIGH[j]-player[k]+room["base_"+k]) for j,k in enumerate(("x","y")))
        if margin <= .5:
            counts["wall"] += dt
        if decision is None:
            continue
        c = choices[ci]
        ci += 1
        check(c["seq"] == seq-1 and c["a"] == a, "decision timing")
        group = classify(f)
        near = group in ("near_signal", "near_quiet")
        change = a != c["proposal"]
        check(change == (enabled and c["candidate"] != c["proposal"]), "override mismatch")
        if group == "far_quiet":
            counts["quiet"] += 1
            counts["quiet_stop"] += int(a == 0)
            check(not change, "quiet changed")
        if near:
            counts["near_stop"] += int(a == 0)
            counts["near_free"] += 1
        if 1 <= a <= 8:
            if last_walk and now-last_walk[0] <= .300001 and (a-last_walk[1]) % 8 == 4:
                counts["reverse"] += 1
                counts["reverse_script"] += int(change or last_walk[2])
            last_walk = now, a, change
        elif a >= 9:
            last_walk = None
        if c["candidate"] != c["proposal"]:
            check(near and not c["proposal"], "unexpected trigger")
            counts["opportunities"] += 1
            counts["changes"] += int(change)
            if now-last >= .999999:
                cases.append(dict(seq=seq-1, t=now, distance=nearest(f), candidate=c["candidate"],
                                  sent=a, next_distance=nearest(after) if not row["death"] or
                                  seq != row["last"] else None))
            last = now
    check(ci == row["decisions"], "decision count")
    for case in cases:
        if frames[row["last"]]["time"] >= case["t"]+1-1e-6:
            case["hurt"] = any(case["t"] < h <= case["t"]+1.000001 for h in hits)
            counts["windows"] += 1
            counts["hurt"] += int(case["hurt"])
    return dict(metrics=dict(counts), cases=cases)


def run(root, live):
    torch.set_num_threads(1)
    root.mkdir(parents=True, exist_ok=True)
    setup = read(ROOT/"setup.json")
    check(sha(MODEL) == read(MODEL.with_suffix(".json"))["hash"], "model changed")
    if live:
        check(sha(t.d.DLL) == t.PLUGIN and sha(t.d.CONFIG) == setup["cfg"], "plugin changed")
    net = e.initial()
    net.load_state_dict(torch.load(MODEL, weights_only=True)["net"])
    net.temperature = 1.
    items = [setup["items"][64+i] for i in IDS]
    files = [*t.SOURCE, Path(__file__), Path("scripts/adr218_retreat.py"),
             Path("scripts/adr209_finish.py"), Path("scripts/adr210_init.py"), Path(e.__file__)]
    confirm(root/"setup.json", dict(items=items, orders=list(ORDERS), model=sha(MODEL),
            dll=t.PLUGIN, cfg=setup["cfg"], files={str(p):sha(p) for p in files}), live)
    records = []
    with e.s.evaluation_clock():
        for idx, item, order in zip(IDS, items, ORDERS, strict=True):
            check(item["seed"] is None, "expected deterministic")
            for mode in order.split():
                home = root / mode / f"{idx:02}"
                with control(mode == "assist"):
                    row, choices = e.s.accepted(net, MODEL, home, item, live, False)
                details = audit(home, row, choices, mode == "assist")
                confirm(home/"audit.json", details, live)
                records.append(dict(mode=mode, layout=idx, trap=bool(item["sides"]), row=row, **details))
                print(mode, idx, details["metrics"], flush=True)
        seq = t.restore(net, root/"restore", live)
    totals = {}
    for mode in ("base", "assist"):
        group = [r for r in records if r["mode"] == mode]
        counts = Counter()
        for rec in group:
            counts.update(rec["metrics"])
        totals[mode] = dict(**t.summarize([r["row"] for r in group]), metrics=dict(counts))
    confirm(root/"report.json", dict(records=records, totals=totals, restored=seq), live)
    print(json.dumps(totals), "restored", seq, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run(Path(args.root), args.live)
