"""Offline stage-0 tests for ADR-144 (B bullet geometry, A native-only bonus)."""
import copy
import unittest
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_guide import LOW, threat_bullets, bullet_roll_features
from etg_gym.roll_env import Wire, make_roll_env

ROOT = Path(__file__).resolve().parents[1]
ADR142_DIR = ROOT / "artifacts/adr142_symmetric_roll/train_20261225_102828/redonly"


def _sample_rows(name="train01", limit=300):
    rows = rp.read_rows(ADR142_DIR / name / "0" / (name + ".jsonl"))
    return rows[:limit]


class BulletRollFeatureTests(unittest.TestCase):
    def test_shape_range_determinism_and_non_mutation(self):
        rows = _sample_rows("train01", 200)
        seen_threat = 0
        for r in rows[1:]:
            raw = r["raw"]
            snapshot = copy.deepcopy(raw)
            out = bullet_roll_features(raw)
            self.assertEqual(out.shape, (9, 3))
            self.assertEqual(out.dtype, np.float32)
            np.testing.assert_array_equal(out[0], np.zeros(3, dtype=np.float32))
            self.assertTrue(np.all(np.isfinite(out)))
            self.assertTrue(np.all(out >= 0.0) and np.all(out <= 1.0))
            np.testing.assert_array_equal(out, bullet_roll_features(raw))
            self.assertEqual(raw, snapshot, "bullet_roll_features must not mutate raw")
            if threat_bullets(raw):
                seen_threat += 1
        self.assertGreater(seen_threat, 0, "expected threat-bullet frames in sample")

    def test_wall_clip_only_blocks_outward_direction(self):
        raw = copy.deepcopy(_sample_rows()[1]["raw"])
        origin_x, origin_y = raw["room"]["base_x"], raw["room"]["base_y"]
        raw["player"]["x"] = origin_x + float(LOW[0])
        raw["player"]["y"] = origin_y + 10.0
        out = bullet_roll_features(raw)
        # Direction 7 points along -x (towards the left wall); direction 3 points along +x.
        self.assertGreater(out[7, 2], 0.5)
        self.assertAlmostEqual(float(out[3, 2]), 0.0, places=6)

    def test_observation_width_switch(self):
        env68 = make_roll_env(Wire([]), bullet_geometry=False)
        env71 = make_roll_env(Wire([]), bullet_geometry=True)
        try:
            self.assertEqual(env68.observation_space.shape, (9, 68))
            self.assertEqual(env71.observation_space.shape, (9, 71))
        finally:
            env68.close()
            env71.close()


class InitialPolicyEquivalenceTests(unittest.TestCase):
    def test_adr144_init_matches_adr142_on_shared_68_cols(self):
        cfg142 = rp.preset_config("adr142")
        cfg144 = rp.preset_config("adr144")
        self.assertTrue(cfg144.bullet_geometry and cfg144.native_only_bonus)
        self.assertFalse(cfg142.bullet_geometry or cfg142.native_only_bonus)

        m142, _ = rp.build_roll_model(cfg142)
        m144, _ = rp.build_roll_model(cfg144)
        try:
            self.assertEqual(m142.policy.features_extractor.score[0].in_features,
                             m144.policy.features_extractor.score[0].in_features)
            rows = _sample_rows("train01", 201)
            obs71 = rp.build_expected_obs(rows, bullet_geometry=True).numpy()
            x71 = torch.from_numpy(obs71)
            x68 = x71[..., :68].clone()
            self.assertTrue(torch.isfinite(x71).all())
            locks = [0] * len(x71)
            with torch.no_grad(), m142.policy.mixed(False, 0.0), m144.policy.mixed(False, 0.0), \
                    m142.policy.locked(locks), m144.policy.locked(locks):
                d142 = m142.policy.get_distribution(x68)
                d144 = m144.policy.get_distribution(x71)
            torch.testing.assert_close(d144.move.probs, d142.move.probs, rtol=0, atol=1e-7)
            # Real 8 conditional roll distributions live in slots 1..8 (slot 0 is padded).
            torch.testing.assert_close(d144.roll.probs[:, 1:], d142.roll.probs[:, 1:],
                                       rtol=0, atol=1e-7)
        finally:
            m142.env.close()
            m144.env.close()


class NativeOnlyBonusTests(unittest.TestCase):
    def test_native_only_pays_only_native_rolls_and_preserves_survival(self):
        name = "train06"  # 51.77s episode with 3 effective rolls (fast offline replay)
        folder = ADR142_DIR / name / "0"
        rows = rp.read_rows(folder / (name + ".jsonl"))
        events = rp.read_rows(folder / (name + ".wire.jsonl"))
        cfg = rp.preset_config("adr142")
        seed = {n: s for _, n, s, _, _ in cfg.plan()}[name]

        torch.set_num_threads(1)
        model, _ = rp.build_roll_model(cfg)
        model.env.close()
        # Pre-update weights for episode train06 are the saved post-train05 checkpoint.
        model = rp.load_roll_weights(ADR142_DIR / "train05.zip", model)
        self.assertEqual(model.observation_space.shape, (9, 68))
        envs = []
        try:
            specs = (("sym_real_tag", False, False), ("native_real_tag", True, False),
                     ("native_forced_true", True, True))
            envs = [make_roll_env(Wire(events), bonus=True, effective_bonus=0.5,
                                  effective_max_paid=None, native_only_bonus=flag)
                    for _, flag, _ in specs]
            xs = [e.reset()[0] for e in envs]
            torch.manual_seed(seed)
            model.policy.mix, model.policy.roll_lambda = True, 0.0
            model.policy.set_training_mode(False)
            credits = [0.0, 0.0, 0.0]
            surv = [0.0, 0.0, 0.0]
            eff_count = 0
            for i, r in enumerate(rows):
                if i == 0:
                    self.assertIsNone(r["action"])
                    continue
                lock = envs[0].lock
                a, value, lp, tag = rp.guided_decide(
                    model, xs[0], False, lock, envs[0].last_raw,
                    cfg.episode_p_guide(name, True), cfg.guide_mode,
                    cfg.fallback_avoid_prob)
                self.assertEqual(a, r["action"])
                self.assertEqual(value, r["value"])
                self.assertEqual(lp, r["logp"])
                next_xs = []
                for k, (e, (_, _, forced)) in enumerate(zip(envs, specs)):
                    e.origin_native = True if forced else (tag == "native")
                    x_next, rew, done, trunc, info = e.step(a)
                    np.testing.assert_array_equal(x_next, r["obs"])
                    self.assertEqual(done, r["terminated"])
                    self.assertFalse(trunc)
                    self.assertAlmostEqual(rew, info["survival_reward"] + info["applied_bonus"],
                                          places=7)
                    self.assertAlmostEqual(info["candidate_bonus"], info["applied_bonus"], places=9)
                    surv[k] += info["survival_reward"]
                    credits[k] += info["candidate_bonus"]
                    next_xs.append(x_next)
                    if k == 0:
                        eff_count += int(bool(info["effective_dodge"]))
                xs = next_xs
            for e in envs:
                self.assertEqual(e.last_raw, rows[-1]["raw"])
            # Three identical Wire trajectories: survival and native attribution are invariant.
            self.assertAlmostEqual(surv[0], surv[1], places=7)
            self.assertAlmostEqual(surv[0], surv[2], places=7)
            self.assertAlmostEqual(credits[2], 0.5 * eff_count, places=5)
            self.assertAlmostEqual(credits[0], credits[2], places=5)
            self.assertAlmostEqual(credits[1], 0.5 * envs[1].native_effective, places=5)
            self.assertEqual(envs[0].native_effective, envs[1].native_effective)
            # ADR-142 A-segment native rolls never produced effective dodges: native-only pays 0
            # while legacy symmetric bonus paid 1.5 (all 3 effective rolls were injected).
            self.assertLess(envs[1].native_effective, eff_count)
            self.assertLess(credits[1], credits[0])
        finally:
            for e in envs:
                e.close()
            model.env.close()


class RollAuxC1Tests(unittest.TestCase):
    """ADR-144-C1: roll-rows-only CE and adaptive KL budget rollback."""

    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.cfg = rp.preset_config("adr144")
        cls.base_dir = Path("artifacts/adr142_symmetric_roll/train_20261225_102828/redonly")
        folder = cls.base_dir / "train01" / "0"
        cls.rows = rp.read_rows(folder / "train01.jsonl")
        cls.locks = [0] * (len(cls.rows) - 1)
        obs71 = rp.build_expected_obs(cls.rows, bullet_geometry=True)
        cls.rows = [dict(r) for r in cls.rows]
        for i in range(len(cls.locks)):
            cls.rows[i]["obs"] = obs71[i].numpy().tolist()
        cls.aux = rp.opportunity_samples(cls.rows, cls.locks)
        assert cls.aux is not None and len(cls.aux[0]) > 0

    def _model_and_buf(self):
        model, _ = rp.build_roll_model(self.cfg)
        rows2 = [dict(r) for r in self.rows]
        x = torch.from_numpy(__import__("numpy").asarray([r["obs"] for r in rows2[:-1]], dtype="float32"))
        a = torch.tensor([r["action"] for r in rows2[1:]], dtype=torch.long)
        lk = torch.tensor(self.locks, dtype=torch.long)
        model.policy.set_training_mode(False)
        with torch.no_grad(), model.policy.mixed(True, 0.0), model.policy.locked(lk):
            v, lp, _ = model.policy.evaluate_actions(x, a)
        for i in range(len(self.locks)):
            rows2[i + 1]["value"] = float(v[i].item())
            rows2[i + 1]["logp"] = float(lp[i].item())
        buf, _ = rp.build_buffer(model, rows2, self.locks)
        return model, buf

    def test_c1_stage_budget_table(self):
        self.assertEqual(self.cfg.aux_lr, 1e-3)
        self.assertEqual(self.cfg.aux_max_epochs, 20)
        self.assertEqual(self.cfg.episode_aux_budget("train01", True), (0.0015, 0.0018))
        self.assertEqual(self.cfg.episode_aux_budget("train08", True), (0.0015, 0.0018))
        self.assertEqual(self.cfg.episode_aux_budget("train09", True), (0.00075, 0.0009))
        self.assertEqual(self.cfg.episode_aux_budget("train17", True), (0.0, 0.0))
        self.assertEqual(self.cfg.episode_aux_budget("det1", False), (0.0, 0.0))
        self.assertEqual(self.cfg.episode_aux_budget("sample1", False), (0.0, 0.0))
        # Legacy presets keep auxiliary budgets disabled so history replay is unchanged.
        self.assertEqual(rp.preset_config("adr142").episode_aux_budget("train01", True), (0.0, 0.0))

    def test_aux_updates_only_roll_rows_and_zero_move_change(self):
        model, _ = rp.build_roll_model(self.cfg)
        policy = model.policy
        before_state = {k: v.clone() for k, v in policy.state_dict().items()}
        x_full = torch.from_numpy(__import__("numpy").asarray(
            [r["obs"] for r in self.rows[:-1]], dtype="float32"))
        xa, aa, _ = self.aux
        m_label = aa[:, 0].long()
        with torch.no_grad():
            pm0 = rp.probabilities(policy, x_full, False)
            q0 = pm0[1][torch.arange(len(xa)), m_label, 1].mean().item()

        abkl, amkl, done, _ = rp.apply_roll_aux(
            policy, x_full, xa, m_label, lr=self.cfg.aux_lr, max_epochs=self.cfg.aux_max_epochs,
            budget_base=0.0015, budget_mix=0.0018)

        self.assertGreater(done, 0)
        self.assertGreater(abkl, 0.0)
        self.assertLessEqual(abkl, 0.0015 + 1e-12)
        self.assertLessEqual(amkl, 0.0018 + 1e-12)
        for k, v in policy.state_dict().items():
            if k in ("action_net.weight", "action_net.bias"):
                continue
            self.assertTrue(torch.equal(v, before_state[k]), f"Unexpected aux change in {k}")
        self.assertTrue(torch.equal(policy.action_net.weight[:9], before_state["action_net.weight"][:9]))
        self.assertTrue(torch.equal(policy.action_net.bias[:9], before_state["action_net.bias"][:9]))
        self.assertFalse(torch.equal(policy.action_net.weight[9:], before_state["action_net.weight"][9:]))
        with torch.no_grad():
            pm1 = rp.probabilities(policy, x_full, False)
            q1 = pm1[1][torch.arange(len(xa)), m_label, 1].mean().item()
        # Linear head with frozen features and frozen move rows: move distribution is bit-identical.
        self.assertEqual(float((pm1[0] - pm0[0]).abs().max()), 0.0)
        self.assertGreater(q1, q0)
        self.assertFalse(policy.mix)
        self.assertEqual(policy.roll_lambda, 0.0)
        model.env.close()

    def test_aux_zero_budget_and_rollback_restore_exact_weights(self):
        model, _ = rp.build_roll_model(self.cfg)
        policy = model.policy
        x_full = torch.from_numpy(__import__("numpy").asarray(
            [r["obs"] for r in self.rows[:-1]], dtype="float32"))
        xa, aa, _ = self.aux
        m_label = aa[:, 0].long()

        # Zero budget is a strict no-op.
        s0 = {k: v.clone() for k, v in policy.state_dict().items()}
        res = rp.apply_roll_aux(policy, x_full, xa, m_label, lr=1e-3, max_epochs=5,
                                budget_base=0.0, budget_mix=0.0)
        self.assertEqual(res, (0.0, 0.0, 0, 0.0))
        for k, v in policy.state_dict().items():
            self.assertTrue(torch.equal(v, s0[k]), k)

        # Tiny budget rejects epoch 1 and rolls back to exact initial roll rows.
        res = rp.apply_roll_aux(policy, x_full, xa, m_label, lr=1e-3, max_epochs=5,
                                budget_base=1e-12, budget_mix=1e-12)
        self.assertEqual(res[2], 0)
        self.assertEqual(res[0], 0.0)
        self.assertEqual(res[1], 0.0)
        for k, v in policy.state_dict().items():
            self.assertTrue(torch.equal(v, s0[k]), f"Rollback mismatch in {k}")
        model.env.close()

    def test_full_optimize_with_c1_passes_outer_gate(self):
        model, buf = self._model_and_buf()
        try:
            np.random.seed(12345)
            torch.manual_seed(12345)
            budget = self.cfg.episode_aux_budget("train01", True)
            upd = rp.optimize(model, buf, self.cfg, aux_budget=budget, aux_samples=self.aux)
            self.assertLess(max(upd["base_kl"], upd["kl"]), rp.EPISODE_KL)
            self.assertEqual(rp.EPISODE_KL, 0.003)
            self.assertGreater(upd["move_delta"], 0.0)
            self.assertGreater(upd["roll_delta"], 0.0)
            self.assertGreater(upd["value_delta"], 0.0)
            self.assertGreaterEqual(upd["aux_epochs_done"], 1)
            self.assertLessEqual(upd["aux_base_kl"], 0.0015 + 1e-12)
            self.assertLessEqual(upd["aux_mix_kl"], 0.0018 + 1e-12)
            # Deterministic repeat produces identical update stats and weights.
            model2, buf2 = self._model_and_buf()
            np.random.seed(12345)
            torch.manual_seed(12345)
            upd2 = rp.optimize(model2, buf2, self.cfg, aux_budget=budget, aux_samples=self.aux)
            self.assertEqual(upd, upd2)
            for (k1, p1), (k2, p2) in zip(model.policy.state_dict().items(),
                                          model2.policy.state_dict().items()):
                self.assertEqual(k1, k2)
                self.assertTrue(torch.equal(p1, p2), k1)
            model2.env.close()
        finally:
            model.env.close()


if __name__ == "__main__":
    unittest.main()
