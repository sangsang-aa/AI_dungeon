from collections import Counter
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from etg_gym.red_layout import FIXED, RedClient, replay_events
from etg_gym.red_trap import TimedRows, side_plan, trap_code, VELOCITY
from etg_gym.mpc import PILOT_LOW, PILOT_HIGH
from tests.test_adr191_trap import frame
from scripts.adr192_distance import distance
from scripts.adr192_horizon import coverage


def wave(side):
    raw = frame(2,5,1,2,side=side)
    raw["room"] = dict(base_x=263,base_y=6)
    for i,shot in enumerate(raw["projectiles"]["items"][:-1]):
        vx,vy = VELOCITY[side]
        x = (17.25 if side==2 else 2.75) if vx else 1.5+i*.65
        y = (17.125 if side==1 else 4.375) if vy else 2.3+i*.65
        shot.update(x=263+x+.05*vx,y=6+y+.05*vy,vx=vx,vy=vy)
    return raw


class TestSides(unittest.TestCase):
    def test_plan(self):
        plans = side_plan()
        self.assertEqual(plans,side_plan())
        self.assertEqual(len(plans),10)
        self.assertEqual(Counter("".join(plans)),dict.fromkeys("1234",15))
        for plan in plans:
            self.assertEqual(trap_code(plan),int(plan))
        for bad in (1,123412,"123451","12341","112211",None):
            with self.assertRaises(ValueError):
                trap_code(bad)

    def test_packet(self):
        plan = side_plan()[0]
        client = RedClient(FIXED,plan)
        client.sock = Mock()
        packet = client.send_action(reset=1,shot_velocity=1,red_shotgun=3)
        self.assertEqual(packet["red_trap"],int(plan))
        self.assertNotIn("red_trap",client.send_action(move=3))
        with TemporaryDirectory() as d:
            file = Path(d)/"wire.jsonl"
            file.write_text(json.dumps(dict(kind="send",request=packet)))
            self.assertNotIn("red_trap",next(replay_events(file,FIXED,plan))["request"])
            for wrong in (False,True,"123412" if plan!="123412" else "432112"):
                with self.assertRaises(ValueError):
                    next(replay_events(file,FIXED,wrong))
        with self.assertRaises(ValueError):
            RedClient((1,2),plan)

    def test_edges_and_velocity(self):
        for side in range(1,5):
            plan = str(side)+"12341"
            raw = wave(side)
            t = TimedRows(frame(side=0),plan)
            t.observe(raw)
            t.finish()
            self.assertEqual(t.waves[0]["side"],side)
            axis = int(side in (2,4))
            radius = (.4375,.5)[axis]
            coord = "xy"[axis]
            points = [p[coord]-raw["room"]["base_"+coord] for p in raw["projectiles"]["items"][:-1]]
            self.assertLess(points[0]+.0625-radius,PILOT_LOW[axis])
            self.assertGreater(points[-1]-.0625+radius,PILOT_HIGH[axis])
            self.assertLess(.65+2*.0625,2*radius)
            for key in ("vx","vy","x","y"):
                bad = wave(side)
                bad["projectiles"]["items"][0][key] += 2
                with self.assertRaises(ValueError):
                    TimedRows(frame(side=0),plan).observe(bad)
            with self.assertRaises(ValueError):
                TimedRows(frame(side=0),plan).observe(wave(side%4+1))
            with self.assertRaises(ValueError):
                TimedRows(frame()).observe(raw)

    def test_skipped_slot(self):
        t = TimedRows(frame(side=0),"123412")
        t.observe(frame(2,5,1,0,1,side=1))
        self.assertEqual(t.skips,1)
        self.assertEqual(t.waves[0]["side"],1)

    def test_nearest(self):
        room = dict(enemies=[dict(x=2,y=1),dict(x=3,y=3)])
        self.assertEqual(distance(dict(x=2,y=3),room),1)

    def test_edge_audit(self):
        for side in range(1,5):
            first = wave(side)
            following = wave(side)
            following["time"] += .08
            following["projectiles"]["items"].pop(0)
            info = coverage({3:first,4:following},dict(slot=1,side=side,seq=2,visible_seq=3))
            self.assertGreater(info["margin"],0)
            self.assertEqual(info["missing"]["count"],26)
            axis = "y" if side in (2,4) else "x"
            first["projectiles"]["items"][0][axis] += 1
            with self.assertRaises(ValueError):
                coverage({3:first},dict(slot=1,side=side,seq=3))
