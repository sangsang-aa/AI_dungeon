import unittest

from etg_gym.proximity import proximity
from scripts.adr212_proximity import summarize


class ProximityTest(unittest.TestCase):
    def test_distances(self):
        raw = dict(player=dict(x=1, y=2), room=dict(enemies=[]))
        self.assertEqual(proximity(raw).intensity, 0)
        raw["room"]["enemies"] = [dict(x=1, y=6), dict(x=3, y=2)]
        self.assertTrue(proximity(raw).high)
        self.assertEqual(proximity(raw).intensity, .5)
        raw["room"]["enemies"].reverse()
        raw["room"]["enemies"][0]["x"] = 2
        self.assertGreater(proximity(raw).intensity, .5)
        raw["room"]["enemies"][0]["x"] = float("nan")
        with self.assertRaises(ValueError):
            proximity(raw)

    def test_exposure(self):
        frames = [dict(t=t, near=True, stop=True, empty=False)
                  for t in (0., .2, .3, 1., 2.)]
        counts = summarize(frames, 2.3, [1., 2.2])
        self.assertEqual(counts["stop_near"], 2)
        self.assertEqual(counts["stop_near_hit"], 1)
        self.assertEqual(counts["stop_covered"], 2)
        self.assertEqual(counts["empty_stop_near"], 0)
