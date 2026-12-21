import json
from pathlib import Path
import sys
import unittest
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from etg_gym.mpc import features, paths, clearance
from etg_gym.bc_data import reconstruct_raw
from etg_gym.telemetry import pack_step


def arena():
    return dict(player=dict(x=10,y=10,hp=3,invuln=False),
                room=dict(base_x=0,base_y=0,dims_x=20,dims_y=20,fixed=True,enemies=[]),
                projectiles=dict(items=[]))


class TestPlanner(unittest.TestCase):
    def test_projectile(self):
        r = arena()
        _, trace = paths(r)
        bullet = dict(x=7,y=10,vx=10,vy=0,radius=.15)
        self.assertLess(clearance(trace,[bullet],(0,0),.15)[0,0].min(),0)
        r["projectiles"]["items"] = [bullet]
        risk = features(r,0,0)
        self.assertGreater(risk[0,1],risk[1,1])
        bullet["y"] = 11
        self.assertGreater(clearance(trace,[bullet],(0,0),.15)[0,0].min(),0)
        bullet.update(x=8,y=10,vx=60)
        self.assertLess(clearance(trace,[bullet],(0,0),.15)[0,0,0],0)

    def test_walls_and_time(self):
        r = arena()
        _, trace = paths(r)
        np.testing.assert_allclose(trace[3,3,-1],[12.8,10],atol=1e-5)
        np.testing.assert_allclose(trace[1,5,-1],[10,10-14/15],atol=1e-5)
        r["player"]["x"] = 18.5
        _, trace = paths(r)
        self.assertTrue((trace<=18.65).all())
        self.assertLess(trace[3,7,3,0],trace[3,7,2,0])

    def test_replay(self):
        p = ROOT / "artifacts/adr067_bc/live_reset_raw_obs.json"
        raw = json.loads(p.read_text(encoding="utf8"))
        replay = reconstruct_raw(pack_step(raw))
        np.testing.assert_allclose(features(raw,1,.2),features(replay,1,.2),atol=.001)
