import unittest
from io import BytesIO
from itertools import product

import numpy as np
import torch

from scripts import adr135_ppo as j
from scripts.adr135_roll_env import arena, Wire, stimulus_wire
from etg_gym.directed import DirectedDistribution
from tests.test_adr135_ppo import example


def tape():
    rows = example()
    for row in rows[1:]:
        row["action"] = row["sent"].copy()
    return rows


class DirectedTests(unittest.TestCase):
    def test_conditional_mass_mode_entropy_and_gradients(self):
        logits = torch.randn(256, 11, dtype=torch.double, requires_grad=True)
        locks = torch.arange(256) % 9
        dist = DirectedDistribution(logits, locks)
        joint = dist.joint()
        self.assertFalse(joint[:, 0, 1].any())
        torch.testing.assert_close(joint.sum((1, 2)), torch.ones(256, dtype=torch.double))
        torch.testing.assert_close(dist.entropy(), -torch.special.xlogy(joint, joint).sum((1, 2)))
        for m, b in product(range(9), range(2)):
            a = torch.tensor([m, b]).expand(256, 2)
            torch.testing.assert_close(dist.log_prob(a).exp(), joint[:, m, b])
        for a in (dist.sample(), dist.mode()):
            self.assertTrue(torch.isfinite(dist.log_prob(a)).all())
            self.assertTrue(torch.equal(a[locks > 0, 0], locks[locks > 0]))
            self.assertFalse(a[locks > 0, 1].any())
        (dist.log_prob(a).sum()+dist.entropy().sum()).backward()
        self.assertTrue(torch.isfinite(logits.grad).all())
        self.assertFalse(logits.grad[locks > 0].any())

    def test_extreme_logits(self):
        z = torch.full((1000, 11), -100.)
        z[:, [0, 10]] = 100
        d = DirectedDistribution(z, None)
        self.assertFalse(d.mode().any())
        self.assertFalse(d.sample().any())
        self.assertTrue(torch.isfinite(d.entropy()).all())

    def test_reject_invalid_requests_before_send(self):
        rows = tape()
        w = Wire(stimulus_wire(rows))
        env = arena(w, directed=True)
        env.reset()
        for bad in ([0, 1], [2.5, 1], [-1, 1]):
            with self.assertRaises(ValueError):
                env.step(bad)
            self.assertEqual(w.seq, 1)
        env.step([3, 1])
        for bad in ([0, 0], [7, 0], [3, 1], [1, 1]):
            with self.assertRaises(ValueError):
                env.step(bad)
            self.assertEqual(w.seq, 2)
        for row in rows[2:]:
            env.step(row["action"])
        w.finish()
        env.close()

    def test_unsolicited_missing_or_chained_start(self):
        for case in ("unsolicited", "missing", "chained"):
            rows = tape()
            if case == "unsolicited":
                rows[1]["sent"][1] = rows[1]["action"][1] = 0
            elif case == "missing":
                rows[1]["raw"]["events"] = rows[0]["raw"]["events"]
                rows[1]["raw"]["player"]["rolling"] = False
            else:
                rows[2]["raw"]["events"]["roll"]["id"] = 2
            env = arena(Wire(stimulus_wire(rows)), directed=True)
            env.reset()
            if case == "chained":
                env.step(rows[1]["action"])
            with self.assertRaisesRegex(RuntimeError, "confirmation"):
                env.step(rows[2 if case == "chained" else 1]["action"])
            env.close()

    def test_reset_clears_lock_and_button(self):
        rows = tape()[:2]
        clean = example()[0]
        clean["seq"] = clean["raw"]["last_action_seq"] = clean["raw"]["reset_ack_seq"] = 3
        clean["raw"]["seq"] = 102
        events = list(stimulus_wire(rows)) + list(stimulus_wire([clean]))
        w = Wire(events)
        env = arena(w, directed=True)
        env.reset()
        env.step([3, 1])
        self.assertEqual(env.env.lock, 3)
        env.reset()
        self.assertEqual((env.env.lock, env.env.button), (0, 0))
        self.assertEqual(env.unwrapped.game.action([7, 1]).tolist(), [7, 0, 0, 1, 0, 0])
        w.finish()
        env.close()

    def test_update_shuffle_and_reload(self):
        m, bc, _ = j.initialize(directed=True)
        legal = [(i, b) for i, b in product(range(9), range(2)) if i or not b]
        obs = torch.rand(200, 9, 65)
        actions = torch.tensor(legal + [(i, 0) for i in range(1, 9)])
        locks = torch.tensor([0]*17 + list(range(1, 9)))
        for mix in (False, True):
            j.verify_distribution(m.policy, obs[:25], actions, mix, locks=locks)
        locks = locks.repeat(8)
        actions = actions.repeat(8, 1)
        with torch.no_grad(), j.sampling(m.policy, True), m.policy.locked(locks):
            v, lp, _ = m.policy.evaluate_actions(obs, actions)
        rows = [dict(obs=x.numpy(), terminated=False, truncated=False) for x in obs]
        rows.append(dict(terminated=True, truncated=False))
        for i, r in enumerate(rows[1:]):
            r.update(action=actions[i].tolist(), value=v[i].item(), logp=lp[i].item(),
                     reward=.02 if i % 7 else -.01)
        buf, _ = j.build_buffer(m, rows, buffer_type=j.DirectedBuffer)
        buf.bind(m.policy, locks)
        with j.sampling(m.policy, True):
            for batch in buf.get(23):
                _, check, _ = m.policy.evaluate_actions(batch.observations, batch.actions)
                torch.testing.assert_close(check, batch.old_log_prob, rtol=0, atol=1e-5)
        self.assertIsNone(m.policy._locks)
        buf, _ = j.build_buffer(m, rows, buffer_type=j.DirectedBuffer)
        buf.bind(m.policy, locks)
        update = j.optimize(m, buf)
        self.assertLess(update["kl"], .003)
        self.assertIsNone(m.policy._locks)
        saved = BytesIO()
        m.save(saved)
        saved.seek(0)
        loaded = j.p.PPO.load(saved, device="cpu")
        self.assertIsInstance(loaded.policy, j.DirectedPolicy)
        with torch.no_grad(), loaded.policy.locked(locks), m.policy.locked(locks):
            torch.testing.assert_close(m.policy.evaluate_actions(obs, actions),
                                       loaded.policy.evaluate_actions(obs, actions), rtol=0, atol=0)
        bc.check()
        m.env.close()
