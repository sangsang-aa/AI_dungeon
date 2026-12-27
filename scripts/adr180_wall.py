"""Offline moving-row feasibility check. Geometry only, never a policy or reward."""
import argparse
from collections import Counter
from dataclasses import asdict, dataclass
from hashlib import sha256
from itertools import product
import json
import math
from pathlib import Path

from etg_gym.mpc import SPEED, PILOT_LOW, PILOT_HIGH
from etg_gym.roll_prediction import TIMES, DISTANCES
from scripts.adr177_curriculum import Ack, Score, Task
from scripts.adr179_single_shot import replay

SOURCE = Path("artifacts/adr179_single_shot")
HASHES = ("02332ae389a44f04bb9681a89b9ebe007781fbfd757de71689fc401d6b92c3b1",
          "b41ec4d0dfa649be12a91eef6fe8c5d25805a01cb15c3afab08ef97c717ab756")
X, Y = 11.25, 11.125
HX, HY = .4375, .5  # combined half-extents, checked against both raw launches
SAFE = (.07, .33)  # sampled overlap, not measured animation boundaries
LIMIT = 4.5
TRIGGER = 2.5
EPS = 1e-8
ROWS = {"solid": tuple(X + i*.65 for i in range(-15, 12)),
        "short": tuple(X + i*.65 for i in range(-2, 3)),
        "gaps": tuple(X + i*1.75 for i in range(-5, 5))}


def calibrate():
    curves = {"adr135": list(zip(TIMES.tolist(), DISTANCES.tolist()))}
    records = {}
    for i, digest in enumerate(HASHES, 1):
        path = SOURCE / f"check0{i}"
        data = (path / "wire.jsonl").read_bytes()
        if sha256(data).hexdigest() != digest:
            raise ValueError("unexpected calibration source")
        result = replay(path)
        frames = [r for line in data.splitlines() if (r := json.loads(line).get("recv"))
                  and r["events"]["roll"]["id"] == 1]
        launch = frames[0]["shot_probe"]["launch"]
        origin, size = launch["player"]
        shot = launch["shots"][0]
        room = frames[0]["room"]
        if (origin != [room["base_x"]+X, room["base_y"]+Y] or
                size != [.5, .625] or shot["box"][1] != [.375, .375] or
                abs(result["roll"]["speed"]-5) > .05):
            raise ValueError("geometry changed")
        curve = [(0., 0.)]
        inv = []
        for r in frames:
            obs = r["shot_probe"]["current"]
            t = round(obs["time"] - launch["time"], 6)
            curve.append((t, obs["player"][0][1]-origin[1]))
            inv.append(r["player"]["invuln"])
        n = sum(inv)
        if not (inv == [True]*n + [False]*(len(inv)-n) and 0 < n < len(inv)
                and curve[1][0] <= SAFE[0] < SAFE[1] <= curve[n][0]):
            raise ValueError("unsupported invulnerability assumption")
        key = path.name
        curves[key] = curve
        records[key] = dict(sha256=digest, speed=result["roll"]["speed"],
                            invulnerable_samples=[curve[1][0], curve[n][0]])
    return curves, records


@dataclass(frozen=True)
class Layout:
    kind: str
    sign: int
    distance: float
    lead: float
    speed: float = 5.

    def __post_init__(self):
        if (self.kind not in ROWS or self.sign not in (-1, 1) or not 0 < self.speed < 20
                or not 0 < self.lead <= 7 or not 1 < self.distance <= 7):
            raise ValueError("invalid layout")

    def pos(self, progress):
        return Y + self.sign * progress

    def shots(self):
        return [(i, x) for i, x in enumerate(ROWS[self.kind], 1)]

    def margin(self):
        xs = ROWS[self.kind]
        return min(PILOT_LOW[0] - xs[0] + HX, xs[-1] + HX - PILOT_HIGH[0],
                   min(HX-(b-a)/2 for a, b in zip(xs, xs[1:])))


@dataclass(frozen=True)
class Point:
    t: float
    x: float
    forward: float
    move: int = 0
    rolling: bool = False


def trajectory(layout, dt, side=0, wait=0, curve=None, delay=0., trigger=TRIGGER):
    """One moving direction at a time. Trigger uses only the current visible gap."""
    if (not 0 < dt <= .2 or not 0 <= delay <= .2 or not math.isfinite(trigger)
            or wait < 0 or (curve is not None and (side or wait))):
        raise ValueError("invalid schedule")
    points = [Point(0., X, 0.)]
    ahead = 1 if layout.sign == 1 else 5
    step = SPEED * dt

    def advance(move=0):
        p = points[-1]
        dx = {3: step, 7: -step}.get(move, 0.)
        points.append(Point(p.t+dt, p.x+dx, p.forward+(step if move == ahead else 0.), move))

    for _ in range(wait):
        advance()
    for _ in range(abs(side)):
        advance(3 if side > 0 else 7)
    launch = landing = None
    if curve is not None:
        while layout.lead-layout.speed*points[-1].t > trigger+EPS:
            advance()
        launch = points[-1].t + delay
        if delay:
            points.append(Point(launch, X, 0.))
        landing = launch + curve[-1][0]
        for t, d in curve[1:]:
            points.append(Point(launch+t, X, d, ahead, t < curve[-1][0]))
    while points[-1].forward < layout.distance-step/2:
        advance(ahead)
    for _ in range(abs(side)):
        advance(7 if side > 0 else 3)
    while points[-1].t < LIMIT:
        advance()
    return points, launch, landing


def sweep(a, b, layout, shots):
    """Intersect the full relative segment with each expanded box, including endpoints."""
    z0 = a.forward + layout.speed*a.t - layout.lead
    z1 = b.forward + layout.speed*b.t - layout.lead
    if z1 < -HY or z0 > HY:
        return [], None
    lo, hi = max(0., (-HY-z0)/(z1-z0)), min(1., (HY-z0)/(z1-z0))
    dx, dt = b.x-a.x, b.t-a.t
    contacts = []
    for identity, x in shots:
        enter, leave = lo, hi
        if abs(dx) < EPS:
            if abs(a.x-x) > HX:
                continue
        else:
            u, v = sorted(((x-HX-a.x)/dx, (x+HX-a.x)/dx))
            enter, leave = max(lo, u), min(hi, v)
        if enter <= leave:
            contacts.append((identity, a.t+dt*enter, a.t+dt*leave))
    crossing = None
    if z0 < 0 <= z1:
        u = -z0/(z1-z0)
        crossing = [a.t+dt*u, a.x+dx*u, layout.pos(a.forward+(b.forward-a.forward)*u)]
    return contacts, crossing


def evaluate(layout, path, shots, *, initial_invuln=False):
    points, launch, landing = path
    if initial_invuln or not shots or shots != layout.shots() or points[0] != Point(0., X, 0.):
        raise ValueError("invalid reset or shot manifest")
    if (launch is None) != (landing is None):
        raise ValueError("missing roll boundary")
    if launch is not None and not (0 <= launch < landing and
                                   any(p.t == launch for p in points) and
                                   any(p.t == landing and not p.rolling for p in points) and
                                   any(p.rolling for p in points)):
        raise ValueError("missing launch or landing evidence")
    goal = X, layout.pos(layout.distance)
    score = Score(Task("cross", goal, LIMIT))
    contacts, crossing = {}, None
    hit = uncertain = False
    last = None
    for i, p in enumerate(points):
        if p.rolling != (launch is not None and launch < p.t < landing):
            raise ValueError("roll state disagrees with path")
        pos = p.x, layout.pos(p.forward)
        if not all(lo-EPS <= v <= hi+EPS for v, lo, hi in zip(pos, PILOT_LOW, PILOT_HIGH)):
            raise ValueError("path outside calibrated room")
        damage = 0.
        if last:
            if p.t <= last.t or p.forward < last.forward:
                raise ValueError("non-monotone route")
            spans, cross = sweep(last, p, layout, shots)
            crossing = cross or crossing
            for identity, start, end in spans:
                contacts[identity] = [contacts.get(identity, [start])[0], end]
                if launch is None or start < launch-EPS or end > landing+EPS:
                    if not hit:
                        damage = .5
                    hit = True
                elif start < launch+SAFE[0]-EPS or end > launch+SAFE[1]+EPS:
                    uncertain = True
        # Preserve the facility descriptor after the row exits the room.
        active = 1 <= layout.pos(layout.lead-layout.speed*p.t) <= 19
        score.feed(Ack("wall", i, p.t, pos, p.move, p.rolling, damage, False, shots, active))
        last = p
        if score.end:
            break
    end = score.finish()
    if end == "arrived_clean":
        if crossing is None or (launch is not None and last.t < landing+.2-EPS):
            end = "unverified"
        elif uncertain:
            end = "unknown_window"
        elif launch is not None and contacts and launch < crossing[0] < landing:
            end = "roll_cross"
        else:
            end = "clean_bypass"
    return dict(end=end, time=last.t, crossing=crossing, contacts=contacts, launch=launch,
                landing=landing, landing_y=next((layout.pos(p.forward) for p in points
                                                if p.t == landing), None))


def trials(layout, curves):
    for dt in (1/15, .073, .079):
        for family, offsets in (("direct", [0]), ("wait", range(1, math.ceil(1.5/dt)+1)),
                                ("side", [i for i in range(-10, 11) if i])):
            for k in offsets:
                path = trajectory(layout, dt, side=k if family == "side" else 0,
                                  wait=k if family == "wait" else 0)
                yield dict(family=family, dt=dt, ticks=k), path
        for (key, curve), delay in product(curves.items(), (0., 1/30)):
            yield dict(family="roll", dt=dt, curve=key, delay=delay), trajectory(
                layout, dt, curve=curve, delay=delay)


def stress_trials(layout, curves):
    for dt, (key, curve) in product((1/15, .073, .079), curves.items()):
        for name, trigger, delay in (("immediate", 7., 0.), ("one_tick_later", TRIGGER, dt),
                                     ("too_late", .3, 0.)):
            yield dict(family=name, dt=dt, curve=key, delay=delay, trigger=trigger), trajectory(
                layout, dt, curve=curve, delay=delay, trigger=trigger)


def examples(curves):
    for kind, move, opts in (
        ("solid", "直走", {}), ("solid", "等待后走", {"wait": 20}),
        ("solid", "向右绕行", {"side": 5}), ("solid", "迎弹翻滚", {"curve": curves["check02"]}),
        ("short", "向右绕行", {"side": 5}), ("gaps", "向右穿缝", {"side": 2}),
    ):
        layout = Layout(kind, 1, 5.5, 6.)
        path = trajectory(layout, 1/15, **opts)
        result = evaluate(layout, path, layout.shots())
        yield dict(kind=kind, move=move, xs=ROWS[kind], speed=layout.speed, lead=layout.lead,
                   goal=layout.distance, track=[[p.t, p.x, p.forward] for p in path[0]
                                               if p.t <= result["time"]], **result)


def run(out):
    curves, sources = calibrate()
    out.mkdir(parents=True, exist_ok=False)
    counts = {k: {g: Counter() for g in ("direct", "wait", "side", "roll")} for k in ROWS}
    stress = {g: Counter() for g in ("immediate", "one_tick_later", "too_late")}
    roll_spans = []
    layouts = []
    with (out/"routes.jsonl").open("x", encoding="utf8") as stream:
        for index, params in enumerate(product(ROWS, (1, -1), (5.5, 6.5), (5.5, 6., 6.5)), 1):
            layout = Layout(*params)
            shots = layout.shots()
            group = {"walk": Counter(), "roll": Counter()}
            for spec, path in trials(layout, curves):
                result = evaluate(layout, path, shots)
                counts[layout.kind][spec["family"]][result["end"]] += 1
                group["roll" if spec["family"] == "roll" else "walk"][result["end"]] += 1
                if layout.kind == "solid" and spec["family"] == "roll":
                    roll_spans.extend(t-result["launch"] for interval in result["contacts"].values()
                                      for t in interval)
                print(json.dumps(dict(layout=index, **spec, **result), allow_nan=False), file=stream)
            if layout.kind == "solid":
                for spec, path in stress_trials(layout, curves):
                    result = evaluate(layout, path, shots)
                    stress[spec["family"]][result["end"]] += 1
                    print(json.dumps(dict(layout=index, **spec, **result), allow_nan=False), file=stream)
            layouts.append(dict(id=index, **asdict(layout), margin=round(layout.margin(), 6),
                                phase=layout.lead/layout.speed, shots=shots, outcomes=group))
    candidate = all((row["margin"] > 0
                     and set(row["outcomes"]["roll"]) == {"roll_cross"}
                     and set(row["outcomes"]["walk"]) == {"arrived_hurt"})
                    if row["kind"] == "solid" else row["outcomes"]["walk"]["clean_bypass"] > 0
                    for row in layouts)
    report = dict(model="offline", sources=sources, curves=curves, start=[X, Y],
                  half_extents=[HX, HY], window=SAFE, trigger=TRIGGER, limit=LIMIT,
                  counts=counts, layouts=layouts, stress=stress, candidate=candidate,
                  contact_after_launch=[min(roll_spans), max(roll_spans)] if roll_spans else None,
                  routes_sha256=sha256((out/"routes.jsonl").read_bytes()).hexdigest())
    (out/"report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
    template = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    data = json.dumps(list(examples(curves)), allow_nan=False)
    (out/"compare.html").write_text(template.replace("/*CASES*/[]", data), encoding="utf8")
    return {k: report[k] for k in ("counts", "stress", "candidate", "contact_after_launch")}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    print(json.dumps(run(parser.parse_args().out), indent=2))
