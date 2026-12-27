"""ADR-195: score alternative initializations on fixed observations, offline only."""
import argparse
from copy import deepcopy
import json
from pathlib import Path

import numpy as np
import torch
from torch import nn

from etg_gym.attack_obs import AttackAdapter, gun_features
from etg_gym.red_layout import attack_layouts, schedule
from etg_gym.red_trap import side_plan
from scripts.adr176_action_audit import T, gaps, trajectories, classify, segments
from scripts.adr190_red import check, network, verify, read, sha, save
from scripts.adr194_obs import MODEL, ROOT, outcome, signals

SIDES = Path("artifacts/adr192_sides/run01/sides")
SEEDS = tuple(range(19501,19509))
SCALES = (.75,.5,.25)


def reset_head(scorer, seed):
    with torch.random.fork_rng(devices=[]):
        torch.random.default_generator.manual_seed(seed)
        head = deepcopy(scorer)
        for layer in head.modules():
            if isinstance(layer,nn.Linear):
                layer.reset_parameters()
    return head.eval()


def distribution(scores, button):
    check(scores.ndim==2 and scores.shape[1]==17 and button.shape==scores.shape[:1]
          and button.dtype==torch.bool and torch.isfinite(scores).all(),"invalid masked policy")
    allowed = scores.double().clone()
    allowed[button,9:] = -torch.inf
    return allowed.softmax(-1)


def stop_boundary(logits, button, target):
    """For old argmax=stop, P(stop) is nondecreasing in the global logit scale."""
    stop = lambda scale: float(distribution(logits.double()*scale,button)[:,0].mean())
    check(distribution(logits,button).argmax(1).eq(0).all(),"expected old stop actions")
    check(stop(0)<=target<=stop(1),"target outside scale range")
    lo,hi = 0.,1.
    for _ in range(36):
        mid = (lo+hi)/2
        if stop(mid)<target:
            lo = mid
        else:
            hi = mid
    return hi


def tradeoff(rows):
    def subset(key):
        group = [r for r in rows if key in r["groups"]]
        return torch.stack([r["score"] for r in group]).double(),torch.tensor([r["button"] for r in group])
    near,nb = subset("near_stop")
    clean,cb = subset("clean_stop")
    clean_target = float(distribution(clean,cb)[:,0].mean())-.05
    upper = stop_boundary(near,nb,.95)
    lower = stop_boundary(clean,cb,clean_target)
    return dict(max_scale_for_exploration=upper,min_scale_for_clean=lower,
                clean_at_exploration=float(distribution(clean*upper,cb)[:,0].mean()),
                non_stop_at_clean=1-float(distribution(near*lower,nb)[:,0].mean()),
                overlap=lower<=upper)


def safety(raw):
    """One safe continuation after two ticks suffices for a first walk/stop action."""
    room,p = raw["room"],raw["player"]
    x,y = room["base_x"],room["base_y"]
    paths = trajectories([p["x"]-x,p["y"]-y])
    def objects(items):
        return [[o["x"]-x,o["y"]-y,o["vx"],o["vy"],o["radius"]] for o in items]
    b = gaps(paths,objects(raw["projectiles"]["items"]))
    e = gaps(paths,objects(room["enemies"])).min(axis=1)
    walk = np.minimum(b[:81].min(axis=1),e[:81])>0
    roll = np.minimum(b[81:,T[:-1]>=.25].min(axis=1),e[81:])>0
    early = b[81:,T[1:]<=.25].min(axis=1)<=0
    return classify(walk,roll,early),np.r_[walk.reshape(9,9).any(axis=1),roll]


def first_c(pressure):
    return {next(r["step"] for r in group if r["group"]=="C")
            for group in segments(pressure,None) if any(r["group"]=="C" for r in group)}


@torch.no_grad()
def extract(adapter,root,index,sites,model):
    attack = root==ROOT
    path = root/f"{index:02}"
    meta = read(path/"accepted.json")
    row = meta["row"]
    folder = path/str(meta["attempt"])
    wire = folder/"wire.jsonl"
    check(meta["model"]==model and sha(wire)==row["wire"] and tuple(row["sites"])==sites,
          "model or input changed")
    replay,choices,pressure = verify(adapter.base,sites,folder,None,False,
                                      False if attack else side_plan()[index],attack)
    check(row==replay and pressure==read(folder/"pressure.json"),"legacy replay mismatch")
    trace = read(folder/"live.json")["trace"]
    with wire.open(encoding="utf8") as f:
        frames = [d["raw"] for line in f if (d:=json.loads(line))["kind"]=="recv"
                  and row["first"]<=d["raw"]["seq"]<=row["last"]]
    check(len(frames)==len(trace)+1,"missing receipt")
    danger = {r["step"]:r["group"] for r in pressure}
    first = first_c(pressure)
    check(len(first)==row["only_roll"],"first C mismatch")
    rows = []
    locked = 0
    for i,(seq,a,_,choice) in enumerate(trace):
        raw = frames[i]
        p = raw["player"]
        check(raw["seq"]+1==seq and p["rolling"]==(choice is None),"action alignment")
        if choice is None:
            check(1<=a<=8 and i and a==(trace[i-1][1]-8 if trace[i-1][1]>=9 else trace[i-1][1]),
                  "lock changed")
            locked += 1
            continue
        saved = choices[len(rows)]
        x = saved["x"]
        button = saved["button"]
        check(saved["a"]==a and button==(i>0 and trace[i-1][1]>=9),"wrong action mask")
        scores,value = adapter.base(x[None])
        if attack:
            guns = gun_features(raw)
            initial,v = adapter(x[None],guns[None])
            check(torch.equal(initial,scores) and torch.equal(v,value),"nonzero gun branch")
        allowed = scores[0,:9] if button else scores[0]
        check(int(allowed.argmax())==a,"old argmax changed")
        eligible = not (p["invuln"] or p["dodge_cd"]>0 or button)
        safe = None
        if eligible:
            group,safe = safety(raw)
            check(group==danger.get(i,"A"),"danger label mismatch")
        else:
            check(i not in danger,"ineligible pressure")
        groups = [root.name+"_all"]
        if attack:
            near = signals(raw,x,guns)["flags"]["same_gun"]
            if near:
                groups.append("near")
                if a==0:
                    groups.append("near_stop")
            if a==0 and outcome(frames,trace,i)[0]=="clean":
                groups.append("clean_stop")
            if 1905<=raw["seq"]<=1908:
                groups.append("case")
        if i in danger:
            groups.append(root.name+"_danger")
        if i in first:
            groups.append("first_c")
        rows.append(dict(x=x,score=scores[0],a=a,button=button,safe=safe,
                         groups=groups,seq=raw["seq"]))
    check(len(rows)==row["decisions"] and len(rows)+locked==row["steps"],"decision count")
    return rows,dict(wire=row["wire"],episode=index+1,source=root.name,locked=locked,
                     decisions=len(rows),masked=sum(r["button"] for r in rows))


def metrics(prob,old,safe,eligible):
    """Averages over frames; safety and old-safe retention have explicit denominators."""
    n = len(old)
    idx = torch.arange(n)
    top = prob.argmax(1)
    known = eligible & safe[idx,old]
    def avg(t,mask=None):
        values = t if mask is None else t[mask]
        return float(values.double().mean()) if len(values) else None
    return dict(n=n,eligible=int(eligible.sum()),old_safe=int(known.sum()),
                stop=avg(prob[:,0]),walk=avg(prob[:,1:9].sum(1)),roll=avg(prob[:,9:].sum(1)),
                top_same=avg(top==old),top_roll=avg(top>=9),top_stop=avg(top==0),
                retain=avg(prob[idx,old],known),top_retain=avg(top==old,known),
                safe=avg((prob*safe).sum(1),eligible),
                safe_roll=avg((prob[:,9:]*safe[:,9:]).sum(1),eligible),
                bad_roll=avg((prob[:,9:]*~safe[:,9:]).sum(1),eligible),
                top_bad_roll=avg((top>=9)&~safe[idx,top],eligible))


@torch.no_grad()
def compare(base,rows):
    x = torch.stack([r["x"] for r in rows])
    logits = torch.stack([r["score"] for r in rows])
    old = torch.tensor([r["a"] for r in rows])
    button = torch.tensor([r["button"] for r in rows])
    eligible = torch.tensor([r["safe"] is not None for r in rows])
    safe = torch.from_numpy(np.stack([r["safe"] if r["safe"] is not None else np.zeros(17,bool)
                                     for r in rows]))
    groups = {g:torch.tensor([g in r["groups"] for r in rows])
              for g in sorted({g for r in rows for g in r["groups"]})}
    def measure(scores):
        prob = distribution(scores,button)
        return {g:metrics(prob[m],old[m],safe[m],eligible[m]) for g,m in groups.items()}
    plans = {"full":measure(logits)}
    for scale in SCALES:
        scores = logits.double()*scale
        plans[f"scale_{scale}"] = measure(scores)
        check(all(v["top_same"]==1. for v in plans[f"scale_{scale}"].values()),"ranking changed")
    resets = {}
    for seed in SEEDS:
        head = reset_head(base.scorer,seed)
        scores = torch.cat([head(chunk).squeeze(-1) for chunk in x.split(512)])
        resets[str(seed)] = measure(scores)
    for mode,agg in (("mean",np.mean),("min",np.min),("max",np.max)):
        plans["reset_"+mode] = {
            g:{k:(v if v is None or k in ("n","eligible","old_safe")
                  else float(agg([s[g][k] for s in resets.values()])))
               for k,v in plans["full"][g].items()} for g in groups}
    return dict(plans=plans,seeds=resets)


def run():
    torch.set_num_threads(1)
    torch.manual_seed(19427)
    model = sha(MODEL)
    adapter = AttackAdapter(network(MODEL)).eval()
    rows,episodes = [],[]
    for root,layouts in ((ROOT,attack_layouts()),(SIDES,schedule()["after"])):
        for i,sites in enumerate(layouts):
            batch,info = extract(adapter,root,i,sites,model)
            episodes.append(dict(**info,**compare(adapter.base,batch)))
            rows.extend(batch)
            print(root.name,i+1,len(batch),info["locked"],flush=True)
    report = compare(adapter.base,rows)
    ref = report["plans"]["full"]
    for key,count in dict(attack_all=2427,near=48,near_stop=45,clean_stop=1272,case=4,first_c=13).items():
        check(ref[key]["n"]==count,"cohort changed "+key)
    check(ref["first_c"]["old_safe"]==8 and sha(MODEL)==model,"wrong C labels or checkpoint")
    return dict(model=model,episodes=episodes,tradeoff=tradeoff(rows),**report)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output",type=Path)
    path = parser.parse_args().output
    data = run()
    if path.exists():
        check(read(path)==data,"recount mismatch")
    else:
        path.parent.mkdir(parents=True,exist_ok=True)
        save(path,data)
    print("tradeoff",data["tradeoff"])
    print("mode near_stop_Pstop clean_Pstop danger_Pbadroll firstC_Psaferoll")
    for name,p in data["plans"].items():
        print(name,*(round(v,6) for v in (p["near_stop"]["stop"],p["clean_stop"]["stop"],
                                         p["sides_danger"]["bad_roll"],p["first_c"]["safe_roll"])))
