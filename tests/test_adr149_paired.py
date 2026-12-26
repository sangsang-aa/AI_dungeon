"""ADR-149 schedule and per-game-minute comparisons. No game access."""
import unittest

from scripts.adr149_paired import ARMS, report, schedule, summarize


def episode(seconds=180, effective=1, idle=18, hits=3, train=True):
    return dict(seconds=seconds, effective=effective, idle=idle, roll_hits=hits,
                training=train, reason="timeout" if seconds == 180 else "death", pinned=.04,
                max_dt_ms=100., rejected=[], steps=2700, starts=25, threat=6, matched=effective,
                damage=1., contacts=0, long_hits=0, paid=.5 * effective if train else 0.,
                crossed=effective, locked=200, update=dict(base_kl=.0001, kl=.0002))


class PairedTests(unittest.TestCase):
    def test_schedule(self):
        plan = list(schedule())
        self.assertEqual(len(plan), 16)
        for i, (first, second) in enumerate(zip(plan[::2], plan[1::2])):
            self.assertEqual(first[0], "launch" if i % 2 else "due")
            self.assertNotEqual(first[0], second[0])
            self.assertEqual(first[1:], second[1:])
            self.assertEqual(first[2], 20279221 + i)
            self.assertEqual(first[3:], (i < 6, i == 6))
        for cfg in ARMS.values():
            self.assertTrue(cfg.sharpen_moves)
            self.assertTrue(all(cfg.p_guide_at(i) == 0 for i in range(6)))

    def test_denominator_is_observed_minutes(self):
        s = summarize([episode(), episode(seconds=60)])
        self.assertEqual((s["mean_s"], s["full"], s["effective_min"]), (120, 1, .5))
        self.assertEqual((s["idle_min"], s["roll_hits_min"]), (9, 1.5))

    def test_frozen_gate_and_first_pair(self):
        games = {arm: {**{f"train{i:02}": episode() for i in range(1, 7)},
                       "det1": episode(effective=0, train=False),
                       "sample1": episode(effective=0, train=False)} for arm in ARMS}
        games["launch"]["train01"] = episode(effective=2)
        result = report(games)
        self.assertFalse(result["expand"])
        self.assertEqual(result["arms"]["launch"]["after_first"]["effective"], 5)
        games["launch"]["sample1"] = episode(train=False)
        self.assertTrue(report(games)["expand"])
        games["launch"]["train06"] = episode(hits=4)
        self.assertFalse(report(games)["expand"])
