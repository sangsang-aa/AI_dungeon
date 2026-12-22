import unittest

import numpy as np
import torch

from scripts.adr120_temperature import GRID, PRIMARY, heldout_grid, metrics, rates, score, select, temperature


class TemperatureScan(unittest.TestCase):
    def test_grid_and_heldout_isolation(self):
        self.assertEqual((min(GRID), max(GRID), len(set(GRID))), (.1, 1.5, 29))
        self.assertEqual(heldout_grid(1.), (1.,))
        for t in GRID:
            self.assertEqual(set(heldout_grid(t)), {1., t})

    def test_extremes_preserve_ranking_and_clean_up(self):
        policy = torch.nn.Module()
        policy.action_net = torch.nn.Identity()
        logits = torch.tensor([[100., -100., 0.], [.1, .2, .3]])
        for t in (min(GRID), 1., max(GRID)):
            with temperature(policy, t):
                p = policy.action_net(logits).softmax(1)
                torch.testing.assert_close(p, (logits/t).softmax(1))
                torch.testing.assert_close(p.sum(1), torch.ones(2))
                self.assertTrue(torch.equal(p.argmax(1), logits.argmax(1)))
            self.assertTrue(torch.equal(policy.action_net(logits), logits))

    def test_only_feasible_mass_counts_and_empty_subset_is_missing(self):
        safe = dict(label="observe", source=None, risk=False, urgent=False, prior=1)
        risk = dict(label="escape", source="bullet", risk=True, urgent=True, prior=6)
        prev = np.array([0, 0, 0])
        target = np.array([0, 2, 0])
        ok = np.zeros((3, 9), bool)
        ok[1:, 2] = True
        masks = metrics(prev, target, [safe, risk, dict(risk, label="exposed_stop")], ok)
        p = np.zeros((3, 9))
        p[:, :3] = [[.8, .1, .1], [.3, .5, .2], [.6, 0., .4]]
        r = rates(p, masks)
        self.assertEqual((r["stay"], r["start_risk"], r["feasible_risk"], r["feasible_starts"]),
                         (80., 55., 30., 20.))
        self.assertIsNone(r["keep_moving"])
        self.assertIsNone(rates(p, masks, np.array([True, False, False]))["urgent_start"])

    def test_selection_priority_and_regression(self):
        human = {k: 50. for k in PRIMARY}
        base = dict(human, feasible_starts=80.)
        def candidate(t, errors, starts=78.):
            v = {k: human[k]+e for k, e in zip(PRIMARY, errors, strict=True)}
            return score(t, dict(v, feasible_starts=starts), human, base)
        a = candidate(.75, [5, 5, 5, 5])
        b = candidate(1., [6, 0, 0, 0])
        c = candidate(.5, [5, 0, 0, 0], 77.99)
        self.assertTrue(a["close"] and not a["regressed"])
        self.assertTrue(c["regressed"] and not b["close"])
        self.assertEqual(select([b, a]), a)
        self.assertEqual(select([a, b, c]), c)
        self.assertEqual(select([dict(c, t=1.2), c, dict(c, t=.8)])["t"], .8)
