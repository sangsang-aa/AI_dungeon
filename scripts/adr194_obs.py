"""Read-only ADR-193 contrast. Labels below never enter observe() or the actor."""
import argparse
from collections import Counter
from copy import deepcopy
import json
import math
from pathlib import Path

import torch

from etg_gym.attack_obs import AttackAdapter, VERSION, FIELDS, SCALE, observe, gun_features
from etg_gym.attack_probe import inspect_frame, strip_probe
from etg_gym.course_survival import project
from etg_gym.red_layout import attack_layouts
from scripts.adr190_red import check, read, sha, save, network, verify

ROOT = Path("artifacts/adr193_attack/run01/attack")
MODEL = Path("artifacts/adr190_red/run01/train/update04.pt")
WINDOW = 4
NEAR = 2.


def outcome(frames, trace, start):
    """Do not credit later movement to a stationary policy. Stop at the first loss."""
    for j in range(start,start+WINDOW):
        if j>=len(trace):
            return "tail",None
        if trace[j][1]!=0:
            return "changed",None
        if frames[j+1]["player"]["hp"] < frames[j]["player"]["hp"]:
            return "hit",frames[j+1]["seq"]
    return "clean",None


def signals(raw,geom,guns):
    p = raw["player"]
    center = min(math.hypot(e["x"]-p["x"],e["y"]-p["y"]) for e in raw["room"]["enemies"])
    valid = guns[0,:,0].bool()
    distance = guns[0,:,3:5].norm(dim=1)*SCALE
    active = guns[0,:,2].bool()
    near = valid & (distance<NEAR)
    return dict(body=round(center,5),muzzle=round(float(distance[valid].min()),5) if valid.any() else None,
                bullet_gap=float(geom[0,4]),body_gap=float(geom[0,5]),
                flags=dict(legacy=bool(geom[0,4]<=0 or geom[0,5]<=0),center=center<NEAR,
                           muzzle=bool(near.any()),prefire=bool(active.any()),
                           same_gun=bool((near & active).any())))


def contrast(raw,geom,guns,ctx,logits,net,x):
    muted = deepcopy(raw)
    for e in muted["room"]["enemies"]:
        if e["gun"] and e["gun"]["prefire"]:
            e["gun"]["prefire"] = False
    c,g,off = observe(muted)
    check(torch.equal(c,ctx) and torch.equal(g,geom),"old state changed with animation")
    check(not torch.equal(guns,off),"prefire not encoded")
    slot = int(guns[0,:,3:5].norm(dim=1).masked_fill(~guns[0,:,0].bool(),torch.inf).argmin())
    check(bool(guns[0,slot,2]),"expected nearby prefire")
    line = guns[:,slot,7:]*SCALE
    check(len(line.unique(dim=0))==17,"action paths collapsed")
    # Only differentiate, never step. Compare the head's score contrast with/without prefire.
    with torch.enable_grad():
        def gradient(features):
            scores,value = net(x,features[None])
            walk = int(logits[1:9].argmax())+1
            delta = scores[0,0]-scores[0,walk]
            diff,critic = torch.autograd.grad(delta+value.sum(),
                (net.actor_delta.weight,net.value_delta.weight),retain_graph=True)
            stop, = torch.autograd.grad(scores.log_softmax(-1)[0,0],net.actor_delta.weight)
            return diff,critic,stop
        diff,critic,stop = gradient(guns)
        muted_diff,_,_ = gradient(off)
        norms = dict(contrast_grad=float(diff.norm()),critic_grad=float(critic.norm()),
                     stop_logp_grad=float(stop.norm()),prefire_grad_change=float((diff-muted_diff).norm()))
        check(all(math.isfinite(v) and v>0 for v in norms.values()),"lost attack gradient")
    return dict(**norms,
                stop_margin=float(logits[0]-logits[1:].max()),
                best_walk_gap=float(logits[0]-logits[1:9].max()),
                best_roll_gap=float(logits[0]-logits[9:].max()),
                path_projection=line.tolist(),legacy_equal=True,new_distinct=True)


@torch.no_grad()
def episode(net,folder,sites,model):
    entry = read(folder/"accepted.json")
    trial = folder/str(entry["attempt"])
    row = entry["row"]
    check(entry["model"]==model and sha(trial/"wire.jsonl")==row["wire"] and not row["death"],
          "expected original nonfatal trial")
    replay,_,_ = verify(net.base,sites,trial,None,False,False,True)
    check(replay==row,"legacy replay changed")
    trace = read(trial/"live.json")["trace"]
    with (trial/"wire.jsonl").open(encoding="utf8") as file:
        frames = [e["raw"] for line in file if (e:=json.loads(line))["kind"]=="recv"
                  and row["first"]<=e["raw"]["seq"]<=row["last"]]
    check(len(frames)==len(trace)+1,"incomplete trial")
    stops,examples = [],[]
    decisions = edits = locks = near_count = 0
    for i,raw in enumerate(frames):
        inspect_frame(raw)
        ctx,geom,guns = observe(raw)
        check(torch.equal(guns,gun_features(dict(raw,room=dict(raw["room"],
              enemies=raw["room"]["enemies"][::-1])))),"order matters")
        if i==len(trace):
            break
        seq,action,_,choice = trace[i]
        check(seq==raw["seq"]+1,"action timing")
        if choice is None:
            locks += 1
            continue
        old_ctx,old_geo = project(strip_probe(raw),red_count=3)
        check(torch.equal(old_ctx,ctx) and torch.equal(old_geo,geom),"geometry changed")
        x = net.base.embed(ctx[None],geom[None])
        original,value = net.base(x)
        scores,v = net(x,guns[None])
        check(torch.equal(original,scores) and torch.equal(value,v),"initial policy drift")
        scores = scores[0].clone()
        if i and trace[i-1][1]>=9:
            scores[9:] = -torch.inf
        check(int(scores.argmax())==action,"decision mismatch")
        decisions += 1
        if guns[0,:,2].any():
            edits += 1
        details = signals(raw,geom,guns)
        near_count += int(details["flags"]["same_gun"])
        if action!=0:
            continue
        label,hit = outcome(frames,trace,i)
        entry_stop = dict(seq=raw["seq"],label=label,hit=hit,invuln=raw["player"]["invuln"],
                          stop_probability=float(scores.double().softmax(-1)[0]),
                          **details)
        stops.append(entry_stop)
        if 1905<=raw["seq"]<=1908:
            check(hit==1909,"wrong outcome for reference case")
            lead = frames[hit-row["first"]]["time"]-raw["time"]
            examples.append(dict(**entry_stop,lead_ms=round(1000*lead),
                                 **contrast(raw,geom,guns,ctx,scores,net,x)))
    check(decisions==row["decisions"],"missed decisions")
    return dict(sites=sites,wire=row["wire"],frames=len(frames),decisions=decisions,
                locked=locks,prefire_decisions=edits,near_prefire_decisions=near_count,
                stops=stops,examples=examples)


def summarize(stops):
    clean = [s for s in stops if s["label"]=="clean"]
    hit = [s for s in stops if s["label"]=="hit"]
    by_flag = {}
    for key in stops[0]["flags"]:
        alerts = [s for s in hit if s["flags"][key]]
        by_flag[key] = dict(clean=sum(s["flags"][key] for s in clean),hit=len(alerts),
                            changed=sum(s["flags"][key] and s["label"]=="changed" for s in stops),
                            events=len({s["hit"] for s in alerts}))
    same = [s for s in stops if s["flags"]["same_gun"]]
    return dict(windows=dict(Counter(s["label"] for s in stops)),events=len({s["hit"] for s in hit}),
                near_prefire_stops=len(same),near_prefire_above_99=sum(s["stop_probability"]>.99 for s in same),
                near_prefire_above_999=sum(s["stop_probability"]>.999 for s in same),
                clean_invulnerable=sum(s["invuln"] for s in clean),alerts=by_flag)


def run():
    torch.set_num_threads(1)
    torch.manual_seed(19427)
    model = sha(MODEL)
    net = AttackAdapter(network(MODEL)).eval()
    runs = [episode(net,ROOT/f"{i:02}",sites,model) for i,sites in enumerate(attack_layouts())]
    examples = [e for r in runs for e in r.pop("examples")]
    check([e["seq"] for e in examples]==list(range(1905,1909)) and
          all(e["hit"]==1909 and e["flags"]["same_gun"] for e in examples),"missing case")
    stops = [s for r in runs for s in r["stops"]]
    totals = {k:sum(r[k] for r in runs) for k in
              ("frames","decisions","locked","prefire_decisions","near_prefire_decisions")}
    check(totals["decisions"]==2427 and sha(MODEL)==model,"wrong checkpoint or decision count")
    return dict(version=VERSION,fields=list(FIELDS),model=model,window=WINDOW,near=NEAR,
                summary=dict(**totals,**summarize(stops)),examples=examples,episodes=runs)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    path = parser.parse_args().output
    result = run()
    if path.exists():
        check(read(path)==json.loads(json.dumps(result)),"recount changed")
    else:
        path.parent.mkdir(parents=True,exist_ok=True)
        save(path,result)
    print(result["summary"])
