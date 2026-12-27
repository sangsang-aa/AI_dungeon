"""Course PPO training with speed and lateral distances for one row."""
import argparse
import json
from pathlib import Path
import torch

from etg_gym.course_policy import RowPolicy, side_distances
from scripts.adr184_train import Sim, SEED, N, T, LR, update


class RowSim(Sim):
    def __init__(self,n,mode="mixed"):
        super().__init__(n,mode,actual_cost=True)

    def features(self):
        x = self.state
        live = x[:,2:4].norm(dim=1)
        offset = x[:,0]*x[:,3]-x[:,1]*x[:,2]
        lateral = offset[:,None]+torch.arange(-13,14)*.65
        side = side_distances(lateral)*live[:,None]
        return torch.cat((x,live[:,None],side),1)


@torch.no_grad()
def validate(net, cls, mode):
    with torch.random.fork_rng():
        torch.manual_seed(8471)
        env = cls(N,mode)
        active = torch.ones(N,dtype=torch.bool)
        wins = hit_count = rolls = one = walk = 0
        for _ in range(72):
            a = net(env.features())[0].argmax(1)
            _, done, win, hit, _ = env.step(a)
            wins += int((active & win).sum())
            hit_count += int((active & hit).sum())
            rolls += int(env.rolls[active & done].sum())
            one += int((active & win & (env.rolls==1)).sum())
            walk += int((active & win & (env.rolls==0)).sum())
            active &= ~done
            if not active.any():
                break
        assert not active.any()
        return dict(n=N,wins=wins,hits=hit_count,rolls=rolls,one=one,walk=walk)


def train(out, steps, cls=RowSim, seed=SEED, modes=("wall","empty","mixed")):
    out.mkdir(parents=True,exist_ok=False)
    torch.set_num_threads(1)
    torch.manual_seed(seed)
    net = RowPolicy()
    opt = torch.optim.Adam(net.parameters(),lr=LR)
    env = cls(N)
    best, total = -1, 0
    with (out/"history.jsonl").open("x") as log:
        for it in range(steps+1):
            row = update(net,opt,env) if it else dict(episodes=0,wins=0)
            total += row["episodes"]
            row.update(iteration=it,total=total,decisions=it*N*T)
            if it%10==0 or it==steps:
                val = {k:validate(net,cls,k) for k in modes}
                row["eval"] = val
                metrics = [val["wall"]["one"],val["empty"]["walk"],val["mixed"]["wins"]]
                if "gap" in val:
                    metrics.extend([val["gap"]["walk"],val["solid"]["one"]])
                rank = sum(metrics)+2*min(metrics)
                print(it,total,metrics,flush=True)
                checkpoint = dict(net=net.state_dict(),optimizer=opt.state_dict(),seed=seed,
                                  policy="row-v1",environment=cls.__name__,iteration=it,
                                  episodes=total,validation=val)
                torch.save(checkpoint,out/f"iter{it:03}.pt")
                if rank>best:
                    best = rank
                    torch.save(checkpoint,out/"best.pt")
            print(json.dumps(row),file=log,flush=True)
    restored = torch.load(out/"best.pt",weights_only=True)
    net.load_state_dict(restored["net"])
    assert all(validate(net,cls,k)==s for k,s in restored["validation"].items())
    print("restored",restored["iteration"],restored["validation"])


if __name__=="__main__":
    p = argparse.ArgumentParser()
    p.add_argument("out",type=Path)
    train(p.parse_args().out,120)
