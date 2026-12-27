"""PPO curriculum with empty, continuous and walkable moving rows."""
import argparse
from pathlib import Path
import torch

from etg_gym.course_policy import D, ROLL, side_distances
from scripts.adr184_train import PROFILE, SAMPLES, SEED
from scripts.adr187_row import train


class MixedSim:
    """Straight, parallel projectiles. Approximate a gap with two swept strips."""
    def __init__(self,n,mode="mixed"):
        self.size,self.mode = n,mode
        self.state = torch.zeros(n,8)
        self.speed = torch.zeros(n)
        self.opening = torch.zeros(n)
        self.time = torch.zeros(n)
        self.hold = torch.zeros(n)
        self.rolls = torch.zeros(n)
        self.reset(torch.ones(n,dtype=torch.bool))

    def reset(self,mask):
        n = int(mask.sum())
        direction = D[1+torch.randint(8,(n,))]
        choice = torch.rand(n)
        empty = choice<.2
        gap = (choice>=.2)&(choice<.55)
        lead = 3.8+3.8*torch.rand(n)
        speed = 3.+5.*torch.rand(n)
        distance = 3.3+3.7*torch.rand(n)
        distance = torch.where(empty,1.+6.*torch.rand(n),distance)
        if self.mode!="mixed":
            empty[:] = self.mode=="empty"
            gap[:] = self.mode=="gap"
        if self.mode in ("empty","wall"):
            direction[:] = D[1]
            lead[:],speed[:],distance[:] = 5.75,5.,5.5
        self.state[mask] = 0.
        self.state[mask,:2] = direction*distance[:,None]
        self.state[mask,2:4] = direction*(~empty)[:,None]
        self.state[mask,4] = lead*(~empty)
        self.speed[mask] = speed*(~empty)
        self.opening[mask] = gap*1.3
        self.time[mask] = self.hold[mask] = self.rolls[mask] = 0.

    def offset(self):
        x = self.state
        return x[:,0]*x[:,3]-x[:,1]*x[:,2]

    def features(self):
        x = self.state.clone()
        offsets = torch.arange(-13,14)*.65
        lateral = self.offset()[:,None]+offsets
        lateral = lateral.masked_fill(offsets.abs()<self.opening[:,None],torch.inf)
        # Missing centres must contribute to neither side.
        side = side_distances(lateral)*(self.speed>0)[:,None]
        x[:,5] = side.amin(1)*3
        return torch.cat((x,self.speed[:,None]/5,side),1)

    def step(self,action):
        x = self.state
        roll = ROLL[action].bool()
        self.rolls += roll
        dt = torch.where(roll,.68+.10*torch.rand(self.size),.066+.015*torch.rand(self.size))
        length = torch.where(roll,5.20+.65*torch.rand(self.size),7*dt)*(action!=0)
        motion = D[action]*length[:,None]
        travel = torch.where(roll[:,None],PROFILE,SAMPLES/.722)
        normal = (motion*x[:,2:4]).sum(1)
        tangent = motion[:,0]*x[:,3]-motion[:,1]*x[:,2]
        z = x[:,4:5]-normal[:,None]*travel-(self.speed*dt)[:,None]*(SAMPLES/.722)
        side = self.offset()[:,None]-tangent[:,None]*travel
        # Project the player+projectile box onto the row normal and tangent.
        half = x[:,2:4].abs()
        longitudinal = (.4375*half[:,0]+.5*half[:,1])[:,None]
        lateral = (.5*half[:,0]+.4375*half[:,1])[:,None]
        overlap = (torch.minimum(z[:,1:],z[:,:-1])<=longitudinal) & (
                    torch.maximum(z[:,1:],z[:,:-1])>=-longitudinal)
        obstructed = torch.maximum(side[:,1:].abs(),side[:,:-1].abs())+lateral>=self.opening[:,None]
        clock = dt[:,None]*(SAMPLES/.722)
        unsafe = ~roll[:,None] | (clock[:,:-1]<.07) | (clock[:,1:]>.33)
        wall = self.speed>0
        hit = wall & (unsafe & overlap & obstructed).any(1)
        old = x[:,:2].norm(dim=1)
        x[:,:2] -= motion
        x[:,4] = z[:,-1]
        dist = x[:,:2].norm(dim=1)
        self.time += dt
        stopped = (action==0)&(dist<=.75)
        self.hold = torch.where(stopped,torch.where(self.hold>0,self.hold+dt,1e-6),0.)
        x[:,6] = (self.hold/.2).clamp_max(1.)
        success = (self.hold>=.2)&(self.time<=4.5)&~hit&(~wall|(x[:,4]<-.5))
        done = success|hit|(self.time>=4.5)
        reward = .24*(old-dist)-.10*length-.14*dt-3.*hit+3.*success-1.*(done & ~hit & ~success)
        return reward,done,success,hit,dt


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    p.add_argument("--updates",type=int,default=220)
    p.add_argument("--seed",type=int,default=SEED)
    a = p.parse_args()
    train(a.out,a.updates,cls=MixedSim,seed=a.seed,modes=("wall","empty","mixed","gap","solid"))
