import unittest
import numpy as np
from scripts import adr176_action_audit as a


class AuditTest(unittest.TestCase):
    def test_groups(self):
        yes, no = np.array([True]), np.array([False])
        self.assertEqual(a.classify(yes, yes, no), "A")
        self.assertEqual(a.classify(np.array([False,True]), yes, no), "B")
        self.assertEqual(a.classify(no, yes, yes), "C")
        self.assertEqual(a.classify(no, no, yes), "D")
        self.assertEqual(a.classify(no, no, no), "E")

    def test_path_order(self):
        paths = a.trajectories([10.,10.])
        np.testing.assert_allclose(paths[0], 10)
        self.assertAlmostEqual(paths[9,-1,1], 10+2*a.DT*a.SPEED, places=5)
        self.assertAlmostEqual(paths[10,-1,1], 10+.722*a.SPEED, places=5)
        self.assertAlmostEqual(paths[81,-1,1], 10+a.DISTANCES[-1])
        self.assertLessEqual(a.trajectories([18.,18.]).max(), a.HIGH.max())

    def test_swept_crossing(self):
        p = a.trajectories([10.,10.])[:1]
        self.assertLess(a.gaps(p, [[9.,10.,60.,0.,.1]])[0,0], 0)
        self.assertGreater(a.gaps(p, [])[0,0], 0)

    def test_continuous_segments(self):
        frames = [dict(ep=e,step=i,group=g) for e,i,g in
                  [('a',1,'B'), ('a',2,'C'), ('a',3,'C'), ('a',5,'C'), ('b',6,'C')]]
        self.assertEqual([len(r) for r in a.segments(frames)], [1,2,1,1])
        self.assertEqual([len(r) for r in a.segments(frames,None)], [3,1,1])

    def test_window(self):
        times = np.array([1.,1.2,2.,2.3])
        total = np.array([0.,0.,.5,1.])
        self.assertEqual(a.damage_window(times,total,1), .5)
        self.assertIsNone(a.damage_window(times,total,3))

    def test_lock_and_invulnerability(self):
        p = dict(dodge_cd=0, rolling=False, invuln=False)
        prev = dict(raw=dict(player=p), action=None)
        self.assertFalse(a.eligible(prev,dict(lock=3)))
        self.assertTrue(a.eligible(prev,dict(lock=0)))
        p["invuln"] = True
        self.assertFalse(a.eligible(prev,dict(lock=0)))

    def test_roll_enemy_during_early_window(self):
        raw = dict(player=dict(x=10,y=10), room=dict(base_x=0,base_y=0,
                   enemies=[dict(x=10,y=11,vx=0,vy=0,radius=.375)]),
                   projectiles=dict(items=[dict(x=10,y=11,vx=0,vy=0,radius=.15)]))
        pred = a.predict(raw)
        self.assertTrue(pred["early"][0] and pred["collision"][0] and pred["unsafe"][0])
        raw["room"]["enemies"] = []
        self.assertFalse(a.predict(raw)["unsafe"][0])
