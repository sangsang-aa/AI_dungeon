"""ADR-177 offline scoring prototype. No game, trainer or reward dependencies."""
import argparse
import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path("artifacts/adr173_direction/check_20261226/run")
EPS = 1e-8


@dataclass(frozen=True)
class Task:
    kind: str
    goal: tuple[float, float] | None
    limit: float = 60.
    radius: float = .75

    def __post_init__(self):
        if self.kind not in ("reach", "evade", "cross", "choice", "survive"):
            raise ValueError("unknown task")
        if (self.kind == "survive") != (self.goal is None):
            raise ValueError("only survival has no goal")
        if self.goal is not None and (len(self.goal) != 2 or
                                      not all(0 <= v <= 20 for v in self.goal)):
            raise ValueError("invalid goal")
        if not all(math.isfinite(v) and v > 0 for v in (self.limit, self.radius)):
            raise ValueError("invalid limits")


@dataclass(frozen=True)
class Ack:
    episode: str
    seq: int
    time: float
    pos: tuple[float, float]
    move: int
    rolling: bool
    damage: float
    dead: bool
    # None means a required sensor failed. Empty means verified empty.
    hazards: tuple | None
    active: bool = False


class Score:
    def __init__(self, task):
        self.task = task
        self.prev = None
        self.end = None
        self.damage = 0.
        self.seen = False
        self.since = None

    def feed(self, ack):
        if self.end is not None:
            raise ValueError("already ended")
        p, task = self.prev, self.task
        if p and (ack.episode != p.episode or ack.seq != p.seq+1
                  or not 0 < ack.time-p.time <= .2+EPS):
            raise ValueError("invalid boundary, ACK or clock")
        if (ack.hazards is None or (task.kind == "cross" or ack.active) and not ack.hazards
                or ack.move not in range(9) or len(ack.pos)!=2
                or not all(0 <= v <= 20 for v in ack.pos)
                or not math.isfinite(ack.time) or not math.isfinite(ack.damage)
                or ack.damage < 0):
            raise ValueError("invalid telemetry")
        if p is None:
            if ack.dead or ack.damage or ack.rolling or ack.move:
                raise ValueError("unclean reset")
            if task.goal is not None and math.dist(ack.pos, task.goal) <= task.radius+EPS:
                raise ValueError("spawn inside goal")
            self.start = ack.time
        elapsed = ack.time-self.start
        self.damage += ack.damage
        self.seen |= ack.active and elapsed <= task.limit+EPS
        dx, dy, hold = 0., 0., 0.
        if task.goal is not None:
            dx, dy = (g-v for g,v in zip(task.goal,ack.pos))
            steady = (p is not None and not ack.rolling and ack.move==0
                      and math.dist(ack.pos,p.pos)<=.05+EPS
                      and math.hypot(dx,dy)<=task.radius+EPS)
            if not steady:
                self.since = None
            elif self.since is None:
                self.since = ack.time
            hold = 0. if self.since is None else min(1., (ack.time-self.since)/.2)
        if ack.dead:
            self.end = "death"
        elif task.kind == "survive":
            if elapsed+EPS >= task.limit:
                self.end = "survived"
        elif hold >= 1-EPS and elapsed <= task.limit+EPS:
            self.end = "arrived_hurt" if self.damage else "arrived_clean"
        elif elapsed+EPS >= task.limit:
            self.end = "timeout"
        if self.end and task.kind == "cross" and not self.seen:
            self.end = "invalid_inactive"
        self.prev = ack
        return (int(task.goal is not None), dx/20, dy/20,
                task.radius/20 if task.goal else 0., max(0.,1-elapsed/task.limit),
                hold, int(self.damage>0))

    def finish(self):
        return self.end or "incomplete"


def replay():
    manifest = json.loads((ROOT/"final.json").read_bytes())
    if len(manifest) != 24:
        raise ValueError("incomplete run")
    results = {}
    for key, run in manifest.items():
        folder = ROOT/key/str(run["attempt"])
        payload = (folder/"episode.jsonl").read_bytes()
        saved = json.loads((folder/"accepted.json").read_bytes())
        if hashlib.sha256(payload).hexdigest()!=saved["files"]["episode.jsonl"]:
            raise ValueError("hash mismatch")
        score = Score(Task("survive", None))
        lines = payload.splitlines()
        for line in lines:
            row = json.loads(line)
            raw, info = row["raw"], row["info"]
            player, room = raw["player"], raw["room"]
            if row["seq"] != raw["last_action_seq"] or row["seq"] != info["last_action_seq"]:
                raise ValueError("ack mismatch")
            pos = (player["x"]-room["base_x"], player["y"]-room["base_y"])
            vec = score.feed(Ack(key,row["seq"],info["game_time"],pos,
                             info.get("effective_move",0),player["rolling"],info["damage_taken"],
                             bool(info["death_delta"]),tuple(raw["projectiles"]["items"])))
            if vec[:4] != (0,0,0,0):
                raise ValueError("goal leak")
        stats = run["stats"]
        if (len(lines)-1 != stats["steps"] or score.damage != stats["damage"]
                or score.finish()!="incomplete" or stats["end"]!="timeout"):
            raise ValueError("replay mismatch")
        results[key] = dict(steps=len(lines)-1, damage=score.damage, end=score.finish(),
                            elapsed=round(score.prev.time-score.start,4))
    return dict(episodes=results, outcomes=Counter(r["end"] for r in results.values()),
                steps=sum(r["steps"] for r in results.values()),
                damage=sum(r["damage"] for r in results.values()))


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=False)
    result = replay()
    (out/"report.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    print({k:v for k,v in result.items() if k!="episodes"})
