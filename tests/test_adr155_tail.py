import unittest
from copy import deepcopy

import numpy as np

from scripts import adr155_tail as audit
from tests.test_adr150_roll_risk import raw, step


def frame(items=()):
    r = raw(0., items)
    r["room"]["enemies"] = [dict(x=16., y=16., vx=0., vy=0.)]
    return r


def sequence():
    rows = [step(i) for i in range(7)]
    for i, row in enumerate(rows):
        row["raw"]["player"]["invuln"] = i == 1
        row["terminated"] = False
        if i > 3:
            row["action"] = [0, 0]
    return rows


def follow(rows):
    return audit.follow(rows, audit.roll_window(rows, 1))


class ForecastTests(unittest.TestCase):
    def test_no_bullets_and_no_mutation(self):
        r = frame()
        before = deepcopy(r)
        results = audit.predict(r)
        self.assertEqual(len(results), 8)
        self.assertEqual(r, before)
        for p in results:
            self.assertIsNone(p["clearance"])
            self.assertFalse(p["flags"]["extended"])

    def test_swept_tangent_and_boundary(self):
        # Tangent at exactly .62, in both closed intervals.
        ts = audit.CUTS
        path = np.zeros((1, len(ts), 2))
        shot = dict(x=-.62, y=.5, vx=1., vy=0.)
        clear = audit.sweep_windows(path, ts, [shot], np.zeros(2), np.array([.5]))
        np.testing.assert_array_equal(clear <= 0, [[False, True, True, False]])
        shot.update(x=-.51, y=0.)
        clear = audit.sweep_windows(path, ts, [shot], np.zeros(2), np.array([.01]))
        np.testing.assert_array_equal(clear <= 0, [[False, True, False, False]])

    def test_tail_only_and_hold_only(self):
        bullet = dict(x=10., y=15.6, vx=0., vy=0., radius=.1)
        f = audit.predict(frame([bullet]))[0]["flags"]
        self.assertTrue(f["tail"] and f["late"])
        self.assertFalse(f["mid"] or f["sample"])
        bullet.update(y=19.4, vy=-4.)
        f = audit.predict(frame([bullet]))[0]["flags"]
        self.assertTrue(f["held"] and f["extended"])
        self.assertFalse(f["late"])

    def test_wall_and_path_contact(self):
        r = frame()
        r["player"]["y"] = 19.375
        p = audit.predict(r)[0]
        self.assertAlmostEqual(p["loss"], 1.)
        self.assertAlmostEqual(p["endpoint"][1], 19.375)
        r = frame()
        r["room"]["enemies"][0].update(x=10., y=11.)
        flags = audit.predict(r)[0]["flags"]
        self.assertTrue(flags["close"])
        self.assertFalse(flags["close_land"] or flags["close_late"])


class ReceiptTests(unittest.TestCase):
    def test_clean_bracket(self):
        f = follow(sequence())
        self.assertEqual((f["last_protected"], f["first_clear"]), (.07, .14))
        self.assertEqual((f["end"], f["phase"], f["mode"]), (6, "safe", "stop"))

    def test_launch_damage_landing_damage_and_no_health_inference(self):
        for i, phase in [(1, "launch"), (2, "rolling"), (3, "landing"), (6, "post")]:
            rows = sequence()
            rows[i]["info"]["damage_taken"] = .5
            f = follow(rows)
            self.assertEqual(f["phase"], phase)
            if i <= 3:
                self.assertIsNone(f["first_clear"])

    def test_contact_invalidates_protection_measurement(self):
        rows = sequence()
        rows[2]["raw"]["events"]["roll"]["contact"] = True
        self.assertIsNone(follow(rows)["last_protected"])

    def test_game_time_deadline_reroll_and_attribution(self):
        rows = sequence()
        rows[6]["raw"]["time"] = rows[3]["raw"]["time"] + .2
        rows[5]["action"] = [3, 0]
        rows[6]["info"].update(roll_started=True, damage_taken=.5)
        f = follow(rows)
        self.assertEqual((f["post"], f["again"], f["mode"]), (6, 6, "reroll"))
        rows[5]["info"]["damage_taken"] = .5
        self.assertEqual(follow(rows)["mode"], "move")

    def test_censored_and_terminal(self):
        rows = sequence()
        for length in (2, 4, 6):
            self.assertEqual(follow(rows[:length])["phase"], "incomplete")
        rows[-1]["terminated"] = True
        self.assertEqual(follow(rows)["phase"], "incomplete")
        rows[4]["info"]["damage_taken"] = .5
        self.assertEqual(follow(rows[:-1])["phase"], "post")
