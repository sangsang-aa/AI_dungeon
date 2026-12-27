import unittest

import numpy as np
import torch

from etg_gym.course_survival import Survival
from scripts.adr176_action_audit import predict
from scripts.adr195_init import distribution, reset_head, metrics, compare, first_c, safety, stop_boundary
from tests.test_adr193_attack import frame, shot


class InitTests(unittest.TestCase):
    def test_scale_boundary(self):
        scores = torch.zeros(5,17,dtype=torch.float64)
        scores[:,0] = torch.arange(2,7)
        button = torch.tensor([True,False,True,False,False])
        target = float(distribution(scores*.625,button)[:,0].mean())
        self.assertAlmostEqual(stop_boundary(scores,button,target),.625,places=9)
        with self.assertRaises(ValueError):
            stop_boundary(scores,button,1.)
        scores[1,2] = 9
        with self.assertRaises(ValueError):
            stop_boundary(scores,button,target)

    def test_mask_and_rank(self):
        scores = torch.arange(17).float().repeat(2,1)
        prev = scores.clone()
        button = torch.tensor([False,True])
        full = distribution(scores,button)
        softer = distribution(scores*.5,button)
        self.assertTrue(torch.equal(prev,scores))
        self.assertEqual(full.argmax(1).tolist(),[16,8])
        self.assertTrue(torch.equal(full.argmax(1),softer.argmax(1)))
        self.assertEqual(softer[1,9:].sum().item(),0.)
        self.assertTrue((full.max(1).values>softer.max(1).values).all())
        scores[0,9] = float("nan")
        with self.assertRaises(ValueError):
            distribution(scores,button)

    def test_seeds_and_immutability(self):
        base = Survival().eval()
        rng = torch.get_rng_state().clone()
        before = {k:v.clone() for k,v in base.state_dict().items()}
        a,b,c = [reset_head(base.scorer,i) for i in (19501,19501,19502)]
        self.assertTrue(torch.equal(torch.get_rng_state(),rng))
        self.assertTrue(all(torch.equal(t,before[k]) for k,t in base.state_dict().items()))
        self.assertTrue(all(torch.equal(t,b.state_dict()[k]) for k,t in a.state_dict().items()))
        for i in (0,2,4):
            self.assertFalse(torch.equal(a[i].weight,c[i].weight))
            self.assertFalse(torch.equal(a[i].weight,base.scorer[i].weight))

    def test_eligibility(self):
        prob = torch.zeros(3,17,dtype=torch.float64)
        prob[0,1],prob[0,9],prob[0,10] = .5,.2,.3
        prob[1,9] = prob[2,10] = 1.
        safe = torch.zeros(3,17,dtype=torch.bool)
        safe[0,[1,9]] = True
        old = torch.tensor([1,2,3])
        result = metrics(prob,old,safe,torch.tensor([True,True,False]))
        self.assertEqual((result["eligible"],result["old_safe"]),(2,1))
        self.assertAlmostEqual(result["retain"],.5)
        self.assertAlmostEqual(result["safe_roll"],.1)
        self.assertAlmostEqual(result["bad_roll"],.65)
        self.assertAlmostEqual(result["top_bad_roll"],.5)
        empty = metrics(prob,old,safe,torch.zeros(3,dtype=torch.bool))
        self.assertIsNone(empty["retain"])
        self.assertIsNone(empty["bad_roll"])

    def test_cohorts_and_recount(self):
        base = Survival().eval()
        x = torch.arange(17*46).float().reshape(17,46)/100.
        rows = [dict(x=x,score=torch.arange(17).float(),a=(8 if i else 16),
                     button=bool(i),safe=np.ones(17,bool),groups=["both",str(i)]) for i in range(2)]
        data = compare(base,rows)
        self.assertEqual(data,compare(base,rows))
        self.assertEqual(data["plans"]["full"]["both"]["top_same"],1.)
        self.assertEqual(data["plans"]["reset_max"]["1"]["roll"],0.)
        self.assertEqual(len(data["seeds"]),8)
        self.assertAlmostEqual(data["plans"]["reset_mean"]["both"]["roll"],
                               np.mean([s["both"]["roll"] for s in data["seeds"].values()]))

    def test_first_c_and_gaps(self):
        p = [dict(group=g,ep=e,step=s) for e,s,g in
             [(1,0,"B"),(1,1,"C"),(1,2,"C"),(2,3,"C"),(2,6,"C")]]
        self.assertEqual(first_c(p),{1,3,6})
        for x in (11.25,12.,14.,16.,19.):
            b = shot(-5)
            b.update(x=x,y=11.125)
            raw = frame(1,b)
            pred = predict(raw)
            group,safe = safety(raw)
            self.assertEqual(pred["group"],group)
            self.assertEqual((~safe[9:]).tolist(),pred["unsafe"])
            self.assertEqual(bool(safe[0]),group=="A" or pred["escape"]>0)
