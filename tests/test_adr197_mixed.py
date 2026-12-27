import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import torch

from etg_gym.mixed_eval import ROSTER, Exposure, MixedClient, events, plan, validate
from etg_gym.red_layout import schedule
from etg_gym.red_trap import side_plan
from scripts.adr197_mixed import decide, frozen
from tests.test_adr193_attack import frame,shot


def scene():
    raw = frame(0)
    raw["room"].update(all=3,clear=3,escape_count=0)
    for g,e in zip(ROSTER,raw["room"]["enemies"]):
        e.update(guid=g,hp=15,max_hp=15)
    return raw


class TestMixed(unittest.TestCase):
    def test_schedule(self):
        self.assertEqual([tuple(sorted(s)) for s,_ in plan()],schedule()["after"])
        self.assertEqual([t for _,t in plan()],side_plan())
        self.assertEqual({sorted(s).index(s[2]) for s,_ in plan()},{0,1,2})

    def test_packet(self):
        sites,sides = plan()[0]
        c = MixedClient(sites,sides)
        c.sock = Mock()
        req = c.send_action(reset=1,red_shotgun=3,shot_velocity=1)
        self.assertEqual(req["mixed_eval"],1)
        self.assertNotIn("mixed_eval",c.send_action(move=1))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"wire"
            p.write_text(json.dumps(dict(kind="send",request=req)))
            self.assertNotIn("mixed_eval",next(events(p,sites,sides))["request"])
            for k in ("mixed_eval","attack_probe","red_trap","red_layout"):
                p.write_text(json.dumps(dict(kind="send",request=dict(req,**{k:0}))))
                with self.assertRaises(ValueError):
                    next(events(p,sites,sides))
        for s,t in (((1,2),sides),(sites,True),(sites,"111111")):
            with self.assertRaises(ValueError):
                MixedClient(s,t)

    def test_roster(self):
        raw = scene()
        validate(raw,(1,2,3))
        raw["room"]["enemies"].reverse()
        validate(raw,(1,2,3))
        with self.assertRaises(ValueError):
            validate(raw,(1,3,2))
        raw["room"]["enemies"][0]["guid"] = ROSTER[1]
        with self.assertRaises(ValueError):
            validate(raw,(1,2,3))

    def test_sources(self):
        raw = scene()
        ex = Exposure(raw)
        raw["room"]["enemies"].reverse()
        raw["projectiles"]["items"] = [shot(-8,-3),shot(-9,-3),dict(course_id=12)]
        ex.observe(raw)
        ex.observe(raw)
        self.assertEqual(ex.counts["blue"]["groups"],1)
        self.assertEqual(ex.counts["blue"]["pellets"],2)
        raw["projectiles"]["items"][0]["source_id"] = -10
        with self.assertRaises(ValueError):
            ex.observe(raw)

    def test_frozen_identity_blind(self):
        net = frozen()
        raw = scene()
        self.assertFalse(any(p.requires_grad for p in net.parameters()))
        a,x = decide(net,raw,3,0,0,None)
        for actor in raw["room"]["enemies"]:
            actor["guid"] = ROSTER[1]
        b,y = decide(net,raw,3,0,0,None)
        self.assertEqual(a,b)
        self.assertTrue(torch.equal(x["x"],y["x"]))
