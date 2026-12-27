"""Batched PPO on a single incoming straight row. One decision per unlocked action."""
import argparse
import json
from pathlib import Path
import torch
from torch.distributions import Categorical

from etg_gym.course_policy import D, ROLL, Policy
from etg_gym.roll_prediction import TIMES, DISTANCES
from scripts.adr184_check import SEED

N, T, BATCH, EPOCHS = 128, 32, 512, 4
CLIP, LR, ENT = .18, .003, .012
# Conservative interval from ADR-180. Sample the swept path of the roll.
SAMPLES = torch.tensor(TIMES, dtype=torch.float32)
PROFILE = torch.tensor(DISTANCES, dtype=torch.float32) / float(DISTANCES[-1])


class Sim:
    def __init__(self, n, mode="mixed", *, actual_cost=False):
        self.actual_cost = actual_cost
        self.size, self.mode = n, mode
        self.state = torch.zeros(n,8)
        self.time = torch.zeros(n)
        self.hold = torch.zeros(n)
        self.rolls = torch.zeros(n)
        self.reset(torch.ones(n,dtype=torch.bool))

    def reset(self, mask):
        n = int(mask.sum())
        direction = D[1+2*torch.randint(4,(n,))]
        solid = torch.rand(n) < .70
        gap = 4.8+torch.rand(n)*2
        distance = 4.6+torch.rand(n)*1.6
        # Include short walks where the destination is close, and long walks
        # where overshooting the target would require backtracking.
        distance = torch.where(solid, distance, 1.0+torch.rand(n)*4.8)
        if self.mode in ("wall","empty"):
            direction[:] = D[1]
            solid[:] = self.mode=="wall"
            gap[:] = 5.75
            distance[:] = 5.5
        self.state[mask] = 0
        self.state[mask,:2] = direction*distance[:,None]
        self.state[mask,2:4] = direction*solid[:,None]
        self.state[mask,4] = gap*solid
        self.time[mask] = self.hold[mask] = self.rolls[mask] = 0

    def features(self):
        return self.state

    def step(self, action):
        x = self.state
        roll = ROLL[action].bool()
        self.rolls += roll
        old = x[:,:2].norm(dim=1)
        dt = torch.where(roll,.68+.10*torch.rand(self.size),.066+.015*torch.rand(self.size))
        length = torch.where(roll,5.20+.65*torch.rand(self.size),7*dt)
        motion = D[action]*length[:,None]
        advance = (motion*x[:,2:4]).sum(1)
        wall = x[:,2:4].abs().sum(1)>0
        gap = x[:,4].clone()
        after = gap - advance - 5*dt
        # Linear walk, or piecewise linear measured travel. Reject any overlap
        # outside the safe time, including segments that skip an entire box.
        curve = gap[:,None] - advance[:,None]*PROFILE - 5*dt[:,None]*(SAMPLES/.722)
        touching = (torch.minimum(curve[:,1:],curve[:,:-1]) <= .50) & (
                    torch.maximum(curve[:,1:],curve[:,:-1]) >= -.50)
        unsafe = (SAMPLES[:-1] < .065) | (SAMPLES[1:] > .35)
        hit = wall & torch.where(roll, (touching & unsafe).any(1),
                                 (torch.minimum(gap,after)<=.50)&(torch.maximum(gap,after)>=-.50))
        x[:,:2] -= motion
        x[:,4] = after * wall
        x[:,5] = ((x[:,5]+motion[:,0]*x[:,3]-motion[:,1]*x[:,2]+.325) % .65-.325).abs()*wall
        dist = x[:,:2].norm(dim=1)
        self.time += dt
        stopped = (action==0) & (dist<=.75)
        self.hold = torch.where(stopped,torch.where(self.hold>0,self.hold+dt,1e-6),0.)
        x[:,6] = (self.hold/.2).clamp_max(1.)
        success = (self.hold>=.2) & (self.time<=4.5) & ~hit & (~wall | (after<-.5))
        done = hit | success | (self.time>=4.5)
        # train02 historically charged even stationary steps. DIR is unit or zero.
        travel = length * (action != 0) if self.actual_cost else length
        reward = .24*(old-dist) - .10*travel - .14*dt - 3.*hit + 3.*success - 1.*(done & ~hit & ~success)
        return reward, done, success, hit, dt


@torch.no_grad()
def evaluate(net, mode, n=128):
    with torch.random.fork_rng():
        torch.manual_seed(8471)
        env = Sim(n,mode)
        active = torch.ones(n,dtype=torch.bool)
        wins = hits = rolls = clean_one = 0
        sample = []
        for _ in range(72):
            a = net(env.state)[0].argmax(1)
            if active[0]:
                sample.append([round(float(env.state[0,4]),2), int(a[0])])
            _, done, success, hit, _ = env.step(a)
            wins += int((active & success).sum())
            hits += int((active & hit).sum())
            rolls += int(env.rolls[active & done].sum())
            clean_one += int((active & success & (env.rolls==1)).sum())
            active &= ~done
            if not active.any():
                break
        assert not active.any()
        return dict(n=n, wins=wins,hits=hits,rolls=rolls,clean_one=clean_one,example=sample)


def update(net, opt, env):
    rows = []
    with torch.no_grad():
        for _ in range(T):
            state = env.features().clone()
            logits, value = net(state)
            dist = Categorical(logits=logits)
            a = dist.sample()
            r, done, win, hit, dt = env.step(a)
            rows.append((state,a,dist.log_prob(a),value,r,done,win,dt))
            env.reset(done)
        states, actions, old, values, rewards, ends, wins, durations = map(torch.stack,zip(*rows))
        nxt = net(env.features())[1]
        adv = torch.zeros_like(values)
        carry = 0
        for k in reversed(range(T)):
            discount = (.995**(durations[k]/.072))*(~ends[k])
            carry = rewards[k]+discount*nxt-values[k]+discount*.96*carry
            adv[k] = carry
            nxt = values[k]
        returns = (adv+values).flatten()
        adv = (adv.flatten()-adv.mean())/(adv.std()+1e-8)
        states, actions, old = states.flatten(0,1), actions.flatten(), old.flatten()
        assert torch.allclose(Categorical(logits=net(states)[0]).log_prob(actions),old,atol=2e-5)
    for epoch in range(EPOCHS):
        for i in torch.randperm(N*T).split(BATCH):
            logits, val = net(states[i])
            dist = Categorical(logits=logits)
            logratio = dist.log_prob(actions[i])-old[i]
            ratio = logratio.exp()
            loss = -torch.minimum(ratio*adv[i],ratio.clamp(1-CLIP,1+CLIP)*adv[i]).mean()
            loss = loss+.5*(val-returns[i]).square().mean()-ENT*dist.entropy().mean()
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(),.7,error_if_nonfinite=True)
            opt.step()
        with torch.no_grad():
            diff = Categorical(logits=net(states)[0]).log_prob(actions)-old
            kl = float((diff.exp()-1-diff).mean())
            if kl>.025:
                break
    return dict(episodes=int(ends.sum()), wins=int(wins.sum()), kl=kl, epochs=epoch+1)


def train(out, steps, *, actual_cost=False):
    out.mkdir(parents=True,exist_ok=False)
    torch.set_num_threads(1)
    torch.manual_seed(SEED)
    net = Policy()
    opt = torch.optim.Adam(net.parameters(),lr=LR)
    env = Sim(N, actual_cost=actual_cost)
    best, total = -1, 0
    with (out/"history.jsonl").open("x") as log:
        for it in range(steps+1):
            row = update(net,opt,env) if it else dict(episodes=0,wins=0)
            total += row["episodes"]
            row.update(iteration=it, total=total, decisions=it*N*T)
            if it%10==0 or it==steps:
                scores = {k:evaluate(net,k) for k in ("wall","empty","mixed")}
                row["eval"] = scores
                w,e,m = scores.values()
                rank = 3*w["clean_one"] + e["wins"] + m["wins"] - min(128,e["rolls"])
                print(it,total,round(row["wins"]/max(1,row["episodes"]),2),
                      [(v["wins"],v["rolls"]) for v in scores.values()],w["example"][:14],flush=True)
                checkpoint = dict(net=net.state_dict(), optimizer=opt.state_dict(), seed=SEED,
                                  iteration=it, episodes=total, validation=scores)
                if actual_cost:
                    checkpoint["actual_cost"] = True
                    torch.save(checkpoint,out/f"iter{it:03}.pt")
                torch.save(checkpoint,out/"latest.pt")
                if rank>best:
                    best = rank
                    torch.save(checkpoint,out/"best.pt")
            print(json.dumps(row),file=log,flush=True)
    restored = torch.load(out/"best.pt",weights_only=True)
    net.load_state_dict(restored["net"])
    assert all(evaluate(net,k)==s for k,s in restored["validation"].items())
    print("restored",restored["iteration"],restored["validation"])


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    p.add_argument("--updates",type=int,default=180)
    p.add_argument("--actual-cost",action="store_true")
    args = p.parse_args()
    train(args.out,args.updates,actual_cost=args.actual_cost)
