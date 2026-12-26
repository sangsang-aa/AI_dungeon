from io import BytesIO
import unittest

import numpy as np
import torch

from scripts import adr135_ppo as j
from scripts.adr135_roll_env import Wire, arena, stimulus_wire
from tests.test_adr135_directed import tape
from etg_gym.roll_prediction import geometry, roll_features, DISTANCES, DURATION, HIGH
from etg_gym.directed import LandingDistribution


def scene(x=10., y=10., ex=13., ey=10., vx=0., vy=0., base=0.):
    return dict(player=dict(x=x+base, y=y+base), room=dict(
        fixed=True, dims_x=20, dims_y=20, base_x=base, base_y=base,
        enemies=[dict(x=ex+base, y=ey+base, vx=vx, vy=vy)]))


class LandingTests(unittest.TestCase):
    def test_wall_and_intersection(self):
        g = geometry(scene())
        # East ends beyond the enemy, but goes through it.
        np.testing.assert_allclose(g[2], [DISTANCES[-1], DISTANCES[-1]-3, 0], atol=1e-6)
        self.assertAlmostEqual(g[6, 2], 3.)
        g = geometry(scene(x=18.))
        self.assertAlmostEqual(g[2, 0], HIGH[0]-18.)
        self.assertGreater(g[1, 0], g[2, 0])
        self.assertLess(g[1, 0], DISTANCES[-1])
        self.assertAlmostEqual(geometry(scene(x=HIGH[0]))[2, 0], 0.)
        self.assertAlmostEqual(geometry(scene(vx=1.))[2, 1], DISTANCES[-1]-3-DURATION)

    def test_current_only(self):
        a, b = scene(), scene(base=210.)
        b.update(events=dict(roll=dict(matched=True)), time=12345, projectiles=dict(items=[]))
        np.testing.assert_array_equal(roll_features(a), roll_features(b))
        self.assertFalse(roll_features(a)[0].any())
        self.assertEqual(roll_features(a).dtype, np.float32)
        for bad in (scene(vx=np.nan), scene(y=float("inf"))):
            with self.assertRaises(ValueError):
                geometry(bad)

    def test_wire_history_keeps_clock_and_columns(self):
        rows = tape()
        for r in rows:
            for e in r["raw"]["room"]["enemies"]:
                e.update(vx=0., vy=0.)
        old, new = [arena(Wire(stimulus_wire(rows)), directed=True, landing=b) for b in (False, True)]
        try:
            for i, r in enumerate(rows):
                left, right = [e.step(r["action"]) if i else e.reset() for e in (old, new)]
                np.testing.assert_array_equal(left[0], right[0][:, :65])
                np.testing.assert_array_equal(roll_features(r["raw"]), right[0][:, 65:])
                self.assertEqual(left[1:], right[1:])
                self.assertTrue(new.observation_space.contains(right[0]))
        finally:
            old.close()
            new.close()

    def test_direction_conditioning_and_locks(self):
        logits = torch.zeros((10, 17), requires_grad=True)
        with torch.no_grad():
            logits[:, 9] = 6.
            logits[:, 10] = -6.
        d = LandingDistribution(logits, torch.arange(10) % 9)
        joint = d.joint()
        self.assertFalse(joint[:, 0, 1].any())
        self.assertGreater(float(joint[0, 1, 1].detach()), .1)
        self.assertLess(float(joint[0, 2, 1].detach()), .001)
        torch.testing.assert_close(joint.sum((1, 2)), torch.ones(10))
        torch.testing.assert_close(d.entropy(), -torch.special.xlogy(joint, joint).sum((1, 2)))
        for i in range(9):
            for b in range(2):
                a = torch.tensor([i, b]).expand(10, 2)
                torch.testing.assert_close(d.log_prob(a).exp(), joint[:, i, b])
        for a in (d.mode(), d.sample()):
            self.assertFalse(a[1:9, 1].any())
            self.assertTrue(torch.equal(a[1:9, 0], torch.arange(1, 9)))
        (d.log_prob(a).sum()+d.entropy().sum()).backward()
        self.assertTrue(torch.isfinite(logits.grad).all())
        self.assertFalse(logits.grad[1:9].any())

    def test_ppo_gradient_kl_and_reload(self):
        m, bc, _ = j.initialize(directed=True, landing=True)
        self.addCleanup(m.env.close)
        x = torch.rand(200, 9, 68)
        x[:, 0, 65:] = 0
        locks = torch.tensor([0]*17 + list(range(1, 9))).repeat(8)
        pairs = [(0, 0)]+[(i, b) for i in range(1, 9) for b in (0, 1)]
        actions = torch.tensor(pairs + [(i, 0) for i in range(1, 9)]).repeat(8, 1)
        policy = m.policy
        with torch.no_grad():
            ref = bc.bc.policy.get_distribution(x[..., :16]).distribution.probs
            move, roll = j.probabilities(policy, x, False)
            torch.testing.assert_close(move.float(), ref, rtol=0, atol=2e-6)
            torch.testing.assert_close(roll[:, 1:, 1], torch.full_like(roll[:, 1:, 1], .01))
            with j.sampling(policy, True), policy.locked(locks):
                v, lp, _ = policy.evaluate_actions(x, actions)
                old = policy.get_distribution(x).joint().double()
        rows = [dict(obs=obs.numpy(), terminated=False, truncated=False) for obs in x]
        rows.append(dict(terminated=True, truncated=False))
        for i, r in enumerate(rows[1:]):
            r.update(action=actions[i].tolist(), value=v[i].item(), logp=lp[i].item(),
                     reward=.02 if i % 7 else -.01)
        buf, _ = j.build_buffer(m, rows, buffer_type=j.DirectedBuffer)
        buf.bind(policy, locks)
        u = j.optimize(m, buf)
        self.assertTrue((policy.action_net.weight[9:, 9:] != 0).all())
        for mix in (True, False):
            j.verify_distribution(policy, x, actions, mix, locks=locks)
        with torch.no_grad(), j.sampling(policy, True), policy.locked(locks):
            updated = policy.get_distribution(x).joint().double()
            positive = old > 0
            kl = (old[positive]*(old[positive]/updated[positive]).log()).sum()/len(x)
            self.assertAlmostEqual(u["kl"], float(kl), delta=2e-7)
        saved = BytesIO()
        m.save(saved)
        saved.seek(0)
        other = j.p.PPO.load(saved, device="cpu")
        with torch.no_grad(), policy.locked(locks), other.policy.locked(locks):
            torch.testing.assert_close(policy.evaluate_actions(x, actions),
                                       other.policy.evaluate_actions(x, actions), rtol=0, atol=0)
        bc.check()
