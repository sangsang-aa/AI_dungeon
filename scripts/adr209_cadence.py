"""A matched-clock frozen baseline, only if the original holdout cadence changed."""
import argparse
from pathlib import Path

import torch

from scripts.adr209_ppo import setup, initial, read, old, check, evaluate, restore, d


def cadence(summary):
    return summary["steps"]/summary["seconds"]


def run(root, live=False, rebuild=False):
    torch.set_num_threads(1)
    cfg = setup(root,live)
    original = read(root/"report.json")
    start,end = (cadence(original[k]) for k in ("before","after"))
    if abs(end/start-1)<=.10:
        print("original baseline cadence within range", start,end)
        return
    net = initial()
    check(not (live and rebuild),"invalid mode")
    report = evaluate(net,d.MODEL,root/"matched",cfg["evaluation"],live,rebuild)
    seq = restore(net,root/"matched_restore",live)
    matched = cadence(report["total"])
    result = dict(start=start,end=end,repeat=matched,comparable=abs(end/matched-1)<=.10,
                  initial=report["total"],final=original["after"],restore=seq)
    old.confirm(root/"matched_comparison.json",result,live)
    print(result)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--rebuild",action="store_true")
    a = p.parse_args()
    run(a.root,a.live,a.rebuild)
