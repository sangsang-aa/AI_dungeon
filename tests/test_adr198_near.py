import tempfile
import unittest
from pathlib import Path

import numpy as np

from scripts import adr198_near as m


def scene(t, prefire=True, x=10., actor=7):
    gun = dict(prefire=prefire, x=x, y=10., angle=0.)
    enemy = dict(actor_id=actor,gun=gun,x=9.,y=10.,radius=.375,vx=0.,vy=0.)
    return dict(time=t,seq=int(100*t),player=dict(x=11.,y=10.),
                room=dict(base_x=0,base_y=0,enemies=[enemy]),projectiles=dict(items=[]))


def calibration():
    return dict(owner=np.array([0,0,1]),speed=np.array([5.,5.]),radius=np.array([.15,.15]),
                scatter=np.array([0.,0.,0.]),turn=np.array([0.,np.pi]),delay=np.array([.2,.2]))


class NearTests(unittest.TestCase):
    def test_no_intersection_before_emission(self):
        path = np.array([[[9.,10.],[9.,10.]]])
        gun = scene(0)["room"]["enemies"][0]["gun"]
        out = m.intersections(path,np.array([0.,.4]),gun,0.,calibration(),"line")
        self.assertFalse(out.any())

    def test_count_volleys_not_pellets(self):
        x = m.snapshot([scene(0)],0,calibration())
        hits = x["guns"][0]["hits"]
        self.assertEqual([hits[k][0] for k in m.MODES], [2,2,1,1])

    def test_delay_and_elapsed(self):
        g = scene(0)["room"]["enemies"][0]["gun"]
        path = np.array([[[11.7,10.],[11.7,10.]]])
        def hit(t,mode):
            return m.intersections(path,np.array([0.,.4]),g,t,calibration(),mode)[0,0]
        self.assertFalse(hit(0,"turn"))
        self.assertTrue(hit(0,"early"))
        self.assertTrue(hit(.1,"turn"))

    def test_history_never_reads_future(self):
        frames = [scene(0,actor=8),scene(.1),scene(.2),scene(.3,False)]
        self.assertAlmostEqual(m.warning_sources(frames,2)[0][1],.1)
        x = m.snapshot(frames,2,calibration())
        self.assertEqual(x,m.snapshot(frames[:3],2,calibration()))
        self.assertFalse(m.warning_sources(frames,3))

    def test_shot_reuse_and_traps(self):
        a,b = scene(0),scene(.1)
        shot = dict(shot_id=9,source_id=7,x=10.,y=10.,vx=5.,vy=0.)
        a["projectiles"]["items"] = [shot]
        b["projectiles"]["items"] = [dict(shot,x=10.5),dict(course_id=1)]
        self.assertFalse(m.new_shots(a,b))
        b["projectiles"]["items"][0]["x"] = 12.
        self.assertEqual(m.receipts([a,b],0,7)["count"],1)

    def test_same_enemy_and_allowed_walks(self):
        raw = scene(0)
        raw["room"]["enemies"].append(dict(raw["room"]["enemies"][0],x=11.,y=11.,actor_id=9,gun=None))
        row = m.describe(m.snapshot([raw],0,calibration()),[])
        self.assertTrue(row["near_body"])
        self.assertFalse(row["same"])
        self.assertFalse(row["turn"]["lower"])

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileExistsError):
                m.run(Path(d))
