"""Audit accepted live trials and measure the gun branch on identical observed frames."""
import argparse
import json
from pathlib import Path

import torch

from etg_gym.attack_obs import FIELDS,SLOTS,SCALE
from etg_gym.course_survival import project
from scripts.adr190_audit import audit,summary
from scripts.adr194_obs import ROOT, MODEL
from scripts.adr196_ppo import initial, read, check, sha, confirm, setup, BATCHES, SIZE, optimizer, same, update

OLD = {"sides":Path("artifacts/adr192_sides/run01/sides"),
       "ordinary":Path("artifacts/adr190_red/run01/after"),"attack":ROOT}


def check_training(root,n):
    """Rebuild each completed PPO step independently from the verified packed decisions."""
    directory = root/"train"
    config = setup(root,False)
    net = initial()
    opt = optimizer(net)
    model = MODEL
    rows,updates = [],[]
    for b in range(n):
        target = directory/f"update{b+1:02}.pt"
        meta = read(target.with_suffix(".json"))
        check(meta==dict(source=sha(model),hash=sha(target)),"checkpoint hash")
        cp = torch.load(target,weights_only=True)
        report = cp["report"]
        decisions = []
        for j in range(SIZE):
            i = b*SIZE+j
            trial = directory/f"{i:03}"
            entry = read(trial/"accepted.json")
            row = entry["row"]
            check(row==report["episodes"][j] and entry["model"]==meta["source"] and
                  all(row[k]==v for k,v in config["train"][i].items()),"trial mismatch")
            rows.append(audit(trial))
            decisions.append(torch.load(trial/str(entry["attempt"])/"choices.pt",weights_only=True))
        result = update(net,opt,decisions,19628+b)
        check(all(result[k]==report[k] for k in result) and same(net.state_dict(),cp["net"])
              and same(opt.state_dict(),cp["optimizer"]),"optimizer replay")
        updates.append(dict(**result,batch=b+1,gun_delta=report["gun_delta"],hash=meta["hash"]))
        model = target
        print("rebuilt",b+1,flush=True)
    return net,model,dict(updates=updates,summary=summary(rows),
                           decisions=sum(x["decisions"] for x in updates),
                           quarters=[summary(rows[i:i+32]) for i in range(0,len(rows),32)])


def observe_trials(directory,n,net,expected):
    rows,inputs = [],[]
    for i in range(n):
        trial = directory/f"{i:02}"
        meta = read(trial/"accepted.json")
        check(meta["model"]==expected,"evaluation model changed")
        row = audit(trial)
        rows.append(row)
        if "attack_version" not in row:
            continue
        source = trial/str(meta["attempt"])
        trace = read(source/"live.json")["trace"]
        with (source/"wire.jsonl").open(encoding="utf8") as f:
            frames = [e["raw"] for line in f if (e:=json.loads(line))["kind"]=="recv"
                      and row["first"]<=e["raw"]["seq"]<row["last"]]
        check(len(frames)==len(trace),"missing frames")
        for j,(raw,(ack,a,_,choice)) in enumerate(zip(frames,trace)):
            if choice is None:
                continue
            check(ack==raw["seq"]+1,"receipt misalignment")
            ctx,geom = project(raw,red_count=3)
            x = net.pack(raw,ctx,geom)[0]
            inputs.append((x,a,j>0 and trace[j-1][1]>=9,raw["seq"]))
    return rows,inputs


@torch.no_grad()
def compare(net,old,inputs,frozen=False):
    x = torch.stack([z[0] for z in inputs])
    guns = x[:,:,-len(FIELDS)*SLOTS:].reshape(len(x),17,SLOTS,len(FIELDS))
    near = (guns[:,0,:,2].bool() & (guns[:,0,:,3:5].norm(dim=-1)*SCALE<2)).any(1)
    active = guns[:,0,:,2].bool().any(1)
    button = torch.tensor([z[2] for z in inputs])
    muted = x.clone()
    muted[:,:,-len(FIELDS)*SLOTS:].reshape_as(guns)[...,2] = 0
    blind = x.clone()
    blind[:,:,-len(FIELDS)*SLOTS:] = 0
    def probs(model,features):
        scores = torch.cat([model(v)[0] for v in features.split(256)])
        scores[button,9:] = -torch.inf
        return scores.double().softmax(-1)
    new = probs(net,x)
    base = probs(old,x)
    no_guns = probs(net,blind)
    no_anim = probs(net,muted)
    check(torch.equal(new[~active],no_anim[~active]),"inactive prefire changed output")
    recorded = torch.tensor([z[1] for z in inputs])
    check(torch.equal((base if frozen else new).argmax(1),recorded),"recorded argmax drift")
    def group(mask):
        if not mask.any():
            return dict(n=0)
        p = new[mask]
        def measures(q):
            q = q[mask]
            a = q.argmax(1)
            return dict(stop=int((a==0).sum()),roll=int((a>=9).sum()),changed=int((a!=p.argmax(1)).sum()),
                        p_stop=float(q[:,0].mean()),p_roll=float(q[:,9:].sum(1).mean()),
                        tv=float((q-p).abs().sum(1).mean()/2))
        return dict(n=len(p),trained=measures(new),old=measures(base),
                    remove_branch=measures(no_guns),clear_prefire=measures(no_anim))
    out = dict(all=group(torch.ones_like(active)),near=group(near),prefire=group(active))
    if frozen:
        out["case"] = group(torch.tensor([1905<=z[3]<=1908 for z in inputs]))
        out["old_near_stop"] = group(near & (recorded==0))
        check(out["case"]["n"]==4 and out["near"]["n"]==48 and out["old_near_stop"]["n"]==45,
              "wrong fixed reference")
    return out


@torch.no_grad()
def evaluate(root,net,model):
    old = initial()
    results = {}
    for name,prior in OLD.items():
        n = 3 if name=="attack" else 10
        before,reference = observe_trials(prior,n,net,sha(MODEL))
        after,inputs = observe_trials(root/name,n,net,sha(model))
        check([(r["sites"],r.get("sides")) for r in before]==[(r["sites"],r.get("sides")) for r in after],
              "unpaired layouts")
        results[name] = dict(before=summary(before),after=summary(after),signals=compare(net,old,inputs),
                             damage_pairs=[[a["damage"],b["damage"]] for a,b in zip(before,after)])
        if name=="attack":
            results["fixed"] = compare(net,old,reference,True)
    return results


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--batches",type=int,default=BATCHES)
    args = p.parse_args()
    torch.set_num_threads(1)
    check(1<=args.batches<=BATCHES,"invalid prefix")
    net,model,train = check_training(args.root,args.batches)
    report = dict(model=sha(model),training=train)
    if args.batches==BATCHES:
        report["eval"] = evaluate(args.root,net,model)
    else:
        _,inputs = observe_trials(ROOT,3,net,sha(MODEL))
        report["fixed"] = compare(net,initial(),inputs,True)
    confirm(args.root/f"audit{args.batches:02}.json",report,True)
    print(train["summary"],flush=True)
