import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import torch

from scripts import adr134_long as r
from scripts.adr100_episodes import build_buffer


class LongRun(unittest.TestCase):
    def test_phases_and_seeds(self):
        entries = list(r.plan())
        self.assertEqual(len(set(e[1] for e in entries)), 628)
        self.assertEqual(sum(e[3] for e in entries), 512)
        for i in range(8):
            block = entries[66*i:66*(i+1)]
            self.assertTrue(all(e[3] for e in block[:64]))
            self.assertEqual([e[2:] for e in block[64:]], [(True, False), (False, False)])
        self.assertEqual([e[2:] for e in entries[-100:]], [(True, False), (False, False)]*50)

    def test_no_early_stop_for_single_bad_episode(self):
        good = dict(reason="timeout", changes=10, dominant=.4, long_hits=0, peak_stop_hits=0,
                    wall=dict(moves=50, blocked=0))
        bad = dict(good, long_hits=2)
        self.assertIsNone(r.stop_reason([bad]+[good]*31))
        self.assertIsNone(r.stop_reason([bad]*16+[good]*16))
        self.assertIsNotNone(r.stop_reason([bad, good]*16))
        self.assertIsNotNone(r.stop_reason([dict(good, changes=0)]*3))

    def test_resume_reproduces_optimizer_and_next_minibatches(self):
        torch.set_num_threads(1)
        bc = r.p.FrozenBC()
        def fresh():
            model = r.p.new_ppo(bc.bc, r.t.TemporalArena(r.p.traced_arena()))
            r.m.configure(model)
            return model
        def step(model, path):
            torch.manual_seed(17)
            frames = r.t.expand(torch.rand(151, 9, 17), [151])
            rows = [dict(obs=frames[0].numpy(), terminated=False, truncated=False)]
            with r.c.sampling(model.policy, "mix"):
                for i in range(150):
                    a, v, lp = r.p.decision(model, frames[i].numpy(), False)
                    rows.append(dict(obs=frames[i+1].numpy(), action=a, value=v, logp=lp,
                                     reward=.01 if i < 149 else -.5, terminated=i == 149, truncated=False))
            buf, _ = build_buffer(model, rows)
            with patch.object(r.p, "drift", return_value=dict(bc_kl=0.)):
                return r.m.optimize(model, buf, path, None, [])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = fresh()
            step(model, root/"first.zip")
            r.write(root/"rng.json", r.shuffle())
            expected = step(model, root/"second.zip")
            restored = fresh()
            r.restore(restored, root/"first.zip", r.p.load(root/"rng.json"))
            self.assertEqual(expected, step(restored, root/"resumed.zip"))
            r.t.verify_checkpoint(restored, root/"second.zip")
            model.env.close()
            restored.env.close()
