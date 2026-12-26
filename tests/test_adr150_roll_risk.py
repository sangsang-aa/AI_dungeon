import unittest

import numpy as np

from scripts import adr150_roll_risk as audit
from scripts import adr150_velocity as speed


def raw(t, items=()):
    return dict(time=t, player=dict(x=10., y=10., rolling=False),
                room=dict(fixed=True, base_x=0, base_y=0, dims_x=20, dims_y=20),
                projectiles=dict(items=list(items)), events=dict(roll=dict(
                    id=1, threats=0, vulnerable=True, contact=False)))


def step(i, hit=False, contact=False):
    r = raw(i * .07)
    r["player"]["rolling"] = i in (1, 2)
    r["events"]["roll"]["contact"] = contact
    return dict(raw=r, action=[2, int(i == 1)], info=dict(
        roll_started=i == 1, roll_direction_locked=i > 1, effective_move=2,
        damage_taken=.5 if hit else 0.))


class RiskTests(unittest.TestCase):
    def test_effective_is_a_subset_of_clean_controls(self):
        roll = dict(old=False, post=False, mid=False, end=True, near=False, effective=True, outcome="clean")
        censored = dict(roll, outcome="censored", effective=False)
        summary = speed.summarize([roll, censored])
        self.assertEqual(summary["proposal"], [0, 1, 1])
        self.assertEqual(summary["current"], [0, 0, 0])

    def test_projected_speed_and_unique_tracks(self):
        frames = [raw(i/10, [dict(x=i/2, y=10., vx=8., vy=0., radius=.1)]) for i in range(7)]
        stat = speed.speed_stats(speed.segments(frames))
        self.assertAlmostEqual(stat["ratio"][1], .625)
        self.assertAlmostEqual(stat["scaled"][1], 0.)
        self.assertEqual(speed.scale_raw(frames[0], .625)["projectiles"]["items"][0]["vx"], 5.)
        self.assertEqual(frames[0]["projectiles"]["items"][0]["vx"], 8.)
        frames[3]["projectiles"]["items"] *= 2
        self.assertFalse(list(speed.segments(frames)))
        self.assertEqual(speed.onset(frames, 0, 6, frames[6]["projectiles"]["items"][0]), "ambiguous")
        frames[3]["projectiles"]["items"] = []
        self.assertEqual(speed.onset(frames, 0, 6, frames[6]["projectiles"]["items"][0]), 4)

    def test_swept_cross_and_stationary(self):
        a = np.array([[1., 0], [1, 0], [1, 0]])
        np.testing.assert_allclose(audit.swept(a, np.array([[-1., 0], [2, 0], [1, 0]])), [0, 1, 1])

    def test_terminal_segment(self):
        b = dict(x=10., y=15.6, vx=0., vy=0., radius=.1)
        self.assertEqual(audit.late_risks(raw(0., [b]))[0].tolist(), [False, True])
        self.assertFalse(audit.late_risks(raw(0.)).any())

    def test_contact_before_hit_and_lock(self):
        rows = [step(0), step(1, contact=True), step(2, True, True), step(3, contact=True)]
        w = audit.roll_window(rows, 1)
        self.assertEqual((w["group"], w["hit"], w["contact"], w["land"]), ("idle", 2, 1, 3))
        rows[2]["action"] = [1, 0]
        with self.assertRaises(AssertionError):
            audit.roll_window(rows, 1)

    def test_censor_and_launch_hit(self):
        rows = [step(0), step(1)]
        self.assertEqual(audit.roll_window(rows, 1)["outcome"], "censored")
        rows[1] = step(1, True)
        rows[1]["raw"]["events"]["roll"]["threats"] = 1
        self.assertEqual(audit.roll_window(rows, 1)["outcome"], "simultaneous")
        self.assertEqual(audit.roll_window(rows, 1)["group"], "threat")

    def test_hit_association(self):
        b = dict(x=10., y=11., vx=0., vy=-8., radius=.1)
        prev = raw(.1, [dict(b, y=10.2)])
        for bullets, label in (([b], "consistent"), ([], "unmatched"), ([b, b], "ambiguous")):
            result = audit.hit_evidence(raw(0., bullets), prev, raw(.2))
            self.assertEqual(result["tag"], label)

    def test_matched_control(self):
        h = dict(arm="due", name="train01", group="idle", flags={"post": True}, outcome="hit", hit=3)
        c = dict(h, flags={"post": False}, outcome="clean", hit=None)
        other = dict(c, group="other", flags={"post": True})
        result = audit.profile([h, c, other], "post")
        self.assertEqual(result["matched_rates"], [1., 0.])
        self.assertEqual(result["clean"], 1)
