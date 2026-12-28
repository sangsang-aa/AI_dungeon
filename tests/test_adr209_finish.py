import copy
import json
from pathlib import Path
import unittest

from scripts.adr209_finish import FrameAudit, snapshot_time, t

WIRE = Path("artifacts/adr209_body/run01/after/00/1/wire.jsonl")


class ClockTest(unittest.TestCase):
    def test_single(self):
        self.assertEqual(snapshot_time(10027.5068),10027.51)

    @unittest.skipUnless(WIRE.is_file(),"local failure prefix")
    def test_raw(self):
        with WIRE.open(encoding="utf8") as f:
            frames = [e["raw"] for l in f if (e:=json.loads(l))["kind"]=="recv"]
        frames = [x for x in frames if x["reset_ack_seq"]==frames[-1]["reset_ack_seq"]]
        audit = FrameAudit(frames[0])
        for r in frames[1:-1]:
            audit.step(r)
        raw = frames[-1]
        for key,delta in (("time",-.012),("frame",1)):
            bad = copy.deepcopy(raw)
            bad["damage_probe"]["events"][0][key] += delta
            with self.assertRaises(ValueError):
                copy.deepcopy(audit).step(bad)
        with self.assertRaises(ValueError):
            t.d.DamageAudit.step(copy.deepcopy(audit),raw)
        self.assertEqual(audit.step(raw)[0].amount,.5)
        self.assertEqual(raw["damage_probe"]["events"][0]["time"],10027.5068)
