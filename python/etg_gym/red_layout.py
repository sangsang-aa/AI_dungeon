"""Reproducible placements on the empty fixed arena, opt-in reset only."""
import itertools
import json
import math
import random
import time

from .env import RED_SHOTGUN_GUID
from .ipc import EtgClient
from .red_trap import trap_code
from .roll_env import TraceClient, Wire, make_roll_env

SITES = ((-3,6),(3,6),(0,-7),(-6,3),(-6,0),(-6,-3),
         (-3,-6),(3,-6),(6,-3),(6,0),(6,3),(0,6))
FIXED = (1,2,3)


def encode(sites):
    if len(sites) not in (2,3) or len(set(sites))!=len(sites) or any(
            type(i) is not int or not 1<=i<=len(SITES) for i in sites):
        raise ValueError("invalid red sites")
    return int("".join(f"{i:02d}" for i in sites))


def schedule():
    rng = random.Random(19027)
    pairs, triples = [list(itertools.combinations(range(1,13),k)) for k in (2,3)]
    triples.remove(FIXED)
    rng.shuffle(pairs)
    rng.shuffle(triples)
    return {"pair":pairs[:10],"fixed":[FIXED]*10,"random":triples[:30],
            "train":triples[30:46],"before":triples[46:56],"after":triples[46:56]}


def attack_layouts():
    used = set(itertools.chain.from_iterable(schedule().values()))
    available = [s for s in itertools.combinations(range(1,13),3) if s not in used]
    return random.Random(19327).sample(available,3)


def validate(raw,sites):
    encode(sites)
    p,room = raw["player"],raw["room"]
    pos = p["x"]-room["base_x"],p["y"]-room["base_y"]
    if math.dist(pos,(11.25,11.125))>.12:
        raise ValueError(f"unexpected player origin {pos}")
    red = room["enemies"]
    if len(red)!=len(sites) or any(e["guid"]!=RED_SHOTGUN_GUID for e in red):
        raise ValueError("red count or identity")
    offsets = [(round(e["x"]-p["x"],3),round(e["y"]-p["y"],3)) for e in red]
    if (any(math.hypot(x,y)<5 or min(pos[0]+x,20-pos[0]-x,pos[1]+y,20-pos[1]-y)<1.5
            for x,y in offsets) or any(math.dist(a,b)<2.5 for a,b in itertools.combinations(offsets,2))
            or any(min(math.dist(SITES[i-1],o) for o in offsets)>1.1 for i in sites)):
        raise ValueError(f"invalid red placement {sites} => {offsets}")
    return offsets


class RedClient(EtgClient):
    def __init__(self,sites,trap=False,attack=False):
        super().__init__()
        if attack and (len(sites)!=3 or (trap and not isinstance(trap,str))):
            raise ValueError("attack requires three reds, optionally with an explicit side plan")
        self.attack = attack
        if trap_code(trap) and len(sites)!=3:
            raise ValueError("trap requires three red sites")
        self.trap = trap
        self.layout = encode(sites) if sites else None

    def send_action(self,**kwargs):
        if not self.layout or not kwargs.get("reset"):
            return super().send_action(**kwargs)
        if self.sock is None:
            raise ConnectionError("missing socket")
        if any(kwargs.pop(k,None)!=v for k,v in (("reset",1),("red_shotgun",3),("shot_velocity",1))) or any(kwargs.values()):
            raise ValueError("expected stationary red reset")
        self.seq += 1
        a = dict(seq=self.seq,move=0,aim=0,shoot=0,roll=0,reload=0,interact=0,
                 reset=1,client_time=int(time.time()*1000),red_shotgun=3,
                 shot_velocity=1,red_layout=self.layout)
        if self.trap:
            a["red_trap"] = trap_code(self.trap)
        if self.attack:
            a["attack_probe"] = 1
        self.sock.sendall((json.dumps(a,separators=(",",":"))+"\n").encode())
        return a


def replay_events(path,sites,trap=False,attack=False):
    with path.open(encoding="utf8") as f:
        for line in f:
            e = json.loads(line)
            if e["kind"]=="send":
                req = e["request"]
                expected = encode(sites) if sites and req["reset"] else None
                if attack and expected:
                    if type(req.get("attack_probe")) is not int or req.pop("attack_probe")!=1:
                        raise ValueError("missing attack probe")
                elif "attack_probe" in req:
                    raise ValueError("unexpected attack probe")
                if req.pop("red_trap",None)!=(trap_code(trap) if req["reset"] else None):
                    raise ValueError("recorded trap mode mismatch")
                if req.pop("red_layout",None)!=expected:
                    raise ValueError("recorded layout mismatch")
            yield e


def arena(sites,path=None,trap=False,attack=False):
    client = (TraceClient(RedClient(sites,trap,attack)) if path is None
              else Wire(replay_events(path,sites,trap,attack)))
    env = make_roll_env(client=client,bonus=False,horizon=60.,roster=3,shot_velocity=1,
                        walk_bounds=1,bullet_geometry=True,roll_window=1)
    if sites:
        env.expected_enemy_guids = env.base.expected_enemy_guids = (RED_SHOTGUN_GUID,)*len(sites)
    return env
