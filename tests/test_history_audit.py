import unittest

import torch

from scripts.adr097_history import behavior, influence, margin


def frame(a, death=False, damage=0., d=0.):
    return dict(action=a, raw=dict(player=dict(x=1.4, y=5., hp=.5),
                                   room=dict(base_x=0, base_y=0)),
                info=dict(displacement=d, damage_taken=damage,
                          episode_reason="death" if death else "running"))


class HistoryAudit(unittest.TestCase):
    def test_blocked_use_previous_outcome(self):
        report, blocked = behavior([frame(None), frame(7), frame(3, d=.3), frame(7, death=True)])
        self.assertEqual(blocked.tolist(), [False, True, False])
        self.assertAlmostEqual(report["pinned"], 1/3)
        self.assertEqual(report["hits"], 1)

    def test_stop_count_excludes_reset_and_includes_lethal(self):
        rows = [frame(None)] + [frame(0)]*5 + [frame(0, damage=.5), frame(0, death=True)]
        report, blocked = behavior(rows)
        self.assertEqual(report["peak_stop"], 7)
        self.assertEqual(report["long_steps"], 1)
        self.assertEqual(report["stop_hits"], 2)
        self.assertEqual(report["long_hits"], 1)
        self.assertFalse(blocked.any())

    def test_score_can_change_without_changing_action(self):
        logits = torch.tensor([[2., -1., 1.], [0., 3., 1.]])
        other = torch.tensor([[3., -1., 1.], [4., 3., 0.]])
        x = torch.zeros(2, 9, 16)
        self.assertEqual(margin(logits).tolist(), [1., -3.])
        changes = influence(logits, other, x, x)
        self.assertEqual(changes["choices_changed"], 1)
        self.assertEqual(changes["same_choice_margin_changed"], 1)
        self.assertEqual(changes["risk_changes"], 0)
