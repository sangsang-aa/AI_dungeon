import json
from copy import deepcopy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import torch

from scripts import adr220_endurance as trial
from etg_gym.outcome import outcome_step


class EnduranceTest(unittest.TestCase):
    def test_mixed_round_trip(self):
        original = trial.t.play, trial.t.playback, trial.t.d.DamageClient
        for item in trial.plan():
            with TemporaryDirectory() as folder, trial.endurance(60):
                client = trial.t.d.DamageClient(item["sites"], item["sides"], body=True)
                client.sock = Mock()
                request = client.send_action(reset=1, shot_velocity=1, red_shotgun=3)
                self.assertEqual(request["body_probe"], 1)
                self.assertEqual(request["mixed_eval"], 1)
                self.assertEqual(request["damage_probe"], 1)
                self.assertEqual("red_trap" in request, bool(item["sides"]))
                self.assertEqual(request.get("mixed_extra",0),trial.extra_code(item["sites"]))
                wire = Path(folder)/"test.jsonl"
                wire.write_text(json.dumps(dict(kind="send",request=request)), encoding="utf8")
                playback = trial.t.d.Wire(trial.t.playback(wire, item["sites"], item["sides"]))
                playback.send_action(reset=1, shot_velocity=1, red_shotgun=3, move=0, roll=0)
                playback.finish()
            self.assertEqual(original, (trial.t.play, trial.t.playback, trial.t.d.DamageClient))

    def test_layouts(self):
        items = trial.plan()
        self.assertEqual(items, trial.plan())
        self.assertEqual(len({tuple(x["sites"]) for x in items}), 9)
        self.assertEqual(sum(bool(x["sides"]) for x in items), 9)
        self.assertTrue(all(x["seed"] is None for x in items))
        self.assertEqual({len(x["sites"]) for x in items[:-1]}, {3,4,5})
        for item in items:
            self.assertEqual(set(trial.roster(item["sites"])),set(trial.mixed.ROSTER))
        with self.assertRaises(ValueError):
            trial.roster([1,2,3,1])

    def test_all_actors_and_order(self):
        torch.set_num_threads(1)
        net = trial.load_policy()
        path = trial.SOURCE/"A/eval/00"
        folder = path/str(trial.read(path/"accepted.json")["attempt"])
        with (folder/"wire.jsonl").open() as f:
            raw = next(v["raw"] for line in f if (v:=json.loads(line))["kind"]=="recv")
        prev = trial.choose(net, raw, None, False)
        enemies = raw["room"]["enemies"]
        for n in (4,5):
            extra = deepcopy(enemies[-1])
            extra.update(body_id=n, actor_id=n, vx=1.5*n)
            enemies.append(extra)
            raw["room"].update(all=n, clear=n)
            a = trial.choose(net, raw, None, False)
            self.assertEqual(a["x"].shape,(17,30+34*n))
            self.assertNotEqual(a["v"],prev["v"])
            enemies.reverse()
            b = trial.choose(net, raw, None, False)
            self.assertTrue(trial.t.old.same(a,b))
            prev = a

    def test_no_reset_at_five_minutes(self):
        for elapsed in (59.95, 299.95):
            self.assertFalse(outcome_step(elapsed, .1, 3, 3, False, trial.LIMIT).terminal)
        result = outcome_step(301., .1, .5, 3, True, trial.LIMIT)
        self.assertTrue(result.terminal)
        self.assertEqual(result.loss, .5)

    def test_continuous_waves(self):
        from tests.test_adr191_trap import frame
        schedule = "342132"
        rows = trial.t.d.TimedRows(frame(side=0), schedule, repeat=True)
        short = trial.t.d.TimedRows(frame(side=0), schedule)
        for i in range(31):
            raw = frame(i+2, 5+10*i, i+1, skip=i+1, side=int(schedule[i%6]))
            rows.observe(raw)
            if i < 6:
                short.observe(raw)
            elif i == 6:
                with self.assertRaises(ValueError):
                    short.observe(raw)
        self.assertEqual(rows.slot, 31)
        self.assertEqual(rows.waves[-1]["side"], 3)

    def test_matches_accepted_sixty_seconds(self):
        torch.set_num_threads(1)
        path = trial.SOURCE/"A/eval/00"
        meta = trial.read(path/"accepted.json")
        folder = path/str(meta["attempt"])
        item = meta["item"]
        client = trial.t.d.Wire(trial.t.playback(folder/"wire.jsonl", item["sites"], False))
        with trial.evaluation_clock(), patch.object(trial, "LIMIT", 60.):
            data, choices = trial.long_play(trial.load_policy(), client, **item)
        self.assertEqual(len(data["row"].pop("minutes")), 1)
        self.assertEqual(data, trial.read(folder/"live.json"))
        self.assertTrue(trial.t.old.same(choices, torch.load(folder/"choices.pt", weights_only=True)))
