"""Body-aware PPO. New live traces only. Offline by default, never auto-promote."""
import argparse
from collections import Counter
import gc
import itertools
import json
from pathlib import Path
import random
import time
import traceback

import numpy as np
import torch
from torch.distributions import Categorical

from etg_gym.body_obs import BodyPPO, VERSION
from etg_gym.course_survival import project
from etg_gym.red_layout import schedule, attack_layouts
from etg_gym.red_trap import side_plan
from scripts import adr196_ppo as old, adr204_damage as d
from scripts.adr190_red import check, read, save, sha
from scripts.adr208_body import PLUGIN, restore, validate_snapshot

SEED = 20927
BATCHES, SIZE = 32, 4
SOURCE = [Path(__file__), *old.SOURCE, Path("scripts/adr204_damage.py"),
          Path("scripts/adr208_body.py"),Path("scripts/adr197_mixed.py"),
          *(Path("python/etg_gym")/(s+".py") for s in
            ("body_obs","enemy_state","body_collision","damage_probe","damage_receipt","mpc","roll_prediction"))]


def plan():
    rng = random.Random(SEED)
    sites = [row["sites"] for row in old.plan()]
    rng.shuffle(sites)
    exclude = set(map(tuple,sites)) | set(itertools.chain.from_iterable(schedule().values())) | set(attack_layouts())
    reserve = rng.sample([list(s) for s in itertools.combinations(range(1,13),3) if s not in exclude],6)
    train = []
    for i in range(BATCHES):
        extra = list("1234")
        rng.shuffle(extra)
        for j in range(SIZE):
            wave = list("1234")+[extra[j],extra[(j+1)%4]]
            rng.shuffle(wave)
            k = len(train)
            train.append(dict(sites=sites[k],sides="".join(wave),seed=SEED*100+k))
    evaluation = [dict(sites=s,sides=side_plan()[i] if mode else False,seed=None)
                  for mode in (False,True) for i,s in enumerate(reserve)]
    return train,evaluation


def initial():
    torch.manual_seed(SEED)
    # Match the frozen CPU inference kernels, including the residual critic.
    return BodyPPO(d.frozen()).requires_grad_(False).eval()


def optimize(net,opt,episodes,seed):
    net.requires_grad_(True)
    net.base.course.requires_grad_(False)
    try:
        return old.update(net,opt,episodes,seed)
    finally:
        net.requires_grad_(False)


def optimizer(net):
    return torch.optim.Adam([
        dict(params=[*net.scorer.parameters(),*net.encoder.parameters(),*net.actor_delta.parameters()],lr=1e-4),
        dict(params=[*net.base.critic.parameters(),*net.value_delta.parameters()],lr=5e-4),
        dict(params=[*net.body_encoder.parameters(),*net.body_actor.parameters(),*net.body_critic.parameters()],lr=1e-3)
    ],eps=1e-5)


def setup(root,live):
    cfg = read(d.ARCHIVE/"setup.json")["cfg"]
    if live:
        check(sha(d.DLL)==PLUGIN and sha(d.CONFIG)==cfg,"deployment drift")
    train,evaluation = plan()
    data = dict(version=VERSION,model=d.DIGEST,dll=PLUGIN,cfg=cfg,seed=SEED,
                sources={p.name:sha(p) for p in SOURCE},train=train,evaluation=evaluation)
    old.confirm(root/"setup.json",data,live)
    return data


def playback(path,sites,sides):
    for e in d.playback(path,sites,sides):
        if e["kind"]=="send":
            req = e["request"]
            if req["reset"]:
                check(type(req.get("body_probe")) is int and req.pop("body_probe")==1,"missing body")
            else:
                check("body_probe" not in req,"body outside reset")
        yield e


@torch.no_grad()
def decision(net, raw, previous, button, rng):
    ctx,geom = project(raw,red_count=3)
    x = net.pack(raw,ctx,geom,previous)
    logits,v = net(x)
    if button:
        logits[:,9:] = -torch.inf
    dist = Categorical(logits=logits)
    a = int(logits.argmax()) if rng is None else int(torch.multinomial(dist.probs[0],1,generator=rng).item())
    return dict(x=x[0],a=a,logp=float(dist.logits[0,a]),v=float(v[0]),button=bool(button),reward=0.)


def play(net, client, sites, sides, seed):
    env = d.arena(sites,trap=sides,attack=True)
    env.base.client = client
    rng = torch.Generator().manual_seed(seed) if seed is not None else None
    choices,trace,incidents = [],[],[]
    counts = Counter()
    damage = stop = near = dt = 0.
    rolls = 0
    prev = None
    try:
        _,start = env.reset()
        first = env.last_raw
        d.validate(first,sites)
        d.inspect_frame(first,timed=bool(sides))
        validate_snapshot(first)
        audit = d.DamageAudit(first)
        waves = d.TimedRows(first,sides) if sides else None
        while True:
            raw = env.last_raw
            p = raw["player"]
            close = min((e["x"]-p["x"])**2+(e["y"]-p["y"])**2 for e in raw["room"]["enemies"]) <= 4
            choice = None
            a = env.lock
            if not a:
                choice = decision(net,raw,prev,env.button,rng)
                choice["base"] = .1*max(0.,60.-(raw["time"]-start["game_time"]))
                choice["v"] += choice["base"]
                choices.append(choice)
                a = choice["a"]
            prev = raw
            _,r,done,trunc,info = env.step(np.array(d.decode(a)))
            raw = env.last_raw
            death = bool(info["death_delta"])
            check(not trunc and not info["applied_bonus"] and info["survival_reward"]==r and
                  0 < info["dt"] <= .200001 and not info["nonfinite_obs_fields"], "step or reward")
            if not death:
                validate_snapshot(raw)
                d.receipt(raw,audit,info,counts,incidents)
                if waves:
                    waves.observe(raw)
            else:
                check(done,"death must terminate")
                counts["terminal_unknown"] += 1
            choices[-1]["reward"] += r
            damage += info["damage_taken"]
            stop += info["dt"]*(a==0)
            near += info["dt"]*close
            rolls += int(info["roll_started"])
            dt = max(dt,info["dt"])
            trace.append([info["seq"],a,r,None if choice is None else [choice["v"],choice["logp"]]])
            if done:
                break
        seconds = info["game_time"]-start["game_time"]
        check((death or seconds>=60-1e-8) and
              abs(sum(c["reward"] for c in choices)-(.1*min(seconds,60)-damage-3*death))<1e-6,"return")
        if waves and not death:
            waves.finish()
            check(waves.slot==6,"wave count")
        if isinstance(client,d.Wire):
            client.finish()
        row = dict(first=first["seq"],last=raw["seq"],steps=len(trace),decisions=len(choices),
                   seconds=round(seconds,4),damage=damage,death=death,rolls=rolls,stop=round(stop,4),
                   near=round(near,4),max_dt=round(dt,4),counts=dict(counts),waves=waves.waves if waves else [])
        return dict(row=row,trace=trace,incidents=incidents),choices
    finally:
        env.close()


def capture(net, folder, item):
    client = d.TraceClient(d.DamageClient(item["sites"],item["sides"],body=True))
    offset = d.LOG.stat().st_size
    enabled = gc.isenabled()
    gc.collect()
    gc.disable()
    try:
        data,choices = play(net,client,**item)
        save(folder/"live.json",data)
        torch.save(choices,folder/"choices.pt")
    finally:
        if enabled:
            gc.enable()
        client.close()
        client.save(folder/"wire.jsonl")
        try:
            d.wait_for_pause(offset)
        finally:
            with d.LOG.open("rb") as f:
                f.seek(offset)
                (folder/"plugin.log").write_bytes(f.read())


def verify(net, folder, item):
    wire = folder/"wire.jsonl"
    client = d.Wire(playback(wire,item["sites"],item["sides"]))
    data,choices = play(net,client,**item)
    check(data==read(folder/"live.json"),"wire replay divergence")
    check(old.same(choices,torch.load(folder/"choices.pt",weights_only=True)),"decision replay divergence")
    log = (folder/"plugin.log").read_text(encoding="utf8",errors="replace")
    check("[idle] tcp-disconnect paused=True" in log,"disconnect")
    row = data["row"]
    if not row["death"]:
        check("[damage]" not in log,"probe error")
    if row["waves"] and row["waves"][-1]["fire"] and not row["death"]:
        last = row["waves"][-1]
        cleanups = [json.loads(l.split("[wall] cleanup ")[1]) for l in log.splitlines() if "[wall] cleanup " in l]
        check(any(c["ids"]==last["ids"] and c["fire"]==last["fire"] and not c["remaining"]
                  for c in cleanups),"pending trap")
    row.update(wire=sha(wire),choices=sha(folder/"choices.pt"),record=sha(folder/"live.json"))
    return row,choices


def cached(home,model,item):
    entry = read(home/"accepted.json")
    folder = home/str(entry["attempt"])
    r = entry["row"]
    check(entry["source"]==sha(model) and item==entry["item"] and
          all(sha(folder/name)==r[key] for name,key in
              (("wire.jsonl","wire"),("live.json","record"),("choices.pt","choices"))),"changed evidence")
    return r,torch.load(folder/"choices.pt",weights_only=True)


def trial(net,model,home,item,live):
    accepted = home/"accepted.json"
    if accepted.exists():
        if live:
            return cached(home,model,item)
        attempt = read(accepted)["attempt"]
    else:
        check(live,"missing trial "+str(home))
        home.mkdir(parents=True,exist_ok=True)
        attempt = 0
        while (home/str(attempt)).exists():
            attempt += 1
    folder = home/str(attempt)
    if live:
        folder.mkdir()
    try:
        if live:
            capture(net,folder,item)
        row,choices = verify(net,folder,item)
        old.confirm(accepted,dict(row=row,source=sha(model),item=item,attempt=attempt),live)
    except Exception:
        if live:
            (folder/"failure.txt").write_text(traceback.format_exc(),encoding="utf8")
        raise
    print(time.strftime("%H:%M:%S"),home,attempt,row["steps"],row["damage"],row["death"],
          row["counts"].get("loss_enemy_body_contact",0),row["max_dt"],flush=True)
    return row,choices


def recover_clock():
    """A single foreground request after an isolated clock jump. Never send keys."""
    import ctypes
    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    hwnd = user.FindWindowW(None,"Enter the Gungeon")
    check(hwnd,"game window unavailable")
    handle = ctypes.c_void_p(hwnd)
    if user.IsIconic(handle):
        user.ShowWindow(handle,9)
    user.SetForegroundWindow(handle)
    deadline = time.monotonic()+45
    offset = d.LOG.stat().st_size
    while time.monotonic()<deadline:
        time.sleep(3)
        with d.LOG.open("rb") as f:
            f.seek(offset)
            perf = [l for l in f if b"[arena-perf]" in l]
        if len(perf)>=2 and all(b"focus=True train=False paused=True owned=True" in l for l in perf[-2:]):
            return
    raise RuntimeError("foreground or pause not confirmed")


def collect(net,model,home,item,live,fast):
    if fast:
        return cached(home,model,item)
    for n in range(3):
        try:
            return trial(net,model,home,item,live)
        except RuntimeError:
            if not live or n==2 or (home/"accepted.json").exists():
                raise
            folder = max((p for p in home.iterdir() if p.name.isdigit()),key=lambda p:int(p.name))
            if not old.clock_failure(folder):
                raise
            print("isolated clock jump",folder,flush=True)
            recover_clock()


def summarize(rows):
    totals = sum((Counter(r["counts"]) for r in rows),Counter())
    return dict(n=len(rows),full=sum(not r["death"] for r in rows),clean=sum(not r["damage"] for r in rows),
                worst=max(r["damage"] for r in rows),counts=dict(totals),
                **{k:round(sum(r[k] for r in rows),4) for k in
                   ("damage","steps","decisions","rolls","stop","near","seconds")})


@torch.no_grad()
def ablation(net, choices):
    x = torch.stack([c["x"] for c in choices])
    button = torch.tensor([c["button"] for c in choices])
    mask = button[:,None] & (torch.arange(17)[None]>=9)
    a = net(x)[0].masked_fill(mask,-torch.inf).argmax(-1)
    b = net(x,ablate=True)[0].masked_fill(mask,-torch.inf).argmax(-1)
    # Stored actions used single-row arithmetic. Batch kernels may round near ties differently.
    actual = torch.tensor([c["a"] for c in choices])
    return dict(changed=int((a!=b).sum()),batch_disagreement=int((actual!=a).sum()),n=len(a))


def evaluate(net,model,root,items,live,fast):
    rows,ablate = [],Counter()
    for i,item in enumerate(items):
        row,choices = collect(net,model,root/f"{i:02}",item,live,fast)
        rows.append(row)
        ablate.update(ablation(net,choices))
    report = dict(model=sha(model),rows=rows,ordinary=summarize(rows[:6]),sides=summarize(rows[6:]),
                  total=summarize(rows),ablation=dict(ablate))
    old.confirm(root/"report.json",report,live)
    print(root,report["total"],report["ablation"],flush=True)
    return report


def train(root,config,net,live,fast):
    model = d.MODEL
    opt = optimizer(net)
    reports = []
    for b in range(BATCHES):
        target = root/f"update{b+1:02}.pt"
        stamp = target.with_suffix(".json")
        if live and stamp.exists():
            check(read(stamp)==dict(source=sha(model),hash=sha(target)),"checkpoint drift")
            cp = torch.load(target,weights_only=True)
            result = cp["report"]
            check(result["batch"]==b+1 and result["source"]==sha(model),"wrong batch")
            for j,row in enumerate(result["episodes"]):
                i = b*SIZE+j
                home = root/f"{i:03}"
                meta = read(home/"accepted.json")
                check(meta["row"]==row and meta["item"]==config["train"][i] and
                      meta["source"]==sha(model) and sha(home/str(meta["attempt"])/"wire.jsonl")==row["wire"],
                      "resume mismatch")
            net.load_state_dict(cp["net"])
            opt.load_state_dict(cp["optimizer"])
        else:
            episodes,rows = [],[]
            for i in range(b*SIZE,(b+1)*SIZE):
                row,choices = collect(net,model,root/f"{i:03}",config["train"][i],live,fast)
                rows.append(row)
                episodes.append(choices)
            before = net.body_actor.weight.detach().clone()
            result = optimize(net,opt,episodes,SEED+1+b)
            delta = float((net.body_actor.weight.detach()-before).norm())
            adam = reports[-1]["adam"] if reports else 0
            check(delta>0 and all(p.grad is None for p in net.base.course.parameters()) and
                  result["adam"]==adam+len(result["kl"])*((result["decisions"]+255)//256),"update")
            result.update(batch=b+1,body_delta=delta,source=sha(model),episodes=rows,version=VERSION)
            old.checkpoint(target,net,opt,result,live)
            old.confirm(stamp,dict(source=sha(model),hash=sha(target)),live)
        print("PPO",b+1,result["decisions"],result["kl"],result["body_delta"],flush=True)
        reports.append(result)
        model = target
    old.confirm(root/"report.json",reports,live)
    return model,summarize([r for result in reports for r in result["episodes"]])


def run(root,live=False,fast=False):
    check(not (live and fast),"incompatible modes")
    torch.set_num_threads(1)
    config = setup(root,live)
    net = initial()
    pre = evaluate(net,d.MODEL,root/"before",config["evaluation"],live,fast)
    check(pre["ablation"]["changed"]==0,"initial action mismatch")
    model,training = train(root/"train",config,net,live,fast)
    post = evaluate(net,model,root/"after",config["evaluation"],live,fast)
    seq = restore(net,root/"restore",live)
    check(sha(d.MODEL)==d.DIGEST,"source drift")
    improved = (all(post[k]["full"]>=pre[k]["full"] for k in ("ordinary","sides")) and
                post["total"]["damage"]<pre["total"]["damage"] and
                post["total"]["counts"].get("loss_enemy_body_contact",0) <
                pre["total"]["counts"].get("loss_enemy_body_contact",0) and
                not any(x["total"]["counts"].get(k,0) for x in (pre,post)
                        for k in ("terminal_unknown","loss_unknown")))
    result = dict(model=sha(model),training=training,before=pre["total"],after=post["total"],
                  improved=improved,restored=seq,ablation=post["ablation"])
    old.confirm(root/"report.json",result,live)
    print("verified",result,flush=True)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--rebuild",action="store_true",help="replay updates from verified decisions")
    args = p.parse_args()
    run(args.root,args.live,args.rebuild)
