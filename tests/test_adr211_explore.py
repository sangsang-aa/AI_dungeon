import unittest

import torch

from scripts import adr211_explore as e
from scripts.adr190_train import distribution


class ExploreTest(unittest.TestCase):
    def test_state_only_and_terminal(self):
        x = torch.zeros(3, 17, 132)
        x[:, 0, 4] = torch.tensor([1., 0., 1.])
        x[:, 0, 81] = 1.
        x[:, 0, 82] = torch.tensor([.5, 0., .5])
        x[:, 0, 93] = torch.tensor([1., 0., 1.])
        x[:, 1:] = -10
        rows = [dict(x=z, v=0., reward=.1) for z in x]
        shaped, trace = e.shape(rows)
        self.assertEqual(trace["extra"], [-.2, .2, -.2])
        self.assertEqual(trace["phi"], [1., 0., 1., 0.])
        self.assertAlmostEqual(sum(r["reward"] for r in shaped), .1)
        self.assertEqual(rows[0]["reward"], .1)
        self.assertAlmostEqual(trace["delta_adv"][-1], -.2)
        terminal, _ = e.shape([dict(rows[0], reward=-3.)])
        self.assertAlmostEqual(terminal[0]["reward"], -3.2)
        x[:, 0, 81] = 0.
        self.assertEqual(e.potential(x), [1., 0., 1.])

    def test_sampling_and_update(self):
        torch.set_num_threads(1)
        net = e.initial()
        folder = e.BASE/"A/train/00"
        attempt = str(e.read(folder/"accepted.json")["attempt"])
        rows = torch.load(folder/attempt/"choices.pt", weights_only=True)[:128]
        x = torch.stack([r["x"] for r in rows])
        button = torch.arange(len(x)) % 2 == 0
        base, v = distribution(net, x, button)
        net.temperature = e.TEMP
        d, value = distribution(net, x, button)
        self.assertTrue(torch.allclose(d.probs, (base.logits/2).softmax(1), atol=1e-6))
        self.assertTrue(torch.equal(value,v))
        self.assertTrue(torch.equal(d.probs.argmax(1),base.probs.argmax(1)))
        self.assertGreater(float(d.entropy().mean()), float(base.entropy().mean()))
        self.assertFalse(d.probs[button,9:].any())
        gen = torch.Generator().manual_seed(31)
        a = torch.multinomial(d.probs, 1, generator=gen).flatten()
        for i,r in enumerate(rows):
            r.update(button=bool(button[i]), a=int(a[i]), logp=float(d.log_prob(a)[i]))
        shaped, trace = e.shape(rows)
        self.assertTrue(any(abs(v)>.001 for v in trace["delta_adv"]))
        result = e.s.optimize(net, e.s.optimizer(net), [shaped], 31)
        self.assertGreater(result["course_delta"], 0)
        self.assertLessEqual(max(result["kl"]), .015)
