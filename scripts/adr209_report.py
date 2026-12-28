"""Recount action windows, rolling losses and conditional ablation in verified holdout trials."""
import argparse
from collections import Counter
import json
from pathlib import Path
import torch

from etg_gym.body_obs import LEGACY, N, SLOTS, FIELDS
from scripts.adr209_ppo import initial, setup, read, check, sha, old, BATCHES, d
from scripts.adr208_compare import windows


@torch.no_grad()
def audit(home, net, model, item):
    meta = read(home/"accepted.json")
    row = meta["row"]
    folder = home/str(meta["attempt"])
    check(meta["source"]==sha(model) and meta["item"]==item and
          all(sha(folder/name)==row[key] for name,key in
              (("wire.jsonl","wire"),("live.json","record"),("choices.pt","choices"))),"invalid evidence")
    choices = torch.load(folder/"choices.pt",weights_only=True)
    data = read(folder/"live.json")
    frames = {}
    with (folder/"wire.jsonl").open(encoding="utf8") as f:
        for line in f:
            item = json.loads(line)
            if item["kind"]=="recv" and item["raw"]["seq"]>=row["first"]:
                raw = item["raw"]
                frames[raw["seq"]] = raw
    check(len(frames)==row["steps"]+1,"frames")
    losses = []
    idle = 0.
    for q,a,reward,_ in data["trace"]:
        pre,post = frames[q-1],frames[q]
        idle = (idle+post["time"]-pre["time"]) if not a else 0.
        dead = post["events"]["death_count"]>pre["events"]["death_count"]
        loss = pre["player"]["hp"]-(0 if dead else post["player"]["hp"])
        credited = min(60-(pre["time"]-frames[row["first"]]["time"]),post["time"]-pre["time"])
        check(abs(reward-(.1*credited-loss-3*dead))<1e-6,"per-step survival credit")
        if loss:
            losses.append((post["time"],loss,idle))
    check(sum(v for _,v,_ in losses)==row["damage"],"loss accounting")

    x = torch.stack([c["x"] for c in choices])
    button = torch.tensor([c["button"] for c in choices])
    mask = button[:,None] & (torch.arange(17)[None]>=9)
    small = net(x,ablate=True)[0].masked_fill(mask,-torch.inf).argmax(-1)
    full = net(x)[0].masked_fill(mask,-torch.inf).argmax(-1)
    check(torch.equal(full,torch.tensor([c["a"] for c in choices])),"batch argmax changed")
    outcome = Counter(decisions=len(choices),long_idle_losses=sum(t>=.5 for _,_,t in losses))
    # Compare choices against the actual callback for the same command and actor.
    events = {(ev["action"],ev["source"]["actor"]) for i in data["incidents"]
              for ev in i["events"] if ev["kind"]=="contact"}
    for j,group in enumerate(windows(data["trace"])):
        seq,action = group[0][:2]
        raw = frames[seq-1]
        p = raw["player"]
        end = frames[group[-1][0]]
        near = min((e["x"]-p["x"])**2+(e["y"]-p["y"])**2 for e in raw["room"]["enemies"])<=4
        if near:
            outcome["near"] += 1
        if action>=9:
            outcome["rolls"] += 1
            if end["player"]["rolling"] or frames[row["last"]]["time"] < end["time"]+.2-1e-8:
                outcome["truncated_rolls"] += 1
            if any(raw["time"]<t<=end["time"]+.2+1e-8 for t,_,_ in losses):
                outcome["roll_loss_windows"] += 1
        body = x[j,:,LEGACY:].reshape(17,SLOTS,N)
        risk = body[:,:,FIELDS.index("overlap")].amax(1).bool()
        outcome["actions_with_body_alternative"] += int(risk.any() and not risk.all())
        if full[j]!=small[j]:
            outcome["changed"] += 1
            outcome["near_changed"] += int(near)
            outcome["changed_to_clear"] += int(risk[small[j]] and not risk[full[j]])
            outcome["changed_to_overlap"] += int(not risk[small[j]] and risk[full[j]])
        # Pre-specified strict interior, clipped to actual decision window, including lock.
        if not row["death"]:
            from scripts.adr208_compare import penetrates
            predicted = penetrates(raw,action,end["time"]-raw["time"])
            commands = {frames[q]["last_action_seq"] for q,_,_,_ in group}
            real = {actor for cmd,actor in events if cmd in commands}
            actors = {e["body_id"] for e in raw["room"]["enemies"]}
            check(real<=actors,"orphan contact")
            warned = {raw["room"]["enemies"][k]["body_id"] for k in predicted}
            outcome["tp"] += len(real & warned)
            outcome["fp"] += len(warned-real)
            outcome["fn"] += len(real-warned)
            outcome["predicted_windows"] += len(actors)
    check(outcome["rolls"]==row["rolls"],"roll count")
    return dict(outcome)


def report(root,group):
    config = setup(root,False)
    net = initial()
    model = d.MODEL
    if group=="after":
        model = root/"train"/f"update{BATCHES:02}.pt"
        check(sha(model)==read(model.with_suffix(".json"))["hash"],"checkpoint drift")
        net.load_state_dict(torch.load(model,weights_only=True)["net"])
    rows = [audit(root/group/f"{i:02}",net,model,item) for i,item in enumerate(config["evaluation"])]
    total = sum(map(Counter,rows),Counter())
    check(total["changed"]==read(root/group/"report.json")["ablation"]["changed"],"ablation mismatch")
    return dict(group=group,rows=rows,total=dict(total))


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root",type=Path)
    p.add_argument("group",choices=("before","after","matched"))
    p.add_argument("output",type=Path)
    args = p.parse_args()
    torch.set_num_threads(1)
    data = report(args.root,args.group)
    old.confirm(args.output,data,True)
    print(data["total"])
