"""Offline, fixed policy recordings. Separate actual trajectories from alternatives."""
from collections import Counter
import json
from pathlib import Path
from hashlib import sha256

import numpy as np
from etg_gym.action_proximity import predict_proximity
from etg_gym.proximity import proximity
from etg_gym.roll_prediction import DURATION, TIMES


def compare(c, name, distance, observed):
    alert, truth = distance <= 2., observed <= 2.
    key = ("tp" if truth else "fp") if alert else ("fn" if truth else "tn")
    c[name+"_"+key] += 1
    c[name+"_error"] += float(abs(distance-observed))


def episode(meta, short=False):
    entry = json.loads(meta.read_text())
    row = entry["row"]
    folder = meta.parent/str(entry["attempt"])
    def data(name, field):
        blob = (folder/name).read_bytes()
        if sha256(blob).hexdigest()!=row[field]:
            raise ValueError("evidence drift")
        return blob
    live = json.loads(data("live.json","record"))
    trace = live["trace"]
    frames = [r for line in data("wire.jsonl","wire").splitlines()
              if (packet:=json.loads(line))["kind"]=="recv" and
              (r:=packet["raw"])["seq"]>=row["first"]]
    if len(frames)!=len(trace)+1 or row["death"]:
        raise ValueError("partial run")
    t = np.array([r["time"] for r in frames])
    actual = np.array([proximity(r).distance for r in frames])
    losses = {e["seq"]:loss["source"] for e in live["incidents"] for loss in e["losses"]}
    if len(losses)*.5!=row["damage"] or np.any(np.diff(t)<=0):
        raise ValueError("bad clock or health")
    counts = Counter()
    cases = []
    available = 0
    for i,(q,a,_,decision) in enumerate(trace):
        f = frames[i]
        if q!=f["seq"]+1 or q!=frames[i+1]["seq"]:
            raise ValueError("wrong snapshot")
        if decision is None:
            continue
        if short and not 1 <= a <= 8:
            continue
        horizon = TIMES[4] if short else DURATION
        pred = predict_proximity(f, horizon=horizon)
        if abs(pred.nearest[0,0]-actual[i])>1e-8:
            raise ValueError("current distance mismatch")
        counts["decisions"] += 1
        warning = not f["projectiles"]["count"] and any(
            (e.get("gun") or {}).get("prefire") for e in f["room"]["enemies"])
        if warning:
            counts["warning"] += 1
            counts["warning_stop"] += int(a==0)
            counts["warning_near"] += int(actual[i]<=2)
            counts["warning_stop_future_near"] += int(pred.nearest[0,1]<=2)
        if a>=9:
            kind = "roll"
            j = i+1
            while j<len(trace) and trace[j][3] is None:
                j += 1
            if frames[j]["player"]["rolling"]:
                counts["cut_roll"] += 1
                continue
            for k in range(i+1,j+1):
                src = losses.get(frames[k]["seq"])
                if src and src["kind"]=="enemy_body_contact":
                    owners = [e["actor_id"] for e in f["room"]["enemies"]]
                    victim = owners.index(src["actor"])
                    cases.append(dict(start=f["seq"], receipt=frames[k]["seq"], action=a,
                                      source_distances=pred.distances[a,victim].tolist(),
                                      different=bool(victim!=pred.distances[a,:,0].argmin()),
                                      nearest=pred.nearest[a].tolist()))
        else:
            if i<available:
                continue
            j = int(np.searchsorted(t,t[i]+horizon))
            if j>=len(frames) or any(z[1]!=a or z[3] is None for z in trace[i:j]):
                continue
            available = j
            kind = "stop" if a==0 else "walk"
        c = Counter()
        c["n"] += 1
        end = actual[j]
        path = actual[i:j+1].min()
        now, closest, finish = pred.nearest[a]
        compare(c,"now_path",now,path)
        compare(c,"path",closest,path)
        compare(c,"now_end",now,end)
        compare(c,"end",finish,end)
        c["end_only_missed"] += int(path<=2 and finish>2 and closest<=2)
        c["new_near"] += int(path<=2 and now>2)
        c["new_detected"] += int(path<=2 and now>2 and closest<=2)
        c["elapsed"] += float(t[j]-t[i])
        counts.update({kind+"_"+k:v for k,v in c.items()})
    if not short and (counts["decisions"]!=row["decisions"] or
                      counts["roll_n"]+counts["cut_roll"]!=row["rolls"]):
        raise ValueError("decision or lock mismatch")
    return dict(counts=counts, roll_contact=cases)


def main(short=False):
    output = {}
    for phase,n in (("eval",3),("train",12)):
        total = Counter()
        details = {}
        for arm in "ABC":
            root = Path("artifacts")/("adr210_init" if arm=="A" else "adr211_explore")
            paths = sorted((root/"run01"/arm/phase).glob("*/accepted.json"))
            if len(paths)!=n:
                raise ValueError("missing evidence")
            for p in paths:
                result = episode(p, short)
                details[str(p)] = result
                total.update(result["counts"])
        output[phase] = dict(total=total, details=details)
        print(phase,dict(total),flush=True)
    path = Path("artifacts/adr213_action_proximity")/("walk.json" if short else "report.json")
    path.parent.mkdir(exist_ok=True)
    if path.exists():
        if output!=json.loads(path.read_text()):
            raise ValueError("changed results")
    else:
        path.write_text(json.dumps(output,indent=2,allow_nan=False),encoding="utf8")


if __name__=="__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--short", action="store_true")
    main(parser.parse_args().short)
