import unittest
from collections import Counter
from copy import deepcopy

from scripts import adr157_timing as audit
from tests.test_adr155_tail import frame, sequence


class TimingTests(unittest.TestCase):
    def test_boundary_and_missing(self):
        self.assertEqual(audit.label(.4, True), "incoming")
        self.assertEqual(audit.label(.400001, True), "later")
        self.assertEqual(audit.label(None, True), "miss")
        self.assertEqual(audit.label(None, False), "missing")

    def test_reforecast_after_motion_and_no_mutation(self):
        before = frame([dict(x=10., y=11., vx=0., vy=-8., radius=.1)])
        after = deepcopy(before)
        after["time"] = .07
        after["player"]["y"] = 10.68
        after["projectiles"]["items"][0]["y"] = 10.44
        snapshot = deepcopy((before, after))
        result = audit.compare(before, after, 1)
        self.assertEqual((before, after), snapshot)
        self.assertAlmostEqual(result["moved"], .68)
        self.assertAlmostEqual(result["shift"], .68)
        self.assertEqual(result["pre"]["factor"], 1.)
        self.assertEqual(result["post"]["factor"], 0.)
        self.assertEqual(result["post"]["threats"], [])

    def test_enemy_can_zero_safety_despite_prediction(self):
        raw = frame([dict(x=10., y=11., vx=0., vy=-8., radius=.1)])
        raw["room"]["enemies"][0].update(x=10., y=11.)
        p = audit.potential(raw, 1)
        self.assertEqual((p["cross"], p["safe"], p["peak"]["kind"]), (1., 0., "enemy"))

    def test_ids_and_first_seen_receipt(self):
        def bullet(sid):
            return dict(id=sid, pos=[10.,11.], nominal=[0.,-8.],
                        box=[[10.,11.],[.2,.2]])
        rows = []
        for i in range(3):
            r = frame([dict(x=10., y=11., vx=0., vy=-8., radius=.1)])
            r["events"]["roll"]["matched"] = False
            r["shot_probe"] = dict(current=dict(time=i*.07, shots=[bullet(1 if i==0 else 2)]),
                                   crossed=[2] if i==2 else [])
            rows.append(dict(raw=r))
        launch = dict(time=.01, player=[[10.,10.],[.5,.625]], incoming=[1], shots=[bullet(1)])
        rows[1]["raw"]["shot_probe"]["launch"] = launch
        p = audit.probe_detail(rows, 1, 3, 1, True)
        self.assertEqual((p["predicted"], p["crossed_ids"]), ([1], [2]))
        self.assertEqual(p["shots"][0]["first_seen"], 1)
        self.assertEqual(p["shots"][0]["first_cross"], 2)
        self.assertEqual(p["shots"][0]["category"], "missing")
        rows[2]["raw"]["shot_probe"]["crossed"] = [1]
        rows[2]["raw"]["events"]["roll"]["matched"] = True
        self.assertEqual(audit.probe_detail(rows, 1, 3, 1, True)["shots"][0]["category"], "incoming")

    def test_deadline_across_rolls(self):
        rows = sequence()
        rows[5]["info"]["roll_started"] = True
        rows[5]["raw"]["player"]["rolling"] = True
        w = audit.window(rows, 1, 5)
        self.assertEqual((w["land"], w["end"], w["again"], w["clean"]), (3,6,5,True))
        rows[6]["info"]["damage_taken"] = .5
        self.assertFalse(audit.window(rows, 1, 5)["clean"])
        rows[6]["info"]["damage_taken"] = 0.
        rows[6]["raw"]["events"]["roll"]["contact"] = True
        self.assertFalse(audit.window(rows, 1, 5)["clean"])

    def test_truncated_or_terminal_never_clean(self):
        rows = sequence()
        self.assertFalse(audit.window(rows[:3], 1, 3)["clean"])
        self.assertFalse(audit.window(rows[:6], 1, 6)["clean"])
        rows[-1]["terminated"] = True
        self.assertFalse(audit.window(rows, 1, 7)["clean"])

    def test_disjoint_budgets_and_switches(self):
        cfg = dict(bonus=True, idle_roll_penalty=.005, idle_roll_max_count=1,
                   cross_potential_bonus=.5, cross_potential_max_paid=1)
        w = dict(incoming=1, vulnerable=True, pre=dict(factor=1.), post=dict(factor=0.))
        counts = Counter()
        self.assertFalse(any(audit.payment(w, dict(cfg, bonus=False), counts).values()))
        self.assertFalse(any(audit.payment(dict(w, vulnerable=False), cfg, counts).values()))
        self.assertEqual(audit.payment(w, cfg, counts)["pre"], .5)
        w["post"]["factor"] = .8
        self.assertEqual(audit.payment(w, cfg, counts), dict(pre=0., post=.4, idle=0.))
        w["incoming"] = 0
        self.assertEqual(audit.payment(w, cfg, counts), dict(pre=0., post=0., idle=.005))
        self.assertFalse(any(audit.payment(w, cfg, counts).values()))

    def test_recorded_shot_identity_can_change(self):
        file = audit.PROBE/"red/0/wire.jsonl"
        if not file.exists():
            self.skipTest("ADR-152 red recording unavailable")
        events = audit.rp.read_rows(file)
        from scripts.adr153_velocity import virtual_wire
        virtual_wire(events)
        frames = [e["raw"] for e in events if e["kind"]=="recv"]
        index = next(i for i,f in enumerate(frames) if f["shot_probe"]["launch"] and
                     set(f["shot_probe"]["launch"]["incoming"]) == set(range(98, 103)))
        self.assertEqual([audit.ids(frames[index-1])[j] for j in audit.threat_bullets(frames[index-1])],
                         list(range(98, 103)))
        self.assertEqual([audit.ids(frames[index])[j] for j in audit.threat_bullets(frames[index])],
                         list(range(103, 108)))
