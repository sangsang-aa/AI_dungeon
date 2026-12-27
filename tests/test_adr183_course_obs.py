"""Offline counterexamples for the downward row and optional goal."""
import unittest

import numpy as np

from scripts.adr183_course_obs import Course, Task
from etg_gym.course_obs import check_action, snapshot


def frame(i=0, xs=(9., 11.)):
    # Walk through a 2-cell gap. The moving row crosses at t=.2.
    y = 10 + min(i, 4)*.5
    line = 12-i*.5
    shots, items = [], []
    for k, x in enumerate(xs):
        shots.append(dict(course_id=k, box=[[x,line],[.375,.375]], local=1, scripted=False,
                          owner="", body=[0,-5], nominal=[0,-5]))
        items.append(dict(course_id=k, x=x, y=line, radius=.188, vx=0, vy=-5))
    cur = dict(player=[[10,y],[.5,.625]], frame=i, time=i/10, mult=1, shots=shots)
    raw = dict(seq=i+10, frame=i, time=i/10, last_action_seq=i+2, reset_ok=True, reset_ack_seq=1,
               room=dict(fixed=True, dims_x=20, dims_y=20, all=0, escape_count=0, enemies=[],
                         base_x=0, base_y=0),
               player=dict(x=10, y=y, hp=3, max_hp=3, armor=0, rolling=False, invuln=False),
               events=dict(death_count=0, roll=dict(id=0)), shot_probe=dict(current=cur),
               projectiles=dict(count=len(xs), enemy=0, items=items, velocity_ok=True, velocity_version=1),
               course=dict(ids=list(range(len(xs))), reset=1, fire=2, frame=0, failed=False))
    return dict(seq=i+2, move=int(0<i<=4), roll=0), raw


def crossing():
    return Course(Task("cross", (10,12)), 2)


class Observations(unittest.TestCase):
    def test_safe_walk_with_or_without_row(self):
        for kind, xs in (("cross", (9.,11.)), ("reach", ())):
            run = Course(Task(kind, (10,12)), len(xs))
            for i in range(8):
                obs = run.feed(*frame(i, xs))
                self.assertEqual(int(obs["shots"][:,0].sum()), len(xs))
                self.assertEqual(run.score.end, "arrived_clean" if i == 7 else None)
            self.assertEqual("line" in run.events, bool(xs))
            self.assertNotIn("launch", run.events)
            with self.assertRaises(ValueError):
                run.feed(*frame(8,xs))

    def test_empty_is_not_crossing(self):
        with self.assertRaises(ValueError):
            Course(Task("cross",(10,12)),0).feed(*frame(0,()))

    def test_goal_is_optional_and_local(self):
        for goal, expected in ((None,[0,0,0,0]), ((5,10),[1,-.25,0,.0375])):
            kind = "survive" if goal is None else "reach"
            obs = Course(Task(kind, goal),0).feed(*frame(0,()))
            np.testing.assert_allclose(obs["goal"][:4], expected)
            self.assertFalse(obs["shots"].any())

    def test_no_label_or_identity_leak(self):
        sent, raw = frame()
        a = crossing().feed(sent,raw)
        raw["events"]["roll"].update(matched=True,crossed=True,threats=10)
        raw["course"].update(ids=[101,102],hits=[102],crossings=[101])
        for group in (raw["projectiles"]["items"],raw["shot_probe"]["current"]["shots"]):
            for shot in group:
                shot["course_id"] += 101
        raw["shot_probe"]["current"]["shots"].reverse()
        b = crossing().feed(sent,raw)
        for k in a:
            np.testing.assert_array_equal(a[k],b[k])
        np.testing.assert_allclose(a["shots"][0],[1,-.05,.1,0,-.25,.1875])

    def test_reject_untrusted_sensors(self):
        for field, value in (("body",[0,0]), ("body",[0,float("nan")]), ("course_id",1)):
            raw = frame()[1]
            raw["shot_probe"]["current"]["shots"][0][field] = value
            with self.assertRaises(ValueError):
                snapshot(raw)
        with self.assertRaises(ValueError):
            snapshot(frame(xs=range(33))[1])
        raw = frame()[1]
        raw["shot_probe"]["current"]["shots"].pop()
        with self.assertRaises(ValueError):
            snapshot(raw)

    def test_reset_ack_and_disappearing_row(self):
        for key in ("seq","reset_ack_seq","last_action_seq","time","missing"):
            run = crossing()
            run.feed(*frame())
            sent, raw = frame(1)
            if key == "missing":
                raw["projectiles"].update(items=[],count=0)
                raw["shot_probe"]["current"]["shots"] = []
            else:
                raw[key] += 1
            with self.assertRaises(ValueError):
                run.feed(sent,raw)

    def test_directed_lock(self):
        for move in range(1,9):
            check_action(move,1,0,0)
            check_action(move,0,move,1)
        for action in ((0,1,0,0),(1,1,0,1),(2,0,1,0),(1,1,1,0),(9,0,0,0)):
            with self.assertRaises(ValueError):
                check_action(*action)

    def test_rolling_requires_confirmation(self):
        run = crossing()
        run.feed(*frame())
        sent, raw = frame(1)
        sent["roll"] = 1
        with self.assertRaisesRegex(ValueError,"confirmation"):
            run.feed(sent,raw)
        raw["player"]["rolling"] = True
        raw["events"]["roll"]["id"] = 1
        obs = run.feed(sent,raw)
        self.assertEqual(obs["lock"][1], 1)
        self.assertEqual(run.score.finish(),"incomplete")
