"""Shared direction scores for course-v2. Action 0 stops, 1..8 walk, 9..16 roll."""
import numpy as np
import torch
from torch import nn
from torch.distributions import Categorical

from .mpc import DIR

D = torch.tensor(np.concatenate((DIR, DIR[1:])))
ROLL = (torch.arange(17) >= 9).float()
STOP = (torch.arange(17) == 0).float()


def decode(a):
    return (int(a-8), 1) if a >= 9 else (int(a), 0)


def inputs(obs):
    """Summarize the closest shot in a single row by its visible relative motion."""
    row = np.asarray(obs["shots"], np.float32)
    live = row[row[:,0] > 0]
    goal = np.asarray(obs["goal"], np.float32)
    if len(live):
        shot = live[np.argmin(np.square(live[:,1:3]).sum(1))]
        motion = shot[3:5]
        normal = -motion / np.linalg.norm(motion)
        pos = shot[1:3] * 20
        gap = pos @ normal
        lateral = abs(pos[0]*normal[1]-pos[1]*normal[0])
    else:
        normal, gap, lateral = np.zeros(2), 0., 0.
    return torch.tensor([*goal[1:3]*20, *normal, gap, lateral, goal[5], goal[6]],
                        dtype=torch.float32)


class Policy(nn.Module):
    encode = staticmethod(inputs)

    def __init__(self, extra_width=0):
        super().__init__()
        self.actor = nn.Sequential(nn.Linear(13+extra_width,32), nn.Tanh(), nn.Linear(32,32),
                                   nn.Tanh(), nn.Linear(32,1))
        self.value = nn.Sequential(nn.Linear(8+extra_width,48), nn.Tanh(), nn.Linear(48,48),
                                   nn.Tanh(), nn.Linear(48,1))
        nn.init.orthogonal_(self.actor[-1].weight, .15)
        nn.init.zeros_(self.actor[-1].bias)

    def candidates(self, x):
        goal, n = x[:,:2], x[:,2:4]
        dist = goal.norm(dim=1, keepdim=True)
        ua = goal / dist.clamp_min(.1)
        align, approach = ua @ D.T, n @ D.T
        gap = x[:,4:5]
        shared = torch.cat((dist/6, (n*ua).sum(1,True), n.square().sum(1,True),
                            gap/6, torch.tanh(gap/2), x[:,5:6].clamp_max(2), x[:,6:]),1)
        remaining = (goal[:,None,:]-D*(.50+ROLL[:,None]*4.9)).norm(dim=-1)
        extra = torch.stack((align, approach, remaining/6, ROLL.expand_as(align),
                             STOP.expand_as(align)),2)
        z = torch.cat((shared[:,None,:].expand(-1,17,-1),extra),2)
        return z, shared

    def forward(self, x, lock=None, button=None):
        z, shared = self.candidates(x)
        logits = self.actor(z).squeeze(-1)
        if lock is not None:
            allowed = (lock[:,None]==0) | (lock[:,None]==torch.arange(17))
            if button is not None:
                allowed &= ~(button[:,None].bool() & ROLL.bool())
            logits = logits.masked_fill(~allowed, -torch.inf)
        return logits, self.value(shared).flatten()

    @torch.no_grad()
    def distribution(self, obs):
        lock = int(np.argmax(obs["lock"]))
        z = self(self.encode(obs)[None], torch.tensor([lock]), torch.tensor([obs["player"][5]]))[0]
        return Categorical(logits=z[0])


def side_distances(lateral):
    """Closest centres on either side, clipped at three tiles, normalized."""
    left = torch.where(lateral<=1e-5, -lateral, 3.).amin(1)
    right = torch.where(lateral>=-1e-5, lateral, 3.).amin(1)
    return torch.stack((left,right),1).clamp(0,3)/3


class RowPolicy(Policy):
    """One straight parallel volley. Keep absolute speed as well as direction."""
    def __init__(self):
        super().__init__(extra_width=3)

    @staticmethod
    def encode(obs):
        x = inputs(obs)
        rows = torch.as_tensor(obs["shots"],dtype=torch.float32)
        shots = rows[rows[:,0]>0]
        if not len(shots):
            return torch.cat((x,torch.zeros(3)))
        velocity = shots[:,3:5]*20
        speed = velocity[0].norm()
        if (not torch.isfinite(shots).all() or speed<.01
                or (velocity-velocity[0]).abs().max()>.01):
            raise ValueError("expected a single moving row")
        delta = shots[:,1:3]*20
        if (delta@x[2:4]-x[4]).abs().max()>.08:
            raise ValueError("multiple rows")
        lateral = delta[:,0]*x[3]-delta[:,1]*x[2]
        return torch.cat((x,(speed/5).view(1),side_distances(lateral[None])[0]))
