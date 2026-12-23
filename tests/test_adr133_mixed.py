from io import BytesIO
import unittest
from unittest.mock import patch

import torch

from scripts import adr133_mixed_ppo as m
from scripts.adr100_episodes import build_buffer


class MixedPPO(unittest.TestCase):
    def test_checks(self):
        m.gradient_check()
        self.assertTrue(m.human_ok(dict(maintain=dict(stop=375), risk_starts=dict(feasible=19))))
        self.assertFalse(m.human_ok(dict(maintain=dict(stop=376), risk_starts=dict(feasible=20))))
        self.assertFalse(m.human_ok(dict(maintain=dict(stop=345), risk_starts=dict(feasible=18))))
        for k in ("base_kl", "kl"):
            u = dict(kl=0., base_kl=0., value_loss=.1, reference=dict(bc_kl=.05))
            u[k] = .0031
            with self.assertRaises(RuntimeError):
                m.check_update(u)

    def test_schedule(self):
        entries = list(m.plan())
        self.assertEqual(len(set(e[1] for e in entries)), 30)
        self.assertEqual([e[3] for e in entries], [True]*8+[False]*22)
        self.assertEqual([e[2] for e in entries[8:]], [True, False]*11)

    def test_fresh_mixed_update_and_plain_checkpoint(self):
        torch.set_num_threads(1)
        model = m.p.new_ppo(m.p.FrozenBC().bc, m.t.TemporalArena(m.p.traced_arena()))
        try:
            m.configure(model)
            frames = m.t.expand(torch.rand(65, 9, 17), [65])
            rows = [dict(obs=frames[0].numpy(), terminated=False, truncated=False)]
            with m.c.sampling(model.policy, "mix"):
                for i in range(64):
                    a, v, lp = m.p.decision(model, frames[i].numpy(), False)
                    rows.append(dict(obs=frames[i+1].numpy(), action=a, value=v, logp=lp,
                                     reward=.01 if i < 63 else -.5, terminated=i == 63, truncated=False))
            m.c.verify_distribution(model.policy, frames[:-1], "mix", rows)
            buf, _ = build_buffer(model, rows)
            dest, events = BytesIO(), [dict(step=12)]
            with patch.object(m.p, "drift", return_value=dict(bc_kl=0.)):
                u = m.optimize(model, buf, dest, None, events)
            self.assertEqual(u["optimizer_steps"], 3)
            self.assertNotEqual(events[0]["stop_before"], events[0]["stop_after"])
            dest.seek(0)
            restored = m.p.PPO.load(dest, device="cpu")
            self.assertEqual(restored.learning_rate, m.LR)
            self.assertFalse(model.policy.action_net._forward_hooks)
            torch.testing.assert_close(m.base(restored.policy, frames).probs, m.base(model.policy, frames).probs)
        finally:
            model.env.close()
