import math
import unittest

from scripts.adr095_outcome import inversion_bounds, outcome_step, rhythm, synthetic


class OutcomeTests(unittest.TestCase):
    def test_timing_and_rate_independent(self):
        for count in (400, 797, 900):
            dt = 60 / count
            for hit in (0, count // 2, count - 1):
                steps = [outcome_step(i*dt, dt, 3 if i <= hit else 2.5,
                                      3 if i < hit else 2.5, False) for i in range(count)]
                self.assertAlmostEqual(math.fsum(r.reward for r in steps), 5.5)
                self.assertEqual(sum(s.terminal for s in steps), 1)
                self.assertTrue(steps[-1].terminal)

    def test_final_step_is_capped(self):
        last = outcome_step(59.98, .08, 1, .5, False)
        self.assertTrue(last.terminal)
        self.assertAlmostEqual(last.seconds, .02)
        self.assertAlmostEqual(last.reward, -.498)

    def test_death_at_horizon_wins_over_timeout(self):
        for after in (0., 1., 3.):
            last = outcome_step(59.98, .08, .5, after, True)
            self.assertTrue(last.terminal)
            self.assertEqual(last.loss, .5)
            self.assertAlmostEqual(last.reward, -3.498)

    def test_invalid_frames(self):
        for args in [(60, .1, 3, 3), (-1, .1, 3, 3), (0, 0, 3, 3), (0, .21, 3, 3),
                     (0, .1, .5, 3), (0, .1, 3, 0), (0, .1, 3, math.nan)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                outcome_step(*args, False)

    def test_style_blindness_is_explicit(self):
        examples = synthetic()
        self.assertEqual({r["score"] for r in examples.values()}, {6.})
        self.assertEqual(examples["push_wall"]["longest_stop"], 0)
        self.assertEqual(rhythm([0]*7 + [1] + [0]*8, 1.)["long_steps"], 3)

    def test_missing_first_dt_uncertainty(self):
        rows = [dict(damage=i, gamma99=r, gamma99_error=.002) for i, r in enumerate([.1, .101, .2])]
        self.assertEqual(inversion_bounds(rows), [2, 3])
