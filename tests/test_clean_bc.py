import tempfile
import unittest
from pathlib import Path

import numpy as np
import torch

from scripts.adr110_bc import action_groups
from scripts.adr110_clean import OPENINGS, excluded_pairs, read_clean


class CleanBC(unittest.TestCase):
    def test_hold_move_stop_is_distinct_from_a_missed_restart(self):
        groups = action_groups(torch.tensor([0, 2, 0, 0, 3]), torch.tensor([1, 0, 0, 1, 1]),
                               torch.tensor([1, 0, 2, 0, 3]))
        self.assertEqual([g["n"] for g in groups.values()], [1]*5)
        self.assertEqual(groups["hold_move"]["predicted_stop"], 1)
        self.assertEqual(groups["hold_stop"]["predicted_stop"], 0)
        self.assertEqual(groups["stop_to_move"]["correct"], 0)
        self.assertEqual(groups["move_to_stop"]["correct"], 1)
        self.assertEqual(groups["move_to_other"]["correct"], 1)

    def test_keep_first_restart_and_later_idle(self):
        for (session, episode), count in OPENINGS.items():
            actions = [0]*count + [7, 0, 0, 0, 3]
            before = actions.copy()
            pairs = list(zip(actions, actions[1:]))
            skip = excluded_pairs(session, episode, actions)
            self.assertEqual(pairs[:skip], [(0, 0)]*(count-1))
            self.assertEqual(pairs[skip:], [(0, 7), (7, 0), (0, 0), (0, 0), (0, 3)])
            self.assertEqual(actions, before)
            self.assertEqual(excluded_pairs(session, 2, actions), 0)
            self.assertEqual(excluded_pairs("heldout", 1, actions), 0)

    def test_refuse_shifted_boundary(self):
        for (session, episode), count in OPENINGS.items():
            for actions in ([0]*count, [0]*(count-1)+[1, 1], [0]*(count+1)+[1]):
                with self.assertRaises(ValueError):
                    excluded_pairs(session, episode, actions)

    def test_reject_changed_source_or_observation(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "train.npz"
            data = dict(obs=np.zeros((1, 9, 16), np.float32), prev=np.array([0]),
                        target=np.array([5]), source=np.array([[1, 1, 947]]))
            np.savez(path, **data)
            self.assertEqual(read_clean(path, data)[2].item(), 5)
            for k in data:
                with self.assertRaises(AssertionError):
                    read_clean(path, {**data, k: data[k]+1})
