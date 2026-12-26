"""Regression checks for the offline direction and credit diagnostic."""
import unittest

import torch

from etg_gym.roll_credit_audit import CP, REAL, audit_windows, metrics, payments


def row(t, rid, *, rolling=False, start=False, loss=0., paid=False):
    roll = dict(id=rid, vulnerable=True, matched=rid == 1, contact=False)
    raw = dict(time=t, events=dict(roll=roll), player=dict(rolling=rolling, invuln=True))
    info = dict(roll_started=start, damage_taken=loss, effective_dodge=paid)
    info.update({REAL: .5 if paid else 0., CP: .1 if start else 0.})
    return dict(raw=raw, info=info, action=[1, int(start)], terminated=False)


class DirectionCreditTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row(0., 0), row(.1, 1, start=True, rolling=True),
                     row(.8, 1), row(.9, 1)]

    def test_aggregate_all_candidates_and_keep_stop_probability(self):
        p = torch.tensor([[.4, .1, .3, .2] + [0.] * 5])
        q = torch.tensor([[0., .8, .2, 1.] + [0.] * 5])
        result = metrics(p, q, (p > 0) & (p != .4) & (p != .2))
        self.assertAlmostEqual(result['direction'], .4)
        self.assertAlmostEqual(result['joint'], .14)
        self.assertAlmostEqual(result['button'], .35)
        self.assertAlmostEqual(result['uniform'], .15)

    def test_same_id_on_deadline(self):
        rows = self.rows + [row(1., 1, paid=True)]
        self.assertTrue(audit_windows(rows)[0]['recorded'])
        self.assertEqual(payments(rows)[1]['delay'], 3)

    def test_new_roll_on_deadline_separates_unpaid_from_damage(self):
        for loss in (0., .5):
            rows = self.rows + [row(1., 2, start=True, rolling=True, loss=loss)]
            result, = audit_windows(rows)
            self.assertEqual(result['next_start'], 4)
            self.assertFalse(result['recorded'])
            self.assertEqual(result['clean'], loss == 0.)
            self.assertEqual(set(payments(rows)), {1, 4})

    def test_no_credit_for_incomplete_window_or_terminal(self):
        for tail in ([], [dict(row(1., 1), terminated=True)]):
            self.assertFalse(audit_windows(self.rows + tail)[0]['clean'])

    def test_premature_relaunch_then_damage(self):
        rows = self.rows + [row(.95, 2, rolling=True, start=True),
                            row(1.01, 2, rolling=True, loss=.5)]
        event, = audit_windows(rows)
        self.assertFalse(event['clean'])
        self.assertEqual(event['damage'], .5)
