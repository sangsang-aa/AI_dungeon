"""Small synthetic checks for the offline stop comparison."""
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts import adr198_stop as m


def enemy(i, x, gun=None):
    return dict(x=x, y=10., vx=0., vy=0., radius=.375, actor_id=i, gun=gun)


def scene(enemies, x=10.):
    return dict(player=dict(x=x, y=10.), room=dict(base_x=0, base_y=0, enemies=enemies))


def stop(seq, result, prefire=False):
    return dict(seq=seq, group="ordinary", episode=1, invuln=False, result=result,
                hit=7 if result == "hit" else None, prefire=prefire)


class StopTests(unittest.TestCase):
    def test_cross_source_and_missing(self):
        a = enemy(1, 11.)
        b = enemy(2, 13., dict(x=11., y=10., prefire=True))
        c = enemy(3, 14., dict(x=10., y=10., prefire=None))
        row, _, mu = m.distances(scene([a, b, c]))
        self.assertTrue(row["cross"])
        self.assertEqual(row["unknown"], 2)
        self.assertIsNone(mu)
        a["gun"] = b["gun"]
        row, _, mu = m.distances(scene([a, b, c]))
        self.assertEqual(row["sources"], [1])
        self.assertEqual(mu.shape, (17, 2))

    def test_common_time_and_wall(self):
        a = enemy(1, 11.)
        a["vx"] = 1.
        row, end, _ = m.distances(scene([a]))
        np.testing.assert_allclose(end[0] - row["now"], [.1444, .2888])
        row, end, _ = m.distances(scene([enemy(1, 4.)], x=m.PILOT_LOW[0]))
        left = int(m.OFFSETS[:9, 4, 0].argmin())
        np.testing.assert_allclose(end[left], row["now"])
        self.assertGreater(end[:9, 0].max(), row["now"])  # can still move along the wall

    def test_only_allowed_paths_count(self):
        row = dict(now=1., same=False)
        end = np.full((17, 2), 2.)
        end[0] = 1.
        end[2] = 1. + 1e-6
        m.candidates(row, np.zeros((17, 14)), end, None, [1, 2], [])
        self.assertEqual(row["walk_stop"], [1, 1])
        self.assertEqual(row["roll_now"], [0, 0])

    def test_deadline_changes_and_short_tail(self):
        frames = [dict(seq=j, time=.1*j) for j in range(6)]
        trace = [[0, 0, 0, True] for _ in range(5)]
        self.assertEqual(m.outcome(0, frames, trace, {4: 1})["result"], "hit")
        self.assertEqual(m.outcome(0, frames, trace, {5: 1})["result"], "clean")
        self.assertEqual(m.outcome(2, frames, trace, {})["result"], "tail")
        trace[2][1] = 1
        self.assertEqual(m.outcome(0, frames, trace, {4: 1})["result"], "changed_hit")
        self.assertEqual(m.outcome(0, frames, trace, {})["result"], "changed")

    def test_segments_and_receipts(self):
        rows = [stop(i, "hit", True) for i in (1, 2, 4, 5)]
        rows[-1]["episode"] = 2
        summary = m.summarize(rows)
        self.assertEqual(summary["segments"], 3)
        self.assertEqual(summary["unique_hits"], [7])

    def test_pair_does_not_cross_invulnerability_or_gaps(self):
        rows = [stop(1, "clean"), stop(2, "clean"), stop(3, "hit", True), stop(5, "hit", True)]
        self.assertEqual(m.matched_controls(rows), [(rows[1], rows[2]), (None, rows[3])])
        rows[1]["invuln"] = True
        self.assertIsNone(m.matched_controls(rows)[0][0])

    def test_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as target:
            with self.assertRaises(FileExistsError):
                m.run(Path(target))
