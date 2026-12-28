import copy
import itertools
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import torch
from etg_gym.body_obs import FIELDS, features
from scripts import adr209_ppo as t


class Schedule(unittest.TestCase):
    def test_disjoint(self):
        train,ev = t.plan()
        self.assertEqual((train,ev),t.plan())
        self.assertEqual(len(set(tuple(i["sites"]) for i in train)),128)
        self.assertEqual(len(ev),12)
        used = set(map(tuple,(i["sites"] for i in train))) | set(t.attack_layouts())
        used.update(itertools.chain.from_iterable(t.schedule().values()))
        self.assertTrue(used.isdisjoint(tuple(i["sites"]) for i in ev))
        self.assertEqual([i["sites"] for i in ev[:6]],[i["sites"] for i in ev[6:]])
        self.assertTrue(all(i["seed"] is None for i in ev))


ROOT = Path("artifacts/adr208_body/live01")


@unittest.skipUnless(ROOT.is_dir() and t.d.MODEL.is_file(),"local frozen model and wires")
class BodyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.frames = {}
        with (ROOT/"sides1/wire.jsonl").open(encoding="utf8") as f:
            for line in f:
                e = json.loads(line)
                if e["kind"]=="recv":
                    cls.frames[e["raw"]["seq"]] = e["raw"]

    def test_touch_and_inward(self):
        x = features(self.frames[5086],self.frames[5085])
        self.assertEqual(tuple(x.shape),(17,3,len(FIELDS)))
        self.assertEqual(x[0,:,FIELDS.index("overlap")].sum().item(),0)
        self.assertGreater(x[3,:,FIELDS.index("overlap")].sum().item(),0)
        self.assertEqual(x[7,:,FIELDS.index("overlap")].sum().item(),0)
        self.assertTrue(torch.isfinite(x).all())
        self.assertTrue((x[:,:,FIELDS.index("has_history")]==1).all())
        self.assertTrue((x[0,:,FIELDS.index("vs_stop")]==0).all())
        self.assertTrue((x[:,:,-1].min()>=0) and (x[:,:,-1].max()<=1))

    def test_exchange_and_no_leak(self):
        r,prev = copy.deepcopy(self.frames[5086]),self.frames[5085]
        expected = features(r,prev)
        r["room"]["enemies"].reverse()
        r.pop("damage_probe")
        r.pop("events")
        for e in r["room"]["enemies"]:
            e.pop("guid")
        self.assertTrue(torch.equal(expected,features(r,prev)))
        self.assertFalse(features(r)[:,:,FIELDS.index("has_history")].any())
        with self.assertRaises(ValueError):
            features(r,self.frames[5084])

    def test_missing_vs_disabled(self):
        r = copy.deepcopy(self.frames[5086])
        for e in r["room"]["enemies"]:
            e["body_pairs"] = []
        self.assertFalse(features(r)[:,:,FIELDS.index("paired")].any())
        r["player"]["body"] = None
        with self.assertRaises(ValueError):
            features(r)

    def test_full_wire(self):
        item = t.read(ROOT/"setup.json")["plan"][6]
        folder = ROOT/item.pop("name")
        client = t.d.Wire(t.playback(folder/"wire.jsonl",**item))
        with patch.object(t.d.DamageClient,"connect",side_effect=AssertionError):
            data,choices = t.play(t.initial(),client,**item,seed=None)
        old = t.read(folder/"live.json")
        self.assertEqual(data["trace"],old["trace"])
        self.assertEqual(data["incidents"],old["incidents"])
        self.assertEqual(t.ablation(t.initial(),choices)["changed"],0)

    def test_ppo_smoke(self):
        net = t.initial()
        before = copy.deepcopy(net.state_dict())
        rng = torch.Generator().manual_seed(209)
        batch = []
        for i in range(5040,5110):
            c = t.decision(net,self.frames[i],self.frames[i-1],False,rng)
            c.update(base=0.,reward=.01 if i%3 else -.5)
            batch.append(c)
        report = t.optimize(net,t.optimizer(net),[batch],20928)
        self.assertTrue(report["kl"])
        self.assertFalse(any(p.requires_grad for p in net.parameters()))
        for key in ("body_actor.weight","body_critic.weight","body_encoder.0.weight","base.scorer.0.weight"):
            self.assertFalse(torch.equal(before[key],net.state_dict()[key]))
        self.assertTrue(all(torch.equal(before[k],v) for k,v in net.state_dict().items() if k.startswith("base.course.")))
