import torch
import unittest
from scripts.adr188_mixed import MixedSim
from tests.test_adr187_row import obs
from etg_gym.course_policy import RowPolicy


class Mixed(unittest.TestCase):
    def test_inputs(self):
        env = MixedSim(3,"wall")
        env.opening[1] = 1.3
        env.speed[2] = 3.
        for i,(layout,speed) in enumerate([("solid",5.),("gap",5.),("solid",3.)]):
            torch.testing.assert_close(env.features()[i],RowPolicy.encode(obs(layout,speed)))

    def test_gap(self):
        env = MixedSim(4,"wall")
        env.state[:,4] = torch.tensor([.7,.7,2.5,5.75])
        env.opening[1] = 1.3
        hit = env.step(torch.tensor([1,1,9,9]))[3]
        self.assertEqual(hit.tolist(),[True,False,False,True])

    def test_wait(self):
        env = MixedSim(1,"wall")
        r,_,_,_,dt = env.step(torch.tensor([0]))
        self.assertAlmostEqual(float(r/dt),-.14,6)
