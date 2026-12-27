"""Frozen deterministic course evaluation. Replay only unless --live is specified."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

import torch

from etg_gym.course_policy import Policy, RowPolicy, decode
from scripts.adr179_single_shot import Recording, Replay, require
from scripts.adr181_wall_probe import WallSession, LOG, wait_for_pause, measure
from scripts.adr182_routes import GOAL, LIMIT
from scripts.adr183_course_obs import Course, Task


class EvalSession(WallSession):
    active = False

    def validate(self, raw, reset, red=False):
        if not self.active:
            return super().validate(raw, reset, red)
        room = raw["room"]
        require(self.base == (room["base_x"],room["base_y"]) and raw["frame"]>self.frame
                and raw["reset_ack_seq"]==reset and raw["course"]["version"]==2, "wrong frame")
        self.frame = raw["frame"]


def trial(s, net, wall, cleanup):
    rejected = []
    for attempt in range(4):
        start = s.start_wall(cleanup)
        raw = s.step(wall_fire=True) if wall else start
        if not wall or not all(q["body"] == [0,0] for q in raw["shot_probe"]["current"]["shots"]):
            break
        c = raw["course"]
        require(raw["frame"] == c["frame"]+1, "unexplained stationary row")
        rejected.append(raw["seq"])
        cleanup = dict(reset=s.reset, fire=c["fire"], ids=c["ids"], disconnect=False,
                       removed=27, remaining=0)
    else:
        raise RuntimeError("repeated stationary launches")
    sent = dict(seq=s.seq, move=0, roll=0, reset=int(not wall))
    course = Course(Task("cross" if wall else "reach", GOAL, LIMIT), 27 if wall else 0)
    ids = raw["course"]["ids"]
    probes = {}
    if wall:
        _, pids, margin = measure(raw, ids)
        require(margin>0 and raw["course"]["frame"]>start["frame"],"wall geometry")
        probes = dict(zip(ids,pids))
    first = raw["seq"]
    actions = []
    crossing, matched, launch_gap = None, False, None
    s.active = True
    for _ in range(100):
        obs = course.feed(sent,raw)
        event, c, probe = raw["events"]["roll"], raw["course"], raw["shot_probe"]
        require(not event["contact"] and bool(c["hits"]) == (course.hp<3), "unexpected damage")
        if sent["roll"]:
            require(probe["launch"] and event["vulnerable"],"missing launch")
        if c["crossings"] and crossing is None:
            require(wall and course.lock and event["crossed"]
                    and {probes[k] for k in c["crossings"]} == set(probe["crossed"]),
                    "unverified protected crossing")
            crossing = raw["seq"]
            matched = event["matched"]
        if course.score.end:
            break
        dist = net.distribution(obs)
        a = int(dist.probs.argmax())
        move, button = decode(a)
        if button:
            launch_gap = course.gap
        actions.append(dict(seq=raw["seq"],action=a,p=round(float(dist.probs[a]),6),
                            gap=course.gap,lock=course.lock))
        sent = dict(seq=s.seq+1,move=move,roll=button)
        raw = s.step(move=move,roll=button)
    require(course.score.end is not None, "step limit")
    s.active = False
    e = course.events
    clean = course.score.end=="arrived_clean"
    success = clean and (course.roll_id==1 and crossing is not None
                         and e["launch"]<=crossing<e["land"] and e["launch"]<=e["line"]<e["land"]
                         if wall else course.roll_id==0)
    proof = dict(reset=s.reset, fire=c["fire"], ids=ids, disconnect=False,
                 removed=raw["projectiles"]["count"], remaining=0) if wall else None
    return dict(wall=wall,first=first,last=raw["seq"],success=success,rolls=course.roll_id,
                rejected_before_movement=rejected,
                end=course.score.end,damage=course.score.damage,events=e,crossing=crossing,
                matched=matched,launch_gap=launch_gap,actions=actions),proof


def run(wire,net,log=None):
    s = EvalSession(wire)
    rows, cleanup = [], None
    for wall in [True]*10+[False]*3:
        row,cleanup = trial(s,net,wall,cleanup)
        rows.append(row)
        if log:
            print(json.dumps(row), file=log,flush=True)
            print({k:v for k,v in row.items() if k!="actions"},flush=True)
    s.start_wall(cleanup)
    red = s.start(red=True)
    return dict(rows=rows,wall=sum(r["success"] for r in rows[:10]),
                empty=sum(r["success"] for r in rows[10:]),red=red["seq"],max_dt=s.max_dt)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("model",type=Path)
    parser.add_argument("folder",type=Path)
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    torch.set_num_threads(1)
    checkpoint = torch.load(args.model,weights_only=True)
    family = checkpoint.get("policy","legacy")
    net = {"legacy":Policy,"row-v1":RowPolicy}[family]().eval()
    net.load_state_dict(checkpoint["net"])
    net.requires_grad_(False)
    out = args.folder
    path = out/"wire.jsonl"
    if args.live:
        out.mkdir(parents=True,exist_ok=False)
        offset = LOG.stat().st_size
        with path.open("x") as stream, (out/"results.jsonl").open("x") as log:
            wire = Recording(stream)
            try:
                wire.connect(retries=1)
                live = run(wire,net,log)
            finally:
                wire.close()
        wait_for_pause(offset)
        (out/"plugin.log").write_bytes(LOG.read_bytes()[offset:])
    with path.open() as stream:
        wire = Replay(stream)
        result = run(wire,net)
        require(next(wire.rows,None) is None,"extra records")
    report = dict(iteration=checkpoint["iteration"],model=sha256(args.model.read_bytes()).hexdigest(),
                  wire=sha256(path.read_bytes()).hexdigest(),result=result)
    saved = out/"report.json"
    if args.live:
        require(result==live,"replay drift")
        saved.write_text(json.dumps(report,indent=2))
    require(json.loads(saved.read_bytes())==report, "report drift")
    print("verified", {k:v for k,v in result.items() if k!="rows"})


if __name__=="__main__":
    main()
