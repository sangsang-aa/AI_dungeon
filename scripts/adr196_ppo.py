"""ADR-196, four-sided PPO. No network unless explicitly given --live."""
import argparse
import itertools
import json
from pathlib import Path
import random
import time

import torch

from etg_gym.attack_obs import AttackPPO, VERSION
from etg_gym.red_layout import schedule, attack_layouts
from etg_gym.red_trap import side_plan
from scripts.adr190_red import CONFIG, DLL, LOG, check, episode, network, read, save, sha
from scripts.adr190_train import update
from scripts.adr194_obs import MODEL, ROOT

BATCHES = 32
SIZE = 4
SOURCE = (Path(__file__),Path("scripts/adr190_red.py"),Path("scripts/adr190_train.py"),
          *(Path("python/etg_gym")/(s+".py") for s in ("attack_probe","attack_obs","red_layout",
            "course_survival","red_trap","roll_env","env","ipc")))


def plan():
    rng = random.Random(19627)
    exclude = set(itertools.chain.from_iterable(schedule().values())) | set(attack_layouts())
    triples = [s for s in itertools.combinations(range(1,13),3) if s not in exclude]
    layouts = rng.sample(triples,SIZE*BATCHES)
    plans = []
    for b in range(BATCHES):
        extra = list("1234")
        rng.shuffle(extra)
        for j in range(SIZE):
            digits = list("1234")+[extra[j],extra[(j+1)%SIZE]]
            rng.shuffle(digits)
            plans.append("".join(digits))
    return [dict(sites=list(s),sides=code,seed=1962700+i)
            for i,(s,code) in enumerate(zip(layouts,plans))]


def initial():
    torch.manual_seed(19427)
    return AttackPPO(network(MODEL)).eval()


def optimizer(net):
    return torch.optim.Adam([
        dict(params=[*net.scorer.parameters(),*net.encoder.parameters(),*net.actor_delta.parameters()],lr=1e-4),
        dict(params=[*net.base.critic.parameters(),*net.value_delta.parameters()],lr=5e-4)],eps=1e-5)


def same(a,b):
    if type(a)!=type(b):
        return False
    if isinstance(a,torch.Tensor):
        return torch.equal(a,b)
    if isinstance(a,dict):
        return a.keys()==b.keys() and all(same(a[k],b[k]) for k in a)
    if isinstance(a,(list,tuple)):
        return len(a)==len(b) and all(same(x,y) for x,y in zip(a,b))
    return a==b


def confirm(path,data,live):
    if not path.exists():
        check(live,"missing "+str(path))
        path.parent.mkdir(parents=True,exist_ok=True)
        save(path,data)
    check(read(path)==data,"mismatch "+str(path))


def setup(root,live):
    expected = read(ROOT/"00/accepted.json")
    check(sha(MODEL)==expected["model"],"wrong update04")
    if live:
        check(sha(DLL)==expected["dll"] and sha(CONFIG)==expected["cfg"],"deployment mismatch")
    data = dict(version=VERSION,model=expected["model"],dll=expected["dll"],cfg=expected["cfg"],
                sources={p.name:sha(p) for p in SOURCE},seed=19627,train=plan(),
                eval_sides=side_plan(),eval_sites=[list(s) for s in schedule()["after"]],
                probes=[list(s) for s in attack_layouts()])
    confirm(root/"setup.json",data,live)
    return data


def clock_failure(folder):
    """Only a clipped game clock with a contiguous, nonfatal prefix may auto-retry."""
    if not (folder/"failure.txt").exists() or not (folder/"plugin.log").exists():
        return False
    failure = (folder/"failure.txt").read_text(encoding="utf8")
    if ("'dt_clipped': True" not in failure or "Invalid arena frame" not in failure
            or b"[idle] tcp-disconnect paused=True" not in (folder/"plugin.log").read_bytes()):
        return False
    with (folder/"wire.jsonl").open(encoding="utf8") as f:
        events = [json.loads(line) for line in f]
    frames = [e["raw"] for e in events if e["kind"]=="recv"]
    if len(frames)<2 or frames[-1]["time"]-frames[-2]["time"]<=.2:
        return False
    return (all(e["kind"]=="send" or (e["kind"]=="recv" and not e["gap"] and
            e["status"] in ("reset","match")) for e in events)
            and frames[0]["events"]["death_count"]==frames[-1]["events"]["death_count"]
            and all(0<b["time"]-a["time"]<=.200001 for a,b in zip(frames,frames[1:-1])))


def trial(net,model,root,sites,live,trap=False,seed=None):
    for attempt in range(3):
        try:
            return episode(net,model,sites,root,seed=seed,live=live,trap=trap,attack=True)
        except RuntimeError:
            if not live or attempt==2 or (root/"accepted.json").exists():
                raise
            dirs = [d for d in root.iterdir() if d.is_dir() and d.name.isdigit()]
            if not dirs or not clock_failure(max(dirs,key=lambda d:int(d.name))):
                raise
            print("quarantined clock jump",root,flush=True)
            time.sleep(6)
            perf = [line for line in LOG.read_bytes()[-65536:].splitlines() if b"[arena-perf]" in line]
            check(perf and b"focus=True train=False paused=True owned=True" in perf[-1],
                  "check focus before retry")


def checkpoint(path,net,opt,report,live):
    state = dict(net=net.state_dict(),optimizer=opt.state_dict(),report=report)
    if not path.exists():
        check(live,"missing checkpoint")
        tmp = path.with_suffix(".tmp")
        with tmp.open("xb") as f:
            torch.save(state,f)
        check(same(torch.load(tmp,weights_only=True),state),"checkpoint mismatch")
        tmp.rename(path)
    cp = torch.load(path,weights_only=True)
    check(same(cp,state),"checkpoint changed")
    net.load_state_dict(cp["net"])
    opt.load_state_dict(cp["optimizer"])


def train(root,live,setup_data,net):
    opt = optimizer(net)
    model = MODEL
    reports = []
    folder = root/"train"
    for b in range(BATCHES):
        target = folder/f"update{b+1:02}.pt"
        stamp = target.with_suffix(".json")
        if live and stamp.exists():
            meta = read(stamp)
            check(meta["source"]==sha(model) and meta["hash"]==sha(target),"broken checkpoint chain")
            cp = torch.load(target,weights_only=True)
            result = cp["report"]
            check(result["batch"]==b+1 and result["source"]==sha(model),"wrong resumed batch")
            for j,r in enumerate(result["episodes"]):
                home = folder/f"{SIZE*b+j:03}"
                entry = read(home/"accepted.json")
                check(entry["row"]==r and entry["model"]==sha(model)
                      and sha(home/str(entry["attempt"])/"wire.jsonl")==r["wire"],"resume evidence")
            net.load_state_dict(cp["net"])
            opt.load_state_dict(cp["optimizer"])
        else:
            episodes,stats = [],[]
            for i in range(SIZE*b,SIZE*(b+1)):
                item = setup_data["train"][i]
                row,choices = trial(net,model,folder/f"{i:03}",item["sites"],live,item["sides"],item["seed"])
                episodes.append(choices)
                stats.append(row)
            old = reports[-1]["adam"] if reports else 0
            before = net.actor_delta.weight.detach().clone()
            result = update(net,opt,episodes,19628+b)
            check(result["adam"]==old+len(result["kl"])*((result["decisions"]+255)//256),"Adam steps")
            delta = float((net.actor_delta.weight.detach()-before).norm())
            check(delta>0 and all(p.grad is None for p in net.base.course.parameters()),"attack update")
            result.update(batch=b+1,episodes=stats,source=sha(model),gun_delta=delta,version=VERSION)
            checkpoint(target,net,opt,result,live)
            confirm(stamp,dict(source=sha(model),hash=sha(target)),live)
        reports.append(result)
        model = target
        print("verified PPO",b+1,result["decisions"],result["kl"],result["gun_delta"],flush=True)
    confirm(folder/"report.json",reports,live)
    return model


def run(root,live):
    torch.set_num_threads(1)
    config = setup(root,live)
    net = initial()
    trial(net,MODEL,root/"frozen"/"00",config["eval_sites"][0],live,config["eval_sides"][0])
    model = train(root,live,config,net)
    for name,sites in (("sides",config["eval_sites"]),("ordinary",config["eval_sites"]),
                       ("attack",config["probes"])):
        rows = []
        for i,layout in enumerate(sites):
            trap = config["eval_sides"][i] if name=="sides" else False
            row,_ = trial(net,model,root/name/f"{i:02}",layout,live,trap)
            rows.append(row)
        confirm(root/name/"report.json",dict(rows=rows,model=sha(model)),live)
    episode(network(MODEL),MODEL,(),root/"restore",live=live,probe=True)
    print("verified final restore",flush=True)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root",type=Path)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    run(args.root,args.live)
