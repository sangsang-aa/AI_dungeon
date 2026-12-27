"""Recount HP and protected crossings on the original game timeline."""
import argparse
import json
from pathlib import Path

from scripts.adr176_action_audit import check, read, sha
from etg_gym.red_layout import schedule


def trap_events(frames,waves,rolls,losses,log):
    cleanups = [json.loads(line.split("[wall] cleanup ")[1]) for line in
                log.read_text(encoding="utf8",errors="replace").splitlines()
                if "[wall] cleanup " in line]
    fired = [w for w in waves if w["fire"]]
    reset = frames[0]["reset_ack_seq"]
    check(len(cleanups)==len(fired),"wrong number of cleanups")
    for c,w in zip(cleanups,fired):
        check(c["reset"]==reset and c["fire"]==w["fire"] and c["ids"]==w["ids"]
              and c["remaining"]==0,"trap cleanup mismatch")
    events = []
    lost = {h["seq"]:h["amount"] for h in losses}
    for w in fired:
        seen = {"hits":set(),"crossings":set()}
        for raw in frames:
            course = raw.get("course")
            if not course or course["slot"]!=w["slot"]:
                continue
            for key,known in seen.items():
                ids = set(course[key])-known
                if not ids:
                    continue
                known.update(ids)
                seq = raw["seq"]
                ev = raw["events"]["roll"]
                cross = key=="crossings"
                if cross:
                    check(ev["crossed"] and ev["id"] in rolls,"unconfirmed trap crossing")
                events.append(dict(slot=w["slot"],seq=seq,kind=key,ids=sorted(ids),
                                   damage=lost.get(seq,0),roll=ev["id"] if cross else None,
                                   clean=bool(cross and rolls[ev["id"]]["clean_cross"])))
        check(all(set(w[k])==v for k,v in seen.items()),"trap event mismatch")
    return events


def trap_landings(row, frames, episode):
    """One record per wave and roll, even when several projectiles were crossed."""
    obs = {f["seq"]:f for f in frames}
    pairs = {(e["slot"],e["roll"]) for e in row["trap_events"] if e["kind"]=="crossings"}
    for slot,number in sorted(pairs):
        o = row["events"][number-1]
        end = o["land"]+.2 if o["land"] is not None else float("inf")
        losses = [dict(seq=h["seq"],dt=round(h["t"]-o["start"],4),damage=h["amount"],
                       rolling=obs[h["seq"]]["player"]["rolling"],
                       after_land=o["land"] is not None and h["t"]>o["land"])
                  for h in row["losses"] if o["start"]<h["t"]<=end+1.e-8]
        check(bool(losses)==o["hit"],"trap landing damage")
        yield dict(episode=episode,slot=slot,roll=number,**o,losses=losses)


def audit(root, landings=None):
    data = read(root/"accepted.json")
    r = data["row"]
    path = root/str(data["attempt"])/"wire.jsonl"
    check(sha(path)==r["wire"],"wire changed")
    frames,actions = [],{}
    with path.open(encoding="utf8") as f:
        for line in f:
            e = json.loads(line)
            if e["kind"]=="send":
                a = e["request"]
                actions[a["seq"]] = a
            elif e["kind"]=="recv" and r["first"]<=e["raw"]["seq"]<=r["last"]:
                frames.append(e["raw"])
    check(len(frames)==r["steps"]+1,"step count")
    idle = stop = 0.
    losses,rolls = [],{}
    for prev,cur in zip(frames,frames[1:]):
        a = actions[cur["last_action_seq"]]
        dt = cur["time"]-prev["time"]
        idle = idle+dt if not a["move"] else 0.
        if not a["move"]:
            stop += dt
        dead = cur["events"]["death_count"]>prev["events"]["death_count"]
        loss = prev["player"]["hp"]-(0 if dead else cur["player"]["hp"])
        if loss:
            losses.append(dict(t=cur["time"],seq=cur["seq"],amount=loss,idle=round(idle,4)))
        roll = cur["events"]["roll"]
        idx = roll["id"]
        if a["roll"]:
            check(idx==len(rolls)+1 and cur["player"]["rolling"],"unconfirmed roll")
            rolls[idx] = dict(start=prev["time"],land=None,seq=cur["seq"],dir=a["move"],
                              threats=roll["threats"],vulnerable=roll["vulnerable"])
        if idx:
            item = rolls[idx]
            for k in ("crossed","contact","matched"):
                item[k] = roll[k]
            if not cur["player"]["rolling"] and item["land"] is None:
                item["land"] = cur["time"]
    for o in rolls.values():
        end = o["land"]+.2 if o["land"] is not None else float("inf")
        o["complete"] = frames[-1]["time"]+1.e-8>=end
        o["hit"] = any(o["start"]<h["t"]<=end+1.e-8 for h in losses)
        o["clean_cross"] = o["crossed"] and o["complete"] and not o["hit"] and not o["contact"]
    check(len(rolls)==r["rolls"] and abs(stop-r["stop"])<.0001,"roll or stop mismatch")
    check(sum(h["amount"] for h in losses)==r["damage"] and
          (frames[-1]["events"]["death_count"]-frames[0]["events"]["death_count"])==int(r["death"]),"outcome")
    for k in ("crossed","contact","matched"):
        check(sum(o[k] for o in rolls.values())==r[k],"event count")
    result = dict(**r,losses=losses,events=list(rolls.values()))
    if "waves" in r:
        result["trap_events"] = trap_events(frames,r["waves"],rolls,losses,path.parent/"plugin.log")
        if landings is not None:
            landings.extend(trap_landings(result,frames,int(root.name)+1))
    return result


def summary(rows):
    events = [o for r in rows for o in r["events"]]
    losses = [h for r in rows for h in r["losses"]]
    counts = {k:round(sum(r[k] for r in rows),4) for k in
              ("seconds","death","damage","rolls","effective","stop","contact","crossed",
               "matched","danger","only_roll","selected","safe")}
    out = dict(n=len(rows),clean=sum(r["damage"]==0 for r in rows),**counts,
                max_dt=max(r["max_dt"] for r in rows),
                long_idle_hits=sum(h["idle"]>=.5 for h in losses),
                hits=len(losses),threat_rolls=sum(o["threats"]>0 for o in events),
                roll_hits=sum(o["hit"] for o in events),unfinished=sum(not o["complete"] for o in events),
                clean_cross=sum(o["clean_cross"] for o in events))
    if "waves" in rows[0]:
        waves = [w for r in rows for w in r["waves"]]
        events = [e for r in rows for e in r["trap_events"]]
        out.update(fired=sum(bool(w["fire"]) for w in waves),
                   skipped=sum(r["skipped"] for r in rows),unreached=6*len(rows)-len(waves),
                   concurrent=sum(w["enemy_peak"]>0 for w in waves),
                   waves_hit=sum(bool(w["hits"]) for w in waves),
                   waves_crossed=sum(bool(w["crossings"]) for w in waves),
                   waves_clean=sum(len({e["slot"] for e in r["trap_events"] if e["clean"]}) for r in rows),
                   damage_on_hit_ack=sum(e["damage"] for e in events if e["kind"]=="hits"),
                   damage_on_cross_ack=sum(e["damage"] for e in events if e["kind"]=="crossings"))
        check(out["fired"]+out["skipped"]+out["unreached"]==6*len(rows),"trap totals")
        if "sides" in rows[0]:
            out["by_source"] = {}
            for i,name in enumerate(("top","right","bottom","left"),1):
                planned = sum(r["sides"].count(str(i)) for r in rows)
                group = [w for w in waves if w["side"]==i]
                clean = sum(len({e["slot"] for e in r["trap_events"] if e["clean"]
                                 and r["sides"][e["slot"]-1]==str(i)}) for r in rows)
                out["by_source"][name] = dict(planned=planned,unreached=planned-len(group),
                    fired=sum(bool(w["fire"]) for w in group),skipped=sum(not w["fire"] for w in group),
                    hit=sum(bool(w["hits"]) for w in group),crossed=sum(bool(w["crossings"]) for w in group),
                    clean=clean)
    return out


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("groups",nargs="*",default=list(schedule()))
    a = p.parse_args()
    for group in a.groups:
        layouts = schedule()["after" if group in ("trap","sides") else group]
        landings = []
        rows = [audit(a.root/group/f"{i:02}",landings) for i in range(len(layouts))]
        check([tuple(r["sites"]) for r in rows]==layouts,"layout change")
        result = dict(summary=summary(rows),rows=rows)
        reports = {"audit.json":result}
        if group in ("trap","sides"):
            reports["landings.json"] = landings
        for name,data in reports.items():
            path = a.root/group/name
            if path.exists():
                check(read(path)==data,f"{name} mismatch")
            else:
                with path.open("x") as f:
                    json.dump(data,f,indent=2)
        print(group,result["summary"])
