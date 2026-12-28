"""Matched observations and live initialization comparison, no game connection."""
import argparse
from collections import Counter
from pathlib import Path
import json
import torch
from scripts import adr210_init as s


def reference():
    net=s.initial("A")
    observations=[]
    mask=[]
    frames=[]
    for i in range(6):
        home=s.SOURCE/"after"/f"{i:02}"
        meta=s.read(home/"accepted.json")
        folder=home/str(meta["attempt"])
        row=meta["row"]
        s.check(s.sha(folder/"wire.jsonl")==row["wire"] and s.sha(folder/"choices.pt")==row["choices"],"reference drift")
        with (folder/"wire.jsonl").open(encoding="utf8") as f:
            raw={r["seq"]:r for line in f if (e:=json.loads(line))["kind"]=="recv"
                 and row["first"]<=(r:=e["raw"])["seq"]}
        choices=iter(torch.load(folder/"choices.pt",weights_only=True))
        for q,a,_,decision in s.read(folder/"live.json")["trace"]:
            if decision is None:
                continue
            r=raw[q-1]
            c=next(choices)
            value=net.pack(r,*s.project(r,red_count=3),raw.get(q-2))
            s.check(torch.equal(net.encoded(value)[0],c["x"]),"input mismatch")
            observations.append(value[0])
            mask.append(c["button"])
            frames.append([i,q-1,a])
        s.check(next(choices,None) is None,"missing decisions")
    return torch.stack(observations),torch.tensor(mask),torch.tensor(frames)


def flags(x):
    guns=x[:,:,30:75].reshape(-1,17,3,15)
    visibly_empty=x[:,0,13]==0
    prefire=guns[:,0,:,2].bool().any(1)
    return dict(empty=visibly_empty,warning=visibly_empty & prefire,
                quiet=visibly_empty & ~prefire,visible=~visibly_empty)


@torch.no_grad()
def measure(net,x,buttons,frames):
    mask=buttons[:,None] & (torch.arange(17)[None]>=9)
    score=net(x)[0].masked_fill(mask,-torch.inf)
    action=score.argmax(1)
    p=score.softmax(1)[:,0]
    margin=score[:,0]-score[:,1:].amax(1)
    ablated=x.clone()
    ablated[:,:,32:75:15]=0
    disabled=net(ablated)[0].masked_fill(mask,-torch.inf)
    alt=disabled.argmax(1)
    result={}
    for key,select in flags(x).items():
        idx=select.nonzero().flatten()
        new=frames[idx,1]-frames[idx-1,1]!=1
        new |= frames[idx,0]!=frames[idx-1,0]
        new |= idx==0
        new |= ~select[idx-1]
        first=idx[new]
        a=action[idx]
        result[key]=dict(n=len(idx),stop=int((a==0).sum()),walk=int(((a>0)&(a<=8)).sum()),
                         roll=int((a>=9).sum()),p_stop=float(p[idx].mean()),
                         p_move=float(score[idx].softmax(1)[:,1:].sum(1).mean()),
                         gap=float(margin[idx].median()),windows=len(first),
                         first_stop=int((action[first]==0).sum()),
                         changed=int((a!=alt[idx]).sum()),
                         stop_change=float((p[idx]-disabled[idx].softmax(1)[:,0]).mean()))
    result["diff_from_recorded"]=int((action!=frames[:,2]).sum())
    return result


def live_stats(root):
    results={}
    for group in ("A","B","C"):
        for phase,n in (("train",12),("eval",3)):
            counters=Counter()
            for i in range(n):
                path=root/group/phase/(f"{i:02}" if phase=="train" else str(i))
                meta=s.read(path/"accepted.json")
                folder=path/str(meta["attempt"])
                s.check(s.sha(folder/"choices.pt")==meta["row"]["choices"],"choices")
                choices=torch.load(folder/"choices.pt",weights_only=True)
                a=torch.tensor([r["a"] for r in choices])
                for k,select in flags(torch.stack([r["x"] for r in choices])).items():
                    counters[k]+=int(select.sum())
                    counters[k+"_stop"]+=int(((a==0)&select).sum())
                counters["roll"]+=int((a>=9).sum())
            results[group+phase]=dict(counters)
    return results


def main(root,final):
    torch.set_num_threads(1)
    inputs=reference()
    out={}
    for group in "ABC":
        net=s.initial(group)
        init=measure(net,*inputs)
        if group=="A":
            s.check(not init["diff_from_recorded"] and init["warning"]["n"]==87,"anchor")
        runs=[init]
        if group!="A":
            runs.extend(measure(s.initial(group,s.SEED+i),*inputs) for i in range(1,8))
        out[group]=runs
        print(group,"warning, quiet, visible",[(v["warning"]["stop"],v["quiet"]["stop"],v["visible"]["stop"]) for v in runs])
    s.confirm(root/"init_metrics.json",out,True)
    if final:
        result={}
        for group in "ABC":
            net=s.initial(group)
            for i in (1,2,3):
                path=root/group/f"update{i}.pt"
                s.check(s.sha(path)==s.read(path.with_suffix(".json"))["hash"],"checkpoint drift")
                net.load_state_dict(torch.load(path,weights_only=True)["net"])
                stats=measure(net,*inputs)
                result[group+str(i)]=stats
                print(group,i,stats["warning"],stats["quiet"]["stop"])
        s.confirm(root/"metrics.json",dict(fixed=result,live=live_stats(root)),True)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("--final",action="store_true")
    a=p.parse_args()
    main(a.root,a.final)
