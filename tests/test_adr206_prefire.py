import copy
from pathlib import Path
import tempfile
import unittest

import torch

from scripts import adr206_prefire as audit
from tests.test_adr193_attack import frame, shot
from tests.test_adr198_near import scene


def data(n=6):
    frames = [scene(j*.1) for j in range(n)]
    for j,r in enumerate(frames):
        r["player"]["invuln"] = False
        r.update(last_action_seq=j+1, damage_probe=dict(events=[], shots=[]))
    return frames, [[r["seq"],0,0,[0,0]] for r in frames[1:]]


class PrefireTests(unittest.TestCase):
    def test_stops_grouped_by_source_and_eligibility(self):
        frames,trace = data()
        frames[2]["player"]["invuln"] = True
        frames[4]["room"]["enemies"][0]["actor_id"] = 8
        self.assertEqual(audit.starts(frames,trace), [(7,[0,1]), (7,[3]), (8,[4])])
        trace[0][1] = 3
        trace[1][3] = None
        self.assertEqual(audit.starts(frames,trace), [(7,[3]), (8,[4])])

    def test_receipt_is_not_active_command(self):
        frames,trace = data()
        trace[1][1] = 3
        event = dict(kind="damaged",before=3,after=2.5,time=.19,action=2)
        frames[2]["damage_probe"]["events"] = [event]
        self.assertEqual(audit.outcome(frames,trace,0)["result"],"hit")
        event["action"] = 3
        self.assertEqual(audit.outcome(frames,trace,0)["result"],"changed_hit")
        event["before"] = 2.5
        self.assertEqual(audit.outcome(frames,trace,0)["result"],"changed")

    def test_uses_event_clock_and_truncation(self):
        frames,trace = data()
        self.assertEqual(audit.outcome(frames,trace,0)["result"],"clean")
        self.assertEqual(audit.outcome(frames,trace,2)["result"],"tail")
        frames[4]["time"] = .41
        frames[4]["damage_probe"]["events"] = [dict(kind="damaged",before=3,after=2.5,time=.398,action=5)]
        self.assertEqual(audit.outcome(frames,trace,0)["result"],"hit")
        frames[4]["damage_probe"]["events"][0]["time"] = .405
        self.assertEqual(audit.outcome(frames,trace,0)["result"],"clean")

    def test_slot_isolation_after_reorder(self):
        raw = frame(4)
        for i,enemy in enumerate(raw["room"]["enemies"]):
            enemy["gun"].update(prefire=True,x=10.-i)
        raw["room"]["enemies"].reverse()
        from etg_gym.attack_obs import gun_features
        x = torch.cat((torch.zeros(17,46),gun_features(raw).flatten(1)),1)[None]
        old = x.clone()
        masked = audit.mask_prefire(x,raw,-1)
        self.assertTrue(torch.equal(x,old))
        self.assertEqual(int((x!=masked).sum()),17)
        self.assertTrue((masked[:,:,46+2*15+2]==0.).all())
        with self.assertRaises(ValueError):
            audit.mask_prefire(x,raw,-4)

    def test_shot_reuse_and_removal(self):
        before,raw = data()[0][:2]
        before["damage_probe"]["shots"] = [[1,11],[2,12]]
        raw["damage_probe"]["shots"] = [[1,14],[2,12],[3,15],[4,16]]
        raw["projectiles"] = dict(items=[shot(1,7),shot(2,7),shot(3,8),dict(course_id=4)],count=4,enemy=3)
        original = copy.deepcopy(raw)
        result = audit.remove_new(before,raw,7)
        self.assertEqual(raw,original)
        self.assertNotIn("damage_probe",result)
        self.assertEqual(result["projectiles"],dict(items=raw["projectiles"]["items"][1:],count=3,enemy=2))

    def test_no_future_input_to_forecast(self):
        from tests.test_adr198_near import calibration
        frames = [frame(i) for i in range(3)]
        for f in frames:
            f["room"]["enemies"][0]["gun"].update(x=11., y=11., prefire=True)
        raw = frames[1]
        first = audit.forecast(raw,audit.near.warning_sources(frames,1),-1,calibration())
        frames[2].clear()
        second = audit.forecast(raw,audit.near.warning_sources(frames,1),-1,calibration())
        self.assertEqual(first,second)
        self.assertAlmostEqual(first["age"],.07)

    def test_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileExistsError):
                audit.run(Path(tmp))
