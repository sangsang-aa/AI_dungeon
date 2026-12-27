"""Frozen geometry probes for the single-row course. No game, training or selection."""
import argparse
from collections import Counter
from hashlib import sha256
from itertools import product
import json
from pathlib import Path

import numpy as np
import torch

from etg_gym.course_obs import Snapshot, pack
from etg_gym.course_policy import Policy, decode, inputs
from etg_gym.mpc import DIR, PILOT_LOW, PILOT_HIGH, SPEED
from etg_gym.roll_prediction import TIMES, DISTANCES
from scripts.adr177_curriculum import Ack, Score, Task
from scripts.adr180_wall import HX, HY, SAFE, LIMIT
from scripts.adr184_train import Sim

ROOT = Path("artifacts/adr184_ppo")
MODEL = ROOT/"train02/best.pt"
DT = .072
ORIGIN = np.array([10.,10.])
SPEEDS = (3.,5.,8.)
LEADS = (4.,5.75,7.5)
DIST = (3.5,5.5,7.)


def row(kind, n, lead):
    side = np.array([n[1],-n[0]])
    return np.array([ORIGIN+lead*n+.65*i*side for i in range(-13,14)
                     if kind=="solid" or kind=="gap" and abs(i)>1]).reshape(-1,2)


def intervals(relative, change):
    """Intersection fractions of moving axis-aligned boxes, including stationary axes."""
    half = np.array([HX, HY])
    still = abs(change)<1e-10
    valid = np.all(~still | (abs(relative)<=half),axis=1)
    a = (-half-relative)/np.where(still,1,change)
    b = (half-relative)/np.where(still,1,change)
    lo = np.maximum(0,np.where(still,0,np.minimum(a,b)).max(axis=1))
    hi = np.minimum(1,np.where(still,1,np.maximum(a,b)).min(axis=1))
    ok = valid & (lo<=hi)
    return list(zip(lo[ok],hi[ok]))


def stationary_cost():
    """Measure the frozen experiment's nonterminal cost for zero displacement."""
    with torch.random.fork_rng():
        torch.manual_seed(185)
        env = Sim(1,"empty")
        before = env.state[:,:2].clone()
        reward,done,_,_,dt = env.step(torch.tensor([0]))
        if done.any() or not torch.equal(before,env.state[:,:2]):
            raise ValueError("expected a stationary intermediate step")
        return dict(displacement=0., per_second=round(float((reward/dt).item()),5),
                    time_only=-.14)


def observe(shots, velocity, pos, t, progress):
    visible = shots+t*velocity
    pts = visible[np.all((visible>=1)&(visible<=19),axis=1)]
    state = Snapshot(tuple(pos),3.,False,False,
                     tuple(sorted((*delta,*velocity,.1875) for delta in pts-pos)))
    return pack(state,progress,0,0)


def trial(net, direction, distance, kind, lead, speed):
    n = DIR[direction].astype(float)
    n /= np.linalg.norm(n)
    goal = ORIGIN + distance*n
    pos = ORIGIN.copy()
    shots = row(kind,n,lead)
    velocity = -speed*n
    score = Score(Task("reach" if kind=="empty" else "cross",tuple(goal),LIMIT))
    manifest = tuple(range(len(shots)))
    seq = 0
    t = peak = 0.
    retreats = rolls = 0
    uncertain = contact = crossed = False
    actions = []
    first_roll = None
    progress = score.feed(Ack("probe",seq,t,tuple(pos),0,False,0.,False,manifest,bool(manifest)))
    while not score.end:
        if net is None:
            action = direction if np.linalg.norm(goal-pos)>.4 else 0
        else:
            obs = observe(shots,velocity,pos,t,progress)
            action = int(net.distribution(obs).probs.argmax())
        actions.append(action)
        move, button = decode(action)
        rolls += button
        if button and first_roll is None:
            first_roll = round(float(t),4)
        retreats += int(DIR[move]@n < -1e-6)
        samples = zip(TIMES[1:],DISTANCES[1:]) if button else [(DT,DT*SPEED)]
        start, origin = t, pos.copy()
        for elapsed, travel in samples:
            end = start+float(elapsed)
            nxt = np.clip(origin+DIR[move]*travel,PILOT_LOW,PILOT_HIGH)
            rel = shots+t*velocity-pos
            spans = intervals(rel, velocity*(end-t)-(nxt-pos))
            if spans:
                contact = True
                if button:
                    uncertain |= any(t-start+a*(end-t)<SAFE[0] or t-start+b*(end-t)>SAFE[1]
                                     for a,b in spans)
            last_gap = lead-speed*t-(pos-ORIGIN)@n
            t,pos = end,nxt
            forward = float((pos-ORIGIN)@n)
            gap = lead-speed*t-forward
            crossed |= bool(last_gap>0>=gap)
            peak = max(peak,forward-distance)
            seq += 1
            hit = bool(spans) and not button
            progress = score.feed(Ack("probe",seq,t,tuple(pos),move,
                                      bool(button and elapsed<TIMES[-1]),.5 if hit else 0.,
                                      False,manifest,bool(manifest)))
            if hit or score.end:
                break
        if hit:
            break
    end = "hit" if hit else score.finish()
    if end=="arrived_clean":
        if kind!="empty" and not crossed:
            end = "not_crossed"
        elif uncertain:
            end = "unknown_window"
    return dict(direction=direction,distance=distance,kind=kind,lead=lead,speed=speed,
                end=end,rolls=rolls,launch=first_roll,peak=round(peak,4),back=retreats,
                contact=contact,actions=actions,elapsed=round(t,4))


def summary(rows):
    return dict(n=len(rows),outcomes=dict(Counter(r["end"] for r in rows)),
                rolled=sum(r["rolls"]>0 for r in rows),rolls=sum(r["rolls"] for r in rows),
                contact=sum(r["contact"] for r in rows),
                peak_max=max(r["peak"] for r in rows),
                overshoot_outside=sum(r["peak"]>.75 for r in rows),
                corrected=sum(r["back"]>0 for r in rows))


def compare(net):
    rows, walk = [], []
    for d, distance in product(range(1,9), DIST):
        rows.append(trial(net,d,distance,"empty",0.,0.))
        for layout in product(("solid","gap"), LEADS, SPEEDS):
            rows.append(trial(net,d,distance,*layout))
            walk.append(trial(None,d,distance,*layout))
    report = dict(stationary=stationary_cost())
    for kind in ("solid","gap","empty"):
        cases = [r for r in rows if r["kind"]==kind]
        info = dict(total=summary(cases))
        for key in ("distance","speed","direction","lead"):
            info[key] = {str(v):summary([r for r in cases if r[key]==v])
                         for v in sorted({r[key] for r in cases})}
        if kind!="empty":
            controls = [r for r in walk if r["kind"]==kind]
            info["straight_walk"] = summary(controls)
            if kind=="gap":
                paired = []
                for policy, control in zip(cases,controls,strict=True):
                    if any(policy[k]!=control[k] for k in ("direction","distance","speed","lead")):
                        raise ValueError("different paired geometries")
                    if control["end"]=="arrived_clean":
                        paired.append(policy)
                info["walkable"] = summary(paired)
        report[kind] = info
    # Same geometry, change only velocity. Compare the actual policy inputs.
    n = np.array([0.,1.])
    shots = row("solid",n,4.)
    obs = [observe(shots,-v*n,ORIGIN,0.,[1,0,.275,.0375,1,0,0]) for v in SPEEDS]
    report["speed_pair"] = dict(states=[inputs(o).tolist() for o in obs],
                                p_roll_forward=[float(net.distribution(o).probs[9]) for o in obs])
    report["timing"] = [{k:r[k] for k in ("lead","speed","launch","end","peak","back")}
                        for r in rows if r["kind"]=="solid" and r["direction"]==1 and r["distance"]==5.5]
    return report,rows,walk


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out",type=Path)
    out = parser.parse_args().out
    torch.set_num_threads(1)
    digest = sha256(MODEL.read_bytes()).hexdigest()
    if digest != json.loads((ROOT/"live02/report.json").read_bytes())["model"]:
        raise ValueError("model changed")
    net = Policy().eval()
    net.load_state_dict(torch.load(MODEL,weights_only=True)["net"])
    report,rows,walk = compare(net)
    report["sha256"] = digest
    out.mkdir(parents=True,exist_ok=False)
    for name, data in (("report",report),("cases",rows),("straight",walk)):
        (out/(name+".json")).write_text(json.dumps(data,indent=2),encoding="utf8")
    for key in ("solid","gap","empty"):
        print(key,report[key]["total"],report[key].get("straight_walk"))
    print(report["speed_pair"],report["timing"])
