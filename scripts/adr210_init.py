"""Paired initialization pilot. Offline by default. Never select a checkpoint on holdout."""
import argparse
from pathlib import Path
import itertools
import random
import json
import torch
from scripts import adr209_ppo as t
from scripts.adr209_finish import evaluation_clock
from scripts.adr190_red import read, sha, check, save
from scripts.adr196_ppo import confirm, checkpoint, same
from etg_gym.course_survival import Survival, WIDTH, project
from etg_gym.attack_obs import AttackPPO, gun_features
from etg_gym.body_obs import BodyPPO, features
from etg_gym.red_layout import schedule, attack_layouts

SOURCE = Path("artifacts/adr209_body/run01")
MODEL = SOURCE/"train/update32.pt"
DIGEST = "9aa6cad6b10de5876df635acec6045df805d5414afea894607c08977d840636e"
SEED = 21028
HEADS = ("base.scorer.", "body_actor.", "actor_delta.")
ORDER = ("ABC","BCA","CAB")


class Net(BodyPPO):
    """Store the 16 course inputs instead of their 32 encoded values during PPO."""
    def pack(self,raw,ctx,geom,previous=None):
        z,_ = self.base.course.candidates(ctx[None])
        return torch.cat((geom[None],z,gun_features(raw).flatten(1)[None],
                          features(raw,previous).flatten(1)[None]),dim=-1)

    def encoded(self,x):
        g,z,rest = x.split((WIDTH,16,102),dim=-1)
        latent = self.base.course.actor[:-1](z.contiguous())
        return torch.cat((g,latent,rest),dim=-1)

    def forward(self,x):
        return super().forward(self.encoded(x))


def initial(group,seed=SEED):
    check(group in ("A","B","C"),"unknown arm")
    torch.manual_seed(seed)
    net = Net(AttackPPO(Survival()))
    # Shared random action heads in B and C. Reset every additive scoring branch.
    net.actor_delta.reset_parameters()
    net.body_actor.reset_parameters()
    if group!="C":
        check(sha(MODEL)==DIGEST,"changed starting model")
        state = torch.load(MODEL,weights_only=True)["net"]
        if group=="B":
            state.update({k:v for k,v in net.state_dict().items() if k.startswith(HEADS)})
        net.load_state_dict(state)
    return net.eval().requires_grad_(False)


def optimizer(net):
    opt = t.optimizer(net)
    opt.add_param_group(dict(params=list(net.base.course.actor[:-1].parameters()),lr=1e-4))
    return opt


def optimize(net,opt,episodes,seed):
    for g in opt.param_groups:
        for p in g["params"]:
            p.requires_grad_(True)
    before = net.base.course.actor[0].weight.detach().clone()
    try:
        stats = t.old.update(net,opt,episodes,seed)
        stats["course_delta"] = float((net.base.course.actor[0].weight.detach()-before).norm())
        check(stats["course_delta"]>0,"course not learning")
        return stats
    finally:
        net.requires_grad_(False)


def plan():
    rng = random.Random(SEED)
    training,prior = t.plan()
    used = {tuple(e["sites"]) for e in training+prior}
    used.update(itertools.chain.from_iterable(schedule().values()))
    used.update(attack_layouts())
    sites = rng.sample([s for s in itertools.combinations(range(1,13),3) if s not in used],15)
    return [dict(sites=list(s),sides=t.side_plan()[i//4] if i<12 and i%4==3 else False,
                 seed=SEED*100+i if i<12 else None) for i,s in enumerate(sites)]


def setup(root,live):
    cfg = read(SOURCE/"setup.json")["cfg"]
    if live:
        check(sha(t.d.DLL)==t.PLUGIN and sha(t.d.CONFIG)==cfg,"deployment drift")
    check(sha(MODEL)==DIGEST,"initial model")
    files = [*t.SOURCE,Path(__file__),Path("scripts/adr209_finish.py"),Path("python/etg_gym/course_policy.py")]
    data = dict(order=list(ORDER),items=plan(),seed=SEED,source=DIGEST,dll=t.PLUGIN,cfg=cfg,
                files={str(f):sha(f) for f in files})
    confirm(root/"setup.json",data,live)
    return data["items"]


def accepted(net,model,folder,item,live,fast):
    for k in range(3):
        try:
            return t.collect(net,model,folder,item,live,fast)
        except ValueError as err:
            if not live or k==2 or "unexpected player origin" not in str(err):
                raise
            latest=max((p for p in folder.iterdir() if p.name.isdigit()),key=lambda p:int(p.name))
            check(not (folder/"accepted.json").exists() and
                  b"[idle] tcp-disconnect paused=True" in (latest/"plugin.log").read_bytes(),
                  "unconfirmed reset")
            with (latest/"wire.jsonl").open(encoding="utf8") as stream:
                check(all(json.loads(l).get("request",{}).get("reset",1)==1 for l in stream),
                      "action before bad reset")
            print("isolated reset",latest,flush=True)


def run(root,live=False,fast=False):
    torch.set_num_threads(1)
    items = setup(root,live)
    nets = {g:initial(g) for g in "ABC"}
    models,opts = {},{}
    for g,net in nets.items():
        home = root/g
        path = home/"start.pt"
        if live and not path.exists():
            home.mkdir(exist_ok=True)
            with path.open("xb") as f:
                torch.save(net.state_dict(),f)
        check(same(net.state_dict(),torch.load(path,weights_only=True)),"initialization drift")
        models[g],opts[g] = path,optimizer(net)
    with evaluation_clock():
        for b,order in enumerate(ORDER):
            for g in order:
                home = root/g
                net,opt = nets[g],opts[g]
                ep,rows = [],[]
                for i in range(4*b,4*b+4):
                    row,choices = accepted(net,models[g],home/"train"/f"{i:02}",items[i],live,fast)
                    ep.append(choices)
                    rows.append(row)
                stats = optimize(net,opt,ep,SEED+1+b)
                stats.update(arm=g,batch=b+1,episodes=rows,source=sha(models[g]))
                target = home/f"update{b+1}.pt"
                checkpoint(target,net,opt,stats,live)
                confirm(target.with_suffix(".json"),dict(source=sha(models[g]),hash=sha(target),**{
                    "stats":stats}),live)
                models[g]=target
                print("verified",g,b+1,stats["decisions"],stats["kl"],flush=True)
        results = {g:[] for g in "ABC"}
        for i,order in enumerate(ORDER):
            for g in order:
                row,_ = accepted(nets[g],models[g],root/g/"eval"/str(i),items[12+i],live,fast)
                results[g].append(row)
        seq = t.restore(nets["A"],root/"restore",live)
    summary = {}
    for g in "ABC":
        rows = [r for b in range(1,4) for r in read(root/g/f"update{b}.json")["stats"]["episodes"]]
        summary[g] = dict(train=t.summarize(rows),evaluation=t.summarize(results[g]),hash=sha(models[g]))
    confirm(root/"report.json",dict(restored=seq,groups=summary),live)
    print("restored",seq,flush=True)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--rebuild",action="store_true")
    args=p.parse_args()
    run(args.root,args.live,args.rebuild)
