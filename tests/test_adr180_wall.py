import json
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest

from scripts import adr180_wall as w


class WallTests(unittest.TestCase):
    def setUp(self):
        self.layout = w.Layout("solid", 1, 5.5, 6.)
        self.shots = self.layout.shots()
        self.curve = list(zip(w.TIMES.tolist(), w.DISTANCES.tolist()))

    def route(self, **kw):
        return w.trajectory(self.layout, 1/15, **kw)

    def test_width_and_edges(self):
        self.assertEqual(len(self.shots), 27)
        self.assertAlmostEqual(self.layout.margin(), .1125)
        for kind in ("short", "gaps"):
            self.assertLess(replace(self.layout, kind=kind).margin(), 0)
        for x in [w.PILOT_LOW[0], w.PILOT_HIGH[0], w.X+.325]:
            spans, _ = w.sweep(w.Point(1., x, 0.), w.Point(1.4, x, 0.), self.layout, self.shots)
            self.assertTrue(spans)

    def test_swept_between_ticks(self):
        spans, cross = w.sweep(w.Point(.4, w.X, 2.8), w.Point(.6, w.X, 4.2),
                               self.layout, self.shots)
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual(cross[0], .5)
        self.assertAlmostEqual(spans[0][1], 5.5/12)
        self.assertAlmostEqual(spans[0][2], 6.5/12)

    def test_lateral_contacts_and_distinct_ids(self):
        spans, _ = w.sweep(w.Point(1.1, w.X-.5, 0.), w.Point(1.3, w.X+.5, 0.),
                           self.layout, self.shots)
        self.assertEqual([s[0] for s in spans], [15, 16, 17])

    def test_bad_facility_or_previous_hit(self):
        for bad in (None, [], self.shots[:15]+self.shots[16:], self.shots+[self.shots[0]],
                    [(0, w.X)]+self.shots[1:]):
            with self.assertRaises(ValueError):
                w.evaluate(self.layout, self.route(), bad)
        with self.assertRaises(ValueError):
            w.evaluate(self.layout, self.route(), self.shots, initial_invuln=True)

    def test_wait_and_walk(self):
        for kwargs in ({}, {"wait": 22}, {"side": -8}, {"side": 8}):
            result = w.evaluate(self.layout, self.route(**kwargs), self.shots)
            self.assertEqual(result["end"], "arrived_hurt")
            self.assertTrue(result["contacts"])

    def test_bypass_counts_as_success(self):
        for kind, side in (("short", 5), ("gaps", -2)):
            layout = replace(self.layout, kind=kind)
            result = w.evaluate(layout, w.trajectory(layout, .073, side=side), layout.shots())
            self.assertEqual(result["end"], "clean_bypass")
            self.assertFalse(result["contacts"])

    def test_early_unknown_and_late_hurt(self):
        for trigger, label in ((7., "unknown_window"), (2.5, "roll_cross"), (.3, "arrived_hurt")):
            path = self.route(curve=self.curve, trigger=trigger)
            self.assertEqual(w.evaluate(self.layout, path, self.shots)["end"], label)

    def test_unconfirmed_landing_and_overshoot(self):
        points, start, end = self.route(curve=self.curve)
        with self.assertRaises(ValueError):
            w.evaluate(self.layout, ([p for p in points if p.t < end], start, end), self.shots)
        path = self.route(curve=[(0., 0.), (.1, 1.), (.3, 3.), (.5, 5.), (.69, 7.)])
        self.assertEqual(w.evaluate(self.layout, path, self.shots)["end"], "timeout")

    def test_locked_roll_and_spoofed_motion(self):
        points, start, end = self.route(curve=self.curve)
        idx = next(i for i, p in enumerate(points) if p.rolling)
        points[idx] = replace(points[idx], rolling=False)
        with self.assertRaises(ValueError):
            w.evaluate(self.layout, (points, start, end), self.shots)

    def test_mirror(self):
        for sign in (1, -1):
            layout = replace(self.layout, sign=sign)
            result = w.evaluate(layout, w.trajectory(layout, .079, curve=self.curve), self.shots)
            self.assertEqual(result["end"], "roll_cross")
            self.assertAlmostEqual(result["landing_y"], w.Y+sign*self.curve[-1][1])
            self.assertGreaterEqual(result["time"], result["landing"]+.2)

    def test_report_and_guard_against_overwriting(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)/"a"
            summary = w.run(root)
            self.assertTrue(summary["candidate"])
            self.assertEqual(summary["counts"]["solid"]["roll"], {"roll_cross": 216})
            self.assertEqual(summary["stress"]["too_late"], {"arrived_hurt": 108})
            report = json.loads((root/"report.json").read_text())
            self.assertEqual(len(report["layouts"]), 36)
            self.assertEqual(len((root/"routes.jsonl").read_bytes().splitlines()), 5508)
            with self.assertRaises(FileExistsError):
                w.run(root)
