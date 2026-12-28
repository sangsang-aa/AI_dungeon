"""Offline diagnostics of ADR-211, including the shared historical A control."""
import argparse
from collections import Counter
from pathlib import Path

import torch

from scripts import adr211_explore as e
from scripts import adr210_compare as c
from scripts.adr190_train import batch


def live(home, phase, group):
    counts = Counter()
    episodes = []
    changes = []
    for p in sorted((home/phase).glob("*/accepted.json")):
        m = e.read(p)
        choices = p.parent/str(m["attempt"])/"choices.pt"
        e.check(e.sha(choices)==m["row"]["choices"], "choices drift")
        rows = torch.load(choices, weights_only=True)
        a = torch.tensor([r["a"] for r in rows])
        counts["n"] += len(a)
        counts["roll"] += int((a>=9).sum())
        for name, flag in c.flags(torch.stack([r["x"] for r in rows])).items():
            counts[name] += int(flag.sum())
            counts[name+"_go"] += int(((a!=0)&flag).sum())
            counts[name+"_roll"] += int(((a>=9)&flag).sum())
        episodes.append(rows)
        if group=="C" and phase=="train" and len(episodes)==4:
            shaped = [e.shape(ep) for ep in episodes]
            before = batch(episodes)[4]
            after = batch([v[0] for v in shaped])[4]
            changes.append(dict(n=len(before),flips=int((before*after<0).sum()),
                                mean_abs=float((after-before).abs().mean()),
                                extra=[sum(v[1]["extra"]) for v in shaped]))
            episodes = []
    return dict(counts=counts, changes=changes)


def main(root, partial):
    torch.set_num_threads(1)
    data = {}
    if not partial:
        inputs = c.reference()
    for group in "ABC":
        home = (e.BASE if group=="A" else root)/group
        result = {phase:live(home, phase, group) for phase in ("train","eval")}
        print(group, result)
        if not partial:
            net = e.initial()
            for i in range(1,4):
                f = home/f"update{i}.pt"
                e.check(e.sha(f)==e.read(f.with_suffix(".json"))["hash"],"model hash")
                net.load_state_dict(torch.load(f,weights_only=True)["net"])
                m = c.measure(net,*inputs)
                result[str(i)] = m
                print(group,i,[(k,m[k]["stop"],m[k]["p_stop"],m[k]["gap"])
                               for k in ("warning","quiet","visible")])
        data[group] = result
    if not partial:
        e.check(e.read(root/"report.json")["restored"]>0,"restore")
        e.confirm(root/"metrics.json",data,True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root",type=Path)
    parser.add_argument("--partial",action="store_true")
    args = parser.parse_args()
    main(args.root,args.partial)
