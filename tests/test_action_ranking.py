import unittest

import torch

from scripts.adr121_action_scores import JOINT, compact, explain, ranking


class ActionRanking(unittest.TestCase):
    def test_single_winner_and_mass_need_not_match(self):
        mask = torch.tensor([False, True, True]+[False]*6)
        row = ranking(torch.tensor([1., .9, .8]+[0.]*6), mask)
        self.assertEqual((row["top"], row["move"], row["move_ok"]), (0, 1, True))
        self.assertGreater(row["safe"]["probability"], row["stop_p"])
        self.assertEqual(row["other"]["best"], 3)
        self.assertAlmostEqual(row["safe"]["gap"], .1)

    def test_tie_and_missing_directions(self):
        x = torch.zeros(9)
        mask = torch.zeros(9, dtype=torch.bool)
        row = ranking(x, mask)
        self.assertEqual((row["top"], row["move"]), (0, 1))
        self.assertIsNone(row["safe"]["best"])
        self.assertIsNone(compact(row)[3])
        mask[1:] = True
        row = ranking(x, mask)
        self.assertEqual(row["safe"]["best"], 1)
        self.assertIsNone(row["other"]["gap"])
        self.assertEqual(row["other"]["probability"], 0)
        mask[0] = True
        with self.assertRaises(AssertionError):
            ranking(x, mask)

    def test_risky_direction_beats_only_feasible_move(self):
        mask = torch.zeros(9, dtype=torch.bool)
        mask[5] = True
        row = ranking(torch.tensor([3., 0., 2., 0., 0., 1., 0., 0., 0.]), mask)
        self.assertEqual((row["move"], row["safe"]["best"], row["other"]["best"]), (2, 5, 2))
        self.assertFalse(row["move_ok"])
        self.assertEqual(compact(row)[:5], [0, 5, 2, 2., 1.])

    def test_fixed_choice_and_joint_stop_features(self):
        self.assertEqual(sorted(i for group in JOINT.values() for i in group), list(range(12)))
        self.assertEqual(JOINT["repeat_stop"], [5, 7])
        for width in (16, 17):
            p = torch.nn.Module()
            p.pi_features_extractor = torch.nn.Module()
            p.pi_features_extractor.score = torch.nn.Linear(width, 1, bias=False)
            with torch.no_grad():
                w = p.pi_features_extractor.score.weight
                w.zero_()
                w[0, [5, 7]] = 1.
                w[0, 2] = -2.
                x = torch.zeros(1, 9, width)
                x[0, 0, [5, 7]] = 1.
                x[0, 0, 2] = .5
                x[0, 4, 2] = .25
                raw = p.pi_features_extractor.score(x).squeeze(-1)
                logits = raw.clone()
                logits[0, 4] += .75
                result, = explain(p, x, logits, raw, torch.tensor([4]))
                self.assertAlmostEqual(result["terms"]["repeat_stop"], 2., places=12)
                self.assertAlmostEqual(result["terms"]["risk"], -.5, places=12)
                self.assertEqual(result["terms"]["head"], -.75)
                self.assertEqual(result["gap"], .75)
