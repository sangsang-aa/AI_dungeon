"""Offline ADR-182 replay. Reference results are consulted only after scoring."""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from etg_gym.course_obs import VERSION, check_action, pack, snapshot
from scripts.adr177_curriculum import Ack, Score, Task, replay as survival
from scripts.adr179_single_shot import require
from scripts import adr182_routes as routes

SOURCE = Path("artifacts/adr182_routes/live04")
PARTS = ("prior", "second", "setup", "wire")


def verify(folder):
    saved = json.loads((folder/"report.json").read_bytes())
    files = [folder/(name+".jsonl") for name in PARTS]
    data = [path.read_bytes() for path in files]
    hashes = [sha256(b).hexdigest() for b in data]
    require(saved["source"] == "live" and hashes[-1] == saved["sha256"], "source changed")
    xs = routes.calibrate()
    prior = routes.recover(data[0], xs)
    prior = routes.recover_second(data[1], xs, prior)
    prior = routes.recover_setup(data[2], prior)
    reference = routes.replay(files[-1], xs, prior)
    require(reference == saved["result"], "reference mismatch")
    return data, hashes, reference["rows"]


def episodes(data):
    for part, payload in zip(PARTS, data, strict=True):
        episode = []
        sent = None
        for line in payload.splitlines():
            record = json.loads(line)
            if "send" in record:
                sent = record["send"]
                continue
            raw = record["recv"]
            if not raw.get("course", {}).get("fire"):
                if episode:
                    yield part, episode
                    episode = []
                continue
            require(sent and raw["last_action_seq"] == sent["seq"], "action alignment")
            require(bool(sent.get("wall_fire")) == (not episode), "invalid start")
            episode.append((sent, raw))
            sent = None
        if episode:
            yield part, episode


class Course:
    """One verified downward row per crossing. Only feed ACKs already received."""
    def __init__(self, task, count):
        self.score = Score(task)
        self.count = count
        self.lock = self.button = self.roll_id = 0
        self.gap = self.action_seq = self.boundary = None
        self.hp = 3.
        self.events = {}
        self.exited = False
        self.live = None

    def feed(self, sent, raw):
        state = snapshot(raw)
        seq, c = raw["seq"], raw["course"]
        boundary = (raw["reset_ack_seq"], c["fire"], c["frame"], raw["events"]["death_count"],
                    raw["room"]["base_x"], raw["room"]["base_y"], frozenset(c["ids"]))
        live = {s["course_id"] for s in raw["projectiles"]["items"]}
        if (len(c["ids"]) != self.count or len(boundary[-1]) != self.count
                or not live <= boundary[-1] or self.live is not None and not live <= self.live):
            raise ValueError("course identity mismatch")
        if self.boundary is None:
            self.boundary = boundary
            if (state.invulnerable or state.rolling or state.hp != 3 or sent["roll"]
                    or len(state.shots) != self.count or (c["fire"] != sent["seq"]
                    and not (self.count == 0 and self.score.task.kind == "reach"
                             and not c["fire"] and sent.get("reset") == 1
                             and sent["seq"] == raw["reset_ack_seq"]))):
                raise ValueError("unclean first frame")
        if (not raw["reset_ok"] or c["failed"] or boundary != self.boundary
                or c["reset"] != boundary[0] or sent["seq"] != raw["last_action_seq"]
                or self.action_seq is not None and sent["seq"] != self.action_seq+1):
            raise ValueError("course or ACK boundary")
        move, button = sent["move"], sent["roll"]
        check_action(move, button, self.lock, self.button)
        if (raw["events"]["roll"]["id"] != self.roll_id+button
                or button and not state.rolling or state.rolling and not (self.lock or button)):
            raise ValueError("roll confirmation")
        if button:
            self.events.setdefault("launch", seq)
        if self.lock and not state.rolling:
            self.events.setdefault("land", seq)
        damage = self.hp-state.hp
        if damage:
            self.events.setdefault("hit", seq)
        cross = self.score.task.kind == "cross"
        if cross:
            if not self.count:
                raise ValueError("missing row")
            if state.shots:
                missing = self.count - len(state.shots)
                if self.exited or missing > int(state.hp < 3):
                    raise ValueError("unexplained loss or reappearance")
                ys = [s[1] for s in state.shots]
                gap = (min(ys)+max(ys))/2
                if max(ys)-min(ys) > .07 or any(s[3] >= 0 for s in state.shots):
                    raise ValueError("invalid downward row")
                if self.gap is None and gap <= 0:
                    raise ValueError("row already passed")
                if self.gap is not None and self.gap > 0 >= gap:
                    self.events.setdefault("line", seq)
                self.gap = gap
            elif ("line" not in self.events or self.lock or state.rolling
                  or not self.exited and self.last_y+self.vy*(raw["time"]-self.score.prev.time) > 2.125+.07):
                raise ValueError("premature row loss")
            else:
                self.exited = True
            if state.shots:
                self.last_y, self.vy = state.pos[1]+gap, state.shots[0][3]
        ack = Ack(str(boundary[:3]), seq, raw["time"], state.pos, move, state.rolling,
                  damage, state.hp == 0, tuple(c["ids"]), bool(state.shots))
        goal = self.score.feed(ack)
        self.hp, self.action_seq = state.hp, sent["seq"]
        self.live = live
        self.lock, self.button = move if state.rolling else 0, button
        self.roll_id += button
        if cross and self.score.end in ("arrived_clean", "arrived_hurt") and (
                "line" not in self.events or self.gap >= -.5):
            raise ValueError("arrival before crossing")
        return pack(state, goal, self.lock, button)


def replay(folder=SOURCE):
    data, hashes, reference = verify(folder)
    rows, excluded, trace = [], [], []
    for part, episode in episodes(data):
        run = Course(Task("cross", routes.GOAL, routes.LIMIT), 27)
        frames = []
        for sent, raw in episode:
            try:
                obs = run.feed(sent, raw)
            except ValueError as exc:
                if part != "setup" or str(exc) != "invalid body velocity" or len(episode) != 1:
                    raise
                excluded.append(dict(seq=raw["seq"], reason=str(exc)))
                break
            frames.append(dict(seq=raw["seq"], gap=run.gap if not run.exited else None,
                               count=int(obs["shots"][:, 0].sum()), hold=round(float(obs["goal"][5]), 5),
                               observation={k:v.tolist() for k,v in obs.items()}))
        if not frames:
            continue
        if not run.score.end:
            require(run.lock and part == "prior", "unexpected incomplete course")
            excluded.append(dict(seq=frames[-1]["seq"], reason="missing landing"))
            continue
        first, last = frames[0]["seq"], frames[-1]["seq"]
        row = dict(first=first, last=last, end=run.score.finish(), damage=run.score.damage,
                   events=run.events, frames=len(frames))
        rows.append(row)
        trace.extend(frames)
    require([e["seq"] for e in excluded] == [136, 242], "wrong exclusions")
    for row, ref in zip(rows, reference, strict=True):
        require(all(row[k] == ref[k] for k in ("first","last","end","damage"))
                and row["events"] == {k:v for k,v in ref["events"].items()
                                      if k in ("line","launch","land","hit")}, "score drift")
        frames = [f for f in trace if row["first"] <= f["seq"] <= row["last"]]
        before = frames[ref["events"]["decision"]-row["first"]]
        require(before["count"] == 27 and before["gap"] == ref["events"]["gap"]
                and before["observation"]["goal"][2] > 0 and before["observation"]["goal"][6] == 0
                and frames[-1]["hold"] == 1, "wrong pre-action or terminal observation")
        approach = [f["gap"] for f in frames if f["seq"] <= row["events"]["line"]]
        require(all(a>b for a,b in zip(approach, approach[1:])), "missing approach")
        row.update(decision=before["seq"], gap=before["gap"], mode=ref["mode"])
    outcomes = Counter(r["end"] for r in rows)
    require(outcomes == {"arrived_clean":3, "arrived_hurt":6}, "unexpected outcomes")
    by_seq = {f["seq"]: f["observation"] for f in trace}
    require(by_seq[209] == by_seq[325] and by_seq[209]["shots"][15][2] * 20 > 2.24
            and by_seq[210]["player"][3] == 1 and by_seq[326]["player"][3] == 0,
            "paired observations differ or actions misaligned")
    require(all(by_seq[i]["goal"][5] == 0 for i in range(219, 238))
            and by_seq[240]["goal"][5] == 1, "premature hold credit")
    old = survival()
    require(old["outcomes"] == {"incomplete":24}, "survival replay")
    return dict(version=VERSION, inputs=dict(zip(PARTS, hashes)), frames=len(trace),
                identical_before_action=[209,325], correction=dict(landing=219,hold_start=237,end=240),
                decisions=len(trace)-len(rows), outcomes=outcomes, excluded=excluded,
                rows=rows, survival={k:v for k,v in old.items() if k!="episodes"}), trace


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=False)
    result, trace = replay()
    (out/"frames.jsonl").write_text("".join(json.dumps(f)+"\n" for f in trace), encoding="utf8")
    (out/"report.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    print(result)
