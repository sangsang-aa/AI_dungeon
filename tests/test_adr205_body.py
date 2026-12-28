import copy
import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts import adr205_body as body
from tests.test_adr193_attack import frame


def box(x,y,w=1.,h=1.):
    return dict(min=[x,y],size=[w,h])


def pair(player, enemy):
    return body.shape_check(dict(player_box=player,source_box=enemy), .375)


class TestBody(unittest.TestCase):
    def test_contact_shape(self):
        d = pair(box(0,1,.875,.25),box(.875,-.5,.75,1.8125))
        self.assertEqual(d["axis_gap"], [0,-.3125])
        self.assertEqual(d["overlap"], [0,.25])
        self.assertTrue(d["touching"])
        self.assertGreater(d["original_radii_gap"],.35)
        self.assertGreater(d["width_radii_gap"],.27)

    def test_overlap_and_shift(self):
        for x, touching in [(1, True), (1.001, False), (.5, True), (-1, True), (-1.001, False)]:
            self.assertEqual(pair(box(0,0),box(x,0))["touching"],touching)
        self.assertFalse(pair(box(0,0),box(.25,1.5))["touching"])
        self.assertEqual(pair(box(2,2),box(2,2))["overlap"], [1.,1.])

    def test_bad_box(self):
        for b in (box(1,2,0),box(float("inf"),2),box(1,2,1,-1)):
            with self.assertRaises(ValueError):
                body.box_values(b)

    def test_sweep_midpoint_and_stationary(self):
        gap, t = body.sweep(np.array([[-1.,.3],[1.,.3]]),.5)
        self.assertAlmostEqual(gap,-.2)
        self.assertAlmostEqual(t,.01805)
        self.assertEqual(body.sweep(np.array([[1.,0.],[1.,0.]]),.5),(.5,0.))

    def test_order_and_future_independence(self):
        r = frame(1)
        r["player"].update(vx=0.,vy=0.)
        r["projectiles"]["velocity_version"] = 1
        r["projectiles"]["velocity_ok"] = True
        expected = body.prediction(r,-1,2)
        other = copy.deepcopy(r)
        other["room"]["enemies"].reverse()
        other["damage_probe"] = dict(events=[dict(kind="contact", player_box=box(1,2))])
        self.assertEqual(body.prediction(other,-1,2),expected)
        with self.assertRaises(ValueError):
            body.prediction(r,-1,9)

    def test_time_and_change(self):
        frames = [dict(player=dict(hp=3), time=i/10,damage_probe=dict(events=[])) for i in range(6)]
        trace = [[i,2,0,[0,0]] for i in range(5)]
        self.assertTrue(body.clean_window(frames,trace,0))
        self.assertFalse(body.clean_window(frames,trace,2))
        frames[3]["damage_probe"]["events"] = [dict(kind="contact")]
        self.assertFalse(body.clean_window(frames,trace,0))
        frames[3]["damage_probe"]["events"] = []
        trace[2][1] = 0
        self.assertFalse(body.clean_window(frames,trace,0))

    def test_exclude_case_segment(self):
        def row(s, d, case=False):
            return dict(segment=s, center=d, case=case, clean=not case)
        self.assertEqual(body.select([row("x",1),row("x",1.3,True),row("y",1.9),row("y",1.5)]),
                         [row("y",1.5)])

    def test_never_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileExistsError):
                body.run(Path(d))
