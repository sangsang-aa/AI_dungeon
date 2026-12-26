from dataclasses import replace
import unittest

import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_residual import ResidualRollHead
from etg_gym.roll_trial import DirectionTrial
from scripts.adr152_probe import verify_wire
from scripts.adr154_walk import ROOTS
from tests.test_adr161_residual import policy


class DirectionTests(unittest.TestCase):
    def setUp(self):
        self.head = ResidualRollHead()
        self.obs = torch.zeros(3, 9, 71)
        self.obs[[0, 2], 3, 68] = .25
        z = torch.zeros(3, 17)
        z[:, 2] = 4.
        self.base = policy(z, torch.tensor([0, 0, 4]))
        self.cfg = rp.preset_config("adr148_mix")

    def test_explicit_versions_legacy_is_unchanged(self):
        trial = DirectionTrial("overlap4")
        for mode in (True, False):
            old = rp._env_kwargs(self.cfg, mode)
            self.assertFalse(set(old).intersection(trial.versions()))
            setup = trial.setup(self.cfg, training=mode, weights="demo")
            self.assertEqual(setup["versions"], dict(shot_velocity=1, roll_window=1, walk_bounds=1))
            self.assertEqual(setup["prior"], "overlap4" if mode else "original")
            env = trial.replay_env(rp.Wire([]), self.cfg, training=mode)
            try:
                self.assertEqual((env.base.shot_velocity, env.walk_bounds, env.roll_window), (1, 1, 1))
                self.assertEqual(env.bonus, mode)
            finally:
                env.close()

    def test_bad_preset_and_client(self):
        trial = DirectionTrial()
        with self.assertRaises(ValueError):
            trial.replay_env(None, self.cfg, training=True)
        with self.assertRaises(ValueError):
            trial.replay_env(rp.Wire([]), rp.preset_config("adr141"), training=True)
        with self.assertRaises(ValueError):
            trial.replay_env(rp.Wire([]), self.cfg, training=1)
        with self.assertRaises(ValueError):
            DirectionTrial("unknown")

    def test_rebuild_observation_and_reject_missing_version(self):
        path = ROOTS["153"]/"kin/0/wire.jsonl"
        trial = DirectionTrial()
        cfg = replace(self.cfg, roster=0, horizon=15.)
        wire = verify_wire(rp.read_rows(path), True)
        env = trial.replay_env(wire, cfg, training=False)
        try:
            x, info = env.reset()
            row = dict(info=info, raw=env.last_raw, terminated=False)
            self.assertTrue((x == trial.reconstruct([row], cfg)[0]).all())
            for key in ("walk_bounds", "roll_window", "roll_transition"):
                with self.assertRaises(ValueError):
                    trial.reconstruct([dict(row, info=dict(info, **{key: 0}))], cfg)
            row["raw"]["projectiles"].pop("velocity_ok")
            with self.assertRaises(RuntimeError):
                trial.reconstruct([row], cfg)
        finally:
            env.close()

    def test_overlap_weight_is_relative_and_all_directions_remain_possible(self):
        for scale, name in ((1, "uniform"), (4, "overlap4"), (16, "overlap16")):
            trial = DirectionTrial(name)
            dist = trial.distribution(self.head, self.obs, self.base, training=True)
            p = dist.joint()
            self.assertAlmostEqual(float((p[0, 3, 1]/p[0, 2, 1]).detach()), scale)
            self.assertTrue((p[0, 1:, 1] > 0).all())
            self.assertTrue(torch.equal(p[:, :, 0], self.base.joint()[:, :, 0]))
            torch.testing.assert_close(p[1:], self.base.joint()[1:])
            self.assertEqual(dist.sample()[2].tolist(), [4, 0])

    def test_half_and_eval_keep_correction(self):
        trial = DirectionTrial("half")
        first = trial.distribution(self.head, self.obs, self.base, training=True)
        torch.testing.assert_close(first.roll[0].exp(), .5*(self.base.roll[0].exp()+1/8))
        with torch.no_grad():
            self.head.weight[68] = 2.
        evaluated = trial.distribution(self.head, self.obs, self.base, training=False)
        expected = self.head.distribution(self.obs, self.base)
        torch.testing.assert_close(evaluated.joint(), expected.joint())
        self.assertTrue(evaluated.roll[0, 2] > self.base.roll[0, 2])

    def test_snapshot_and_mismatched_prior(self):
        trial = DirectionTrial("uniform")
        sample = trial.sample(self.head, self.obs, self.base)
        self.obs.zero_()
        self.base.roll.zero_()
        adv = torch.ones(3)
        _, ratio = trial.loss(self.head, sample, adv, clip=.1)
        self.assertTrue(torch.equal(ratio, adv.double()))
        with self.assertRaises(ValueError):
            DirectionTrial("half").loss(self.head, sample, adv, clip=.1)
        for bad in (torch.ones(3, 1), torch.full((3,), float("nan"))):
            with self.assertRaises(ValueError):
                trial.loss(self.head, sample, bad, clip=.1)

    def test_fresh_sample_ppo_step_and_clipping(self):
        trial = DirectionTrial("overlap4")
        x = self.obs[:1].repeat(128, 1, 1)
        base = policy(torch.zeros(128, 17))
        for sign in (1., -1.):
            head = ResidualRollHead()
            with torch.random.fork_rng():
                torch.manual_seed(163)
                sample = trial.sample(head, x, base)
            pick = (sample.actions == torch.tensor([3, 1])).all(1)
            self.assertTrue(pick.any())
            adv = sign*pick.float()
            opt = torch.optim.SGD(head.parameters(), lr=.1)
            loss, ratio = trial.loss(head, sample, adv, clip=.1)
            self.assertTrue((ratio == 1.).all())
            loss.backward()
            opt.step()
            new, ratio = trial.loss(head, sample, adv, clip=.1)
            self.assertTrue(((ratio[pick]-1)*sign > 0).all())
            self.assertLess(float(new.detach()), float(loss.detach()))
            with torch.no_grad():
                head.weight[68] = 50.*sign
            clipped, _ = trial.loss(head, sample, adv, clip=.1)
            self.assertAlmostEqual(float(clipped.detach()), -sign*(1+.1*sign)*int(pick.sum())/128)
            opt.zero_grad()
            clipped.backward()
            self.assertEqual(float(head.weight.grad.abs().sum()), 0.)

    def test_only_locked_action_contributes_no_gradient(self):
        trial = DirectionTrial("overlap16")
        sample = trial.sample(self.head, self.obs, self.base)
        loss, _ = trial.loss(self.head, sample, torch.tensor([0., 0., 1.]), clip=.1)
        loss.backward()
        self.assertTrue((self.head.weight.grad == 0).all())

    def test_transfer_preserves_old_mass_and_gives_every_donor_a_floor(self):
        self.obs[0, 1, 68] = .1
        hint = self.obs[0, 1:, 68] > 0
        old = self.base.roll[0].exp()
        trial = DirectionTrial("transfer")
        prob = trial.distribution(self.head, self.obs, self.base, training=True).roll[0].exp()
        torch.testing.assert_close(prob[~hint], old[~hint]*.25)
        torch.testing.assert_close(prob[hint], old[hint]+.375*old[~hint].sum())

    def test_distance_preserves_near_hint_and_scales_total(self):
        self.obs[0, 1, 68] = .1
        self.obs[0, 1, 67] = .05
        self.obs[0, 3, 67] = .15
        trial = DirectionTrial("distance")
        dist = trial.distribution(self.head, self.obs, self.base, training=True)
        p, old = dist.roll[0].exp(), self.base.roll[0].exp()
        self.assertAlmostEqual(float(p[0].detach()), float(old[0]))
        self.assertAlmostEqual(float((p[1]/old[1]).detach()), .625, places=6)
        self.assertGreater(p[2], old[2])
        sample = trial.sample(self.head, self.obs, self.base)
        _, ratio = trial.loss(self.head, sample, torch.ones(3), clip=.1)
        self.assertTrue((ratio == 1).all())

    def test_no_eligible_recipients_or_no_donors(self):
        for all_hinted in (True, False):
            if all_hinted:
                self.obs[0, 1:, 68] = .1
                self.obs[0, 1:, 67] = .5
            else:
                self.obs[0, 1:, 67] = .05
                self.obs[0, 1, 68] = 0.
            trial = DirectionTrial("distance")
            dist = trial.distribution(self.head, self.obs, self.base, training=True)
            torch.testing.assert_close(dist.joint(), self.base.joint(), rtol=0, atol=1e-12)
