import copy
import json
import unittest
import torch
from scripts import adr210_init as s


class InitTest(unittest.TestCase):
    def test_disjoint(self):
        plan=s.plan()
        self.assertEqual(len(set(tuple(row["sites"]) for row in plan)),15)
        self.assertTrue(all(item["seed"] is None and not item["sides"] for item in plan[12:]))
        self.assertEqual(sum(bool(item["sides"]) for item in plan),3)

    def test_reset(self):
        a,b,c=[s.initial(g).state_dict() for g in "ABC"]
        self.assertTrue(all(torch.equal(b[k],c[k] if k.startswith(s.HEADS) else a[k]) for k in a))
        self.assertFalse(torch.equal(c["base.course.actor.0.weight"],a["base.course.actor.0.weight"]))
        self.assertFalse(torch.equal(a["body_actor.weight"],b["body_actor.weight"]))

    def test_exact_inputs(self):
        torch.set_num_threads(1)
        old=s.t.initial()
        old.load_state_dict(torch.load(s.MODEL,weights_only=True)["net"])
        net=s.initial("A")
        p=s.SOURCE/"after/00"
        f=p/str(s.read(p/"accepted.json")["attempt"])/"wire.jsonl"
        with f.open(encoding="utf8") as stream:
            first=s.read(p/"accepted.json")["row"]["first"]
            frames=[v["raw"] for line in stream if (v:=json.loads(line))["kind"]=="recv"
                    and v["raw"]["seq"]>=first]
        samples=[]
        for i in range(1,100):
            raw,prev=frames[i],frames[i-1]
            ctx,geom=s.project(raw,red_count=3)
            ref=old.pack(raw,ctx,geom,prev)
            x=net.pack(raw,ctx,geom,prev)
            self.assertTrue(torch.equal(net.encoded(x),ref))
            self.assertTrue(s.same(net(x),old(ref)))
            samples.append(x)
        r=copy.deepcopy(raw)
        r.pop("damage_probe")
        r.pop("events")
        r["room"]["enemies"].reverse()
        self.assertTrue(torch.equal(x,net.pack(r,*s.project(r,red_count=3),prev)))
        for g in "ABC":
            model=s.initial(g)
            entries=[]
            rng=torch.Generator().manual_seed(8)
            for i,v in enumerate(samples):
                scores,value=model(v)
                dist=torch.distributions.Categorical(logits=scores)
                a=int(torch.multinomial(dist.probs[0],1,generator=rng))
                entries.append(dict(a=a,v=float(value[0]),base=0.,reward=.01 if i%4 else -.5,
                                    button=False,x=v[0],logp=float(dist.logits[0,a])))
            result=s.optimize(model,s.optimizer(model),[entries],123)
            self.assertGreater(result["course_delta"],0)
            self.assertGreater(result["delta"],0)
