import unittest

from scripts import adr162_idle as audit
from scripts.adr157_timing import window
from tests.test_adr155_tail import sequence

CFG = dict(bonus=True, idle_roll_penalty=.005, idle_roll_max_count=200)


def event(**kwargs):
    data = dict(idle_candidate=True, crossed=True, clean=True, idle=.005, step=1, end=6, again=None)
    data.update(kwargs)
    return data


class IdleTests(unittest.TestCase):
    def test_complete_and_vetoes(self):
        for reason in ("ok", "contact", "hit", "terminal", "truncated", "airborne"):
            with self.subTest(reason=reason):
                rows = sequence()
                if reason == "contact":
                    rows[6]["raw"]["events"]["roll"]["contact"] = True
                elif reason == "hit":
                    rows[6]["info"]["damage_taken"] = .5
                elif reason == "terminal":
                    rows[6]["terminated"] = True
                elif reason in ("truncated", "airborne"):
                    rows = rows[:6 if reason == "truncated" else 3]
                events = [event(**window(rows, 1, len(rows)))]
                self.assertEqual(audit.fees(events, CFG, "B"), [0.])
                self.assertEqual(audit.fees(events, CFG, "C"), [0. if reason == "ok" else .005])

    def test_no_cross_no_candidate_and_frozen(self):
        events = [event(crossed=False), event(idle_candidate=False), event(clean=False)]
        for arm in audit.ARMS:
            self.assertEqual(audit.fees(events, dict(CFG, bonus=False), arm), [0.]*3)
            self.assertEqual(audit.fees(events, CFG, arm)[:2], [.005, 0.])

    def test_debit_and_waiver_budgets(self):
        events = [event(), event(), event(crossed=False)]
        cfg = dict(CFG, idle_roll_max_count=2)
        self.assertEqual(audit.fees(events, cfg, "A"), [.005, .005, 0.])
        self.assertEqual(audit.fees(events, cfg, "C"), [0.]*3)
        self.assertEqual(audit.fees(events, cfg, "C_one"), [0., .005, 0.])
        self.assertEqual(audit.fees(events, cfg, "C_reuse"), [0., 0., .005])
        self.assertEqual(audit.fees([event(clean=False), event()], cfg, "C_one"), [.005, 0.])
        self.assertEqual(audit.fees(events, dict(cfg, idle_roll_max_count=0), "A"), [0.]*3)

    def test_overlapping_refund_and_other_credit(self):
        for again in (5, 6):
            rows = [dict(value=.1*i) for i in range(8)]
            buffer = [0., -.005, 0., 0., 0., 0., .5, 0.]
            buffer[again] -= .005
            first = event(again=again)
            second = event(step=again, crossed=False, end=None, clean=False)
            totals = audit.compare(rows, buffer, [first, second], CFG)
            self.assertAlmostEqual(totals["A"]["buffer"], .49)
            self.assertAlmostEqual(totals["C_due"]["buffer"], .495)
            self.assertEqual(first["C"]["next"], 0.)
            self.assertAlmostEqual(first["C_due"]["own"], .005*.95**5)
            self.assertAlmostEqual(first["C_due"]["next"], .005*.95**(6-again))
            self.assertAlmostEqual(second["C_due"]["delta_adv"], first["C_due"]["next"])
            self.assertAlmostEqual(second["C"]["delta_adv"], 0.)
            self.assertEqual(second["C_due"]["fee"], .005)
            self.assertAlmostEqual(sum(buffer), .49)

    def test_reused_slot_can_reduce_later_advantage(self):
        cfg = dict(CFG, idle_roll_max_count=1)
        first, second = event(), event(step=7, end=None, clean=False, crossed=False, idle=0.)
        totals = audit.compare([dict(value=0.)]*8, [0., -.005]+[0.]*6, [first, second], cfg)
        self.assertAlmostEqual(totals["C_reuse"]["buffer"], totals["A"]["buffer"])
        self.assertAlmostEqual(second["C_reuse"]["delta_adv"], -.005)
        self.assertAlmostEqual(first["C_reuse"]["delta_adv"], .005*(1-.95**6))

    def test_wrong_baseline_fails(self):
        with self.assertRaises(AssertionError):
            audit.compare([dict(value=0.)]*7, [0.]*7, [event(idle=0.)], CFG)

    def test_probe_counts_roll_once_and_keeps_ambiguity(self):
        shots = [dict(id=1, category="missing", eta=None), dict(id=2, category="miss", eta=None),
                 dict(id=3, category="later", eta=.41), dict(id=4, category="later", eta=.4002)]
        w = event(name="test", roll_id=1, hit=None, contact=None, score=dict(idle=0.), effective_paid=0.,
                  probe=dict(shots=shots, crossed_ids=[1, 2, 3, 4]))
        result = audit.diagnose([w])
        self.assertEqual(result["clean_later"], 1)
        self.assertEqual(result["clean_shots"], dict(later=2, missing=1, miss=1))
        self.assertEqual(result["cases"][0]["earliest"], .4002)
        shots[3]["eta"] = .4
        with self.assertRaises(AssertionError):
            audit.diagnose([w])
        shots[3]["eta"] = .4002
        shots[3]["id"] = 3
        with self.assertRaises(AssertionError):
            audit.diagnose([w])
