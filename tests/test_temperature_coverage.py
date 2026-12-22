import unittest

import numpy as np
import torch

from scripts.adr103_temperature import (PPO, SOURCE, counts, distribution_check, schedule,
                                        temperature, useful, warm_sampling)
from scripts.adr100_episodes import decision


class FrozenTemperature(unittest.TestCase):
    def test_warmup_preserves_rng_parameters_and_sample_stream(self):
        model = PPO.load(SOURCE, device="cpu")
        p = model.policy
        p.requires_grad_(False)
        p.set_training_mode(False)
        weights = {key: v.clone() for key, v in p.state_dict().items()}
        x = torch.linspace(-1., 1., 12*9*17).reshape(12, 9, 17)

        def sample(t):
            with temperature(p, t):
                probs = p.get_distribution(x).distribution.probs.clone()
                outputs = [decision(model, obs.numpy(), False) for obs in x]
            return probs, outputs, torch.get_rng_state()

        with torch.random.fork_rng(devices=[]):
            for name, seed, t in schedule():
                with self.subTest(name=name):
                    torch.manual_seed(seed)
                    before = torch.get_rng_state()
                    probs, outputs, after = sample(t)
                    torch.set_rng_state(before)
                    warm_sampling(model)
                    self.assertTrue(torch.equal(before, torch.get_rng_state()))
                    new_probs, new_outputs, new_after = sample(t)
                    self.assertTrue(torch.equal(probs, new_probs))
                    self.assertEqual(outputs, new_outputs)
                    self.assertTrue(torch.equal(after, new_after))
        for key, v in p.state_dict().items():
            self.assertTrue(torch.equal(v, weights[key]))

    def test_order_and_gate(self):
        plan = list(schedule())
        self.assertEqual(len({n for n, _, _ in plan}), 8)
        for i in range(4):
            pair = plan[2*i:2*i+2]
            self.assertEqual({s for _, s, _ in pair}, {20261222+i})
            self.assertEqual({t for _, _, t in pair}, {1., .55})
        groups = {"1.0": dict(episodes=4, near_per_1000=1.),
                  "0.55": dict(episodes=4, covered_games=2, near_per_1000=3., moved=1, held=2)}
        self.assertTrue(useful(groups))
        for k, value in (("episodes", 3), ("covered_games", 1), ("held", 0),
                         ("moved", 0), ("near_per_1000", 1.)):
            self.assertFalse(useful({**groups, "0.55": dict(groups["0.55"], **{k: value})}))

    def test_consecutive_alerts_and_exit_count_once(self):
        d = dict(action=np.array([0, 1, 0, 0]), age=np.array([6, 7, 0, 6]),
                 risk=np.ones(4, bool), near=np.ones(4, bool), loss=np.array([.5, 0., 0., 0.]))
        self.assertEqual(counts(d)["near"], dict(steps=3, runs=2, held=2, moved=1, hit_held=1))

    def test_actual_log_probs_and_restoration(self):
        model = PPO.load(SOURCE, device="cpu")
        p = model.policy
        x = torch.rand(12, 9, 17)
        orig = p.get_distribution(x).distribution.probs.detach().clone()
        for t in (1., .55):
            rows = [{}]
            with temperature(p, t):
                for obs in x:
                    a, value, logp = decision(model, obs.numpy(), False)
                    rows.append(dict(action=a, value=value, logp=logp))
            distribution_check(p, x, rows, t)
        with self.assertRaises(RuntimeError):
            with temperature(p, .55):
                raise RuntimeError
        torch.testing.assert_close(p.get_distribution(x).distribution.probs, orig)
        with self.assertRaises(ValueError):
            with temperature(p, 0):
                pass
