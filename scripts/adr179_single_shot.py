"""ADR-179. Replay by default. --live uses one TCP session and no policy."""
import argparse
import json
import math
from pathlib import Path

from etg_gym.env import DT_CAP, TWO_RED_ROSTER
from etg_gym.course_ipc import CourseClient
from etg_gym.ipc import check_shot_velocity


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def validate(raw, reset, red=False):
    check_shot_velocity(raw, 1)
    room, shots, p = raw["room"], raw["projectiles"], raw["player"]
    require(raw["reset_ok"] is True and raw["reset_ack_seq"] == reset, "bad reset ack")
    require(room["fixed"] is True and room["escape_count"] == 0
            and room["dims_x"] == room["dims_y"] == 20, "bad room")
    require(p["max_hp"] == 3 and type(p["rolling"]) is bool and type(p["invuln"]) is bool,
            "invalid player")
    roll = raw["events"]["roll"]
    if red:
        require("course" not in raw and "shot_probe" not in raw and room["all"] == 2
                and tuple(e["guid"] for e in room["enemies"]) == TWO_RED_ROSTER, "bad roster")
        require(shots["count"] == shots["enemy"] == 0 and shots["items"] == []
                and roll["id"] == 0, "dirty roster reset")
        return
    require(room["all"] == room["clear"] == 0 and room["enemies"] == [], "not empty")
    c, probe = raw["course"], raw["shot_probe"]
    require(c["version"] == 1 and c["reset"] == reset and c["failed"] is False
            and type(c["hit"]) is bool and type(c["cross"]) is bool, "course failure")
    items = shots["items"]
    require(shots["enemy"] == 0 and len(items) == shots["count"] <= 1
            and len(probe["current"]["shots"]) == len(items), "shot count")
    if not c["fire"]:
        require(c["fire"] == c["id"] == 0 and not items and not c["hit"] and not c["cross"]
                and roll["id"] == 0 and probe["crossed"] == [], "dirty course reset")
    if items:
        s = items[0]
        diagnostic = probe["current"]["shots"][0]
        require(s["course_id"] == c["id"] != 0 and diagnostic["owner"] == ""
                and diagnostic["scripted"] is False, "wrong source")
        require(abs(s["vx"]) < .01 and abs(s["vy"] + 5) < .01
                and math.isfinite(s["x"]) and math.isfinite(s["y"]), "wrong velocity")


class Session:
    validate = staticmethod(validate)

    def __init__(self, wire):
        self.wire = wire
        self.prev = None
        self.reset = self.seq = self.waits = 0
        self.max_dt = 0.

    def receive(self, seq, reset, red=False):
        for _ in range(100):
            raw = self.wire.recv_obs()
            ack = raw["last_action_seq"]
            if self.prev is None and ack == -1:
                continue
            if self.prev is not None:
                dt = raw["time"] - self.prev["time"]
                require(raw["seq"] == self.prev["seq"] + 1 and 0 < dt <= DT_CAP + 1e-9,
                        f"clock or sequence gap at {raw['seq']}, dt={dt}")
                self.max_dt = max(dt, self.max_dt)
            self.prev = raw
            if ack != seq:
                require(ack == self.reset == seq - 1 and ack > 0, "unexpected action ack")
                self.validate(raw, ack)
                require(raw["course"]["fire"] == 0, "unexpected fire while waiting")
                continue
            self.validate(raw, reset, red)
            return raw
        raise RuntimeError("ack timeout")

    def step(self, **kwargs):
        action = self.wire.send_action(**kwargs)
        self.seq += 1
        require(action["seq"] == self.seq, "request sequence")
        reset = self.seq if action["reset"] else self.reset
        raw = self.receive(self.seq, reset, "red_shotgun" in action)
        self.reset = reset
        return raw

    def start(self, red=False):
        options = dict(red_shotgun=3) if red else dict(single_shot=True, shot_probe=True)
        for attempt in range(2):
            raw = self.step(reset=1, shot_velocity=1, **options)
            require(raw["player"]["hp"] == 3 and (red or raw["course"]["fire"] == 0),
                    "dirty start")
            if not busy(raw):
                return raw
            require(not red and not attempt, "still busy after clean reset")
            for _ in range(100):
                raw = self.receive(self.seq, self.reset)
                self.waits += 1
                require(raw["course"]["fire"] == 0, "unexpected fire during reset")
                if not busy(raw):
                    break
            else:
                raise RuntimeError("reset wait timeout")


def busy(raw):
    return raw["player"]["invuln"] or raw["player"]["rolling"]


def trial(session, mode):
    origin = session.prev["player"]
    require(not busy(session.prev) and origin["hp"] == 3, "invalid pre-fire state")
    raw = session.step(course_fire=True)
    fire, identity = session.seq, raw["course"]["id"]
    launch = raw["time"]
    samples = []
    rolled = False
    probe_id = None
    for i in range(80):
        c, p, r, probe = raw["course"], raw["player"], raw["events"]["roll"], raw["shot_probe"]
        require(c["fire"] == fire and c["id"] == identity != 0, "shot replaced")
        items = raw["projectiles"]["items"]
        require(abs(p["x"] - origin["x"]) <= .08, "lateral drift")
        if not rolled and not c["hit"]:
            require(not busy(raw) and abs(p["y"] - origin["y"]) <= .08, "not stationary")
        if items:
            s = items[0]
            pid = probe["current"]["shots"][0]["id"]
            if probe_id is None:
                probe_id = pid
            require(probe_id == pid, "probe changed")
            require(abs(s["x"] - origin["x"]) <= .08, "shot off axis")
            if samples:
                t0, _, y0 = samples[-1]
                require(abs(s["y"] - y0 + 5 * (raw["time"] - t0)) <= .15, "trajectory jump")
            samples.append((raw["time"], s["x"], s["y"]))
        else:
            require(not samples or c["hit"], "shot disappeared before result")
        require(r["id"] == int(rolled) and not r["contact"], "unexpected roll or contact")
        require(p["hp"] == (2.5 if c["hit"] else 3) and (mode == "hit" or not c["hit"]),
                "hit/HP mismatch")
        require(c["cross"] == r["crossed"] == r["matched"]
                and probe["crossed"] == ([probe_id] if c["cross"] else []), "cross mismatch")
        if mode == "clear" and len(samples) >= 3:
            return {"id": identity, "live_at_reset": True}
        if mode == "hit" and c["hit"]:
            require(not c["cross"], "hit also crossed")
            break
        if rolled and not busy(raw):
            require(c["cross"] and r["threats"] == 1 and r["vulnerable"] is True,
                    "no matched crossing on landing")
            require(p["y"] > origin["y"] and items[0]["y"] < p["y"], "no forward crossing")
            break
        press = (mode == "roll" and not rolled and bool(items)
                 and items[0]["y"] - p["y"] <= 1.8)
        if press:
            require(not busy(raw), "invalid roll start")
            rolled = True
        raw = session.step(course_fire=(i == 0), move=int(rolled), roll=int(press))
        if press:
            require(raw["player"]["rolling"] and raw["shot_probe"]["launch"]["incoming"] == [probe_id],
                    "launch did not match")
    else:
        raise RuntimeError(f"no {mode} result")
    require(len(samples) >= 2, "missing trajectory")
    t, x, y = samples[0]
    end, x2, y2 = samples[-1]
    require(end - t >= .5 and abs(x2 - x) <= .08, "short or drifting track")
    speed = (y - y2) / (end - t)
    require(abs(speed - 5) <= .3, f"measured speed {speed}")
    return dict(id=identity, speed=round(speed, 3), samples=len(samples), hp=p["hp"],
                matched=r["matched"], hit=c["hit"], elapsed=round(raw["time"] - launch, 3))


def run(wire):
    s = Session(wire)
    s.start()
    clear = trial(s, "clear")
    raw = s.start()
    start = raw["time"]
    for _ in range(50):
        raw = s.step()
        require(raw["course"]["fire"] == 0 and raw["player"]["hp"] == 3, "unexpected refire")
        if raw["time"] - start >= 1.5:
            break
    else:
        raise RuntimeError("insufficient idle time")
    hit = trial(s, "hit")
    s.start()
    roll = trial(s, "roll")
    require(len({row["id"] for row in (clear, hit, roll)}) == 3, "reused shot")
    red = s.start(red=True)
    return dict(clear=clear, idle=round(raw["time"] - start, 3), hit=hit, roll=roll,
                restored=red["room"]["all"], waits=s.waits, actions=s.seq, max_dt=round(s.max_dt, 4))


class Recording(CourseClient):
    def __init__(self, stream):
        super().__init__()
        self.stream = stream

    def record(self, key, value):
        print(json.dumps({key: value}, separators=(",", ":")), file=self.stream, flush=True)
        return value

    def send_action(self, **kwargs):
        return self.record("send", super().send_action(**kwargs))

    def recv_obs(self):
        return self.record("recv", super().recv_obs())


class Replay(CourseClient):
    def __init__(self, stream):
        super().__init__()
        self.rows = iter(stream)
        self.sock = self  # exercise the same serializer without a network connection

    def sendall(self, payload):
        actual = json.loads(next(self.rows))["send"]
        expected = json.loads(payload)
        expected["client_time"] = actual["client_time"]
        require(actual == expected, "action differs from replay")

    def recv_obs(self):
        return json.loads(next(self.rows))["recv"]


def replay(path):
    with (path / "wire.jsonl").open(encoding="utf-8") as stream:
        wire = Replay(stream)
        result = run(wire)
        require(next(wire.rows, None) is None, "extra packets")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    path = args.path
    report = path / "report.json"
    if args.live:
        path.mkdir(parents=True, exist_ok=False)
        with (path / "wire.jsonl").open("x", encoding="utf-8") as stream:
            wire = Recording(stream)
            try:
                wire.connect(retries=1)
                live = run(wire)
            except Exception as exc:
                (path / "failure.txt").write_text(repr(exc), encoding="utf-8")
                raise
            finally:
                wire.close()
        require(live == replay(path), "replay mismatch")
        report.write_text(json.dumps(live, indent=2), encoding="utf-8")
    result = replay(path)
    require(json.loads(report.read_text(encoding="utf-8")) == result, "report mismatch")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
