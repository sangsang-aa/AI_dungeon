"""Two short facility probes, no policy. Without --live only read an existing recording."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import time

from etg_gym.ipc import check_shot_velocity
from etg_gym.mpc import PILOT_LOW, PILOT_HIGH
from scripts.adr179_single_shot import Recording, Replay, Session, busy, require, trial, validate
from scripts.adr180_wall import ROWS, X, Y

WALL = dict(reset=1, wall_row=True, shot_probe=True, shot_velocity=1)
XS = ROWS["solid"]
LOG = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log")


def index(items, ids):
    by_id = {item["course_id"]: item for item in items}
    require(len(by_id) == len(items) and set(by_id) == set(ids), "missing or duplicate instance")
    return by_id


def inspect_row(raw, reset):
    check_shot_velocity(raw, 1)
    c, room, p = raw["course"], raw["room"], raw["player"]
    probe, group = raw["shot_probe"], raw["projectiles"]
    current = probe["current"]
    require(c["version"] == 2 and raw["reset_ok"] is True and c["failed"] is False
            and c["reset"] == raw["reset_ack_seq"] == reset, "wall reset failed")
    require(room["fixed"] is True and room["dims_x"] == room["dims_y"] == 20
            and room["escape_count"] == room["all"] == room["clear"] == 0
            and room["enemies"] == [], "invalid empty room")
    require(p["hp"] == p["max_hp"] == 3 and type(p["invuln"]) is bool
            and type(p["rolling"]) is bool and raw["events"]["roll"]["id"] == 0
            and c["hits"] == c["crossings"] == probe["crossed"] == []
            and probe["launch"] is None, "unexpected hit or roll")
    require(current["frame"] == raw["frame"] and abs(current["time"]-raw["time"]) <= .002
            and current["mult"] == 1, "probe clock or speed multiplier")
    (px, py), size = current["player"]
    require(size == [.5, .625] and abs(px-room["base_x"]-X) <= .07
            and abs(py-room["base_y"]-Y) <= .07
            and abs(px-p["x"]) <= .07 and abs(py-p["y"]) <= .07, "player box moved")
    ids = c["ids"]
    n = len(XS) if c["fire"] else 0
    require(group["enemy"] == 0 and group["count"] == len(ids) == len(set(ids)) == n
            and all(type(i) is int and i for i in ids), "invalid wall count or identity")
    index(group["items"], ids)
    index(current["shots"], ids)
    if not n:
        require(c["frame"] == c["fire"] == 0, "dirty wall reset")
    else:
        require(reset < c["fire"] <= raw["last_action_seq"] and 0 < c["frame"] <= raw["frame"]
                and not busy(raw), "bad fire metadata")


class WallSession(Session):
    def __init__(self, wire, base=None):
        super().__init__(wire)
        self.base = base
        self.frame = -1
        self.wall_resets = set()

    def validate(self, raw, reset, red=False):
        room = raw["room"]
        base = room["base_x"], room["base_y"]
        require(self.base in (None, base) and raw["frame"] > self.frame, "room or frame changed")
        self.base, self.frame = base, raw["frame"]
        if reset in self.wall_resets:
            inspect_row(raw, reset)
        else:
            validate(raw, reset, red)

    def start_wall(self, cleanup=None):
        for attempt in range(2):
            self.wall_resets.add(self.seq+1)
            raw = self.step(**WALL)
            for wait in range(100):
                c = raw["course"]
                require(c["fire"] == 0, "not a clean wall")
                if cleanup is not None:
                    require(c["cleanup"] == cleanup, "missing prior cleanup proof")
                if not busy(raw):
                    if not wait:
                        return raw
                    break
                require(not attempt, "busy after second reset")
                raw = self.receive(self.seq, self.reset)
                self.waits += 1
            else:
                raise RuntimeError("wall reset timeout")
        raise RuntimeError("no clean start")

    def idle(self):
        start = self.prev["time"]
        for _ in range(50):
            raw = self.step()
            require(raw["course"]["version"] == 2 and raw["course"]["fire"] == 0
                    and not busy(raw), "residual shot or state")
            if raw["time"]-start >= 1.5:
                return round(raw["time"]-start, 3)
        raise RuntimeError("short idle observation")


def coverage(xs, half):
    left = PILOT_LOW[0]+half-xs[0]
    right = xs[-1]+half-PILOT_HIGH[0]
    inside = min(half-(b-a)/2 for a, b in zip(xs, xs[1:]))
    require(min(left, right, inside) > 0, "open lane")
    return float(min(left, right, inside))


def measure(raw, ids):
    room, probe = raw["room"], raw["shot_probe"]["current"]
    bx, by = room["base_x"], room["base_y"]
    obs = index(raw["projectiles"]["items"], ids)
    boxes = index(probe["shots"], ids)
    xs, ys, tracks, probes = [], [], [], []
    for identity, expected in zip(ids, XS):
        s, q = obs[identity], boxes[identity]
        (x, y), dims = q["box"]
        require(q["owner"] == "" and q["scripted"] is False and q["local"] == 1
                and dims == [.375, .375] and abs(s["radius"]-.1875) < .002, "source or size")
        require(abs(s["x"]-q["pos"][0]) <= .002 and abs(s["y"]-q["pos"][1]) <= .002
                and abs(s["x"]-x) <= .07 and abs(s["y"]-y) <= .07
                and abs(x-bx-expected) <= .07, "position or slot")
        for vx, vy in ((s["vx"], s["vy"]), q["nominal"], q["body"]):
            require(abs(vx) < .01 and abs(vy+5) < .01, "velocity")
        xs.append(x-bx)
        ys.append(y-by)
        tracks.append(s["y"]-by)
        probes.append(q["id"])
    require(len(set(probes)) == len(XS) and all(type(i) is int and i > 0 for i in probes)
            and max(ys)-min(ys) <= .07, "probe ids or phase")
    return tracks, probes, coverage(xs, (probe["player"][1][0]+.375)/2)


def volley(s, disconnect):
    start = s.prev
    first = s.step(wall_fire=True)
    c = first["course"]
    ids = c["ids"]
    require(c["version"] == 2 and c["fire"] == s.seq and c["frame"] > start["frame"],
            "fire not acknowledged")
    original, probes, margin = measure(first, ids)
    require(all(Y+6-5*(first["time"]-start["time"])-.1 <= y <= Y+6+.07 for y in original),
            "bad initial height")
    prev, previous = first, original
    for i in range(30):
        raw = s.step(wall_fire=(i == 0))
        require(raw["course"] == c and raw["frame"] > prev["frame"]
                and raw["events"]["death_count"] == first["events"]["death_count"], "volley changed")
        tracks, current, m = measure(raw, ids)
        require(probes == current, "probe identity changed")
        margin = min(margin, m)
        dt = raw["time"] - prev["time"]
        require(all(abs(a-b-5*dt) <= .12 for a, b in zip(previous, tracks)), "trajectory jump")
        elapsed = raw["time"]-first["time"]
        if elapsed >= .70:
            speeds = [(a-b)/elapsed for a, b in zip(original, tracks)]
            require(all(abs(v-5) <= .25 for v in speeds), "measured speed")
            cleanup = dict(reset=s.reset, fire=c["fire"], disconnect=disconnect, ids=ids,
                           removed=len(ids), remaining=0)
            return dict(cleanup=cleanup, samples=i+2, elapsed=round(elapsed, 3),
                        min_margin=round(margin, 5), speeds=[round(v, 3) for v in speeds])
        prev, previous = raw, tracks
    raise RuntimeError("insufficient motion")


def run(open_session):
    with open_session(1) as wire:
        s = WallSession(wire)
        s.start_wall()
        a = volley(s, False)
        s.start_wall(a["cleanup"])
        idle = s.idle()
        b = volley(s, True)
        require(set(a["cleanup"]["ids"]).isdisjoint(b["cleanup"]["ids"]), "reused volley")
    with open_session(2) as wire:
        t = WallSession(wire, s.base)
        t.start_wall(b["cleanup"])
        idle2 = t.idle()
        t.start()
        check = trial(t, "clear")
        red = t.start(red=True)
        require(not busy(red) and red["player"]["hp"] == 3, "dirty final roster")
    return dict(reset=a, disconnect=b, idle=[idle, idle2], single=check,
                reds=red["room"]["all"], max_dt=round(max(s.max_dt, t.max_dt), 4))


def wait_for_pause(offset):
    deadline = time.monotonic()+12
    while time.monotonic() < deadline:
        with LOG.open("rb") as f:
            f.seek(offset)
            if b"[idle] tcp-disconnect paused=True" in f.read():
                return
        time.sleep(.2)
    raise RuntimeError("disconnect pause unconfirmed")


def execute(folder, live=False):
    @contextmanager
    def open_session(i):
        path = folder / f"wire{i}.jsonl"
        with path.open("x" if live else "r", encoding="utf8") as stream:
            if live:
                offset = LOG.stat().st_size
                client = Recording(stream)
                try:
                    client.connect(retries=1)
                    yield client
                finally:
                    client.close()
                wait_for_pause(offset)
            else:
                client = Replay(stream)
                yield client
                require(next(client.rows, None) is None, "extra recording")
    return run(open_session)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    path = args.folder
    report = path/"report.json"
    if args.live:
        path.mkdir(parents=True, exist_ok=False)
        try:
            result = execute(path, True)
            require(result == execute(path), "live and replay differ")
            report.write_text(json.dumps(dict(source="live", result=result), indent=2), encoding="utf8")
        except Exception as exc:
            (path/"failure.txt").write_text(repr(exc), encoding="utf8")
            raise
    result = execute(path)
    saved = json.loads(report.read_bytes())
    require(saved["source"] in ("live", "synthetic") and saved["result"] == result, "summary mismatch")
    print(json.dumps(saved, indent=2))


if __name__ == "__main__":
    main()
