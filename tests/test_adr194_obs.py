import unittest
from copy import deepcopy

import torch

from etg_gym.attack_obs import AttackAdapter, FIELDS, SCALE, observe, gun_features
from etg_gym.course_survival import Survival
from scripts.adr194_obs import outcome, signals, summarize
from tests.test_adr193_attack import frame, shot


class AttackObsTests(unittest.TestCase):
    def test_permutation_ids_and_no_memory(self):
        raw = frame(0,shot(10))
        raw["room"]["enemies"][1]["gun"]["prefire"] = True
        before = observe(raw)
        swapped = deepcopy(raw)
        swapped["room"]["enemies"].reverse()
        for i,e in enumerate(swapped["room"]["enemies"]):
            e.update(actor_id=i+50,facing=None)
            e["gun"]["firing"] = True
        swapped["projectiles"]["items"][0].update(shot_id=-90,source_id=52)
        swapped.update(time=20,seq=800)
        for x,y in zip(before,observe(swapped)):
            self.assertTrue(torch.equal(x,y))
        self.assertEqual(int(before[2][0,:,2].sum()),1)
        self.assertEqual(float(observe(frame(0))[2][0,:,2].sum()),0)

    def test_missing_states(self):
        raw = frame(0)
        a,b,c = raw["room"]["enemies"]
        a["gun"] = None
        b["gun"].update(configured=False,prefire=None)
        self.assertEqual(gun_features(raw)[0,:,:3].tolist(),[[0,0,0],[1,0,0],[1,1,0]])
        c["gun"].update(prefire=None)
        self.assertEqual(float(gun_features(raw)[0,:,1].sum()),0)
        raw["room"]["enemies"].pop()
        self.assertEqual(gun_features(raw).shape,(17,3,len(FIELDS)))
        self.assertTrue(torch.equal(gun_features(raw)[:,2],torch.zeros(17,len(FIELDS))))

    def test_reject_old_or_malformed(self):
        for update in (dict(x=float("inf")),dict(angle=True),dict(prefire=1),
                       dict(configured=False,prefire=False)):
            raw = frame(0)
            raw["room"]["enemies"][0]["gun"].update(update)
            with self.assertRaises(ValueError):
                observe(raw)
        raw = frame(0)
        del raw["attack_version"]
        with self.assertRaises(ValueError):
            observe(raw)

    def test_signed_axes_and_wall(self):
        raw = frame(0)
        a,b,c = raw["room"]["enemies"]
        a["gun"] = b["gun"] = None
        p = raw["player"]
        p.update(x=18.5,y=10)
        c["gun"].update(angle=0,x=17.5,y=10.5)
        x = gun_features(raw)
        self.assertAlmostEqual(float(x[0,2,7]*SCALE),1.)
        self.assertAlmostEqual(float(x[0,2,8]*SCALE),-.5)
        self.assertAlmostEqual(float(x[3,2,-2]*SCALE),1.063,places=5)
        self.assertGreater(x[9,2,10],x[1,2,10])
        c["gun"]["angle"] = -360
        self.assertTrue(torch.equal(x,gun_features(raw)))
        c["gun"]["angle"] = 90
        vertical = gun_features(raw)
        self.assertAlmostEqual(float(vertical[0,2,7]*SCALE),-.5)
        self.assertAlmostEqual(float(vertical[0,2,8]*SCALE),-1.)

    def test_same_source(self):
        raw = frame(0)
        a,b,c = raw["room"]["enemies"]
        p = raw["player"]
        a["gun"].update(x=p["x"]+.5,y=p["y"])
        b["gun"]["prefire"] = c["gun"]["prefire"] = True
        _,geom,guns = observe(raw)
        flags = signals(raw,geom,guns)["flags"]
        self.assertTrue(flags["prefire"] and flags["muzzle"])
        self.assertFalse(flags["same_gun"])
        a["gun"]["prefire"] = True
        _,g,new = observe(raw)
        self.assertTrue(signals(raw,g,new)["flags"]["same_gun"])
        self.assertEqual(float(new[0,:,2].sum()),3)
        self.assertTrue(torch.equal(geom,g))

    def test_frozen_compatibility_and_gradients(self):
        torch.manual_seed(194)
        base = Survival()
        net = AttackAdapter(base)
        ctx,geom,guns = observe(frame(0))
        x = base.embed(ctx[None],geom[None])
        scores,value = net(x,guns[None])
        old,old_value = base(x)
        self.assertTrue(torch.equal(scores,old) and torch.equal(value,old_value))
        (scores[0,0]-scores[0,1]+value.sum()).backward()
        for layer in (net.actor_delta,net.value_delta):
            self.assertGreater(float(layer.weight.grad.norm()),0)
        self.assertTrue(all(p.grad is None for p in base.parameters()))
        with self.assertRaises(ValueError):
            net(x,guns[None,:,:2])
        with torch.no_grad():
            net.actor_delta.weight.fill_(.1)
            net.value_delta.weight.fill_(.1)
        no_gun = torch.zeros_like(guns)
        scores,value = net(x,no_gun[None])
        self.assertTrue(torch.equal(scores,old) and torch.equal(value,old_value))

    def test_stationary_windows(self):
        frames = [frame(n) for n in range(5)]
        trace = [[i,0] for i in range(1,5)]
        self.assertEqual(outcome(frames,trace,0),("clean",None))
        self.assertEqual(outcome(frames,trace,1),("tail",None))
        frames[-1]["player"]["hp"] = 2.5
        self.assertEqual(outcome(frames,trace,1),("hit",4))
        trace[2][1] = 1
        self.assertEqual(outcome(frames,trace,1),("changed",None))
        self.assertEqual(outcome(frames,trace,3),("hit",4))
        rows = [dict(label="hit",hit=4,flags=dict(same_gun=True),stop_probability=.9999)]*4
        self.assertEqual(summarize(rows)["alerts"]["same_gun"],dict(hit=4,events=1,clean=0,changed=0))
