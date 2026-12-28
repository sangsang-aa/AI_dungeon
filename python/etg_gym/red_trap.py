"""Validate timed rows on the observation side, never in policy inputs."""
from math import isfinite
from random import Random


def side_plan():
    """Ten paired layouts, 15 scheduled rows from each side before safety skips."""
    rng = Random(19227)
    plans = []
    for _ in range(5):
        extras = list("1234")
        rng.shuffle(extras)
        for pair in (extras[:2],extras[2:]):
            sides = list("1234")+pair
            rng.shuffle(sides)
            plans.append("".join(sides))
    return plans


def trap_code(mode):
    if type(mode) is bool:
        return 1 if mode else None
    if isinstance(mode,str) and len(mode)==6 and set(mode)==set("1234"):
        return int(mode)
    raise ValueError("invalid trap plan")


VELOCITY = {1:(0,-5),2:(-5,0),3:(0,5),4:(5,0)}


class TimedRows:
    def __init__(self,raw,mode=True, *, repeat=False):
        if not trap_code(mode):
            raise ValueError("expected trap mode")
        self.plan = mode if isinstance(mode,str) else None
        self.max_slots = 360 if repeat else 6
        self.reset = raw["reset_ack_seq"]
        self.origin = raw["time"]
        self.slot = self.skips = 0
        self.waves = []
        self.ids = set()
        self.fire = 0
        self.previous = set()
        self.pending = None
        self.last_action = self.reset
        self.observe(raw)
        if self.slot:
            raise ValueError("nonempty wave at reset")

    def finish(self):
        if self.pending is not None:
            raise ValueError("unconfirmed initial row")

    def observe(self,raw):
        c = raw.get("course") or {}
        if c.get("version")!=2 or c["failed"] or c["reset"]!=self.reset:
            raise ValueError("missing or failed row source")
        slot,skip,fire = c["slot"],c["skipped"],c["fire"]
        if not 0<=slot<=self.max_slots:
            raise ValueError("invalid slot")
        side = int(self.plan[(slot-1)%6]) if self.plan and slot else 0
        if c.get("side")!=(side if self.plan else None):
            raise ValueError("unexpected trap side")
        vx,vy = VELOCITY[side or 1]
        ids = set(c["ids"])
        shots = raw["projectiles"]
        row = [p for p in shots["items"] if "course_id" in p]
        current = {p["course_id"] for p in row}
        if (len(ids)!=len(c["ids"]) or len(current)!=len(row) or not current<=ids or
                not set(c["crossings"]+c["hits"])<=ids or
                shots["enemy"]+len(row)!=shots["count"] or len(shots["items"])!=shots["count"]):
            raise ValueError("shot identities or counts")
        for p in row:
            if (not all(isfinite(p[k]) for k in ("vx","vy","x","y","radius"))
                    or abs(p["vx"]-vx)>(.05 if vx else .01)
                    or abs(p["vy"]-vy)>(.05 if vy else .01) or abs(p["radius"]-.1875)>.002):
                raise ValueError("invalid trap velocity")
        if side and row and (slot!=self.slot or self.pending is not None):
            room = raw["room"]
            axis,along = ("y","x") if vx else ("x","y")
            start = 2.3 if vx else 1.5
            line = (17.125,17.25,4.375,2.75)[side-1]
            coords = sorted(p[axis]-room["base_"+axis] for p in row)
            travel = [(p[along]-room["base_"+along]-line)/(vx or vy) for p in row]
            if (any(abs(x-start-i*.65)>.08 for i,x in enumerate(coords))
                    or min(travel)<-.02 or max(travel)>.23 or max(travel)-min(travel)>.02):
                raise ValueError("invalid launch line")
        if self.pending is not None:
            seq,frame = self.pending
            if (raw["seq"]!=seq+1 or raw["frame"]<=frame or c["frame"]!=frame
                    or slot!=self.slot or current!=self.ids):
                raise ValueError("incomplete row after spawn frame")
            self.pending = None
            self.previous = current
            self.waves[-1]["visible_seq"] = raw["seq"]
        if slot!=self.slot:
            elapsed = raw["time"]-self.origin
            if (slot!=self.slot+1 or slot>self.max_slots or abs(elapsed-(5+10*self.slot))>.3
                    or skip-self.skips not in (0,1)):
                raise ValueError("wave timing mismatch")
            if self.fire:
                last = c["cleanup"]
                if (last["fire"]!=self.fire or set(last["ids"])!=self.ids or
                        last["remaining"] or last["reset"]!=self.reset or last["disconnect"]):
                    raise ValueError("unverified prior cleanup")
            if skip>self.skips:
                if ids or fire:
                    raise ValueError("unexpected fire on skipped wave")
            # Tick runs every Unity frame. The previous action is held between ACKs.
            elif (fire not in (self.last_action,raw["last_action_seq"]) or fire<=self.reset
                    or len(ids)!=27 or 0 in ids or self.ids.intersection(ids)):
                raise ValueError("missing initial row or reused identity")
            elif current!=ids:
                # Projectile.Start registers the instances after the spawn-frame ACK.
                if (current or c["hits"] or c["crossings"] or not c.get("frame")
                        or c["frame"]!=raw.get("frame")):
                    raise ValueError("missing initial row")
                self.pending = raw["seq"],raw["frame"]
            self.previous = current
            self.slot,self.skips,self.fire,self.ids = slot,skip,fire,ids
            self.waves.append(dict(slot=slot,seq=raw["seq"],time=round(elapsed,4),fire=fire,
                                   ids=c["ids"],hits=[],crossings=[],enemy_peak=0))
            if side:
                self.waves[-1]["side"] = side
        if (self.skips!=skip or self.fire!=fire or ids!=self.ids or not current<=self.previous):
            raise ValueError("unstable wave")
        self.previous = current
        self.last_action = raw["last_action_seq"]
        if self.waves:
            w = self.waves[-1]
            if not set(w["hits"])<=set(c["hits"]) or not set(w["crossings"])<=set(c["crossings"]):
                raise ValueError("lost trap evidence")
            w["hits"],w["crossings"] = c["hits"],c["crossings"]
            if row:
                w["enemy_peak"] = max(w["enemy_peak"],shots["enemy"])
