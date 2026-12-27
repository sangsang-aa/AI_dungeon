import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import torch

from etg_gym.red_layout import FIXED, SITES, RED_SHOTGUN_GUID, RedClient, encode, replay_events, schedule, validate
from etg_gym.course_survival import Survival, project
from scripts.adr190_red import decide
from scripts.adr190_train import gae, optimizer, update
from tests.test_adr189_survival import scene


def example(sites=FIXED):
    r = scene()
    r["player"].update(x=11.25,y=11.125)
    r["room"]["enemies"] = [dict(x=11.25+SITES[i-1][0],y=11.906+SITES[i-1][1],
        vx=0,vy=0,radius=.375,guid=RED_SHOTGUN_GUID) for i in sites]
    return r


class TestRed(unittest.TestCase):
    def test_positions(self):
        codes = set()
        for n in (2,3):
            for s in itertools.combinations(range(1,13),n):
                validate(example(s),s)
                codes.add(encode(s))
        self.assertEqual(len(codes),286)
        self.assertEqual(encode((1,2,3)),10203)
        for bad in ((1,1),(0,2),(1,13),(False,3),(1,),(1,2,3,4)):
            with self.assertRaises(ValueError):
                encode(bad)
        with self.assertRaises(ValueError):
            validate(example(),(1,2,4))

    def test_plan(self):
        plan = schedule()
        self.assertEqual(plan,schedule())
        self.assertEqual(plan["before"],plan["after"])
        self.assertEqual(len(set(plan["train"]+plan["random"]+plan["before"]+[FIXED])),57)
        self.assertEqual(len(set(plan["pair"])),10)

    def test_protocol(self):
        client = RedClient(FIXED)
        client.sock = Mock()
        self.assertEqual(client.send_action(reset=1,shot_velocity=1,red_shotgun=3)["red_layout"],10203)
        self.assertNotIn("red_layout",client.send_action(move=3))
        with self.assertRaises(ValueError):
            client.send_action(reset=1,move=1,shot_velocity=1,red_shotgun=3)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"wire.jsonl"
            path.write_text(json.dumps(dict(kind="send",request=dict(reset=1,red_layout=10203))))
            self.assertEqual(list(replay_events(path,FIXED))[0]["request"],dict(reset=1))
            with self.assertRaises(ValueError):
                list(replay_events(path,(1,2)))

    def test_geometry(self):
        r = example()
        with self.assertRaises(ValueError):
            project(r)
        x,g = project(r,red_count=3)
        self.assertEqual(g.shape,(17,14))
        two = example((1,2))
        self.assertFalse(torch.equal(g,project(two)[1]))
        r["room"]["enemies"].reverse()
        self.assertTrue(torch.equal(g,project(r,red_count=3)[1]))

    def test_returns(self):
        points = gae([dict(reward=.1,v=.5),dict(reward=-.4,v=.3)])
        self.assertAlmostEqual(points[0][0],.1+.3-.5-.97*.7)
        self.assertAlmostEqual(points[0][1],-.3)
        self.assertEqual(points[-1],(-.7,-.4))

    def test_deterministic_update(self):
        torch.manual_seed(29)
        net = Survival()
        rng = torch.Generator().manual_seed(33)
        backup = {k:v.clone() for k,v in net.state_dict().items()}
        self.assertEqual(decide(net,None,3,5,1,rng),(5,None))
        rows = []
        for i in range(32):
            a,row = decide(net,example(),3,0,i%2,rng)
            self.assertTrue(i%2==0 or a<9)
            row.update(reward=-.5 if i==16 else .01,base=0.)
            rows.append(row)
        result = update(net,optimizer(net),[rows],123)
        self.assertTrue(result["delta"]>0)
        self.assertTrue(max(result["kl"])<=.015)
        self.assertTrue(all(torch.equal(v,backup[k]) for k,v in net.state_dict().items() if k.startswith("course.")))
        net.load_state_dict(backup)
        self.assertEqual(update(net,optimizer(net),[rows],123),result)
