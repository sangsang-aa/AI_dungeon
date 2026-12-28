from copy import deepcopy
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from etg_gym.body_collision import BodyClient, _paths, predict, segments
from etg_gym.mpc import PILOT_HIGH
from etg_gym.damage_probe import DamageClient


def box(x,y,w=1.,h=1.,layer=1,enabled=True,trigger=False):
    return dict(min=[x-w/2,y-h/2],size=[w,h],layer=layer,enabled=enabled,trigger=trigger)


def enemy(x=13.,y=10.,vx=0.,vy=0.):
    return dict(body=[box(x,y,layer=2)],body_pairs=[[0,0]],vx=vx,vy=vy)


def snapshot(*enemies):
    return dict(body_version=1,player=dict(x=10.,y=10.,body=[box(10.,10.)]),
                room=dict(fixed=True,dims_x=20,dims_y=20,base_x=0.,base_y=0.,enemies=list(enemies)))


class CollisionTests(unittest.TestCase):
    def test_no_attack_dependency(self):
        c = BodyClient()
        c.sock = Mock()
        for roster in (None,0,1,2,3):
            packet = c.send_action(reset=1,red_shotgun=roster,shot_velocity=1)
            self.assertEqual(packet["body_probe"],1)
            self.assertEqual(packet.get("red_shotgun"),roster)
            self.assertNotIn("attack_probe",packet)
            self.assertNotIn("damage_probe",packet)
            self.assertEqual(json.loads(c.sock.sendall.call_args.args[0]),packet)
        self.assertNotIn("body_probe",c.send_action(move=2))
        with self.assertRaises(ValueError):
            c.send_action(reset=1,roll=1)

    def test_reset_option(self):
        for body in (False,True):
            client = DamageClient((1,2,3),body=body)
            client.sock = Mock()
            reset = client.send_action(reset=1,shot_velocity=1,red_shotgun=3)
            self.assertEqual(reset.get("body_probe"),1 if body else None)
            self.assertNotIn("body_probe",client.send_action(move=2))
        with self.assertRaises(ValueError):
            DamageClient((1,2,3),body=1)

    @unittest.skipUnless(shutil.which("powershell.exe"),"requires Windows CLR")
    def test_csharp_to_sweep(self):
        code = ("$ErrorActionPreference='Stop'; Add-Type -Path tests/BodyProbeTests.cs,"
                "game/EtgGym/BodyProbe.cs; [EtgGym.BodyProbeTests]::Run()")
        out = subprocess.check_output(["powershell.exe","-NoProfile","-Command",code],
                                      cwd=Path(__file__).resolve().parents[1],timeout=30)
        rows = [json.loads(line) for line in out.splitlines() if line.strip()]
        self.assertEqual(len(rows),9)
        for i in (0,6,7,8):
            self.assertNotIn("body_version",rows[i])
            self.assertEqual(rows[i],rows[0])
        r = rows[1]
        self.assertEqual(r["room"]["enemies"][0]["body_pairs"],[[1,0],[1,3]])
        self.assertEqual(predict(r).pairs,2)
        self.assertAlmostEqual(predict(r).first_contact[3],.25)
        for i in (2,3):
            self.assertEqual(predict(rows[i]).pairs,0)
        for i in (4,5):
            self.assertIsNone(predict(rows[i]))
        r["player"]["body_center"][0] += .25
        with self.assertRaises(ValueError):
            predict(r)

    def test_center_index_and_incomplete_list(self):
        raw = snapshot(enemy())
        raw["room"]["all"] = 2
        self.assertIsNone(predict(raw))
        raw["room"]["all"] = 1
        raw["player"].update(body_center=[10,10],center_box=0)
        raw["player"]["body"][0]["size"] = [16,16]
        with self.assertRaises(ValueError):
            predict(raw)

    def test_static(self):
        for x,want in [(0.,-1.),(.5,-.5),(1.,0.),(2.,1.)]:
            gap,t = segments([x,0],[x,0],[1.,1.])
            self.assertEqual(gap,want)
            self.assertEqual(t,0. if x<=1 else np.inf)

    def test_cross_between_ticks(self):
        gap,t = segments([10.,0],[-10.,0],[.1,.2])
        self.assertAlmostEqual(t,.495)
        self.assertAlmostEqual(gap,-.1)
        r = predict(snapshot(enemy(13.,10.,-400.)))
        self.assertAlmostEqual(r.first_contact[0],.005)
        self.assertLess(r.travel_gap[0],0)
        self.assertGreater(r.landing_gap[0],0)

    def test_touch_corner_and_disjoint_axes(self):
        for y,miss in [(2.,False),(2.2,True)]:
            gap,t = segments([0.,y],[2.,y-2.],[1.,1.])
            if miss:
                self.assertAlmostEqual(gap,.1)
                self.assertTrue(np.isinf(t))
            else:
                self.assertAlmostEqual(t,.5)
                self.assertEqual(gap,0.)

    def test_same_velocity_and_closing(self):
        r = predict(snapshot(enemy(vx=7.)))
        self.assertEqual(r.pairs,1)
        self.assertAlmostEqual(r.travel_gap[3],2.)
        r = predict(snapshot(enemy(vx=-3.)))
        self.assertAlmostEqual(r.first_contact[3],.2)
        self.assertAlmostEqual(r.first_contact[0],2/3)

    def test_late_contact(self):
        r = predict(snapshot(enemy(12.6,10.,-2.)))
        self.assertGreater(r.travel_gap[0],0.)
        self.assertLess(r.landing_gap[0],0.)
        self.assertAlmostEqual(r.first_contact[0],.8)
        self.assertAlmostEqual(r.end_gap[0],-.28)

    def test_body_offset_and_wall(self):
        r = snapshot(enemy())
        r["player"]["body"][0] = box(10.5,10.)
        self.assertAlmostEqual(predict(r).first_contact[3],1.5/7)
        r["player"].update(x=18.)
        t,path = _paths(r)
        edge = PILOT_HIGH[0]-18
        self.assertTrue(np.any(np.isclose(t,edge/7)))
        self.assertAlmostEqual(path[3,-1,0],edge)
        self.assertAlmostEqual(path[11,-1,0],edge)
        self.assertAlmostEqual(path[3,0,0],0.)
        self.assertTrue(np.all(np.diff(t)>0))

    def test_roll_vs_walk(self):
        r = predict(snapshot(enemy(16.25,10.)))
        self.assertTrue(np.isinf(r.first_contact[3]))
        self.assertTrue(.6 < r.first_contact[11] < .722)
        self.assertEqual(r.travel_gap.shape,(17,))

    def test_multi_box_does_not_fill_empty_space(self):
        e = enemy()
        e.update(body=[box(12,9,.5,.5,2),box(12,11,.5,.5,3)],body_pairs=[[0,0],[0,1]])
        r = snapshot(e)
        result = predict(r)
        self.assertEqual(result.pairs,2)
        self.assertAlmostEqual(result.travel_gap[3],.25)
        self.assertTrue(np.isinf(result.first_contact[3]))
        r["player"]["body"].append(box(10,9,.5,.5,0))
        e["body_pairs"].append([1,0])
        self.assertAlmostEqual(predict(r).first_contact[3],1.5/7)

    def test_layer_and_trigger_filter(self):
        e = enemy()
        e["body"].extend([box(10,10,trigger=True),box(10,10,enabled=False),box(10,10,layer=3)])
        r = snapshot(e)
        self.assertAlmostEqual(predict(r).travel_gap[0],2.)
        for idx in [1,2,-1,4,False]:
            e["body_pairs"] = [[0,idx]]
            with self.assertRaises(ValueError):
                predict(r)
        e["body_pairs"] = [[0,0],[0,0]]
        with self.assertRaises(ValueError):
            predict(r)

    def test_enemy_independent(self):
        r = snapshot(enemy(),enemy(9,11),enemy(5,10),enemy(6,8))
        before = deepcopy(r)
        y = predict(r)
        self.assertEqual(r,before)
        r["room"]["enemies"].reverse()
        for i,e in enumerate(r["room"]["enemies"]):
            e.update(guid="unseen"+str(i),actor_id=i,gun={"anything":True},radius=777)
        r.update(damage_probe={"events":[{"kind":"damaged"}]})
        z = predict(r)
        for field in ("first_contact","travel_gap","landing_gap","end_gap"):
            np.testing.assert_array_equal(getattr(y,field),getattr(z,field))

    def test_per_enemy(self):
        r = snapshot(enemy(),dict(enemy(),body_pairs=[]),enemy(x=12))
        a,missing,b = predict(r,per_enemy=True)
        self.assertEqual(missing.pairs,0)
        self.assertTrue(np.isinf(missing.first_contact).all())
        self.assertAlmostEqual(a.first_contact[3],2/7)
        self.assertAlmostEqual(b.first_contact[3],1/7)
        np.testing.assert_array_equal(predict(r).travel_gap,np.minimum(a.travel_gap,b.travel_gap))
        r["room"]["enemies"].reverse()
        np.testing.assert_array_equal(predict(r,per_enemy=True)[0].travel_gap,b.travel_gap)

    def test_unchanged_frozen_inputs(self):
        import torch
        from tests.test_adr201_enemy import scene
        from etg_gym.course_survival import Survival, project
        from etg_gym.attack_obs import AttackPPO
        old = scene()
        raw = deepcopy(old)
        raw["body_version"] = 1
        raw["player"]["body"] = [box(10,10)]
        for e in raw["room"]["enemies"]:
            e.update(body=[box(e["x"],e["y"],layer=2)], body_pairs=[[0,0]])
        self.assertEqual(predict(raw).pairs,3)
        net = AttackPPO(Survival()).eval()
        def pack(r):
            return net.pack(r,*project(r,red_count=3))
        self.assertTrue(torch.equal(pack(old),pack(raw)))

    def test_unavailable_vs_none_active(self):
        self.assertIsNone(predict({}))
        self.assertEqual(predict(snapshot()).pairs,0)
        e = enemy()
        e["body_pairs"] = []
        self.assertTrue(np.isinf(predict(snapshot(e)).first_contact).all())
        del e["body_pairs"]
        self.assertIsNone(predict(snapshot(enemy(),e)))
        with self.assertRaises(ValueError):
            predict(dict(snapshot(),body_version=True))

    def test_bad_geometry(self):
        for bad in (box(11,12,w=-.5),box(11,12,h=0),box(float("nan"),12),box(11,12,layer=True)):
            with self.assertRaises(ValueError):
                predict(snapshot(dict(enemy(),body=[bad])))
        with self.assertRaises(ValueError):
            predict(snapshot(enemy(vx=float("inf"))))

    def test_no_overwrite(self):
        from scripts.adr207_collision import run
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(FileExistsError):
                run(Path(t))
