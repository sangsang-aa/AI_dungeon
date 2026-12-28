"""Offline, no gradient steps. Rebuild the survival reward from accepted traces."""
from collections import Counter
from hashlib import sha256
import json
from math import isclose
from pathlib import Path

from etg_gym.distance_penalty import extra_reward, multiplier, source_distance
from etg_gym.proximity import proximity
from scripts.adr190_train import gae


def episode(path):
    entry = json.loads(path.read_text())
    folder = path.parent/str(entry["attempt"])
    row = entry["row"]
    def read(name, key):
        blob = (folder/name).read_bytes()
        if sha256(blob).hexdigest()!=row[key]:
            raise ValueError("evidence drift")
        return blob
    live = json.loads(read("live.json","record"))
    frames = {f["seq"]:f for line in read("wire.jsonl","wire").splitlines()
              if (p:=json.loads(line))["kind"]=="recv" and (f:=p["raw"])["seq"]>=row["first"]}
    receipts = {}
    for rec in live["incidents"]:
        if rec["seq"] in receipts:
            raise ValueError("duplicate step")
        receipts[rec["seq"]] = rec["losses"]
    actions, facts, cases = [], [], []
    seen = set()
    for seq,a,r,decision in live["trace"]:
        f = frames[seq-1]
        if decision is not None:
            actions.append(dict(reward=0., v=decision[0], debit=0.))
            gun = any((e.get("gun") or {}).get("prefire") for e in f["room"]["enemies"])
            facts.append(dict(seq=seq-1, t=f["time"], action=a,
                              warning=bool(gun and not f["projectiles"]["count"])))
        actions[-1]["reward"] += r
        losses = receipts.pop(seq,[])
        if not isclose(sum(z["amount"] for z in losses),f["player"]["hp"]-frames[seq]["player"]["hp"]):
            raise ValueError("receipt mismatch")
        for loss in losses:
            key = (seq,loss["call"])
            if key in seen:
                raise ValueError("duplicate payment")
            seen.add(key)
            src = loss.get("source") or {}
            d = source_distance(f,src)
            near = proximity(f).distance
            debit = extra_reward(f,loss)
            actions[-1]["debit"] += debit
            fact = facts[-1]
            prior = [z["seq"] for z in facts if z["warning"] and z["action"]==0
                     and 0 < frames[seq]["time"]-z["t"] <= 1.000001]
            cases.append(dict(**fact,receipt=seq,kind=src.get("kind"),distance=d,nearest=near,
                              amount=loss["amount"],extra=debit,prior_warning_stops=prior,
                              nearest_extra=-loss["amount"]*(multiplier(near)-1.),
                              mode="roll" if fact["action"]>=9 else "walk" if fact["action"] else "stop"))
    if (row["death"] or len(actions)!=row["decisions"] or any(receipts.values())
            or sum(z["amount"] for z in cases)!=row["damage"]
            or not isclose(sum(a["reward"] for a in actions),6.-row["damage"],abs_tol=1e-6)):
        raise ValueError("episode mismatch")
    shaped = [dict(a,reward=a["reward"]+a["debit"]) for a in actions]
    delta = [b[0]-a[0] for a,b in zip(gae(actions),gae(shaped))]
    if max(delta)>1.e-9 or not isclose(gae(shaped)[0][1]-gae(actions)[0][1],
                                    sum(z["extra"] for z in cases),abs_tol=1e-7):
        raise ValueError("advantage mismatch")
    return cases, [dv for dv,z in zip(delta,facts) if z["warning"] and z["action"]==0]


def main():
    out = {}
    for phase,n in (("eval",3),("train",12)):
        rows, shifts = [], []
        for arm in "ABC":
            root = Path("artifacts")/("adr210_init" if arm=="A" else "adr211_explore")
            paths = sorted((root/"run01"/arm/phase).glob("*/accepted.json"))
            if len(paths)!=n:
                raise ValueError("missing episodes")
            for p in paths:
                cases,dv = episode(p)
                rows.extend(dict(z,file=str(p)) for z in cases)
                shifts.extend(dv)
        paid = [z for z in rows if z["extra"]<0]
        stats = dict(losses=len(rows), paid=len(paid), by_action=Counter(z["mode"] for z in paid),
                     by_source=Counter(z["kind"] for z in paid), extra=sum(z["extra"] for z in paid),
                     nearest=sum(z["nearest_extra"]<0 for z in rows),
                     nearest_only=sum(z["nearest_extra"]<0 and not z["extra"] for z in rows),
                     nearest_stronger=sum(z["nearest_extra"]<z["extra"]-1.e-8 for z in rows),
                     direct_warning_stop=sum(z["warning"] and z["mode"]=="stop" for z in paid),
                     prior_warning_stop=sum(bool(z["prior_warning_stops"]) for z in paid),
                     warning_stops=len(shifts),max_warning_adv_drop=-min(shifts))
        print(phase,stats)
        out[phase]=dict(stats=stats,rows=rows)
    path=Path("artifacts/adr214_distance/report.json")
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        if json.loads(path.read_text())!=out:
            raise ValueError("changed evidence")
    else:
        path.write_text(json.dumps(out,indent=2,allow_nan=False),encoding="utf8")


if __name__=="__main__":
    main()
