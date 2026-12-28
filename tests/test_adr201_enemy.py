from copy import deepcopy
from pathlib import Path
import tempfile
import unittest

import numpy as np
import torch

from etg_gym.attack_obs import AttackPPO
from etg_gym.course_survival import project, Survival, PILOT_LOW
from etg_gym.enemy_state import candidate_gaps, observe_enemies
from scripts import adr201_enemy as audit
from tests.test_adr193_attack import frame


def scene():
    raw = frame(0)
    raw["player"].update(x=10.,y=10.,vx=1.,vy=0.)
    room = raw["room"]
    room.update(base_x=0,base_y=0)
    for e,x,v in zip(room["enemies"],(11.,8.,13.),(-1.,2.,3.)):
        e.update(x=x,y=10.,vx=v,vy=0.)
        e["gun"].update(x=x,y=10.)
    return raw


class EnemyTests(unittest.TestCase):
    def test_simultaneous_approach_and_escape(self):
        a,b,c = observe_enemies(scene())
        self.assertEqual([a.approach,b.approach,c.approach],[2.,1.,-2.])
        self.assertEqual(b.direction,(-1.,0.))
        self.assertAlmostEqual(a.gap,1.-.375-.35)

    def test_lateral_comoving_zero_distance(self):
        raw = scene()
        e = raw["room"]["enemies"][0]
        for speed in (0.,4.):
            e.update(vx=1.,vy=speed)
            self.assertEqual(observe_enemies(raw)[0].approach,0.)
        e.update(x=10.)
        a = observe_enemies(raw)[0]
        self.assertIsNone(a.approach)
        self.assertIsNone(a.direction)
        self.assertLess(a.gap,0)

    def test_owner_and_missing_states(self):
        raw = scene()
        a,b,c = raw["room"]["enemies"]
        a["gun"] = None
        b["gun"].update(prefire=None)
        c["gun"].update(x=11.,prefire=True)
        rows = observe_enemies(raw)
        self.assertIsNone(rows[0].gun)
        self.assertIsNone(rows[1].gun.prefire)
        self.assertTrue(audit.gun_near(rows[2]))
        self.assertFalse(any(x.center<2 and audit.gun_near(x) for x in rows))
        c["gun"].update(prefire=False)
        self.assertFalse(observe_enemies(raw)[2].gun.prefire)

    def test_order_identity_and_reset(self):
        raw = scene()
        before = observe_enemies(raw)
        old = candidate_gaps(raw)
        second = deepcopy(raw)
        second["room"]["enemies"].reverse()
        for j,e in enumerate(second["room"]["enemies"]):
            e.update(actor_id=100+j)
        second.update(seq=345,time=6.,events={"hit":True})
        self.assertEqual(observe_enemies(second),before[::-1])
        np.testing.assert_allclose(candidate_gaps(second),old[:,::-1])
        second["room"]["enemies"].clear()
        self.assertEqual(candidate_gaps(second).shape,(17,0,2))
        self.assertEqual(observe_enemies(raw),before)

    def test_candidate_change_and_wall(self):
        raw = scene()
        gap = candidate_gaps(raw)
        self.assertEqual(gap.shape,(17,3,2))
        np.testing.assert_allclose(gap[0,0],1.-np.array([.1444,.2888])-.375-.35)
        self.assertTrue((gap[7,0] > gap[0,0]).all())
        raw["player"]["x"] = float(PILOT_LOW[0])
        gap = candidate_gaps(raw)
        np.testing.assert_allclose(gap[7],gap[0])
        np.testing.assert_allclose(gap[15],gap[0])
        raw["room"]["fixed"] = False
        with self.assertRaises(ValueError):
            candidate_gaps(raw)

    def test_invalid(self):
        for edit in (dict(x=np.nan),dict(vy=True),dict(radius=-1),dict(vx=float("inf"))):
            x = scene()
            x["room"]["enemies"][0].update(edit)
            with self.assertRaises(ValueError):
                observe_enemies(x)
        x = scene()
        x["room"]["enemies"][0]["gun"].update(configured=False,prefire=False)
        with self.assertRaises(ValueError):
            observe_enemies(x)

    def test_legacy_unchanged(self):
        raw = scene()
        net = AttackPPO(Survival()).eval()
        original = deepcopy(raw)
        def legacy():
            x = net.pack(raw,*project(raw,red_count=3))
            return (x,*net(x))
        before = legacy()
        observe_enemies(raw)
        candidate_gaps(raw)
        self.assertEqual(raw,original)
        for a,b in zip(before,legacy()):
            self.assertTrue(torch.equal(a,b))

    def test_same_source_receipt(self):
        a = scene()
        b = deepcopy(a)
        b["time"] = .1
        b["player"].update(x=10.7)
        b["room"]["enemies"][0].update(x=10.9)
        b["room"]["enemies"].reverse()
        z = audit.next_error(a,b,3,0,2)
        self.assertAlmostEqual(z["observed"],.2)
        self.assertAlmostEqual(z["residual"],0.)
        with self.assertRaises(ValueError):
            audit.next_error(a,b,3,0,0)

    def test_window_and_control_isolation(self):
        frames = [dict(time=.1*i,player=dict(hp=3.)) for i in range(6)]
        trace = [[i,i+1,0,True] for i in range(5)]
        self.assertEqual(audit.window(frames,trace,0),"clean")
        self.assertEqual(audit.window(frames,trace,2),"tail")
        trace[1][1] = 0
        frames[4]["player"]["hp"] = 2.5
        self.assertEqual(audit.window(frames,trace,0),"changed_hit")
        def row(i,segment):
            return dict(id=i,segment=segment,group="a",episode=1,center=1.,seq=i,kind="walk")
        pairs = audit.match([row(1,"a"),row(2,"b")],[row(0,"b"),row(3,"c"),row(4,"c")])
        self.assertEqual(pairs[0][1]["segment"],"c")
        self.assertIsNone(pairs[1][1])

    def test_exclusive_output(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(FileExistsError):
                audit.run(Path(d))

    def test_history_ignores_future_lock_and_expired_frames(self):
        frames = []
        for i,speed in enumerate((11.,10.,4.,1.,8.)):
            x = scene()
            x.update(seq=i,time=i*.15)
            x["room"]["enemies"][0].update(vx=1.-speed)
            if i == 2:
                x["room"]["enemies"].reverse()
            frames.append(x)
        trace = [[i,1,0,None if i==1 else True] for i in range(len(frames))]
        peak = audit.past_peak(frames,trace,list(map(observe_enemies,frames)),
                               list(map(audit.index,frames)),3,-1)
        self.assertEqual(peak["speed"],4.)
        self.assertEqual(peak["seq"],2)

    def test_near_control_one_per_segment(self):
        def row(d,**kw):
            return dict(dict(kind="walk",center=d,segment="a",invuln=False,outcome="clean"),**kw)
        rows = [row(1.9),row(1.7),row(1.4,invuln=True),row(1.3,outcome="tail"),
                row(2.,segment="b"),row(1.,kind="stop"),row(1.6,segment="c")]
        self.assertEqual(audit.near_controls(rows),[rows[1],rows[-1]])
