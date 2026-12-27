import itertools
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import Mock

import torch

from etg_gym.attack_obs import AttackPPO
from etg_gym.attack_probe import inspect_frame
from etg_gym.course_survival import Survival
from etg_gym.red_layout import RedClient, schedule, attack_layouts, replay_events
from scripts.adr190_red import decide
from scripts.adr190_train import update
from scripts.adr196_ppo import checkpoint, plan, optimizer, same
from tests.test_adr193_attack import frame, shot


class FourSideTests(unittest.TestCase):
    def test_layouts(self):
        items = plan()
        self.assertEqual(items,plan())
        sites = {tuple(i["sites"]) for i in items}
        self.assertEqual(len(sites),128)
        self.assertTrue(sites.isdisjoint(itertools.chain.from_iterable(schedule().values())))
        self.assertTrue(sites.isdisjoint(attack_layouts()))
        for i in range(0,128,4):
            batch = items[i:i+4]
            self.assertTrue(all(set(s["sides"])==set("1234") for s in batch))
            self.assertEqual(Counter("".join(s["sides"] for s in batch)),dict.fromkeys("1234",6))

    def test_mixed(self):
        sites = (2,5,8)
        client = RedClient(sites,"123421",True)
        client.sock = Mock()
        req = client.send_action(reset=1,shot_velocity=1,red_shotgun=3)
        self.assertEqual((req["red_trap"],req["attack_probe"]),(123421,1))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"events"
            p.write_text(json.dumps(dict(kind="send",request=req)))
            packet = next(replay_events(p,sites,"123421",True))["request"]
            self.assertNotIn("attack_probe",packet)
            self.assertNotIn("red_trap",packet)
        raw = frame(0,shot(-10))
        raw["course"] = dict(version=2)
        raw["projectiles"]["items"].append(dict(course_id=-7))
        raw["projectiles"]["count"] = 2
        self.assertEqual(list(inspect_frame(raw,timed=True)[1]),[-10])
        with self.assertRaises(ValueError):
            inspect_frame(raw)
        raw["projectiles"]["items"][1]["source_id"] = -1
        with self.assertRaises(ValueError):
            inspect_frame(raw,timed=True)

    def test_real_update_replay(self):
        torch.manual_seed(19627)
        base = Survival().eval()
        net = AttackPPO(base).eval()
        raw = frame(0)
        raw["room"]["enemies"][0]["gun"]["prefire"] = True
        rng = torch.Generator().manual_seed(14)
        old = torch.Generator().manual_seed(14)
        rows = []
        for i in range(48):
            a,r = decide(net,raw,3,0,i%2,rng)
            b,s = decide(base,raw,3,0,i%2,old)
            self.assertEqual((a,r["v"],r["logp"]),(b,s["v"],s["logp"]))
            r.update(base=0.,reward=.1 if i%3 else -.5)
            rows.append(r)
        opt = optimizer(net)
        before = {k:v.clone() for k,v in net.state_dict().items()}
        result = update(net,opt,[rows],100)
        self.assertGreater(float(net.actor_delta.weight.detach().norm()),0.)
        self.assertTrue(all(torch.equal(v,before[k]) for k,v in net.state_dict().items()
                            if k.startswith("base.course.")))
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/"step.pt"
            checkpoint(path,net,opt,result,True)
            net.load_state_dict(before)
            opt = optimizer(net)
            self.assertEqual(update(net,opt,[rows],100),result)
            checkpoint(path,net,opt,result,False)
        self.assertFalse(same(before,net.state_dict()))
