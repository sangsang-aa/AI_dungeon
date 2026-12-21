import unittest

from scripts.adr093_returns import alias_example, scores


def step(hp, reward=0., reason="running"):
    return dict(player=dict(hp=hp), reward=reward, info=dict(episode_reason=reason))


class TestReturns(unittest.TestCase):
    def test_equal_observations_and_action_different_rewards(self):
        straight, pacing = alias_example()
        self.assertAlmostEqual(straight, .075)
        self.assertAlmostEqual(pacing, .075 * .15)

    def test_death_cost_does_not_depend_on_restored_hp(self):
        for hp in [0., 1., 3.]:
            death = step(hp, -9.98, "death")
            rows = [step(2.5, -.5), step(.5, -2.), death]
            result = scores(rows, .99)
            self.assertEqual(result["health"], -13)
            self.assertAlmostEqual(result["health_gamma"], -.5 - .99*2 - .99**2*10.5)
            self.assertAlmostEqual(result["legacy_gamma"], -.5 - .99*2 - .99**2*9.98)

    def test_early_single_hit_vs_late_two_hits(self):
        early = scores([step(2.5)] * 121, .99)
        late = scores([step(3.)] * 100 + [step(2.5)] * 20 + [step(2., reason="timeout")], .99)
        self.assertGreater(early["health"], late["health"])
        self.assertLess(early["health_gamma"], late["health_gamma"])
        self.assertGreater(early["health_slow"], late["health_slow"])
