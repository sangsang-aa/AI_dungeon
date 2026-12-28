import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts import adr198_follow as m


def item(x, y, vx=0., vy=0.):
    return dict(x=x, y=y, vx=vx, vy=vy, radius=.15, gun=None)


class FollowTests(unittest.TestCase):
    def test_wall_kink_and_delay(self):
        start = np.array([m.PILOT_HIGH[0]-.1, 10.])
        ts, paths = m.motion(start, np.zeros(2), m.DT, .2)
        self.assertTrue(np.allclose(paths[:, ts <= m.DT], start))
        self.assertAlmostEqual(paths[2,-1,0], m.PILOT_HIGH[0])
        self.assertGreater(paths[2,-1,1], 10.)
        self.assertTrue(np.any(np.isclose(ts, m.DT+.1/(7*m.DIR[2,0]))))

    def test_continuous_crossing(self):
        paths = np.zeros((1,2,2))
        times = np.array([.722,.922])
        gap = m.sweep(paths, times, [item(-8.22,0.,10.)])
        self.assertAlmostEqual(gap[0,0], -.5)
        self.assertEqual(m.sweep(paths,times,[]).shape, (1,0))

    def test_visible_body_and_bullet(self):
        start = np.array([10.,10.])
        enemy = item(10.,11.)
        raw = dict(room=dict(base_x=0, base_y=0, enemies=[enemy]),
                   projectiles=dict(items=[item(11.,10.,-5.)]))
        x = m.calculate(raw,start,0)
        self.assertFalse(x["stop"])
        self.assertNotIn(1,x["walks"])  # blocked by body
        self.assertIn(7,x["walks"])
        self.assertEqual(m.classify(dict(immediate=x)), "walk_clear")
        self.assertEqual(m.classify(dict(immediate=m.calculate(raw,start,.2))), "initial_bullet")
        enemy.update(x=10.,y=10.)
        self.assertEqual(m.classify(dict(immediate=m.calculate(raw,start,0))), "initial_body")

    def test_warning_is_not_a_projectile(self):
        e = item(15.,10.)
        e.update(actor_id=1,gun=dict(x=12.,y=10.,prefire=True,angle=180.))
        raw = dict(room=dict(base_x=0,base_y=0,enemies=[e]),projectiles=dict(items=[]))
        m0 = m.calculate(raw,np.array([10.,10.]),0)
        self.assertTrue(m0["stop"])
        np.testing.assert_allclose(m0["prefire"][0]["along_lateral"][0], [2.,0.], atol=1e-8)
        e["gun"]["prefire"] = None
        self.assertEqual(m.gun_lines([e],np.zeros((1,2))), [])

    def test_chain_and_slot(self):
        def frame(seq, number, ids):
            return dict(seq=seq,time=.07*seq,events=dict(roll=dict(id=number,crossed=bool(ids))),
                        player=dict(rolling=seq==3),course=dict(slot=1,crossings=ids))
        frames = [frame(1,1,[]),frame(2,1,[]),frame(3,2,[8]),frame(4,2,[8])]
        next_row = dict(seq=2,land_seq=4,action=9,clean=False,hit_ids=[14],contact=False)
        selected = dict(immediate=dict(nearest_source="trap",nearest_id=8))
        def check():
            return m.reroll(frames,0,1,next_row,dict(first=9),selected)
        info = check()
        self.assertTrue(info["same_trap"])
        self.assertFalse(info["clean"])
        self.assertEqual(len(info["trap_crossings"]),1)
        frames[0]["course"]["slot"] = 2
        self.assertFalse(check()["same_trap"])
        frames[2]["events"]["roll"]["id"] = 3
        with self.assertRaises(ValueError):
            check()

    def test_refuse_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileExistsError):
                m.run(Path(folder))
