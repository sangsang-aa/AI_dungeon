"""ADR-206. Offline stop decisions. Forecast uses only the current snapshot and past gun ages."""
import argparse
from collections import Counter
import hashlib
import math
from pathlib import Path

import torch

from etg_gym.attack_obs import FIELDS, SLOTS, _gun
from etg_gym.course_survival import project
from scripts import adr198_near as near
from scripts.adr198_injury_review import path_geometry, reconstruct_lock_button
from scripts.adr204_cases import review
from scripts.adr204_damage import DIGEST, MODEL, PLUGIN, decide, frozen
from scripts.adr205_body import ROOT, check, dump, load, plan, read, sha


def stopping(row):
    return row[1] == 0 and row[3] is not None


def starts(frames, trace):
    """First eligible stop per uninterrupted prefire run, independently for each source."""
    runs, active = [], {}
    for j, row in enumerate(trace):
        p = frames[j]["player"]
        current = {}
        if stopping(row) and not p["invuln"]:
            for actor, _ in near.warning_sources(frames, j):
                g = actor["gun"]
                if math.hypot(g["x"]-p["x"],g["y"]-p["y"]) >= 2.:
                    continue
                uid = actor["actor_id"]
                if uid not in active:
                    runs.append((uid, []))
                    current[uid] = runs[-1][1]
                else:
                    current[uid] = active[uid]
                current[uid].append(j)
        active = current
    return runs


def outcome(frames, trace, j):
    """Use the damage event clock and active command, not the enclosing observation's command."""
    begin = frames[j]["time"]
    deadline = begin + near.H
    changed = None
    for k in range(j,len(trace)):
        r = frames[k+1]
        if changed is None and not stopping(trace[k]):
            changed = r["last_action_seq"]
        for e in r["damage_probe"]["events"]:
            if e["kind"] != "damaged" or e["after"] >= e["before"] or e["time"] > deadline+1e-8:
                continue
            switched = changed is not None and changed <= e["action"]
            return dict(result="changed_hit" if switched else "hit", ack=r["seq"],
                        event_action=e["action"], lead=e["time"]-begin)
        if r["time"] >= deadline-1e-8:
            return dict(result="clean" if changed is None else "changed", changed_action=changed)
    return dict(result="tail")


def mask_prefire(x, raw, uid):
    """Identify the slot as sorted by gun_features. Leave all other fields unchanged."""
    guns = sorted((_gun(e,raw["player"]), e["actor_id"]) for e in raw["room"]["enemies"])
    slots = [k for k,(g,u) in enumerate(guns) if u==uid]
    check(len(slots)==1 and len(guns)==SLOTS, "source mismatch")
    masked = x.clone()
    slot = masked[:,:, -SLOTS*len(FIELDS):].reshape(1,17,SLOTS,len(FIELDS))[:,:,slots[0]]
    check(torch.all(slot[:,:,FIELDS.index("prefire")]==1).item(), "missing prefire")
    slot[:,:,FIELDS.index("prefire")] = 0.
    return masked


@torch.no_grad()
def scores(net, raw, uid, button, logged):
    x = net.pack(raw,*project(raw,red_count=3))
    limit = 9 if button else 17
    logits = net(x)[0][0,:limit]
    check(int(logits.argmax())==0 and abs(float(logits.log_softmax(0)[0])-logged[1])<2e-6,
          f"policy drift at {raw['seq']}")
    def stats(z):
        v = z[0,:limit].double()
        return dict(choice=int(v.argmax()), stop_p=float(v.softmax(0)[0]),
                    margin=float(v[0]-v[1:].max()), best_walk=1+int(v[1:9].argmax()),
                    walk_margin=float(v[0]-v[1:9].max()))
    original = stats(logits[None])
    legacy = stats(net.base(x[:,:,:-SLOTS*len(FIELDS)].contiguous())[0])
    masked = stats(net(mask_prefire(x,raw,uid))[0]) if uid is not None else None
    return dict(original=original, no_prefire=masked, no_guns=legacy, button=button,
                input_sha256=hashlib.sha256(x.contiguous().numpy().tobytes()).hexdigest(),
                prefire_effect=original["margin"]-masked["margin"] if masked else None,
                scores=logits.tolist())


def forecast(raw, sources, uid, cal):
    """No observed injury time, no generation or event labels in this calculation."""
    e, age = next(pair for pair in sources if pair[0]["actor_id"] == uid)
    g, p = e["gun"], raw["player"]
    theta = math.radians(g["angle"])
    x, y = p["x"]-g["x"], p["y"]-g["y"]
    geom = path_geometry(raw)
    allowed = geom["walk_safe_dirs"]
    state = near.predict(raw,sources,cal)
    target = next(r for r in state["guns"] if r["id"]==uid)
    actual = near.describe(state,allowed)
    fresh = near.describe(near.predict(raw,[(a,0.) for a,_ in sources],cal),allowed)
    return dict(source=uid, angle=g["angle"], along=x*math.cos(theta)+y*math.sin(theta),
                lateral=-x*math.sin(theta)+y*math.cos(theta), age=age,
                muzzle=target["muzzle"], body=target["body"], other_guns=len(sources)-1,
                visible=raw["projectiles"]["count"], stop_pass=geom["stop_safe_conservative"],
                source_hits=target["hits"], walks=actual["walks"], fresh_turn=fresh["turn"],
                **{m:actual[m] for m in near.MODES})


def baseline(frames, trace, j):
    for k in range(j-1,-1,-1):
        if not stopping(trace[k]) or frames[k]["player"]["invuln"]:
            break
        if (frames[j]["time"]-frames[k]["time"] >= near.H and
                not near.warning_sources(frames,k) and outcome(frames,trace,k)["result"]=="clean"):
            return k
    return None


def new_ids(before, raw, uid):
    generations = dict(raw["damage_probe"]["shots"])
    prev = dict(before["damage_probe"]["shots"])
    return {b["shot_id"] for b in raw["projectiles"]["items"] if b.get("source_id")==uid
            and generations[b["shot_id"]] > 0 and prev.get(b["shot_id"]) != generations[b["shot_id"]]}


def remove_new(before, raw, uid):
    ids = new_ids(before,raw,uid)
    shots = raw["projectiles"]
    kept = [b for b in shots["items"] if b.get("shot_id") not in ids]
    check(len(kept)+len(ids)==shots["count"], "unexpected shot list")
    result = {k:v for k,v in raw.items() if k!="damage_probe"}
    result["projectiles"] = dict(shots, items=kept, count=len(kept), enemy=shots["enemy"]-len(ids))
    return result


def followup(frames, trace, j, uid):
    """Observed changes only. Neither future visibility nor future commands feed forecast()."""
    observed = {}
    for k in range(j+1,len(frames)):
        raw = frames[k]
        delay = raw["time"]-frames[j]["time"]
        if delay > near.H+1.e-8:
            break
        new = new_ids(frames[k-1],raw,uid)
        if new and "first_visible" not in observed:
            observed["first_visible"] = dict(seq=raw["seq"], delay=delay, count=len(new))
        if k < len(trace) and not stopping(trace[k]) and "first_change" not in observed:
            observed["first_change"] = dict(seq=raw["seq"], delay=delay, action=trace[k][1])
    return observed


def episode(name,net,cal,case):
    frames, trace, losses, _ = load(name)
    locks = reconstruct_lock_button(frames[0]["seq"],frames,trace)
    def score_at(k,uid):
        raw = {key:v for key,v in frames[k].items() if key!="damage_probe"}
        return scores(net,raw,uid,locks[k]["button"],trace[k][3])
    runs = []
    for uid, indices in starts(frames,trace):
        j = indices[0]
        result = outcome(frames,trace,j)
        rows = []
        for k in indices:
            raw = {key:v for key,v in frames[k].items() if key!="damage_probe"}
            rows.append(dict(seq=raw["seq"], time=raw["time"], action_seq=frames[k+1]["last_action_seq"],
                             forecast=forecast(raw,near.warning_sources(frames,k),uid,cal),
                             policy=score_at(k,uid)))
        run = dict(trial=name,actor=uid,**result,rows=rows, observed=followup(frames,trace,j,uid))
        follow = run["observed"]
        if "first_change" in follow and "first_visible" in follow:
            change = follow["first_change"]
            if change["seq"] == follow["first_visible"]["seq"]:
                k = change["seq"]-frames[0]["seq"]
                check(not locks[k]["locked"], "change locked")
                original = {key:v for key,v in frames[k].items() if key!="damage_probe"}
                reduced = remove_new(frames[k-1],frames[k],uid)
                actions = [decide(net,r,3,0,locks[k]["button"],None)[0] for r in (original,reduced)]
                check(actions[0]==change["action"], "follow-up policy drift")
                run["without_new"] = actions[1]
        if result.get("ack")==case["seq"] and uid==case["loss"]["source"]["actor"]:
            check(name==case["trial"] and result["event_action"]==case["event_action"]
                  and result["result"]=="hit" and not case["visible_before"] and not case["visible_after"],
                  "wrong injury")
            check(rows[-1]["action_seq"]==case["event_action"],"command alignment")
            check(all(stopping(trace[k]) for k in range(j,indices[-1]+1)), "stop interrupted")
            for i,r in enumerate(rows):
                r["until_damage"]=rows[0]["time"]+result["lead"]-r["time"]
                r["remaining_decisions"]=len(rows)-i
            b = baseline(frames,trace,j)
            if j and stopping(trace[j-1]):
                run["previous_stop"] = dict(seq=frames[j-1]["seq"],policy=score_at(j-1,None))
            if b is not None:
                early = frames[b]
                body = next(e for e in early["room"]["enemies"] if e["actor_id"]==uid)
                run["baseline"]=dict(seq=early["seq"], seconds_before=frames[j]["time"]-early["time"],
                    visible=early["projectiles"]["count"], policy=score_at(b,None),
                    center=math.dist(near.point(body),near.point(early["player"])),
                    muzzle=math.dist(near.point(body["gun"]),near.point(early["player"])) if body["gun"] else None)
        runs.append(run)
    return runs, losses, len(trace)


def run(out):
    out.mkdir(parents=True,exist_ok=False)
    setup = read(ROOT/"setup.json")
    check(setup["model"]==sha(MODEL)==DIGEST and setup["dll"]==PLUGIN and setup["plan"]==plan(),"wrong set")
    files = [ROOT/"setup.json",ROOT/"report.json",ROOT/"cases.json",MODEL,Path(__file__),
             Path("scripts/adr198_near.py"),Path("python/etg_gym/attack_obs.py")]
    for item in setup["plan"]:
        files.extend(ROOT/item["name"]/p for p in ("live.json","wire.jsonl","accepted.json"))
    hashes = {str(p):sha(p) for p in files}
    cal_hashes = {p:h for p,h in read(Path("artifacts/adr198_near/check02/hashes.json")).items()
                  if near.CAL in Path(p).parents}
    check(len(cal_hashes)==7,"wrong historical sample")
    hashes.update(cal_hashes)
    dump(out/"hashes.json",hashes)
    def verify():
        check(all(sha(Path(p))==h for p,h in hashes.items()),"input changed")
    verify()
    cases = review(ROOT)
    check(cases==read(ROOT/"cases.json") and len(cases)==6,"case drift")
    wrong, = [c for c in cases if c["seq"]==2845]
    check((wrong["event_action"],wrong["receipt_action"])==(381,382),"action counterexample")
    case, = [r for r in cases if r["seq"]==4842 and r["loss"]["source"]["kind"]=="enemy_bullet"]
    torch.set_num_threads(1)
    net, cal = frozen(), near.calibrate()
    runs, steps, losses = [], 0, Counter()
    for item in setup["plan"]:
        records, counts, n = episode(item["name"],net,cal,case)
        runs.extend(records)
        losses.update(counts)
        steps += n
    check(steps==4922 and losses==dict(enemy_bullet=2,enemy_body_contact=1,trap_bullet=3),"ledger drift")
    target, = [r for r in runs if "until_damage" in r["rows"][0]]
    frames = [p for r in runs for p in r["rows"]]
    check(len({p["seq"] for p in frames})==len(frames),"overlapping sources")
    summary = dict(steps=steps,losses=losses,frames=len(frames),runs=len(runs),
                   outcomes=dict(Counter(r["result"] for r in runs)),
                   changed_ablation=Counter("stop" if r["without_new"]==0 else
                       "unchanged" if r["without_new"]==r["observed"]["first_change"]["action"] else "other"
                       for r in runs if r["result"]=="changed" and "without_new" in r),
                   simultaneous=sum("without_new" in r and r["result"]=="changed" for r in runs),
                   change_before_visible=sum(r["observed"]["first_change"]["seq"] <
                                             r["observed"]["first_visible"]["seq"] for r in runs
                                             if r["result"]=="changed" and len(r["observed"])==2),
                   changed_with_both=sum(r["result"]=="changed" and len(r["observed"])==2 for r in runs),
                   peak_abs_prefire_effect=max(abs(p["policy"]["prefire_effect"]) for p in frames),
                   mask_changed=sum(p["policy"]["no_prefire"]["choice"]!=0 for p in frames),
                   no_guns_changed=sum(p["policy"]["no_guns"]["choice"]!=0 for p in frames),
                   both_near=Counter(r["result"] for r in runs if r["rows"][0]["forecast"]["body"]<2),
                   same_source=[r["rows"][0]["seq"] for r in runs if r["actor"]==target["actor"]
                                and r["trial"]==target["trial"] and r is not target],
                   target=target["rows"][0]["seq"])
    verify()
    dump(out/"warnings.json",runs)
    dump(out/"summary.json",summary)
    print(summary)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",required=True,type=Path)
    run(parser.parse_args().out)
