"""ADR-182: three scripted routes. Default is an exact, network-free replay."""
import argparse
from io import StringIO
from hashlib import sha256
import json
from pathlib import Path

from etg_gym.ipc import check_shot_velocity
from etg_gym.mpc import PILOT_LOW
from scripts.adr177_curriculum import Ack, Score, Task
from scripts.adr179_single_shot import Recording, Replay, busy, require
from scripts.adr180_wall import HX, HY, LIMIT, TRIGGER, X, Y
from scripts.adr181_wall_probe import WallSession, coverage, execute, index, measure

BASELINE = Path("artifacts/adr181_wall/live01")
GOAL = (X, Y+5.5)
MODES = ("direct", "wait", "roll")
ORDER = tuple(MODES[(i+j) % 3] for i in range(3) for j in range(3))


def calibrate():
    manifest = json.loads((BASELINE/"hashes.json").read_bytes())
    report = json.loads((BASELINE/"report.json").read_bytes())
    require(report["source"] == "live" and report["result"] == execute(BASELINE), "baseline replay")
    samples = []
    for i in (1, 2):
        path = BASELINE / f"wire{i}.jsonl"
        data = path.read_bytes()
        digest = next(v["Hash"] for v in manifest if v["Path"].endswith(path.name))
        require(sha256(data).hexdigest().upper() == digest, "baseline changed")
        for line in data.splitlines():
            raw = json.loads(line).get("recv", {})
            c = raw.get("course", {})
            if c.get("version") == 2 and c["fire"]:
                shots = index(raw["shot_probe"]["current"]["shots"], c["ids"])
                samples.append(tuple(shots[k]["box"][0][0]-raw["room"]["base_x"] for k in c["ids"]))
    require(len(samples) == 22 and len(set(samples)) == 1, "unstable calibration")
    xs = samples[0]
    require(len(xs) == 27 and xs[15] == X and coverage(xs, HX) > 0, "bad center or coverage")
    return xs


class RouteSession(WallSession):
    moving = False

    def validate(self, raw, reset, red=False):
        if not self.moving:
            return super().validate(raw, reset, red)
        check_shot_velocity(raw, 1)
        c, room, p = raw["course"], raw["room"], raw["player"]
        q = raw["shot_probe"]["current"]
        require(raw["reset_ok"] is True and raw["reset_ack_seq"] == c["reset"] == reset
                and c["version"] == 2 and c["failed"] is False and c["fire"] > reset,
                "course changed")
        require(room["fixed"] is True and room["dims_x"] == room["dims_y"] == 20
                and (room["base_x"], room["base_y"]) == self.base
                and room["all"] == room["clear"] == room["escape_count"] == 0
                and room["enemies"] == [], "arena changed")
        require(q["frame"] == raw["frame"] > self.frame and abs(q["time"]-raw["time"]) <= .002
                and q["mult"] == 1, "clock or multiplier")
        self.frame = raw["frame"]
        (x, y), size = q["player"]
        require(size == [.5, .625] and abs(x-self.base[0]-X) <= .07
                and abs(x-p["x"]) <= .07 and abs(y-p["y"]) <= .07
                and p["max_hp"] == 3 and type(p["rolling"]) is type(p["invuln"]) is bool,
                "player drift or invalid state")


def track(raw, first, xs, probes, tracks, missing, events):
    """Only the identified hit projectile may disappear. Neighbours still define the line."""
    c, origin = raw["course"], first["course"]
    require(all(c[k] == origin[k] for k in ("ids", "frame", "fire", "cleanup"))
            and raw["events"]["death_count"] == first["events"]["death_count"], "volley changed")
    ids, group = c["ids"], raw["projectiles"]
    mid = ids[15]
    require(c["hits"] in ([], [mid]) and c["crossings"] in ([], [mid]), "off-axis contact")
    elapsed = raw["time"]-first["time"]
    if not group["count"]:
        require(not missing and not c["hits"] and c["crossings"] == [mid]
                and {"protected", "line", "land"} <= events.keys()
                and max(tracks)-5*elapsed <= PILOT_LOW[1]
                and group["enemy"] == 0 and group["items"] == raw["shot_probe"]["current"]["shots"] == [],
                "premature or inconsistent row disappearance")
        events.setdefault("exit", raw["seq"])
        return None, False
    require("exit" not in events, "row reappeared")
    alive = [k for k in ids if k not in c["hits"]]
    if group["count"] == 27 and not missing:
        alive = ids
    require(group["enemy"] == 0 and group["count"] == len(alive), "unexpected loss or respawn")
    shots = index(raw["shot_probe"]["current"]["shots"], alive)
    items = index(group["items"], alive)
    room = raw["room"]
    ys = []
    for i, k in enumerate(ids):
        if k not in shots:
            continue
        q, item = shots[k], items[k]
        (x, y), dims = q["box"]
        require(q["id"] == probes[i] and q["owner"] == "" and q["scripted"] is False
                and q["local"] == 1 and dims == [.375, .375] and abs(item["radius"]-.1875) < .002,
                "shot identity or size")
        require(x-room["base_x"] == xs[i] and abs(item["x"]-x) <= .07 and abs(item["y"]-y) <= .07
                and abs(q["pos"][0]-item["x"]) <= .002 and abs(q["pos"][1]-item["y"]) <= .002
                and abs(item["y"]-room["base_y"]-tracks[i]+elapsed*5) <= .12, "trajectory changed")
        for vx, vy in (q["body"], q["nominal"], (item["vx"], item["vy"])):
            require(abs(vx) < .01 and abs(vy+5) < .01, "wrong speed")
        ys.append(y-room["base_y"])
    require(max(ys)-min(ys) <= .07, "desynchronized row")
    return (min(ys)+max(ys))/2, mid not in shots


def action(mode, gap, y, started, rolling):
    if not started and mode != "direct" and gap > TRIGGER:
        return 0, 0
    if not started and mode == "roll":
        require(gap > HY, "missed roll window")
        return 1, 1
    if rolling:
        return 1, 0
    delta = GOAL[1]-y
    return (1 if delta > .28 else 5 if delta < -.28 else 0), 0


def trial(s, mode, xs, cleanup):
    initial = s.start_wall(cleanup)
    raw = first = s.step(wall_fire=True)
    c = first["course"]
    require(c["fire"] == s.seq and c["frame"] > initial["frame"]
            and first["events"]["death_count"] == initial["events"]["death_count"], "invalid fire")
    ids = c["ids"]
    mid = ids[15]
    tracks, probes, margin = measure(first, ids)
    require(all(Y+6-5*(first["time"]-initial["time"])-.1 <= y <= Y+6+.07 for y in tracks)
            and margin == coverage(xs, HX), "launch geometry")
    score = Score(Task("cross", GOAL, LIMIT))
    events = {}
    move = roll = 0
    started = missing = False
    hp, previous_gap = 3, 6.
    incoming = None
    prev = initial
    s.moving = True
    for _ in range(100):
        p, c, probe = raw["player"], raw["course"], raw["shot_probe"]
        r, seq = raw["events"]["roll"], raw["seq"]
        row_y, missing = track(raw, first, xs, probes, tracks, missing, events)
        x, y = (v-b for v, b in zip(probe["current"]["player"][0], s.base))
        gap = row_y-y if row_y is not None else None
        require(abs(y-(prev["player"]["y"]-s.base[1])) <= 16*(raw["time"]-prev["time"])+.15,
                "player jump")
        if not started:
            require(abs(y-Y) <= .07, "movement before command")
        if roll:
            launch = probe["launch"]
            require(not busy(prev) and hp == 3 and p["rolling"] and launch
                    and prev["frame"] < launch["frame"] <= raw["frame"]
                    and prev["time"]-.002 <= launch["time"] <= raw["time"]+.002
                    and r["vulnerable"] is True, "invalid roll launch")
            shots = index(launch["shots"], ids)
            require(all(shots[k]["id"] == pid for k, pid in zip(ids, probes)), "launch identity")
            incoming = launch["incoming"]
            require(incoming in ([], [probes[15]]) and r["threats"] == len(incoming),
                    "wrong incoming identity")
            events["launch"] = seq
            events["launch_gap"] = shots[mid]["box"][0][1]-launch["player"][0][1]
        launched = "launch" in events
        # ProjectileProbe.Append consumes the snapshot once. The roll ID persists.
        require(r["id"] == int(launched) and not r["contact"] and (probe["launch"] is not None) == bool(roll)
                and (not p["rolling"] or (launched and "land" not in events)), "unexpected roll")
        if launched and not p["rolling"]:
            events.setdefault("land", seq)
        if gap is not None and previous_gap > 0 >= gap:
            events.setdefault("line", seq)
        if gap is not None and previous_gap >= -HY and gap <= HY:
            events.setdefault("overlap", seq)
        damage = hp-p["hp"]
        require(damage in (0, .5) and p["hp"] == (2.5 if c["hits"] else 3), "damage mismatch")
        if damage:
            require(previous_gap >= -HY-.07 and gap <= HY+.07, "hit outside row")
            events["hit"] = seq
        if c["crossings"]:
            require((launched and "land" not in events) or "protected" in events, "cross outside roll")
            if "protected" not in events:
                require(previous_gap >= -HY-.07 and gap <= HY+.07, "cross outside row")
                events["protected"] = seq
        crossed = "protected" in events
        require(bool(c["crossings"]) == r["crossed"] == crossed
                and probe["crossed"] == ([probes[15]] if crossed else [])
                and r["matched"] == (crossed and bool(incoming)), "cross identity mismatch")
        require(not p["invuln"] or p["rolling"] or c["hits"], "unexplained invulnerability")
        score.feed(Ack(str(s.reset), seq, raw["time"], (x, y), move, p["rolling"], damage,
                       False, tuple(ids), row_y is not None))
        if score.end:
            break
        move, roll = action(mode, gap, y, started, p["rolling"])
        if move and not started:
            events.update(decision=seq, gap=gap)
            started = True
        hp, previous_gap, prev = p["hp"], gap, raw
        raw = s.step(move=move, roll=roll)
    else:
        raise RuntimeError("decision limit")
    s.moving = False
    if score.end.startswith("arrived"):
        require("line" in events and "overlap" in events and (gap is None or gap < -HY),
                "arrival before crossing")
    clean = score.end == "arrived_clean"
    if mode == "roll":
        clean = (clean and crossed and events["launch"] <= events["line"] < events["land"]
                 and events["protected"] < events["land"])
    proof = dict(reset=s.reset, fire=c["fire"], ids=ids, disconnect=False,
                 removed=raw["projectiles"]["count"], remaining=0)
    return dict(mode=mode, first=first["seq"], last=seq, center=mid, probe=probes[15],
                end=score.finish(), verified_clean=clean, matched=r["matched"], events=events,
                damage=score.damage, y=y, elapsed=round(raw["time"]-first["time"], 3)), proof


def recover(data, xs):
    """Replay the two completed trials and audit the interrupted roll without scoring it."""
    digest = sha256(data).hexdigest()
    require(digest == "75deea92b56dac492067a1b92ee64ccd245e25b6cd55c10d1e93994fa839be40",
            "unexpected interruption record")
    s = RouteSession(Replay(StringIO(data.decode("utf8"))))
    rows, cleanup = [], None
    for mode in ORDER[:2]:
        row, cleanup = trial(s, mode, xs, cleanup)
        rows.append(row)
    try:
        trial(s, ORDER[2], xs, cleanup)
    except StopIteration:
        last = s.prev
        c = last["course"]
        require(last["seq"] == 136 and last["player"]["rolling"] and c["crossings"] == [c["ids"][15]],
                "interruption not at expected boundary")
        proof = dict(reset=c["reset"], fire=c["fire"], disconnect=True, ids=c["ids"],
                     removed=27, remaining=0)
        return dict(rows=rows, cleanup=proof, base=s.base, actions=last["last_action_seq"],
                    waits=s.waits, max_dt=s.max_dt, sha256=digest)
    raise RuntimeError("unexpected completed roll")


def recover_second(data, xs, prior):
    """Require a full decision trace through the original stop criterion, with no padding."""
    digest = sha256(data).hexdigest()
    require(digest == "706ab1b3356ea2b0077d182b4d2ccd1fbbbae34b640884765a9b1327d3334ee8",
            "unexpected second recording")
    s = RouteSession(Replay(StringIO(data.decode("utf8"))), prior["base"])
    rows, cleanup = list(prior["rows"]), prior["cleanup"]
    for mode in ORDER[2:5]:
        row, cleanup = trial(s, mode, xs, cleanup)
        rows.append(row)
    require(next(s.wire.rows, None) is None and rows[-1]["last"] == rows[-1]["events"]["exit"] == 240,
            "missing stop boundary")
    cleanup["disconnect"] = True
    return dict(prior, rows=rows, cleanup=cleanup, actions=prior["actions"]+s.seq,
                waits=prior["waits"]+s.waits, max_dt=max(prior["max_dt"], s.max_dt),
                second_sha256=digest)


def recover_setup(data, prior):
    """Check the discarded first observation and carry its cleanup proof, never its state."""
    digest = sha256(data).hexdigest()
    require(digest == "a28580f66005ba2f34a795ccb3ff951a0185d84ab797a8d7261b71a293f10910",
            "unexpected setup recording")
    s = RouteSession(Replay(StringIO(data.decode("utf8"))), prior["base"])
    s.start_wall(prior["cleanup"])
    raw = s.step(wall_fire=True)
    c = raw["course"]
    require(next(s.wire.rows, None) is None and raw["frame"] == c["frame"]+1
            and all(q["body"] == [0, 0] for q in raw["shot_probe"]["current"]["shots"]),
            "unexpected first-frame failure")
    proof = dict(reset=s.reset, fire=c["fire"], disconnect=True, ids=c["ids"],
                 removed=27, remaining=0)
    return dict(prior, cleanup=proof, setup_sha256=digest, setup_dt=round(s.max_dt, 4),
                actions=prior["actions"]+s.seq)


def run(wire, xs, prior=None):
    s = RouteSession(wire, prior["base"] if prior else None)
    rows = list(prior["rows"]) if prior else []
    cleanup = prior["cleanup"] if prior else None
    for mode in ORDER[len(rows):]:
        row, cleanup = trial(s, mode, xs, cleanup)
        rows.append(row)
    s.start_wall(cleanup)
    red = s.start(red=True)
    require(not busy(red) and red["player"]["hp"] == 3, "roster not restored")
    clean = {k: sum(r["verified_clean"] for r in rows if r["mode"] == k) for k in MODES}
    decision = ("walking_counterexample" if clean["direct"]+clean["wait"] else
                "repeatable_roll" if clean["roll"] == 3 and
                all(r["damage"] > 0 and "line" in r["events"] for r in rows if r["mode"] != "roll")
                else "inconclusive")
    result = dict(rows=rows, verified_clean=clean, decision=decision, margin=coverage(xs, HX),
                  max_dt=round(s.max_dt, 4), actions=s.seq, waits=s.waits, reds=red["room"]["all"])
    if prior:
        result.update(prior_sha256=prior["sha256"], interrupted=["roll"], attempts=10,
                      max_dt=round(max(s.max_dt, prior["max_dt"]), 4),
                      actions=s.seq+prior["actions"], waits=s.waits+prior["waits"])
        if "second_sha256" in prior:
            result["second_sha256"] = prior["second_sha256"]
        if "setup_sha256" in prior:
            result.update(setup_sha256=prior["setup_sha256"], setup_dt=prior["setup_dt"],
                          rejected_before_movement=1, volleys=11)
    return result


def replay(path, xs, prior=None):
    with path.open(encoding="utf8") as stream:
        client = Replay(stream)
        result = run(client, xs, prior)
        require(next(client.rows, None) is None, "trailing record")
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--resume", type=Path, nargs=3, help="live only: live01 through live03 wire files")
    args = parser.parse_args()
    xs = calibrate()
    folder = args.folder
    path, report = folder/"wire.jsonl", folder/"report.json"
    prefix = [folder/name for name in ("prior.jsonl", "second.jsonl", "setup.jsonl")]
    require(args.live or not args.resume, "resume only when recording")
    source = args.resume if args.live else prefix if any(p.exists() for p in prefix) else None
    prior = None
    if source:
        data = [p.read_bytes() for p in source]
        prior = recover_second(data[1], xs, recover(data[0], xs))
        prior = recover_setup(data[2], prior)
    if args.live:
        folder.mkdir(parents=True, exist_ok=False)
        try:
            if prior:
                for p, payload in zip(prefix, data):
                    p.write_bytes(payload)
            with path.open("x", encoding="utf8") as stream:
                client = Recording(stream)
                try:
                    client.connect(retries=1)
                    result = run(client, xs, prior)
                finally:
                    client.close()
            require(result == replay(path, xs, prior), "live and replay differ")
            saved = dict(source="live", sha256=sha256(path.read_bytes()).hexdigest(), result=result)
            report.write_text(json.dumps(saved, indent=2), encoding="utf8")
        except Exception as exc:
            (folder/"failure.txt").write_text(repr(exc), encoding="utf8")
            raise
    saved = json.loads(report.read_bytes())
    require(saved["source"] in ("live", "synthetic")
            and sha256(path.read_bytes()).hexdigest() == saved["sha256"], "bad recording")
    result = replay(path, xs, prior)
    require(result == saved["result"], "report mismatch")
    print(saved["source"], {k:v for k,v in result.items() if k != "rows"})


if __name__ == "__main__":
    main()
