import unittest

import numpy as np
import torch

from scripts.adr094_stop import (contacts, features, grouped_choice, margins, mask_columns,
                                previous_move, restart_metrics)


class StopScores(unittest.TestCase):
    def setUp(self):
        self.raw = dict(room=dict(fixed=True, base_x=0, base_y=0, dims_x=20, dims_y=20,
                                  enemies=[dict(x=10, y=10.5)]),
                        player=dict(x=10, y=10, hp=3, invuln=False), projectiles=dict(items=[]))

    def test_history_replacement_matches_real_encoder(self):
        original = features(self.raw, 0, .7)
        x = torch.from_numpy(original.copy()).unsqueeze(0)
        for move in range(9):
            self.assertTrue(np.array_equal(previous_move(x, move)[0].numpy(),
                                          features(self.raw, move, .7)))
        self.assertEqual(int(mask_columns(x, [5, 6, 15]).count_nonzero().item()),
                         int(x.count_nonzero().item()) - 10)
        self.assertTrue(np.array_equal(x[0].numpy(), original))

    def test_enemy_only_contact(self):
        stats = contacts(self.raw)
        self.assertLess(stats["enemy_gap"], 0)
        self.assertGreater(stats["bullet_gap"], 0)
        self.assertEqual(stats["clear_directions"], 0)

    def test_grouped_choice(self):
        probs = torch.tensor([[.4, .31, .29], [.6, .1, .3], [.25, .26, .49]])
        self.assertEqual(grouped_choice(probs.log()).tolist(), [1, 0, 2])
        self.assertEqual(probs.argmax(1).tolist(), [0, 0, 2])

    def test_restart_denominators(self):
        result = restart_metrics(torch.tensor([3, 0, 2, 4, 0, 1]),
                                 torch.tensor([0, 0, 0, 0, 0, 1]),
                                 torch.tensor([3, 1, 3, 0, 0, 1]))
        self.assertEqual(result, dict(starts=3, holds=2, correct_starts=2, false_starts=1,
                                      direction_hits=1, total_hits=3))

    def test_signed_margins(self):
        parts = [torch.tensor([[n, 1.]]) for n in [4, -1, 1.5, 2.5]]
        self.assertEqual(margins(parts, 0, 1), dict(net=3, fixed=-2, head_delta=.5, total=1.5))
