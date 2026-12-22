from io import BytesIO
import unittest

import numpy as np
import torch

from scripts.adr100_episodes import build_buffer, decision
from scripts.adr115_ppo import (BC_KL, EPISODE_KL, FrozenBC, PARAMS, limits, new_ppo,
                                optimize, plan, warm_sampling)


class CleanPPO(unittest.TestCase):
    def test_schedule_and_budgets(self):
        short, formal = plan(), plan(True)
        self.assertEqual([r[3] for r in short], [True]*4+[False]*2)
        self.assertEqual([r[2] for r in short[-2:]], [True, False])
        self.assertEqual(len(set(r[1] for r in short+formal)), 26)
        self.assertEqual([r[2] for r in formal], [True, False]*10)
        self.assertFalse(any(r[3] for r in formal))
        limits(EPISODE_KL, BC_KL)
        for a, b in [(np.nan, 0), (0, np.inf), (.00301, 0), (0, .00501)]:
            with self.assertRaises(RuntimeError):
                limits(a, b)

    def test_new_actor_and_disposable_update(self):
        frozen = FrozenBC()
        model = new_ppo(frozen.bc)
        self.addCleanup(model.env.close)
        p = model.policy
        rng = torch.get_rng_state()
        warm_sampling(model)
        self.assertTrue(torch.equal(rng, torch.get_rng_state()))
        self.assertEqual(p.optimizer.param_groups[0]["lr"], PARAMS["learning_rate"])
        self.assertEqual(model.clip_range(1), .1)
        self.assertTrue(all(v.requires_grad for v in p.parameters()))
        x = torch.rand(130, 9, 17)
        with torch.no_grad():
            original = frozen.bc.policy.get_distribution(x[..., :16]).distribution.logits
            torch.testing.assert_close(original, p.get_distribution(x).distribution.logits)
        rows = [dict(obs=x[0].numpy(), terminated=False, truncated=False)]
        for i in range(129):
            a, v, lp = decision(model, x[i].numpy(), False)
            rows.append(dict(obs=x[i+1].numpy(), action=a, value=v, logp=lp,
                             reward=.007 if i != 128 else -3.5, terminated=i == 128, truncated=False))
        buf, _ = build_buffer(model, rows)
        demo = (x, torch.zeros(len(x), dtype=torch.long), torch.ones(len(x), dtype=torch.long))
        reference = demo, x, original.argmax(1), torch.zeros(len(x), dtype=torch.bool), original.double().log_softmax(-1)
        expected = np.random.RandomState()
        expected.set_state(np.random.get_state())
        for _ in range(3):
            expected.permutation(129)
        u = optimize(model, buf, BytesIO(), reference)
        self.assertEqual(u["batch_size"], 127)
        self.assertEqual(u["optimizer_steps"], 6)
        self.assertEqual(u["epochs"], 3)
        self.assertGreater(u["reference"]["bc_kl"], 0.)
        np.testing.assert_array_equal(np.random.permutation(25), expected.permutation(25))
        frozen.check()
