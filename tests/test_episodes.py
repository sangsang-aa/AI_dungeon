import unittest

import numpy as np
import torch

from scripts.adr100_episodes import build_buffer, candidate, decision, traced_arena


class Episodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = candidate(traced_arena())

    @classmethod
    def tearDownClass(cls):
        cls.model.env.close()

    def test_independent_value_and_no_penalty(self):
        p = self.model.policy
        self.assertFalse(p.pi_features_extractor.fixed_penalty)
        self.assertFalse(p.vf_features_extractor.fixed_penalty)
        self.assertFalse(set(p.pi_features_extractor.parameters()) & set(p.vf_features_extractor.parameters()))
        w = p.pi_features_extractor.score[0].weight
        self.assertTrue(w.requires_grad)
        self.assertEqual(w[:, -1].count_nonzero(), 0)
        self.assertFalse(self.model.policy.optimizer.state)

    def test_no_bootstrap_and_no_post_action_obs(self):
        rows = []
        for i in range(4):
            x = np.full((9, 17), i/4, np.float32)
            a, v, lp = decision(self.model, x, False)
            rows.append(dict(action=a, obs=x, value=v, logp=lp, reward=-3.5 if i == 3 else .01,
                             terminated=i == 3, truncated=False))
        buf, err = build_buffer(self.model, rows)
        self.assertLess(err, 1e-5)
        self.assertEqual(buf.buffer_size, 3)
        self.assertAlmostEqual(buf.returns[-1, 0], -3.5, places=5)
        np.testing.assert_array_equal(buf.observations[:, 0], [r["obs"] for r in rows[:-1]])
        np.testing.assert_array_equal(buf.actions[:, 0, 0], [r["action"] for r in rows[1:]])
        for invalid in (rows[:-1], rows+rows, rows[:-1]+[dict(rows[-1], truncated=True)]):
            with self.assertRaises(ValueError):
                build_buffer(self.model, invalid)
