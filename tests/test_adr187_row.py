import unittest
import torch
import numpy as np
from etg_gym.course_policy import RowPolicy
from scripts.adr185_transfer import row,observe,ORIGIN
from scripts.adr187_row import RowSim


def obs(kind,speed=5.,side=0.):
    n = np.array([0.,1.])
    return observe(row(kind,n,5.75)+[side,0],-n*speed,ORIGIN,0.,[1,0,.275,.0375,1,0,0])


class RowTests(unittest.TestCase):
    def test_same_as_sim(self):
        for kind,mode in [("solid","wall"),("empty","empty")]:
            x = RowPolicy.encode(obs(kind))
            torch.testing.assert_close(x,RowSim(1,mode).features()[0])

    def test_speed(self):
        for value in (3.,5.,8.):
            self.assertAlmostEqual(float(RowPolicy.encode(obs("gap",value))[8]),value/5,5)

    def test_sides(self):
        a = RowPolicy.encode(obs("gap",side=.2))
        b = RowPolicy.encode(obs("gap",side=-.2))
        torch.testing.assert_close(a[9:],b[9:].flip(0))
        self.assertLess(a[9],a[10])
        raw = obs("solid")
        raw["shots"][1,4] *= .7
        with self.assertRaises(ValueError):
            RowPolicy.encode(raw)
