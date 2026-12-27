import unittest
import torch
from scripts.adr184_train import Sim


class Cost(unittest.TestCase):
    def test_paired(self):
        with torch.random.fork_rng():
            def sample(actual):
                torch.manual_seed(18427)
                env = Sim(6,"wall",actual_cost=actual)
                env.state[2,4] = .6
                env.state[3,4] = 2.5
                env.time[4] = 4.49
                env.state[5,:] = 0
                env.hold[5] = .19
                r, *events = env.step(torch.tensor([0,1,1,9,0,0]))
                return r, events, env.state, torch.rand(1)
            old, a, x, rx = sample(False)
            new, b, y, ry = sample(True)
            for p,q in zip([*a,x,rx],[*b,y,ry]):
                self.assertTrue(torch.equal(p,q))
            self.assertTrue(b[2][2] and not b[2][3] and b[0][4] and b[1][5])
            dt = b[-1]
            torch.testing.assert_close(new-old,.70*dt*torch.tensor([1,0,0,0,1,1]))
            self.assertAlmostEqual(float(new[0]/dt[0]),-.14,6)
