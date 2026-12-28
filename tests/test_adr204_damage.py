"""Synthetic diagnostics on local red wire copies. Never open a game connection."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import torch

from scripts import adr204_damage as d
from scripts.adr201_enemy import ROOT


def synthetic(path, target):
    hp = 3
    with path.open(encoding="utf8") as src, target.open("x", encoding="utf8") as out:
        for line in src:
            e = json.loads(line)
            if e["kind"] == "send" and e["request"]["reset"]:
                e["request"]["damage_probe"] = 1
            if e["kind"] == "recv":
                raw = e["raw"]
                shots = [[b.get("shot_id", b.get("course_id")), 0] for b in raw["projectiles"]["items"]]
                new = raw["player"]["hp"]
                events = []
                if new < hp:
                    events.append(dict(kind="damaged", call=raw["seq"], action=raw["last_action_seq"],
                                       before=hp, after=new, armor_before=0, armor_after=0, category="Normal",
                                       frame=raw["frame"], time=raw["time"], rolling=False, vulnerable=True))
                hp = new
                raw["damage_probe"] = dict(version=1, episode=1, player=-1, reset=raw["reset_ack_seq"],
                                           seq=raw["seq"], shots=shots, error=None, events=events)
            print(json.dumps(e), file=out)


@unittest.skipUnless(d.MODEL.is_file() and ROOT.is_dir(), "local recordings required")
class TrialTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.net = d.frozen()

    def test_archive(self):
        plan = d.plan()
        self.assertEqual(len(plan), 6)
        for index in (0, 3):
            case = plan[index]
            home = ROOT / ("sides" if index else "ordinary") / "00"
            acc = d.read(home/"accepted.json")
            path = home/str(acc["attempt"])/"wire.jsonl"
            self.assertEqual(d.sha(path), acc["row"]["wire"])
            args = case["sites"], case["sides"]
            with self.assertRaises(ValueError):
                next(d.playback(path, *args))
            with tempfile.TemporaryDirectory() as temp:
                target = Path(temp)/"wire.jsonl"
                synthetic(path, target)
                client = d.Wire(d.playback(target, *args))
                with patch.object(d.DamageClient, "connect", side_effect=AssertionError):
                    result = d.play(self.net, client, *args)
                for actual, old in zip(result["trace"], d.read(path.parent/"live.json")["trace"], strict=True):
                    self.assertEqual(actual[:3], old[:3])
                    if old[3] is None:
                        self.assertIsNone(actual[3])
                    else:
                        for x, y in zip(actual[3], old[3], strict=True):
                            self.assertAlmostEqual(x, y, delta=1e-6)
                self.assertEqual(result["row"]["damage"], acc["row"]["damage"])

    def test_restore(self):
        source = ROOT/"restore"
        row = d.read(source/"accepted.json")["row"]
        with patch.object(d, "episode", return_value=(row, [])):
            self.assertEqual(d.restore(self.net, source, False), row["first"])

    def test_failure_stops_and_restores_after_pause(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)/"trial"
            def stop(net, folder, sites, sides, live):
                folder.mkdir()
                (folder/"paused").touch()
                raise ValueError("simulated")
            with patch.object(d, "trial", side_effect=stop) as trial, patch.object(d, "restore") as restore, \
                 patch.object(d, "sha", side_effect=lambda path: d.PLUGIN if path == d.DLL else
                              d.read(d.ARCHIVE/"setup.json")["cfg"]), patch.object(d, "frozen", return_value=self.net):
                with self.assertRaisesRegex(ValueError, "simulated"):
                    d.execute(root, True)
                self.assertEqual(trial.call_count, 1)
                restore.assert_called_once()
                self.assertTrue((root/"failure.txt").is_file())
                with self.assertRaises(FileExistsError):
                    d.execute(root, True)
