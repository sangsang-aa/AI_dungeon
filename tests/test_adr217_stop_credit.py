import unittest
from scripts import adr217_stop_credit as audit
from scripts.adr190_train import batch
import torch


class CreditTest(unittest.TestCase):
    def test_actual_batch_normalization(self):
        episodes = []
        for n in range(4):
            _, rows, _ = audit.episode("B", "train", n)
            episodes.append([dict(r, reward=r["reward"]+r["extra"], x=torch.zeros(1),
                                  logp=0., button=False, base=0.) for r in rows])
        expected = batch(episodes)[4].tolist()
        self.assertEqual(expected, audit.normalize([r["raw"] for ep in episodes for r in ep]))

    def test_roll_lock(self):
        actions = [dict(a=0, group="near_signal", t=t) for t in (0., .8, .9)]
        actions.append(dict(a=12, group="near_quiet", t=1.))
        hit = dict(index=3, time=1.6, extra=-.1)
        audit.trace_hits(actions, [hit])
        self.assertEqual(hit["ending_stops"], 0)
        self.assertEqual([r["lag"] for r in hit["prior"]], [2, 1, 0])
        self.assertAlmostEqual(hit["prior"][1]["this_delta"], -.097)

    def test_frozen_no_actual_boost(self):
        _, actions, losses = audit.episode("C", "eval", 9)
        audit.trace_hits(actions, losses)
        h = next(h for h in losses if h["receipt"] == 349616)
        self.assertLess(h["extra"], 0.)
        self.assertEqual(h["prior"][-1]["seq"], 349615)
        self.assertTrue(h["prior"][-1]["continuous"])
