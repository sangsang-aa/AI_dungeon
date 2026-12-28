"""ADR-197. Explicit frozen evaluation only, separate from the archived red training path."""
from collections import Counter
import json
import math
import time

from .env import BULLET_KIN_GUID, RED_SHOTGUN_GUID
from .ipc import EtgClient
from .red_layout import SITES, encode, schedule
from .red_trap import side_plan, trap_code
from .roll_env import TraceClient, Wire, make_roll_env

BLUE = "b54d89f9e802455cbb2b8a96a31e8259"
ROSTER = (BULLET_KIN_GUID, RED_SHOTGUN_GUID, BLUE)
NAMES = dict(zip(ROSTER,("kin","red","blue")))


def plan():
    return [(s[i%3:]+s[:i%3],sides) for i,(s,sides) in
            enumerate(zip(schedule()["after"],side_plan(),strict=True))]


def extras(sites,sides):
    if len(sites)!=3 or type(sides) is not str:
        raise ValueError("three distinct sites and four-sided plan required")
    return dict(red_layout=encode(sites),red_trap=trap_code(sides),attack_probe=1,mixed_eval=1)


class MixedClient(EtgClient):
    def __init__(self,sites,sides):
        super().__init__()
        self.extra = extras(sites,sides)

    def send_action(self,**kwargs):
        if not kwargs.get("reset"):
            return super().send_action(**kwargs)
        if (any(kwargs.pop(k,None)!=v for k,v in (("reset",1),("red_shotgun",3),("shot_velocity",1)))
                or any(kwargs.values())):
            raise ValueError("expected stationary mixed reset")
        if self.sock is None:
            raise ConnectionError("missing socket")
        self.seq += 1
        req = dict(seq=self.seq,move=0,aim=0,shoot=0,roll=0,reload=0,interact=0,reset=1,
                   red_shotgun=3,shot_velocity=1,client_time=int(time.time()*1000),**self.extra)
        self.sock.sendall((json.dumps(req,separators=(",",":"))+"\n").encode())
        return req


def events(path,sites,sides):
    extra = extras(sites,sides)
    with path.open(encoding="utf8") as f:
        for line in f:
            event = json.loads(line)
            if event["kind"]=="send":
                a = event["request"]
                for k,v in extra.items():
                    if a["reset"]:
                        if type(a.get(k)) is not int or a.pop(k)!=v:
                            raise ValueError("wrong mixed reset")
                    elif k in a:
                        raise ValueError("mixed settings outside reset")
            yield event


def arena(sites,sides,path=None):
    client = TraceClient(MixedClient(sites,sides)) if path is None else Wire(events(path,sites,sides))
    env = make_roll_env(client=client,bonus=False,horizon=60.,roster=3,shot_velocity=1,
                        walk_bounds=1,bullet_geometry=True,roll_window=1)
    env.expected_enemy_guids = env.base.expected_enemy_guids = ROSTER
    return env


def identity(raw, roster=ROSTER):
    room = raw["room"]
    enemies = room["enemies"]
    if (not room["fixed"] or room["escape_count"] or room["all"]!=len(roster) or room["clear"]!=len(roster)
            or Counter(e["guid"] for e in enemies)!=Counter(roster)
            or type(raw.get("attack_version")) is not int or raw["attack_version"]!=1):
        raise ValueError("wrong mixed arena")
    actors = {e["actor_id"]:NAMES[e["guid"]] for e in enemies}
    if len(actors)!=len(roster) or any(type(k) is not int or not k for k in actors):
        raise ValueError("invalid actor identifiers")
    return actors


def validate(raw,sites,roster=ROSTER):
    encode(sites[:3])
    if len(set(sites)) != len(sites) or any(type(s) is not int or not 1<=s<=12 for s in sites):
        raise ValueError("invalid mixed sites")
    identity(raw,roster)
    room,p = raw["room"],raw["player"]
    pos = (p["x"]-room["base_x"],p["y"]-room["base_y"])
    if math.dist(pos,(11.25,11.125))>.12 or raw["projectiles"]["count"]:
        raise ValueError("dirty mixed reset")
    remaining = list(room["enemies"])
    offsets = {}
    for guid,site in zip(roster,sites,strict=True):
        e = min((a for a in remaining if a["guid"]==guid),
                key=lambda a:math.dist((a["x"]-p["x"],a["y"]-p["y"]),SITES[site-1]))
        remaining.remove(e)
        xy = [round(e["x"]-p["x"],3),round(e["y"]-p["y"],3)]
        if (not math.dist(xy,SITES[site-1])<=1.1 or math.hypot(*xy)<5
                or not e["hp"]==e["max_hp"]>0
                or any(math.dist(xy,v)<2.5 for v in offsets.values())):
            raise ValueError(f"invalid mixed placement or HP {guid} {site} {xy}")
        offsets[NAMES[guid] if len(roster)==3 else str(site)] = xy
    return offsets


class Exposure:
    def __init__(self,raw,roster=ROSTER):
        self.roster = roster
        self.actors = identity(raw,roster)
        self.previous = {}
        self.counts = {name:dict(pellets=0,groups=0,gun_frames=0,prefire_frames=0)
                       for name in NAMES.values()}
        self.observe(raw)

    def observe(self,raw):
        if self.actors!=identity(raw,self.roster):
            raise ValueError("changed mixed roster")
        for e in raw["room"]["enemies"]:
            g = e["gun"]
            if g is not None:
                entry = self.counts[self.actors[e["actor_id"]]]
                entry["gun_frames"] += 1
                entry["prefire_frames"] += int(g["prefire"] is True)
        current,seen = {},set()
        for b in raw["projectiles"]["items"]:
            if "course_id" in b:
                if "source_id" in b or "shot_id" in b:
                    raise ValueError("ambiguous projectile")
                continue
            uid,src = b["shot_id"],b["source_id"]
            if (type(uid) is not int or not uid or uid in current or type(src) is not int
                    or src not in self.actors or not all(math.isfinite(b[k]) for k in ("vx","vy","x","y"))):
                raise ValueError("bad projectile origin")
            if self.previous.get(uid)!=src:
                self.counts[self.actors[src]]["pellets"] += 1
                seen.add(src)
            current[uid] = src
        for src in seen:
            self.counts[self.actors[src]]["groups"] += 1
        self.previous = current
