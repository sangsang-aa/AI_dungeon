"""Offline exposure audit. Uses only ADR-211 and its historical A control."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from etg_gym.proximity import proximity


def windows(frames, end):
    until = float("-inf")
    for f in frames:
        if f["t"] + 1 > end + 1e-6:
            break
        if f["t"] >= until - 1e-6:
            yield f
            until = f["t"] + 1


def summarize(frames, end, losses):
    out = Counter(losses=len(losses))
    for name, test in (("all", lambda f: True), ("stop", lambda f: f["stop"]),
                       ("empty_stop", lambda f: f["stop"] and f["empty"])):
        selected = [f for f in frames if test(f)]
        for risk in (True, False):
            key = name + ("_near" if risk else "_far")
            for f in windows((f for f in selected if f["near"]==risk), end):
                out[key] += 1
                out[key+"_hit"] += int(any(f["t"] < t <= f["t"]+1+1e-6 for t in losses))
        out[name+"_covered"] = sum(any(f["near"] and 0 < t-f["t"] <= 1.000001
                                       for f in selected) for t in losses)
    return out


def episode(meta):
    m = json.loads(meta.read_text())
    folder = meta.parent/str(m["attempt"])
    row = m["row"]
    def load(name, field):
        data = (folder/name).read_bytes()
        if sha256(data).hexdigest() != row[field]:
            raise ValueError("record drift")
        return data
    trace = json.loads(load("live.json", "record"))["trace"]
    raw = {v["seq"]:v for line in load("wire.jsonl", "wire").splitlines()
           if (r:=json.loads(line))["kind"]=="recv" and (v:=r["raw"])["seq"]>=row["first"]}
    if row["death"] or len(trace)!=row["steps"] or len(raw)!=len(trace)+1:
        raise ValueError("incomplete episode")
    frames, losses = [], []
    for seq, action, _, decision in trace:
        now, after = raw[seq-1], raw[seq]
        if now["player"]["hp"] > after["player"]["hp"]:
            losses.append(after["time"])
        if decision is not None and not now["player"]["invuln"]:
            frames.append(dict(t=now["time"], near=proximity(now).high,
                               stop=action==0, empty=not now["projectiles"]["count"]))
    if len(losses)*.5!=row["damage"]:
        raise ValueError("health mismatch")
    return summarize(frames,raw[row["last"]]["time"],losses)


def main():
    output = {}
    for phase,n in (("eval",3),("train",12)):
        total = Counter()
        details = {}
        for group in "ABC":
            root = Path("artifacts")/("adr210_init" if group=="A" else "adr211_explore")
            files = sorted((root/"run01"/group/phase).glob("*/accepted.json"))
            if len(files)!=n:
                raise ValueError("missing records")
            for p in files:
                details[str(p)] = episode(p)
                total.update(details[str(p)])
        output[phase] = dict(total=total, details=details)
        print(phase,dict(total))
    folder = Path("artifacts/adr212_proximity")
    folder.mkdir(exist_ok=True)
    path = folder/"report.json"
    if path.exists():
        if json.loads(path.read_text())!=output:
            raise ValueError("changed result")
    else:
        path.write_text(json.dumps(output,indent=2),encoding="utf8")


if __name__=="__main__":
    main()
