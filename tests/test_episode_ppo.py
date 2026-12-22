import tempfile
from pathlib import Path
import unittest

import torch

from scripts.adr100_episodes import build_buffer, candidate, decision, traced_arena
from scripts.adr101_ppo import StopMonitor, check_stats, update


class EpisodePPO(unittest.TestCase):
    def test_stop_hits_across_runs(self):
        watch = StopMonitor(True)
        for _ in range(6):
            watch(0, dict(damage_taken=0))
        watch(0, dict(damage_taken=.5))
        watch(1, dict(damage_taken=0))
        for _ in range(6):
            watch(0, dict(damage_taken=0))
        with self.assertRaises(RuntimeError):
            watch(0, dict(damage_taken=.5))
        watch = StopMonitor(False)
        watch(0, dict(damage_taken=.5))
        with self.assertRaises(RuntimeError):
            watch(0, dict(damage_taken=.5))

    def test_training_death_is_a_sample(self):
        data = dict(behavior_flags=["survival"], long_hits=0)
        check_stats(data, False)
        with self.assertRaises(RuntimeError):
            check_stats(data, True)
        with self.assertRaises(RuntimeError):
            check_stats(dict(behavior_flags=["stuck"]), False)

    def test_update_reload_and_singleton_remainder(self):
        model = candidate(traced_arena())
        x = torch.rand(130, 9, 17).numpy()
        rows = [dict(obs=x[0], terminated=False, truncated=False)]
        for i in range(129):
            a, v, lp = decision(model, x[i], False)
            rows.append(dict(action=a, obs=x[i+1], value=v, logp=lp, reward=.007 if i<128 else -3.5,
                             terminated=i == 128, truncated=False))
        buf, _ = build_buffer(model, rows)
        with tempfile.TemporaryDirectory() as tmp:
            result = update(model, buf, Path(tmp) / "test.zip")
        self.assertEqual(result["total_steps"], 129)
        self.assertEqual(result["batch_size"], 127)
        self.assertGreater(result["max_prob_delta"], 0)
        self.assertGreater(result["max_value_delta"], 0)
        model.env.close()
