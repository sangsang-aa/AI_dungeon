"""Offline body sweep validation. No game, model update, or reconstruction of missing past boxes."""
import argparse
from itertools import combinations
import math
from pathlib import Path

import numpy as np
import torch

from etg_gym.body_collision import predict, segments
from etg_gym.course_survival import project
from etg_gym.mpc import RADIUS
from scripts.adr204_damage import frozen, MODEL
from scripts.adr205_body import ROOT, box_values, check, dump, load, plan, sha


def reference(start,end,half):
    """Independent oracle: enumerate all crossings of four affine signed face distances."""
    slopes = end-start
    lines = [(sign*start[k]-half[k],sign*slopes[k]) for k in range(2) for sign in (1.,-1.)]
    times = [0.,1.]
    for (b,m),(c,n) in combinations(lines+[(0.,0.)],2):
        if m!=n:
            t = (c-b)/(m-n)
            if 0.<t<1.:
                times.append(t)
    vals = [(max(b+m*t for b,m in lines),t) for t in times]
    return min(v for v,_ in vals),min((t for v,t in vals if v<=1.e-11),default=math.inf)


def compare(n=12000):
    rng = np.random.default_rng(207)
    start,end = rng.uniform(-8.,8.,(2,n,2))
    half = rng.uniform(.02,2.,(n,2))
    end[::5,0] = start[::5,0]
    end[::7,1] = start[::7,1]
    start[::11,0] = half[::11,0]
    gap,t = segments(start,end,half)
    g0,t0 = np.asarray([reference(*args) for args in zip(start,end,half,strict=True)]).T
    np.testing.assert_allclose(gap,g0,rtol=0,atol=1.e-9)
    np.testing.assert_allclose(t,t0,rtol=0,atol=1.e-9)
    hits = np.isfinite(t)
    return dict(n=n, seed=207, hits=int(hits.sum()), max_gap_error=float(abs(gap-g0).max()),
                max_time_fraction_error=float(abs(t[hits]-t0[hits]).max(initial=0)))


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    paths = [Path(__file__),Path("python/etg_gym/body_collision.py"),Path("tests/test_adr207_collision.py"),
             ROOT/"setup.json",ROOT/"report.json",MODEL,Path("python/etg_gym/damage_probe.py"),
             Path("tests/BodyProbeTests.cs"),Path("tests/ProjectileCourseTests.cs"),
             Path("tests/DamageProbeTests.cs"),Path("tests/test_adr203_damage.py")]
    paths.extend(Path("game/EtgGym")/p for p in
                 ("BodyProbe.cs","Plugin.cs","Net/TcpServer.cs","DamageProbe.cs","Arena/ArenaController.cs"))
    for item in plan():
        paths.extend(ROOT/item["name"]/p for p in ("accepted.json","wire.jsonl","live.json"))
    hashes = {str(p):sha(p) for p in paths}
    dump(out/"hashes.json",hashes)
    result = compare()
    torch.set_num_threads(1)
    net = frozen()
    steps, snapshots, contacts, checked = 0,0,[],0
    for item in plan():
        frames,trace,_,case = load(item["name"])
        steps += len(trace)
        for raw in frames:
            check(predict(raw) is None, "legacy frame interpreted as measured geometry")
            snapshots += 1
        # Empty synthetic extension tests feature isolation only. Never claim these are measured boxes.
        for raw in (frames[0],frames[-1]):
            extra = dict(raw,body_version=1,player=dict(raw["player"],body=None),
                         room=dict(raw["room"],enemies=[dict(e,body=None,body_pairs=None)
                                                       for e in raw["room"]["enemies"]]))
            def outputs(r):
                x = net.pack(r,*project(r,red_count=3))
                return x,*net(x)
            check(all(torch.equal(x,y) for x,y in zip(outputs(raw),outputs(extra),strict=True)),
                  "extension affected frozen input")
            checked += 1
        if case is None:
            continue
        j, actor, event = case
        pc,ph = box_values(event["player_box"])
        ec,eh = box_values(event["source_box"])
        # This is only the static instant in the callback. No old decision is amended.
        gap, fraction = segments(ec-pc,ec-pc,ph+eh)
        radius = next(e["radius"] for e in frames[j]["room"]["enemies"] if e["actor_id"]==actor)
        old = float(np.linalg.norm(ec-pc))-radius-RADIUS
        check(gap==0 and fraction==0 and old>0,"wrong static geometry")
        contacts.append(dict(seq=frames[j+1]["seq"],player_layer=event["player_box"]["layer"],
                             source_layer=event["source_box"]["layer"],circle_gap=old,box_gap=float(gap)))
    check(steps==4922 and snapshots==4928 and len(contacts)==1,"population mismatch")
    check(all(sha(Path(p))==v for p,v in hashes.items()),"input changed")
    report = dict(reference=result,steps=steps,missing_snapshots=snapshots,
                  callback_only=contacts,frozen_invariance=checked,live_forecasts_verified=0,hashes=len(hashes))
    dump(out/"summary.json",report)
    print(report)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    run(parser.parse_args().out)
