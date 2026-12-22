import unittest

import numpy as np
import torch

from scripts.adr102_coverage import coverage, hit_component, masks, normalize, prior_stops, signal


class CoverageAudit(unittest.TestCase):
    def test_restart_opportunity_includes_the_move_after_six_stops(self):
        actions = np.array([0]*6 + [3] + [0]*7)
        age = prior_stops(actions)
        self.assertEqual(age[[5, 6, 7, 13]].tolist(), [5, 6, 0, 6])
        risk = age >= 6
        d = dict(action=actions, age=age, risk=risk, near=risk, loss=np.zeros(len(age)),
                 capped=np.zeros(len(age), dtype=bool))
        summary = coverage(d)
        self.assertEqual(summary["segments"], 2)
        self.assertEqual(summary["longest"], 7)
        self.assertEqual(summary["late"]["near"],
                         dict(opportunities=2, stopped=1, moved=1, hit_stopped=0))
        self.assertEqual(np.flatnonzero(masks(d)["long_risk_restart"]).tolist(), [6])
        self.assertEqual(np.flatnonzero(masks(d)["long_risk_stop"]).tolist(), [13])

    def test_damage_only_affects_past_in_same_episode(self):
        np.testing.assert_allclose(hit_component([0., .5, 0.]), [-.475, -.5, 0.])
        np.testing.assert_allclose(hit_component([.5, .5]), [-.975, -.5])
        self.assertEqual(prior_stops([0])[0], 0)

    def test_minibatch_sign_is_not_raw_sign(self):
        raw = torch.tensor([1., 2., 3.])
        z = normalize(raw)
        torch.testing.assert_close(z, torch.tensor([-1., 0., 1.]))
        d = dict(adv=raw.numpy(), z=np.stack([z.numpy()]*4, 1), reward=np.zeros(3),
                 direct=np.zeros(3), delta=np.zeros(3))
        self.assertEqual(signal(d, np.zeros(3, dtype=bool)), dict(n=0))
        result = signal(d, np.ones(3, dtype=bool))
        self.assertEqual(result["negative"], 0)
        self.assertEqual(result["negative_uses"], 4)
        self.assertEqual(result["negative_all_epochs"], 1)
        self.assertEqual(result["uses"], 12)
