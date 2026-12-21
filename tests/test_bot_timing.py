"""Check temporal boundaries independently of archived game files."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from etg_gym import bc_data


class DemonstrationTiming(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / "session").mkdir()

    def write(self, rows, number=1):
        path = self.root / "session" / f"episode_{number:04d}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    @staticmethod
    def row(step, move, episode=1, reason="running"):
        return dict(episode=episode, type="step", seq=step, t=step, action=[move, 0],
                    player={"hp": 3.0, "x": step}, info={"episode_reason": reason,
                                                        "human_move": move})

    def test_no_future_observation_or_boundary_leak(self):
        rows = [self.row(1, 8), self.row(2, 3, reason="timeout"), self.row(3, 2),
                self.row(4, 6, episode=2), self.row(5, 7, episode=2)]
        self.write(rows)
        self.write([self.row(6, 1)], 2)
        eps = bc_data.load_bot_dataset(self.root, obs_version="v4")
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["actions"].tolist(), [3, 7])
        for i, row in enumerate([rows[0], rows[3]]):
            expected = bc_data.reconstruct_obs(row, obs_version="v4")
            for key, values in expected.items():
                np.testing.assert_array_equal(eps[0]["obs"][key][i], values)

    def test_reset_and_bad_action(self):
        self.write([self.row(1, 4), {"type": "reset", "episode": 1}, self.row(2, 5)])
        self.assertFalse(bc_data.load_bot_dataset(self.root))
        self.write([self.row(1, 4), dict(self.row(2, 5), action=[5, 1])])
        with self.assertRaises(ValueError):
            bc_data.load_bot_dataset(self.root)

    def test_unshifted_sources(self):
        self.write([self.row(1, 4), self.row(2, 7)])
        self.assertEqual(bc_data.load_dataset(self.root)[0]["actions"].tolist(), [4, 7])
        with patch("etg_gym.rule_bot.RuleBot.select", side_effect=[1, 3]):
            ep = bc_data.load_bot_relabel_dataset(self.root)[0]
            self.assertEqual(ep["actions"].tolist(), [1, 3])


if __name__ == "__main__":
    unittest.main()
