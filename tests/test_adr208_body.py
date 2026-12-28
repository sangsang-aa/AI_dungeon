"""Offline only. Synthetic boxes for protocol testing, never historical measurements."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import torch
import numpy as np
from scripts import adr208_body as b
from scripts import adr208_compare as compare
from tests.test_adr207_collision import enemy, snapshot

OLD = Path("artifacts/adr204_damage/live01")


def extend(item):
    if item["kind"] == "send":
        if item["request"]["reset"]:
            item["request"]["body_probe"] = 1
        return
    raw = item["raw"]
    raw["body_version"] = 1
    for obj in [raw["player"], *raw["room"]["enemies"]]:
        x, y = obj["x"], obj["y"]
        obj.update(body_id=obj.get("actor_id", raw["damage_probe"]["player"]),
                   body_center=[x, y], center_box=0,
                   body=[dict(layer=1, enabled=True, trigger=False, min=[x-.5,y-.5], size=[1,1])])
        if "actor_id" in obj:
            obj["body_pairs"] = [[0,0]]


class Contract(unittest.TestCase):
    def test_first_circle(self):
        def first(y):
            return compare.first_circle(np.array([0., 1.]), np.array([[2., y], [-2., y]]), 1.)
        self.assertEqual(first(0), .25)
        self.assertEqual(first(1), .5)
        self.assertEqual(first(2), np.inf)
        self.assertEqual(compare.first_circle(np.array([0., 1.]), np.zeros((2,2)), 1.), 0.)

    def test_separate_instances(self):
        a, c = enemy(x=12), enemy(x=11.5)
        for obj, x in [(a,12), (c,11.5)]:
            obj.update(x=x, y=10, radius=.375)
        a["body_pairs"] = []
        rows = list(compare.forecasts(snapshot(a,c), 3))
        self.assertEqual(rows[0][2], np.inf)
        self.assertAlmostEqual(rows[1][2], .5/7)
        self.assertAlmostEqual(rows[1][1], .775/7)
        self.assertGreater(rows[0][1], rows[1][1])

    def test_late_receipt_and_lock(self):
        trace = [[1, 10, 0, []], [2, 2, 0, None], [3, 1, 0, []]]
        self.assertEqual(list(compare.windows(trace)), [trace[:2], trace[2:]])
        with self.assertRaises(ValueError):
            list(compare.windows(trace[1:]))
        event = dict(kind="contact", action=2, source=dict(actor=7), call=1)
        data = dict(incidents=[dict(seq=3, losses=[dict(call=1,amount=.5)], events=[event])])
        matched = compare.contacts(data, {3:dict(last_action_seq=3)})
        self.assertEqual(dict(matched), {(2,7):[(3,event,.5)]})

    def test_callback_metrics(self):
        rows = [dict(callbacks=2, rect=True, interior=True, circle=False),
                dict(callbacks=0, rect=True, interior=False, circle=False)]
        score = compare.metrics(rows)
        self.assertEqual(score["rect"], dict(tp=1, fn=0, fp=1, tn=0))
        self.assertEqual(score["circle"], dict(tp=0, fn=1, fp=0, tn=1))
        self.assertEqual(score["interior"], dict(tp=1, fn=0, fp=0, tn=1))

    def test_boundary_motion(self):
        raw = snapshot(enemy(x=11))
        for a in (0, 1, 7):
            self.assertEqual(compare.penetrates(raw, a, .07), set())
        self.assertEqual(compare.penetrates(raw, 3, .07), {0})
        raw = snapshot(enemy(x=11.5))
        self.assertEqual(compare.penetrates(raw, 3, .05), set())
        self.assertEqual(compare.penetrates(raw, 3, .09), {0})

    def test_one_decision_multiple_enemies(self):
        rows = [dict(trial="a", seq=1, actor=i, callbacks=int(i==1),
                     rect=True, interior=True, circle=False) for i in range(3)]
        score = compare.metrics(compare.by_decision(rows))
        self.assertEqual(score["rect"], dict(tp=1, fn=0, fp=0, tn=0))
        with self.assertRaises(ValueError):
            compare.by_decision(rows[:2])

    def test_flags(self):
        for req in [dict(reset=1), dict(reset=1, body_probe=True), dict(reset=0, body_probe=1)]:
            with patch.object(b.d, "playback", return_value=[dict(kind="send", request=req)]):
                with self.assertRaises(ValueError):
                    list(b.playback(None, (), False))

    def test_failure(self):
        def stop(net, folder, *args, **kwargs):
            folder.mkdir()
            (folder/"paused").touch()
            raise ValueError("stop")
        with TemporaryDirectory() as temp, patch.object(b.d, "trial", side_effect=stop) as trial, \
             patch.object(b, "restore") as restore, patch.object(b.d, "frozen"), \
             patch.object(b, "sha", side_effect=[b.PLUGIN, "cfg"]), \
             patch.object(b, "read", return_value=dict(cfg="cfg")), \
             patch.object(b, "plan", return_value=[dict(name="a",sites=[],sides=False)]*2):
            root = Path(temp)/"trial"
            with self.assertRaisesRegex(ValueError, "stop"):
                b.execute(root, True)
            self.assertEqual(trial.call_count, 1)
            restore.assert_called_once()
            self.assertTrue((root/"failure.txt").is_file())


@unittest.skipUnless(OLD.is_dir() and b.d.MODEL.is_file(), "local recordings required")
class Archive(unittest.TestCase):
    def test_replay(self):
        torch.set_num_threads(1)
        net = b.d.frozen()
        plan = b.plan()
        self.assertEqual(len(plan), 12)
        self.assertEqual([c["sites"] for c in plan[:6]], [c["sites"] for c in plan[6:]])
        for case in (plan[0], plan[7]):
            folder = OLD/case["name"]
            args = case["sites"], case["sides"]
            with TemporaryDirectory() as temp:
                path = Path(temp)/"wire.jsonl"
                with (folder/"wire.jsonl").open(encoding="utf8") as src, path.open("x", encoding="utf8") as dst:
                    for line in src:
                        item = json.loads(line)
                        extend(item)
                        print(json.dumps(item), file=dst)
                with patch.object(b.d.DamageClient, "connect", side_effect=AssertionError):
                    result = b.d.play(net, b.d.Wire(b.playback(path, *args)), *args)
                self.assertEqual(result, b.read(folder/"live.json"))
                for change in [dict(body_id=0), dict(body_pairs=[[0,2]]), dict(body=None)]:
                    raw = json.loads(line)
                    extend(raw)
                    raw["raw"]["room"]["enemies"][0].update(change)
                    with self.assertRaises(ValueError):
                        b.validate_snapshot(raw["raw"])

    def test_restore(self):
        folder = OLD/"restore"
        seq = b.read(folder/"accepted.json")["row"]["first"]
        with patch.object(b.d, "restore", return_value=seq):
            self.assertEqual(b.restore(None, folder, False), seq)
