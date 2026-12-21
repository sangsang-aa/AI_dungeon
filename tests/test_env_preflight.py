import unittest

from scripts.adr091_env import candidate_score, inversions, metrics, reward_reference
from etg_gym.env import compute_dt_reward


class TestPreflight(unittest.TestCase):
    def test_identical_current_position_different_credit(self):
        # Same last step and position, different direction history.
        line = [(x / 2, 0) for x in range(9)]
        pace = [(4 - x % 2 / 2, 0) for x in range(9)]
        self.assertEqual(line[-2:], pace[-2:])
        for history, net, coherence in ((line, 4., 1.), (pace, 0., 0.)):
            expected = reward_reference(history, .07, .5, 0)
            actual = compute_dt_reward(.07, 0., 2.5, 3., 0, displacement=.5,
                                       net_disp=net, coherence=coherence)[0]
            self.assertAlmostEqual(actual, expected)
        self.assertGreater(reward_reference(line, .07, 0, 0), reward_reference(pace, .07, 0, 0))

    def test_pair_count_and_damage_priority(self):
        rows = [dict(damage=d, score=s) for d, s in [(0, 1), (1, 2), (1, 0)]]
        self.assertEqual(inversions(rows, "score"), dict(comparable=2, worse_scores_more=1))
        self.assertGreater(candidate_score(60., 0., 0.), candidate_score(60., 60., .5))

    def test_single_action(self):
        result = metrics([7] * 10, 10)
        self.assertEqual(result, dict(entropy_nats=0., dominant=1., changes=0, pinned=1.))
