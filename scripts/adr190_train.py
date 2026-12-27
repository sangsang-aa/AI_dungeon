"""Complete-episode PPO fine tuning on disjoint random red layouts."""
import argparse
import copy
import json
from pathlib import Path

import torch
from torch.distributions import Categorical, kl_divergence
from scripts.adr190_red import BASE, check, episode, network, read, save, schedule, sha


def optimizer(net):
    return torch.optim.Adam([dict(params=net.scorer.parameters(),lr=1e-4),
                             dict(params=net.critic.parameters(),lr=5e-4)],eps=1e-5)


def gae(rows):
    # Locked frames have already been credited to the decision initiating the roll.
    out = []
    adv = next_value = 0.
    remaining = 0.
    for row in reversed(rows):
        v = row["v"]
        adv = row["reward"] + next_value - v + .97*adv
        remaining += row["reward"]
        out.append((adv,remaining))
        next_value = v
    return list(reversed(out))


def batch(episodes):
    rows = [r for ep in episodes for r in ep]
    advantages,returns = torch.tensor([p for ep in episodes for p in gae(ep)]).T
    x = torch.stack([r["x"] for r in rows])
    a,button,logp,baseline = [torch.tensor([r[k] for r in rows]) for k in ("a","button","logp","base")]
    check(torch.isfinite(x).all() and torch.isfinite(returns).all() and (a[button]<9).all(),"batch")
    # Critic learns residual return beyond the known remaining survival credit.
    return x,a,button,logp,(advantages-advantages.mean())/(advantages.std()+1.e-8),returns-baseline


def distribution(net,x,button):
    logits,v = net(x)
    mask = button[:,None] & (torch.arange(17)[None]>=9)
    return Categorical(logits=logits.masked_fill(mask,-torch.inf)),v


def update(net,opt,episodes,seed):
    x,a,button,old,adv,target = batch(episodes)
    rng = torch.Generator().manual_seed(seed)
    with torch.no_grad():
        prior,v = distribution(net,x,button)
        check(float((prior.log_prob(a)-old).abs().max())<1e-4,"sampling distribution mismatch")
        saved = torch.tensor([r["v"]-r["base"] for ep in episodes for r in ep])
        check(torch.allclose(v,saved,atol=1e-5),"value mismatch")
    initial = copy.deepcopy(net.scorer.state_dict())
    kls = []
    for _ in range(4):
        backup = copy.deepcopy((net.state_dict(),opt.state_dict()))
        for idx in torch.randperm(len(a),generator=rng).split(256):
            d,value = distribution(net,x[idx],button[idx])
            ratio = (d.log_prob(a[idx])-old[idx]).exp()
            loss = -torch.minimum(ratio*adv[idx],ratio.clamp(.85,1.15)*adv[idx]).mean()
            loss += .5*(value-target[idx]).square().mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(),.5,error_if_nonfinite=True)
            opt.step()
        with torch.no_grad():
            cur,_ = distribution(net,x,button)
            kl = float(kl_divergence(prior,cur).mean())
            check(0<=kl+1.e-6<1.e6,"invalid KL")
            if kl>.015:
                net.load_state_dict(backup[0])
                opt.load_state_dict(backup[1])
                break
            kls.append(kl)
    delta = sum(float((v-initial[k]).square().sum()) for k,v in net.scorer.state_dict().items())**.5
    check(kls and delta>0 and all(torch.isfinite(p).all() for p in net.parameters()),"no valid update")
    return dict(decisions=len(a),kl=kls,delta=delta,adam=int(next(iter(opt.state.values()))["step"]))


def train(root,live):
    plan = schedule()["train"]
    torch.set_num_threads(1)
    model = BASE
    net = network(model)
    opt = optimizer(net)
    reports = []
    for b in range(4):
        episodes,stats = [],[]
        for i in range(4*b,4*b+4):
            row,choices = episode(net,model,plan[i],root/"train"/f"{i:02}",1902700+i,live)
            episodes.append(choices)
            stats.append(row)
        old_steps = reports[-1]["adam"] if reports else 0
        result = update(net,opt,episodes,19028+b)
        check(result["adam"]==old_steps+len(result["kl"])*((result["decisions"]+255)//256),"Adam step")
        result.update(episodes=stats,source=sha(model))
        model = root/"train"/f"update{b+1:02}.pt"
        if not model.exists():
            check(live,"checkpoint missing")
            torch.save(dict(net=net.state_dict(),optimizer=opt.state_dict(),report=result),model)
        cp = torch.load(model,weights_only=True)
        check(cp["report"]==result and all(torch.equal(cp["net"][k],v) for k,v in net.state_dict().items()),
              "saved model mismatch")
        state = opt.state_dict()
        check(state["param_groups"]==cp["optimizer"]["param_groups"] and all(
              torch.equal(v,cp["optimizer"]["state"][k][field]) for k,s in state["state"].items()
              for field,v in s.items()),"Adam mismatch")
        net = network(model)
        opt = optimizer(net)
        opt.load_state_dict(cp["optimizer"])
        reports.append(result)
        print("verified PPO",b+1,result["decisions"],result["kl"],result["delta"],flush=True)
    path = root/"train/report.json"
    if path.exists():
        check(read(path)==reports,"training summary differs")
    else:
        save(path,reports)


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--live",action="store_true")
    args = p.parse_args()
    train(args.root,args.live)
