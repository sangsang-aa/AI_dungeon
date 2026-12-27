"""One-decision PPO on short extrapolations from verified historical world states."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import torch
from torch.distributions import Categorical
from etg_gym.course_survival import Survival, project
from scripts.adr177_curriculum import ROOT

COURSE = Path("artifacts/adr188_mixed/train01/best.pt")


def data(net):
    splits = {"train":[],"sample":[],"det":[]}
    for name,entry in json.loads((ROOT/"final.json").read_bytes()).items():
        folder = ROOT/name/str(entry["attempt"])
        content = (folder/"episode.jsonl").read_bytes()
        if sha256(content).hexdigest()!=json.loads((folder/"accepted.json").read_bytes())["files"]["episode.jsonl"]:
            raise ValueError("old episode changed")
        split = next(s for s in splits if name.split("/")[-1].startswith(s))
        for line in content.splitlines()[:-1]:
            raw = json.loads(line)["raw"]
            if not raw["player"]["rolling"] and not raw["player"]["invuln"]:
                splits[split].append(project(raw))
    return {k:net.embed(*map(torch.stack,zip(*v))) for k,v in splits.items()}


def proxy(x,travel_cost=0.):
    g = x[:,:,:14]
    # Projected unsafe bullet interval, enemy contact, follow-up shot, and wall clearance.
    hit = torch.minimum(g[:,:,4],g[:,:,5])<=0
    cost = (2.*hit + .65*torch.relu(.8-g[:,:,4]) + .6*torch.relu(1.2-g[:,:,5])
            + .3*torch.relu(.6-g[:,:,3]) + .18*torch.relu(1.-g[:,:,7]) + .12*g[:,:,8])
    # Walking can change direction at the next tick. A roll is committed to landing.
    travel = torch.where(g[:,:,10].bool(), (5.39169-g[:,:,8]).clamp_min(0),
                         .504*(1-g[:,:,11]))
    return -cost-travel_cost*travel,hit


@torch.no_grad()
def evaluate(net,x):
    reward,hit = proxy(x)
    a = net(x)[0].argmax(1)
    i = torch.arange(len(a))
    return dict(n=len(x),score=float(reward[i,a].mean()),risk=int(hit[i,a].sum()),
                uniform=float(hit.float().mean()),roll=int((a>=9).sum()),stop=int((a==0).sum()))


def train(out,travel_cost):
    out.mkdir(parents=True,exist_ok=False)
    torch.set_num_threads(1)
    torch.manual_seed(18927)
    net = Survival()
    net.course.load_state_dict(torch.load(COURSE,weights_only=True)["net"])
    states = data(net)
    opt = torch.optim.Adam([p for p in net.parameters() if p.requires_grad],lr=.002)
    best = -float("inf")
    with (out/"history.jsonl").open("x") as log:
        for it in range(121):
            if it%10==0:
                stats = evaluate(net,states["sample"])
                print(it,stats,flush=True)
                if stats["score"]>best:
                    best = stats["score"]
                    torch.save(dict(iteration=it,net=net.state_dict(),validation=stats,
                                    course=sha256(COURSE.read_bytes()).hexdigest()),out/"best.pt")
                if it==120:
                    break
            x = states["train"][torch.randint(len(states["train"]),(2048,))]
            with torch.no_grad():
                logits,v = net(x)
                dist = Categorical(logits=logits)
                a = dist.sample()
                old = dist.log_prob(a)
                target = proxy(x,travel_cost)[0][torch.arange(len(x)),a]
                adv = target-v
                adv = (adv-adv.mean())/(adv.std()+1e-8)
            for epoch in range(4):
                for i in torch.randperm(len(x)).split(512):
                    logits,value = net(x[i])
                    dist = Categorical(logits=logits)
                    ratio = (dist.log_prob(a[i])-old[i]).exp()
                    loss = -torch.minimum(adv[i]*ratio,adv[i]*ratio.clamp(.82,1.18)).mean()
                    loss += .5*(target[i]-value).square().mean()-.01*dist.entropy().mean()
                    opt.zero_grad()
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(net.parameters(),.7,error_if_nonfinite=True)
                    opt.step()
                with torch.no_grad():
                    r = Categorical(logits=net(x)[0]).log_prob(a)-old
                    kl = float((r.exp()-1-r).mean())
                    if kl>.025:
                        break
            print(json.dumps(dict(it=it+1,mean=float(target.mean()),kl=kl)),file=log)
    checkpoint = torch.load(out/"best.pt",weights_only=True)
    net.load_state_dict(checkpoint["net"])
    result = {k:evaluate(net,x) for k,x in states.items()}
    assert result["sample"] == checkpoint["validation"]
    summary = dict(iteration=checkpoint["iteration"],splits=result,decisions=120*2048,travel_cost=travel_cost)
    print(summary)
    (out/"report.json").write_text(json.dumps(summary,indent=2))


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    p.add_argument("--travel-cost",type=float,default=0.)
    args = p.parse_args()
    train(args.out,args.travel_cost)
