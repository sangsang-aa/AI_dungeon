"""Compare the stationary-player test to shots actually crossed, with no reward changes."""
import argparse
from collections import defaultdict
from pathlib import Path

import numpy as np

from scripts.adr151_physics import describe
from scripts.adr152_audit import candidate, entry_time, vector
from scripts.adr152_probe import rp


def classify(launch, crossed):
    by_id = {s["id"]: s for s in launch["shots"]}
    times = {str(i): entry_time(launch["player"], by_id[i]["box"], candidate(by_id[i]))
             for i in crossed if i in by_id}
    soonest = min((t for t in times.values() if t is not None), default=None)
    assert soonest is None or soonest > .4
    missing = sorted(set(crossed)-by_id.keys())
    reason = "later" if soonest is not None else "unresolved" if missing else "miss"
    return dict(reason=reason, first_s=soonest, times=times, missing=missing)


def inspect(root, report):
    result = {}
    for name in ("kin", "red", "mixed"):
        group = report["results"][name]
        path, = (root/name).glob("*/summary.json")
        wire = path.with_name("wire.jsonl")
        assert rp.sha256(wire) == group["summary"]["wire"]
        steps = [e["raw"] for e in rp.read_rows(wire) if e["kind"] == "recv"][-group["summary"]["steps"]:]
        shots, errors = defaultdict(list), defaultdict(list)
        for step, raw in enumerate(steps, 1):
            frame = raw["shot_probe"]["current"]
            for s, item in zip(frame["shots"], raw["projectiles"]["items"], strict=True):
                track = shots[s["id"]]
                if track:
                    assert track[-1][0]+1 == step
                track.append((step, frame["time"], s, item))
        for track in shots.values():
            for (_, t, s, item), (_, end, other, _) in zip(track, track[6:]):
                delta = vector(other["box"], 0)-vector(s["box"], 0)
                emitted = np.array([item["vx"], item["vy"]])
                kind = "script" if s["scripted"] else "ordinary"
                for key, v in (("nominal", vector(s, "nominal")), ("wire", emitted)):
                    errors[kind+"_"+key].append(float(np.linalg.norm(delta-v*(end-t))))
        events = []
        for event in group["events"]:
            if event["idle_cross"]:
                step = event["step"]
                raw = steps[step-1]
                launch = raw["shot_probe"]["launch"]
                assert launch and raw["events"]["roll"]["vulnerable"]
                verdict = classify(launch, event["crossed"])
                # Later samples are only for diagnosis. They never alter the launch label.
                later = {}
                for sid in verdict["missing"]:
                    if sid not in shots:
                        continue
                    first_step, t, s, _ = shots[sid][0]
                    if first_step > step:
                        eta = entry_time(launch["player"], s["box"], candidate(s))
                        later[str(sid)] = dict(first_step=first_step, delay_s=t-launch["time"],
                                               from_first_s=eta)
                events.append(dict(step=step, clean=event["clean"], later_samples=later, **verdict))
        result[name] = dict(idle_cross=events, box_six={k: describe(v) for k, v in errors.items()})
        print(name, [(e["step"], e["reason"], e["first_s"], e["clean"]) for e in events])
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve().is_relative_to(args.root.resolve()):
        parser.error("Choose a new file outside the input directory")
    rp.save_new_json(args.output, dict(report=rp.sha256(args.report), script=rp.sha256(Path(__file__)),
                                      results=inspect(args.root, rp.load_json(args.report))))
