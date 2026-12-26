import unittest
from copy import deepcopy

from scripts import adr158_potential as audit

CFG = dict(bonus=True, cross_potential_bonus=.5, cross_potential_max_paid=10)


def roll(rid=1, step=1, **kwargs):
    record = dict(name="test", step=step, roll_id=rid, direction=2, land=step+1,
                  end=step+2, again=None, contact=None, hit=None, crossed=True,
                  matched=True, clean=True, effective=True, effective_paid=.5,
                  eligible=True, score=dict(post=.5, idle=0.), post=dict(factor=1.))
    record.update(kwargs)
    return record


class PotentialTests(unittest.TestCase):
    def test_budget_spent_at_confirmation(self):
        records = [roll(effective=False, matched=False), roll(2, 4), roll(3, 7)]
        cfg = dict(CFG, cross_potential_max_paid=1)
        self.assertEqual(audit.allocate(records, cfg, confirmed=False), {1: .5, 2: 0., 3: 0.})
        self.assertEqual(audit.allocate(records, cfg, confirmed=True), {1: 0., 2: .5, 3: 0.})

    def test_threshold_eligibility_and_switch(self):
        records = [roll(post=dict(factor=2e-6)), roll(2, 4, eligible=False), roll(3, 7)]
        for flag in (False, True):
            self.assertEqual(audit.allocate(records, CFG, confirmed=flag), {1: 0., 2: 0., 3: .5})
            off = audit.allocate(records, dict(CFG, bonus=False), confirmed=flag)
            self.assertFalse(any(off.values()))

    def test_duplicate_id_rejected(self):
        with self.assertRaises(AssertionError):
            audit.ledger([roll(), roll(step=4)], CFG, False)

    def test_veto_or_incomplete(self):
        for change in (dict(hit=3), dict(contact=2), dict(end=None), dict(land=None, end=None)):
            event = roll(clean=False, effective=False, effective_paid=0., **change)
            entry, = audit.ledger([event], CFG, False)
            self.assertEqual(entry["A"]["amount"], .5)
            self.assertEqual(entry["C"]["amount"], 0.)
            self.assertIsNone(entry["C"]["at"])

    def test_inconsistent_evidence_rejected(self):
        for change in (dict(hit=2), dict(contact=2), dict(end=None), dict(matched=False)):
            with self.assertRaises(AssertionError):
                audit.ledger([roll(**change)], CFG, False)

    def test_same_step_next_roll_and_unchanged_fee(self):
        records = [roll(again=3), roll(2, 3, eligible=False, effective=False, matched=False,
                   crossed=False, effective_paid=0., score=dict(post=0., idle=.005))]
        rows = [dict(reward=x, value=.1, info=dict(cross_potential_bonus=.5 if i == 1 else 0.))
                for i, x in enumerate([0., .5, 0., .495, 0., 0.])]
        before = deepcopy(rows)
        for backfill in (False, True):
            events = audit.ledger(records, CFG, backfill)
            buffer = [r["reward"] for r in rows]
            if backfill:
                buffer[1], buffer[3] = 1., -.005
            totals = audit.compare(rows, buffer, events)
            self.assertAlmostEqual(totals["C"]["buffer"], .995)
            self.assertAlmostEqual(totals["B"]["receipt"], .495)
            first, second = events
            self.assertEqual(first["C"]["receipt"], 3)
            self.assertEqual(first["C"]["at"], 1 if backfill else 3)
            self.assertAlmostEqual(first["C"]["own"], .5 if backfill else .5*.95**2)
            self.assertEqual(second["C"]["amount"], 0.)
            self.assertEqual(second["C"]["other"], 0. if backfill else .5)
            self.assertEqual(second["C"]["other"], first["C"]["next"])
            self.assertEqual(rows, before)

    def test_gae_uses_next_value_and_zero_terminal(self):
        rows = [dict(value=None), dict(value=.4), dict(value=.2)]
        result = audit.gae(rows, [0., -.1, .5])
        self.assertAlmostEqual(result[2], .3)
        self.assertAlmostEqual(result[1], -.1+.05*.2+.95*.5-.4)

    def test_recorded_counterexamples(self):
        if not audit.REF.exists():
            self.skipTest("ADR-157 local evidence unavailable")
        recordings = audit.rp.load_json(audit.REF)["rolls"]["149"]
        for name, step, expected in (("due/train01", 188, 0.), ("due/train05", 1688, 0.),
                                     ("launch/train05", 176, .5)):
            records = [w for w in recordings if w["name"] == name]
            events = audit.ledger(records, CFG, name.startswith("launch/"))
            event, = [e for e in events if e["step"] == step]
            self.assertGreater(event["A"]["amount"], 0.)
            self.assertEqual(event["C"]["amount"], expected)
            if expected:
                self.assertEqual(event["C"]["at"], 176)
                self.assertEqual(event["C"]["receipt"], 190)
                self.assertEqual(event["c_due_next"], .475)
                self.assertEqual(event["C"]["next"], 0.)
