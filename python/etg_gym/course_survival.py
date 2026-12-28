"""Goal-free transfer. Keep the course embedding, add current multi-source geometry."""
import numpy as np
import torch
from torch import nn
from .course_policy import RowPolicy, D
from .ipc import check_shot_velocity
from .mpc import PILOT_LOW, PILOT_HIGH
from .roll_prediction import TIMES, DISTANCES

TIMES_ALL = np.r_[TIMES, .82, .94]
DIR = D.numpy().astype(float)
LENGTHS = np.where((np.arange(17)>=9)[:,None],
                   np.interp(TIMES_ALL,TIMES,DISTANCES),7*np.minimum(TIMES_ALL,.722))
OFFSETS = DIR[:,None,:]*LENGTHS[:,:,None]
ROLL = np.arange(17)>=9
WIDTH = 14


def project(raw, *, red_count=2):
    check_shot_velocity(raw,1)
    p,room = raw["player"],raw["room"]
    shots, enemies = raw["projectiles"]["items"],room["enemies"]
    if (not room["fixed"] or red_count not in (2,3,4,5) or len(enemies)!=red_count
            or room["dims_x"]!=20 or room["dims_y"]!=20
            or len(shots)!=raw["projectiles"]["count"]):
        raise ValueError("expected selected enemy count and complete shot list")
    base = np.array([room["base_x"],room["base_y"]])
    pos = np.array([p["x"],p["y"]])-base
    path = np.clip(pos+OFFSETS,PILOT_LOW,PILOT_HIGH)
    def bodies(items):
        return np.array([[o[k] for k in ("x","y","vx","vy","radius")] for o in items],float)
    def swept(items):
        b = bodies(items)
        delta = path[:, :, None, :] - (b[None,None,:,:2]-base+TIMES_ALL[None,:,None,None]*b[None,None,:,2:4])
        r, v = delta[:,:-1], np.diff(delta,axis=1)
        frac = np.clip(-np.einsum("...i,...i->...",r,v)/np.maximum(1e-12,np.einsum("...i,...i->...",v,v)),0,1)
        sep = np.linalg.norm(r+frac[...,None]*v,axis=-1)-b[:,4]-.35
        return sep.min(axis=2)
    enemy = swept(enemies)
    bullet = swept(shots) if shots else np.full_like(enemy,10.)
    # A single nearest source supplies course context only. All shots are swept above.
    context = np.zeros(11,np.float32)
    context[7] = p["hp"]<3
    if shots:
        b = bodies(shots)
        xy = b[:,:2]-base-pos
        i = np.argmin(np.linalg.norm(xy,axis=1))
        speed = np.linalg.norm(b[i,2:4])
        if speed>1e-5:
            n = -b[i,2:4]/speed
            offset = xy[:,0]*n[1]-xy[:,1]*n[0]
            context[2:6] = *n,xy[i]@n,abs(offset[i])
            context[8:] = speed/5, min(3,(-offset[offset<=0]).min(initial=3))/3, min(3,offset[offset>=0].min(initial=3))/3
    early = bullet[:,:2].min(1)
    mid = bullet[:,2:9].min(1)
    late = bullet[:,9:20].min(1)
    after = bullet[:,20:].min(1)
    danger = np.minimum(np.minimum(early,late),np.where(ROLL,10.,mid))
    near = enemy[:,:20].min(1)
    landing = enemy[:,19:].min(1)
    wall = np.minimum(path[:,20]-PILOT_LOW,PILOT_HIGH-path[:,20]).min(1)
    lost = np.maximum(0,LENGTHS[:,20]*np.linalg.norm(DIR,axis=1)-np.linalg.norm(path[:,20]-pos,axis=1))
    geom = np.column_stack((early,mid,late,after,danger,near,landing,wall,lost,
                            (10-pos)@DIR.T/10, ROLL, np.arange(17)==0,
                            np.full(17,p["invuln"]),np.full(17,len(shots)/10)))
    geom[:,:9] = np.clip(geom[:,:9],-1,4)
    if not np.isfinite(geom).all() or not np.isfinite(context).all():
        raise ValueError("invalid geometry")
    return torch.from_numpy(context),torch.tensor(geom,dtype=torch.float32)


class Survival(nn.Module):
    def __init__(self):
        super().__init__()
        self.course = RowPolicy().requires_grad_(False)
        self.scorer = nn.Sequential(nn.Linear(WIDTH+32,48),nn.Tanh(),nn.Linear(48,32),nn.Tanh(),nn.Linear(32,1))
        self.critic = nn.Sequential(nn.Linear(WIDTH*2,32),nn.Tanh(),nn.Linear(32,1))

    @torch.no_grad()
    def embed(self,ctx,geom):
        z,_ = self.course.candidates(ctx)
        latent = self.course.actor[:-1](z)
        return torch.cat((geom,latent),dim=-1)

    def forward(self,features):
        g = features[:,:,:WIDTH]
        value = self.critic(torch.cat((g.mean(1),g.amin(1)),1))
        return self.scorer(features).squeeze(2),value.flatten()

    @torch.no_grad()
    def action(self,raw,lock,button):
        if lock:
            return lock
        context,geom = project(raw)
        features = self.embed(context[None],geom[None])
        scores = self(features)[0][0]
        if not torch.isfinite(scores).all():
            raise ValueError("nonfinite logits")
        return int(scores[:9 if button else 17].argmax())
