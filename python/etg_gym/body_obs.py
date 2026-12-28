"""Decision-time per-enemy state and action outcomes for the fixed arena."""
import numpy as np
import torch
from torch import nn

from .attack_obs import AttackPPO, FIELDS as GUN, SLOTS
from .body_collision import _pairs, _paths, segments, LANDING_START, VERSION as BODY
from .course_survival import DIR, WIDTH, TIMES_ALL
from .enemy_state import observe_enemies
from .mpc import PILOT_LOW, PILOT_HIGH, RADIUS, SPEED, DT
from .roll_prediction import DURATION

VERSION = "survival-body-v1"
LEGACY = WIDTH + 32 + len(GUN)*SLOTS
FIELDS = ("dx", "dy", "distance", "approach", "has_history", "observed_approach",
          "paired", "gap", "early", "mid", "end", "vs_stop", "travel", "landing",
          "overlap", "contact_urgency", "closest_change", "lock", "exits")
N = len(FIELDS)


def _history(raw, previous):
    if previous is None:
        return {}, 1.
    dt = raw["time"] - previous["time"]
    if (raw["seq"] != previous["seq"]+1 or not 0 < dt <= .200001 or
            raw["reset_ack_seq"] != previous["reset_ack_seq"] or
            raw["player"]["body_id"] != previous["player"]["body_id"]):
        raise ValueError("invalid history boundary")
    p = previous["player"]
    return {e["body_id"]:np.hypot(e["x"]-p["x"], e["y"]-p["y"])
            for e in previous["room"]["enemies"]}, dt


def _exits(raw, end, pairs):
    """Fraction of eight short straight continuations from 722 ms with clear swept paths."""
    p, room = raw["player"], raw["room"]
    pos = np.array([p["x"]-room["base_x"], p["y"]-room["base_y"]])
    t = TIMES_ALL[-1]
    target = end[:,None,:] + DIR[1:9]*SPEED*(t-DURATION)
    free = ((target+pos >= PILOT_LOW) & (target+pos <= PILOT_HIGH)).all(-1)
    if pairs:
        _, rel, half, v = map(np.asarray,zip(*pairs))
        start = rel+v*DURATION-end[:,None,None,:]
        finish = rel+v*t-target[:,:,None,:]
        gap, _ = segments(start,finish,half)
        free &= (gap >= 0).all(-1)
    shots = raw["projectiles"]["items"]
    if shots:
        b = np.array([[o["x"]-p["x"],o["y"]-p["y"],o["vx"],o["vy"],o["radius"]] for o in shots])
        start = b[:,:2]+DURATION*b[:,2:4]-end[:,None,None,:]
        delta = b[:,:2]+t*b[:,2:4]-target[:,:,None,:]-start
        u = np.clip(-(start*delta).sum(-1)/np.maximum(1e-12,(delta*delta).sum(-1)),0,1)
        free &= (((start+u[...,None]*delta)**2).sum(-1) > (b[:,4]+RADIUS)**2).all(-1)
    return free.mean(1)


def features(raw, previous=None, *, slots=SLOTS):
    """17 x 3 x N. Instance IDs only associate consecutive snapshots, never enter the tensor."""
    enemies = raw["room"]["enemies"]
    if (slots not in (3,4,5) or raw.get("body_version") != BODY or len(enemies)!=slots or raw["room"]["all"]!=slots
            or len({e["body_id"] for e in enemies}) != slots
            or any(not obj.get("body") for obj in [raw["player"],*enemies])):
        raise ValueError("incomplete body observation")
    hist, dt = _history(raw, previous)
    states = observe_enemies(raw)
    pairs = _pairs(raw)
    t, path = _paths(raw)
    end = path[:,np.searchsorted(t,DURATION)]
    exits = _exits(raw,end,pairs)
    if pairs:
        owners, rel, half, velocity = map(np.asarray,zip(*pairs))
        delta = rel + t[None,:,None,None]*velocity - path[:,:,None,:]
        gap, hit = segments(delta[:,:-1],delta[:,1:],half)
        first = np.where(gap<0, t[:-1,None]+np.diff(t)[:,None]*hit, np.inf).min(1)
        travel = gap[:,t[1:]<=DURATION].min(1)
        landing = gap[:,t[:-1]>=LANDING_START].min(1)
        indices = np.searchsorted(t,TIMES_ALL[[0,4,8,20]])
        samples = (abs(delta[:,indices])-half).max(-1)
    result = np.zeros((17,slots,N),dtype=np.float32)
    for i,(enemy,state) in enumerate(zip(enemies,states,strict=True)):
        x = result[:,i]
        last = hist.get(enemy["body_id"])
        x[:,:6] = (state.dx/6,state.dy/6,state.center/6,(state.approach or 0)/7,
                    float(last is not None),0 if last is None else (last-state.center)/(7*dt))
        if enemy["body_pairs"]:
            mask = owners==i
            now,early,mid,finish = samples[:,:,mask].min(-1).T
            during,late = travel[:,mask].min(1),landing[:,mask].min(1)
            contact = first[:,mask].min(1)
            x[:,6] = 1
            x[:,7:17] = np.column_stack((now/2,early/2,mid/2,finish/2,(finish-finish[0])/4,
                                         during/2,late/2,during<0,np.maximum(0,1-contact),
                                         (during-now)/4))
        x[:,17] = np.where(np.arange(17)>=9,DURATION,DT)
        x[:,18] = exits
    if not np.isfinite(result).all():
        raise ValueError("invalid body features")
    # Canonicalize rows by geometry, including ties. Do not use opaque IDs to order the sum.
    order = sorted(range(slots),key=lambda i:result[:,i].tobytes())
    return torch.from_numpy(result[:,order].clip(-2,2))


class BodyPPO(AttackPPO):
    policy_version = VERSION

    def __init__(self, legacy):
        super().__init__(legacy.base)
        self.load_state_dict(legacy.state_dict())
        self.body_encoder = nn.Sequential(nn.Linear(N,32),nn.Tanh(),nn.Linear(32,32),nn.Tanh())
        self.body_actor = nn.Linear(32+N,1,bias=False)
        self.body_critic = nn.Linear(32+N,1,bias=False)
        nn.init.zeros_(self.body_actor.weight)
        nn.init.zeros_(self.body_critic.weight)

    def pack(self, raw, ctx, geom, previous=None):
        old = super().pack(raw,ctx,geom)
        return torch.cat((old,features(raw,previous).flatten(1)[None]),dim=-1)

    def forward(self, x, *, ablate=False):
        legacy,body = x.split((LEGACY,SLOTS*N),dim=-1)
        logits,value = super().forward(legacy.contiguous())
        if ablate:
            return logits,value
        rows = body.reshape(-1,17,SLOTS,N)
        h = torch.cat([rows,self.body_encoder(rows)],dim=-1).sum(2)
        return logits+self.body_actor(h).squeeze(-1), value+self.body_critic(h.mean(1)).squeeze(-1)
