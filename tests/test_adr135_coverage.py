"""Checks for the paired frozen roll diagnostic, without a live TCP client."""
import unittest
from types import SimpleNamespace
import torch

from scripts import adr135_coverage as run
from scripts.adr135_coverage_report import rolls, group


class FrozenCoverage(unittest.TestCase):
    def test_schedule_pairs_same_seed_and_alternates(self):
        entries = list(run.plan())
        self.assertEqual(len(entries), 32)
        self.assertEqual(len(set(x[0] for x in entries)), 32)
        self.assertEqual(len(set(x[2] for x in entries)), 16)
        for i, (left, right) in enumerate(zip(entries[::2], entries[1::2])):
            self.assertEqual(left[2], right[2])
            self.assertEqual([left[1], right[1]], ["p01", "p02"][::(-1 if i % 2 else 1)])

    def test_frozen_parameters_include_bias(self):
        policy = torch.nn.Linear(2, 2)
        policy.optimizer = torch.optim.Adam(policy.parameters())
        model = SimpleNamespace(policy=policy, num_timesteps=0)
        original = {k: v.clone() for k, v in policy.state_dict().items()}
        with self.assertRaises(AssertionError):
            run.check_frozen(model, original)
        policy.requires_grad_(False)
        run.check_frozen(model, original)
        policy.bias[1] += .1
        with self.assertRaises(AssertionError):
            run.check_frozen(model, original)

    def test_grouping_and_timing(self):
        def step(i, x, move=0, start=False, locked=False, paid=False, loss=0.):
            event = dict(id=i, threats=1, crossed=True, matched=True,
                         contact=False, vulnerable=True)
            raw = dict(time=x*.1, events=dict(roll=event), player=dict(x=x, y=0, rolling=start),
                       room=dict(enemies=[dict(x=10., y=0.)]))
            info = dict(roll_started=start, roll_direction_locked=locked, effective_move=3,
                        damage_taken=loss, episode_reason="running", effective_dodge=paid,
                        applied_bonus=0., survival_reward=.01-loss,
                        candidate_bonus=.02 if paid else 0.)
            return dict(action=[move, int(start)], raw=raw, info=info, reward=.01-loss)
        rows = [step(0, 0), step(1, 1, start=True), step(1, 2, 5, locked=True),
                step(1, 3), step(1, 4, paid=True), step(2, 5, 7, start=True),
                step(2, 6, locked=True), step(2, 7, loss=.5), step(3, 8, 3, start=True)]
        a, b, c = rolls(rows)
        self.assertEqual(a["source"], "fallback")
        self.assertEqual(a["lag"], 3)
        self.assertAlmostEqual(a["advantage"], .02*.95**3)
        self.assertTrue(b["later_hit"])
        self.assertFalse(b["hurt"])
        self.assertIsNone(c["landing_distance"])
        data = group([a, b, c])
        self.assertEqual((data["completed"], data["closer"], data["effective"]), (2, 2, 1))
        self.assertEqual(data["landing"], 6.)
        self.assertIsNone(group([])["landing"])

    def test_invalid_priors_rejected_before_model_loading(self):
        for value in (0, 1, -1, float("nan")):
            with self.assertRaises(ValueError):
                run.joint.initialize(value)
