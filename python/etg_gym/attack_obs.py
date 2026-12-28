"""Current-frame gun geometry for the fixed arena. Offline adapter, no action rules."""
import math

import numpy as np
import torch
from torch import nn

from .course_survival import OFFSETS, WIDTH, project
from .mpc import PILOT_LOW, PILOT_HIGH

VERSION = "survival-gun-v1"
# Same path samples as the old sweep: now, 144, 289 and 722 ms.
SAMPLES = (0, 4, 8, 20)
SCALE = 6.
FIELDS = ("gun", "animation", "prefire", "dx", "dy", "cos", "sin") + tuple(
    f"{key}_{i}" for i in SAMPLES for key in ("along", "lateral"))
SLOTS = 3


def _gun(enemy, player):
    gun = enemy["gun"]
    if gun is None:
        return (0.,)*7
    if not all(type(gun[k]) in (int, float) and math.isfinite(gun[k]) for k in ("x","y","angle")):
        raise ValueError("invalid muzzle geometry")
    state = gun["prefire"]
    if type(gun["configured"]) is not bool or (state is not None and
                                               (type(state) is not bool or not gun["configured"])):
        raise ValueError("invalid prefire state")
    theta = math.radians(gun["angle"] % 360)
    return (1., float(state is not None), float(state is True),
            (gun["x"]-player["x"])/SCALE, (gun["y"]-player["y"])/SCALE,
            math.cos(theta), math.sin(theta))


def gun_features(raw, *, slots=SLOTS):
    """[action, source, field]. No history, IDs, shot labels or learned thresholds."""
    room, player = raw["room"], raw["player"]
    enemies = room["enemies"]
    if (type(raw.get("attack_version")) is not int or raw["attack_version"] != 1
            or not room["fixed"] or (room["dims_x"],room["dims_y"]) != (20,20)
            or slots not in (3,4,5) or not 2 <= len(enemies) <= slots):
        raise ValueError("expected attack v1 in the fixed arena")
    pos = np.array([player["x"]-room["base_x"],player["y"]-room["base_y"]])
    # Sort solely for reproducible reductions. The scorer shares parameters across sources.
    rows = sorted(_gun(e,player) for e in enemies)
    features = np.zeros((17,slots,len(FIELDS)),np.float64)
    features[:,:len(rows),:7] = rows
    travel = (np.clip(pos+OFFSETS[:,SAMPLES],PILOT_LOW,PILOT_HIGH)-pos)/SCALE
    delta = travel[:,None,:,:] - features[:,:,None,3:5]
    c, s = features[:,:,5,None], features[:,:,6,None]
    features[:,:,7::2] = delta[...,0]*c + delta[...,1]*s
    features[:,:,8::2] = delta[...,1]*c - delta[...,0]*s
    result = torch.tensor(features,dtype=torch.float32)
    if not torch.isfinite(result).all():
        raise ValueError("nonfinite gun features")
    return result


def observe(raw):
    guns = gun_features(raw)
    ctx, geometry = project(raw,red_count=len(raw["room"]["enemies"]))
    return ctx, geometry, guns


class AttackAdapter(nn.Module):
    """A separate version. The frozen survival policy still consumes its original tensors."""
    version = VERSION

    def __init__(self, base):
        super().__init__()
        self.base = base
        self.encoder = nn.Sequential(nn.Linear(len(FIELDS),16),nn.Tanh())
        self.actor_delta = nn.Linear(16,1,bias=False)
        self.value_delta = nn.Linear(16,1,bias=False)
        nn.init.zeros_(self.actor_delta.weight)
        nn.init.zeros_(self.value_delta.weight)

    def forward(self, x, guns):
        if guns.shape != (len(x),17,SLOTS,len(FIELDS)) or x.shape[1:] != (17,WIDTH+32):
            raise ValueError("incompatible observation")
        with torch.no_grad():
            logits, value = self.base(x)
        return self.combine(logits,value,guns)

    def combine(self,logits,value,guns):
        # Unknown guns and padding contribute nothing. Keep a separate bit for missing clips.
        pooled = (self.encoder(guns)*guns[...,0:1]).sum(2)
        return (logits+self.actor_delta(pooled).squeeze(-1),
                value+self.value_delta(pooled.mean(1)).squeeze(-1))


class AttackPPO(AttackAdapter):
    """Pack raw gun features, not trainable activations, for PPO replay."""
    policy_version = VERSION

    @property
    def scorer(self):
        return self.base.scorer

    def pack(self, raw, ctx, geom):
        x = self.base.embed(ctx[None],geom[None])
        return torch.cat((x,gun_features(raw).flatten(1)[None]),dim=-1)

    def forward(self, x):
        if x.shape[1:]!=(17,WIDTH+32+SLOTS*len(FIELDS)):
            raise ValueError("expected packed attack observations")
        legacy,guns = x.split([WIDTH+32,SLOTS*len(FIELDS)],dim=-1)
        logits,value = self.base(legacy.contiguous())
        return self.combine(logits,value,guns.reshape(-1,17,SLOTS,len(FIELDS)))
