import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import torch

from etg_gym.attack_probe import inspect_frame, strip_probe
from etg_gym.course_survival import project, Survival
from etg_gym.red_layout import RedClient, attack_layouts, replay_events, schedule
from scripts.adr190_red import decide
from scripts.adr193_legacy import fresh
from scripts.adr193_attack import timeline, error, results, opportunities
from tests.test_adr190_red import example


def frame(n, *shots):
    raw = example()
    raw.update(attack_version=1,seq=n,time=n*.07)
    for i,e in enumerate(raw["room"]["enemies"],1):
        e.update(actor_id=-i,facing=178,gun=dict(x=e["x"],y=e["y"],angle=-179,
                 configured=True,prefire=False,firing=False))
    raw["projectiles"].update(count=len(shots),items=list(shots))
    return raw


def shot(uid,source=-1):
    return dict(shot_id=uid,source_id=source,x=10,y=9,vx=-5,vy=0,radius=.15)


class TestAttack(unittest.TestCase):
    def test_schedule(self):
        plan = attack_layouts()
        self.assertEqual(plan,attack_layouts())
        self.assertEqual(len(set(plan)),3)
        for group in schedule().values():
            self.assertTrue(set(plan).isdisjoint(group))

    def test_reset_only(self):
        sites = attack_layouts()[0]
        client = RedClient(sites,attack=True)
        client.sock = Mock()
        req = client.send_action(reset=1,shot_velocity=1,red_shotgun=3)
        self.assertEqual(req["attack_probe"],1)
        self.assertNotIn("attack_probe",client.send_action(move=1))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"wire.jsonl"
            path.write_text(json.dumps(dict(kind="send",request=req)))
            self.assertNotIn("attack_probe",list(replay_events(path,sites,attack=True))[0]["request"])
            with self.assertRaises(ValueError):
                list(replay_events(path,sites))
        for args in [((),False),(sites,True),((1,2),False)]:
            with self.assertRaises(ValueError):
                RedClient(*args,attack=True)

    def test_nulls_and_bad_schema(self):
        raw = frame(1)
        a,b,c = raw["room"]["enemies"]
        a.update(gun=None,facing=None)
        b["gun"].update(configured=False,prefire=None)
        c["gun"].update(prefire=None)
        inspect_frame(raw)
        with self.assertRaises(ValueError):
            inspect_frame(raw,False)
        b["gun"]["prefire"] = False
        with self.assertRaises(ValueError):
            inspect_frame(raw)
        b["gun"]["prefire"] = None
        c["gun"]["angle"] = float("nan")
        with self.assertRaises(ValueError):
            inspect_frame(raw)
        c["gun"]["angle"] = 0
        c["actor_id"] = a["actor_id"]
        for bad in (raw,frame(1,shot(0)),frame(1,shot(1,8)),frame(1,shot(1),shot(1))):
            with self.assertRaises(ValueError):
                inspect_frame(bad)

    def test_policy_invariance(self):
        raw = frame(1,shot(-8))
        clean = strip_probe(raw)
        inspect_frame(clean,False)
        inspect_frame(raw)
        for a,b in zip(project(raw,red_count=3),project(clean,red_count=3)):
            self.assertTrue(torch.equal(a,b))
        net = Survival().eval()
        for button in (0,1):
            self.assertEqual(decide(net,raw,3,0,button,None)[0],decide(net,clean,3,0,button,None)[0])

    def test_legacy(self):
        prev,cur = frame(0,shot(1)),frame(1,shot(2),shot(3))
        cur["projectiles"]["items"][0]["x"] -= .35
        self.assertEqual(fresh(prev,cur),[shot(3)])

    def test_pooled_and_reordered(self):
        frames = [frame(0),frame(1,shot(1),shot(2),shot(3,-2)),frame(2,shot(1),shot(2,-2)),
                  frame(3),frame(4,shot(1))]
        frames[1]["room"]["enemies"].reverse()
        runs = [timeline(frames,i) for i in (1,2)]
        self.assertEqual([(e["actor"],e["pellets"]) for e in runs[0][1]],
                         [(-1,2),(-2,1),(-2,1),(-1,1)])
        self.assertEqual(results(runs)["incomplete_history"],6)
        frames[2]["projectiles"]["items"][0]["x"] += 3
        self.assertEqual(len(timeline(frames,1)[1]),5)
        self.assertEqual(error(-179,179),2)
        self.assertIsNone(error(None,0))

    def test_no_lookahead(self):
        frames = [frame(i) for i in range(4)]+[frame(4,shot(-8))]
        for i in (0,4):
            frames[i]["room"]["enemies"][1]["gun"]["prefire"] = True
        frames[4]["room"]["enemies"][0]["gun"]["prefire"] = True
        ticks,events = timeline(frames,1)
        sig = results([(ticks,events)])["signals"]["prefire"]
        self.assertEqual((sig["missed"],sig["false_alarms"],sig["censored_warnings"]),(1,1,2))
        frames[0]["room"]["enemies"][0]["gun"]["prefire"] = True
        ticks,events = timeline(frames,1)
        sig = results([(ticks,events)])["signals"]["prefire"]
        self.assertEqual((sig["covered"],sig["precision"],sig["earliest_lead_seconds"]["median"]),(1,.5,.28))
        trace = [(i,0,0,None if i==1 else [0,0]) for i in range(1,5)]
        self.assertFalse(opportunities(frames,trace,events)[0]["window"][0]["free"])
        self.assertEqual(events[0]["history"][0]["gun_error"],1)

    def test_unavailable(self):
        frames = [frame(i) for i in range(4)]+[frame(4,shot(10))]
        for raw in frames:
            raw["room"]["enemies"][0]["gun"] = None
        out = results([timeline(frames,1)])
        self.assertEqual(out["signals"]["prefire"]["unavailable_windows"],1)
        self.assertEqual(out["angles"]["1"]["gun_error"]["n"],0)
