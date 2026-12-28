"""Three-arm distance-loss trial. No connection without --live."""
import argparse
from collections import Counter
import itertools
import json
from pathlib import Path
import random
import torch

from etg_gym.distance_penalty import source_distance, extra_reward
from etg_gym.mpc import PILOT_LOW, PILOT_HIGH
from scripts import adr211_explore as e
from scripts.adr210_init import check, confirm, read, sha, same, t
from scripts.adr190_train import gae

s = e.s
SEED = 21528
BOOST = dict(A=0., B=.25, C=.5)
ORDER = ("ABC", "BCA", "CAB")


def plan():
    rng = random.Random(SEED)
    pool, prior = t.plan()
    train = rng.sample(pool, 64)
    used = {tuple(p["sites"]) for p in pool + prior + s.plan()}
    used.update(itertools.chain.from_iterable(s.schedule().values()))
    used.update(s.attack_layouts())
    fresh = [a for a in itertools.combinations(range(1, 13), 3) if a not in used]
    # Prefer unused triples, then reserve previous diagnostic sites outside training.
    reserve = rng.sample(fresh, min(12, len(fresh)))
    if len(reserve)<12:
        reserve += rng.sample([tuple(p["sites"]) for p in s.plan()], 12-len(reserve))
    out = [dict(sites=p["sites"], sides=p["sides"] if i%4==3 else False, seed=SEED*100+i)
           for i,p in enumerate(train)]
    out.extend(dict(sites=list(sites), sides=t.side_plan()[i//2] if i%2 else False, seed=None)
               for i,sites in enumerate(reserve))
    check(len({tuple(p["sites"]) for p in out})==76, "layout overlap")
    return out


def debit(before, losses, boost):
    seen = set()
    value = near = 0.
    for loss in losses:
        check(loss["call"] not in seen, "duplicate payment")
        seen.add(loss["call"])
        d = source_distance(before, loss.get("source"))
        if d is not None and d < 3:
            near += loss["amount"]
        value += extra_reward(before, loss, boost=boost)
    return value, near


def ledger(folder, choices, boost):
    live = read(folder/"live.json")
    row = live["row"]
    events = {r["seq"]: r["losses"] for r in live["incidents"] if r["losses"]}
    with (folder/"wire.jsonl").open(encoding="utf8") as fp:
        frames = {raw["seq"]: raw for line in fp if (v:=json.loads(line))["kind"]=="recv"
                  and (raw:=v["raw"])["seq"]>=row["first"]}
    sums = Counter()
    turns = []
    hits = []
    for seq, action, reward, decision in live["trace"]:
        before, after = frames[seq-1], frames[seq]
        p, room = before["player"], before["room"]
        dt = after["time"]-before["time"]
        if min(min(p[k]-room["base_"+k]-PILOT_LOW[j], PILOT_HIGH[j]-p[k]+room["base_"+k])
               for j,k in enumerate(("x","y"))) <= .5:
            sums["wall"] += dt
        if decision is not None:
            check(choices[len(turns)]["a"]==action, "choice mismatch")
            turns.append(dict(start=seq-1, a=action, base=0., extra=0., damage=0., crossed=False,
                              body=False, matched=False))
            if not before["projectiles"]["count"]:
                warn = any((enemy.get("gun") or {}).get("prefire") for enemy in room["enemies"])
                key = "warning" if warn else "quiet"
                sums[key] += 1
                sums[key+"_move"] += int(action!=0)
        cur = turns[-1]
        cur["base"] += reward
        cur["end"] = seq
        terminal = row["death"] and seq==row["last"]
        losses = events.pop(seq, [])
        loss = sum(l["amount"] for l in losses)
        if terminal:
            loss = row["damage"]-sums["damage"]
            sums["unlinked_terminal"] += loss
        else:
            check(abs(p["hp"]-after["player"]["hp"]-loss)<1e-6, "unlinked damage")
        extra,near = debit(before,losses,boost)
        check(-loss*boost-1e-8<=extra<=0, "invalid debit")
        if loss:
            hits.append((seq,after["time"],loss))
        sums["damage"] += loss
        sums["near_damage"] += near
        sums["extra"] += extra
        cur["extra"] += extra
        cur["damage"] += loss
        if cur["a"]>=9:
            ev = after["events"].get("roll") or {}
            cur["crossed"] |= bool(ev.get("crossed"))
            cur["matched"] |= bool(ev.get("matched"))
            cur["body"] |= any((l.get("source") or {}).get("kind")=="enemy_body_contact" for l in losses)
    check(not events and abs(sums["damage"]-row["damage"])<1.e-6, "damage mismatch")
    updated = []
    for turn,c in zip(turns, choices, strict=True):
        check(abs(turn["base"]-c["reward"])<1.e-7,"lock reward")
        updated.append(dict(c,reward=c["reward"]+turn["extra"]))
    rolls = []
    for turn,(adv,_) in zip(turns,gae(updated),strict=True):
        if turn["a"]<9:
            continue
        end = frames[turn["end"]]
        turn["advantage"] = adv
        turn["net"] = turn["base"]+turn["extra"]
        turn["complete"] = not end["player"]["rolling"] and not (
            row["death"] and turn["end"]==row["last"])
        check(not turn["damage"] or turn["net"]<0., "damaged roll nonnegative")
        sums["roll"] += 1
        sums["roll_hit"] += int(bool(turn["damage"]))
        sums["roll_body"] += int(turn["body"])
        if turn["crossed"]:
            sums["crossed"] += 1
            sums["cross_hit"] += int(bool(turn["damage"]))
            sums["cross_hit_adv_positive"] += int(turn["damage"]>0 and adv>0)
            if turn["complete"] and frames[row["last"]]["time"]-end["time"]>=.5:
                sums["post_observed"] += 1
                turn["post_hit"] = any(q>turn["end"] and tm-end["time"]<=.5 for q,tm,_ in hits)
                sums["post_hit"] += int(turn["post_hit"])
        rolls.append(turn)
    check(len(rolls)==row["rolls"], "roll count")
    check(abs(sum(v["reward"] for v in updated)-(.1*min(60,row["seconds"])-row["damage"]
              -3*row["death"]+sums["extra"]))<1.e-4,"net return")
    return updated,dict(sums=dict(sums),rolls=rolls,boost=boost)


def collect(net,model,folder,item,live,boost):
    row,choices = s.accepted(net,model,folder,item,live,True if not live else False)
    attempt = read(folder/"accepted.json")["attempt"]
    updated,record = ledger(folder/str(attempt), choices, boost)
    confirm(folder/"credit.json",record,live)
    return row,updated


def summary(root):
    report = {}
    for g in BOOST:
        report[g] = {}
        for phase in ("train","eval"):
            paths = sorted((root/g/phase).glob("*/accepted.json"))
            for label,flag in (("all",None),("plain",False),("trap",True)):
                rows,totals,net = [],Counter(),[]
                for path in paths:
                    m = read(path)
                    if flag is not None and bool(m["item"]["sides"])!=flag:
                        continue
                    log = read(path.parent/"credit.json")
                    rows.append(m["row"])
                    totals.update(log["sums"])
                    net.extend(r["net"] for r in log["rolls"] if r["damage"] and r["crossed"])
                report[g][phase+"_"+label] = dict(raw=t.summarize(rows),credits=dict(totals),
                                                   max_cross_hit_net=max(net,default=None))
    return report


def run(root, live):
    torch.set_num_threads(1)
    cfg = read(s.SOURCE/"setup.json")["cfg"]
    if live:
        check(sha(t.d.DLL)==t.PLUGIN and sha(t.d.CONFIG)==cfg, "deployment drift")
    paths = [*t.SOURCE, Path(s.__file__),Path(e.__file__),Path(__file__),
             Path("scripts/adr209_finish.py"),Path("python/etg_gym/distance_penalty.py"),
             Path("python/etg_gym/course_policy.py")]
    items = plan()
    confirm(root/"setup.json",dict(files={str(p):sha(p) for p in paths},dll=t.PLUGIN,cfg=cfg,
            seed=SEED,source=s.DIGEST,items=items,temp=e.TEMP,boost=BOOST,order=list(ORDER)),live)
    nets = {g:e.initial() for g in BOOST}
    opts = {g:s.optimizer(net) for g,net in nets.items()}
    models = {g:s.MODEL for g in BOOST}
    with s.evaluation_clock():
        for b in range(16):
            for g in ORDER[b%3]:
                home = root/g
                net = nets[g]
                net.temperature = e.TEMP
                rows, episodes = [], []
                for i in range(4*b,4*b+4):
                    row,choices = collect(net,models[g],home/"train"/f"{i:02}",items[i],live,BOOST[g])
                    rows.append(row)
                    episodes.append(choices)
                stats = s.optimize(net,opts[g],episodes,SEED+b+1)
                stats.update(source=sha(models[g]),arm=g,batch=b+1,boost=BOOST[g],episodes=rows)
                model = home/f"update{b+1:02}.pt"
                s.checkpoint(model,net,opts[g],stats,live)
                confirm(model.with_suffix(".json"),dict(hash=sha(model),stats=stats),live)
                models[g] = model
                print("verified",g,b+1,stats["decisions"],stats["kl"],flush=True)
        for net in nets.values():
            net.temperature = 1.
        for i in range(12):
            for g in ORDER[i%3]:
                collect(nets[g],models[g],root/g/"eval"/f"{i:02}",items[64+i],live,0.)
        seq = t.restore(nets["A"],root/"restore",live)
    result = summary(root)
    confirm(root/"report.json",dict(groups=result,restored=seq),live)
    print("verified 228 restored",seq,flush=True)


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("--live",action="store_true")
    args = p.parse_args()
    run(args.root,args.live)
