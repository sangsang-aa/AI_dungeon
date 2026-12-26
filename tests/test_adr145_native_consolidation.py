"""Offline tests for ADR-145 native consolidation and training-only shaping."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np
from stable_baselines3 import PPO
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_env import Wire, make_roll_env
from etg_gym.roll_metrics import is_pinned

ADR144 = Path("artifacts/adr144_bullet_native_aux/train_20261225_122029/redonly")


def _wall_penalty_expected(raw, info, rate):
    room = raw["room"]
    rp_ = raw["player"]
    x, y = rp_["x"] - room["base_x"], rp_["y"] - room["base_y"]
    assert is_pinned(raw, info["displacement"]) == (
        min(x, y, 20 - x, 20 - y) < 2.2 and info["displacement"] < 0.05)
    if (info["episode_reason"] != "death" and info["displacement"] >= 0
            and is_pinned(raw, info["displacement"])):
        return rate * float(info["credited_dt"])
    return 0.0


class Adr145ConfigTests(unittest.TestCase):
    def test_preset_and_plan(self):
        cfg = rp.preset_config("adr145")
        self.assertEqual(cfg.train_episodes, 16)
        self.assertEqual(cfg.seed_offset, 17000)
        self.assertEqual(cfg.wall_pin_rate, 0.10)
        self.assertEqual(cfg.idle_roll_penalty, 0.005)
        self.assertEqual(cfg.idle_roll_max_count, 200)
        self.assertTrue(cfg.native_only_bonus and cfg.bullet_geometry)
        plan = list(cfg.plan())
        self.assertEqual(len(plan), 18)
        self.assertEqual([p[1] for p in plan],
                         [f"train{i:02d}" for i in range(1, 17)] + ["det1", "sample1"])
        self.assertFalse(plan[-2][3])
        self.assertTrue(plan[-2][4])
        self.assertFalse(plan[-1][3] or plan[-1][4])
        for _, name, _, train, det in plan:
            self.assertEqual(cfg.episode_p_guide(name, train), 0.0)
            self.assertEqual(cfg.episode_aux_budget(name, train), (0.0, 0.0))
        d = rp.plan_setup_dict(cfg, "bcsha")
        self.assertEqual(d["train_episodes"], 16)
        self.assertEqual(d["wall_pin_rate"], 0.10)
        self.assertEqual(d["init_sha256"], cfg.init_sha256)
        for legacy in ("adr141", "adr142", "adr144"):
            lc = rp.preset_config(legacy)
            self.assertEqual(lc.wall_pin_rate, 0.0)
            self.assertEqual(lc.idle_roll_penalty, 0.0)
            self.assertIsNone(lc.init_from)
            self.assertIsNone(lc.init_sha256)

    def test_penalty_validation(self):
        for bad in (-0.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                make_roll_env(Wire([]), wall_pin_rate=bad)
            with self.assertRaises(ValueError):
                make_roll_env(Wire([]), idle_roll_penalty=bad)
        with self.assertRaises(ValueError):
            make_roll_env(Wire([]), idle_roll_max_count=-1)


class Adr145ShapingEnvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = ADR144 / "train19" / "0"
        n = 300  # slice first 300 frames (wire has 2 events per row) for fast pure-env tests
        cls.rows = rp.read_rows(folder / "train19.jsonl")[:n]
        cls.wire = rp.read_rows(folder / "train19.wire.jsonl")[:2 * n]

    def test_zero_penalty_byte_identical_replay(self):
        env = make_roll_env(Wire(list(self.wire)),
                            **rp._env_kwargs(rp.preset_config("adr144"), True))
        try:
            env.reset()
            for r in self.rows[1:]:
                env.origin_native = True
                obs, rew, done, trunc, info = env.step(r["action"])
                self.assertEqual(rew, r["reward"])
                self.assertEqual(info, r["info"])
                self.assertNotIn("wall_pin_penalty", info)
                np.testing.assert_array_equal(obs, np.asarray(r["obs"], dtype=np.float32))
        finally:
            env.close()

    def test_shaping_formula_cap_and_eval_zero(self):
        cap, rate, ipen = 2, 0.10, 0.005
        kwargs = {**rp._env_kwargs(rp.preset_config("adr145"), True),
                  "wall_pin_rate": rate, "idle_roll_penalty": ipen, "idle_roll_max_count": cap}
        env = make_roll_env(Wire(list(self.wire)), **kwargs)
        n_idle_paid = 0
        wp_sum = ip_sum = 0.0
        try:
            env.reset()
            for r in self.rows[1:]:
                env.origin_native = True
                obs, rew, done, trunc, info = env.step(r["action"])
                wp = _wall_penalty_expected(env.last_raw, info, rate)
                raw_ev = (env.last_raw.get("events", {}) or {}).get("roll") or {}
                ir = (ipen if (info["roll_started"] and raw_ev.get("vulnerable") is True
                               and raw_ev.get("threats", 0) == 0 and n_idle_paid < cap) else 0.0)
                if ir > 0:
                    n_idle_paid += 1
                self.assertAlmostEqual(info["wall_pin_penalty"], wp, places=12)
                self.assertAlmostEqual(info["idle_roll_penalty"], ir, places=12)
                self.assertAlmostEqual(
                    rew - (info["survival_reward"] + info["applied_bonus"]) + wp + ir, 0.0,
                    places=9)
                self.assertAlmostEqual(rew, r["reward"] - wp - ir, places=9)
                self.assertEqual(info["applied_bonus"], r["info"]["applied_bonus"])
                np.testing.assert_array_equal(obs, np.asarray(r["obs"], dtype=np.float32))
                wp_sum += wp
                ip_sum += ir
        finally:
            env.close()
        self.assertEqual(n_idle_paid, cap)
        self.assertGreater(wp_sum, 0.0)
        self.assertAlmostEqual(ip_sum, cap * ipen, places=9)

        # bonus=False (evaluation): shaping must be zero and rewards identical to baseline env.
        base_env = make_roll_env(Wire(list(self.wire)),
                                 **rp._env_kwargs(rp.preset_config("adr145"), False))
        eval_env = make_roll_env(Wire(list(self.wire)), **{
            **rp._env_kwargs(rp.preset_config("adr145"), False),
            "wall_pin_rate": rate, "idle_roll_penalty": ipen})
        try:
            base_env.reset()
            eval_env.reset()
            for r in self.rows[1:]:
                _, r1, d1, _, _ = base_env.step(r["action"])
                _, r2, d2, _, i2 = eval_env.step(r["action"])
                self.assertEqual(r1, r2)
                self.assertEqual(i2["wall_pin_penalty"], 0.0)
                self.assertEqual(i2["idle_roll_penalty"], 0.0)
                self.assertEqual(d1, d2)
        finally:
            base_env.close()
            eval_env.close()


def pen_sum_check(rows):
    return sum(float(r["info"].get("wall_pin_penalty", 0.0))
               + float(r["info"].get("idle_roll_penalty", 0.0)) for r in rows[1:])


class Adr145InitAndReplayOptimizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)

    def test_build_initial_model_weights_and_sha(self):
        cfg = rp.preset_config("adr145")
        model, _ = rp.build_initial_model(cfg)
        src = PPO.load(str(rp.ROOT / cfg.init_from), device="cpu")
        for (k1, p1), (k2, p2) in zip(model.policy.state_dict().items(),
                                      src.policy.state_dict().items()):
            self.assertEqual(k1, k2)
            self.assertTrue(torch.equal(p1, p2))
        self.assertEqual(model.num_timesteps, 0)
        self.assertEqual(model._n_updates, 0)
        self.assertEqual(len(model.policy.optimizer.state), 0)
        model.env.close()
        bad = replace(cfg, init_sha256="0" * 64)
        with self.assertRaises(RuntimeError):
            rp.build_initial_model(bad)

        c142 = rp.preset_config("adr142")
        m1, _ = rp.build_initial_model(c142)
        m2, _ = rp.build_roll_model(c142)
        for (k1, p1), (k2, p2) in zip(m1.policy.state_dict().items(),
                                      m2.policy.state_dict().items()):
            self.assertEqual(k1, k2)
            self.assertTrue(torch.equal(p1, p2))
        m1.env.close()
        m2.env.close()

    def test_real_tape_shaped_replay_and_optimize_gates(self):
        cfg = rp.preset_config("adr145")
        folder = ADR144 / "train19" / "0"
        orig_rows = rp.read_rows(folder / "train19.jsonl")
        wire_rows = rp.read_rows(folder / "train19.wire.jsonl")
        meta = json.loads((ADR144 / "train19.json").read_text(encoding="utf-8"))

        wire_obj = Wire(list(wire_rows))
        env = make_roll_env(wire_obj, **rp._env_kwargs(cfg, True))
        new_rows = []
        try:
            x0, info0 = env.reset()
            new_rows.append(dict(orig_rows[0], obs=x0.tolist(), reward=0.0, info=info0,
                                 seq=wire_obj.seq))
            for r in orig_rows[1:]:
                env.origin_native = True
                x, rew, done, trunc, info = env.step(r["action"])
                new_rows.append(dict(r, obs=x.tolist(), reward=rew, info=info,
                                     seq=wire_obj.seq))
        finally:
            env.close()

        # Pre-update model for ADR-144 train19 is train18.zip weights.
        pre_w = PPO.load(str(ADR144 / "train18.zip"), device="cpu").policy.state_dict()

        with tempfile.TemporaryDirectory() as tmp:
            folder_t = Path(tmp) / "redonly" / "train01" / "0"
            folder_t.mkdir(parents=True)
            (folder_t / "train01.wire.jsonl").write_bytes(
                (ADR144 / "train19" / "0" / "train19.wire.jsonl").read_bytes())
            with (folder_t / "train01.jsonl").open("w", encoding="utf8") as f:
                for row in new_rows:
                    f.write(json.dumps(row, allow_nan=False) + "\n")

            def fresh_pre():
                m, _ = rp.build_roll_model(cfg)
                m.policy.load_state_dict(pre_w)
                m.policy.mix, m.policy.roll_lambda = False, 0.0
                return m

            # Exercise the real run_single_episode offline branch (including its final
            # candidate/applied_bonus/score accounting asserts) on the shaped temp tape.
            m_single = fresh_pre()
            st_single, _, _ = rp.run_single_episode(
                Path(tmp) / "redonly", "train01", "redonly", m_single, int(meta["seed"]),
                True, False, False, cfg)
            self.assertAlmostEqual(st_single["score"] - st_single["survival"] - st_single["candidate"],
                                   -pen_sum_check(new_rows), delta=1e-4)
            m_single.env.close()

            def run_once():
                # DirectedBuffer.bind ties locks to the policy instance inside replay_episode,
                # so optimize must run on that exact same model instance (as verify_saved_dir).
                m = fresh_pre()
                stats, buf, _ = rp.replay_episode(
                    folder_t, "train01", m, int(meta["seed"]), False, True, True, cfg, 0.0)
                np.random.seed(int(meta["seed"]) + 1000)
                u = rp.optimize(m, buf, cfg, aux_budget=(0.0, 0.0))
                return m, stats, u

            m1, s1, u1 = run_once()
            m2, s2, u2 = run_once()
            pen_sum = sum(float(r["info"]["wall_pin_penalty"] + r["info"]["idle_roll_penalty"])
                          for r in new_rows[1:])
            pen_sum = pen_sum_check(new_rows)
            self.assertGreater(pen_sum, 1.0)
            self.assertAlmostEqual(
                s1["score"] - s1["survival"] - s1["candidate"], -pen_sum, delta=1e-5)
            self.assertEqual(s1, s2)
            self.assertLess(u1["kl"], rp.EPISODE_KL)
            self.assertEqual(u1, u2)
            for p1, p2 in zip(m1.policy.parameters(), m2.policy.parameters()):
                self.assertTrue(torch.equal(p1, p2))
            self.assertNotIn("aux_base_kl", u1)
            for m in (m1, m2):
                m.env.close()


class Adr145PlanPlumbingTests(unittest.TestCase):
    """Verify 16+2 plan loop and verify_saved_dir addressing with stubbed episode execution."""

    def test_run_plan_and_verify_saved_dir_16_plus_2(self):
        cfg = rp.preset_config("adr145")

        def fake_single(base, name, arm, model, seed, train, det, live, c):
            self.assertEqual(base, Path(base))
            self.assertFalse(det and name != "det1")
            self.assertEqual(cfg.episode_p_guide(name, train), 0.0)
            return dict(seconds=180.0, reason="timeout", damage=1.0, long_hits=0, requests=2,
                        starts=1, contacts=0, roll_hits=0, crossed=0, matched=0, effective=0,
                        native_effective=0, injected_effective=0,
                        locked=1, candidate=0.0, flags=[], rejected=[], max_dt_ms=60.0,
                        peak_stop_hits=0, changes=100, dominant=0.3,
                        wall={"moves": 100, "blocked": 0, "blocked_hits": 0,
                              "idle": 0, "peak": 0},
                        steps=100, score=17.0, survival=17.0), object(), base / name / "0"

        def fake_opt(model, buf, c, *, aux_budget=None, aux_samples=None):
            self.assertEqual(aux_budget, (0.0, 0.0))
            self.assertIsNone(aux_samples)
            with torch.no_grad():
                model.policy.action_net.bias[9:].add_(0.01)
            model.num_timesteps += 100
            return dict(base_kl=1e-4, kl=1e-4, move_delta=1e-3, roll_delta=1e-3,
                        value_delta=1e-3, batch_size=64, total_steps=model.num_timesteps,
                        optimizer_steps=1, roll_mean=0.2, roll_max=0.3,
                        value_loss=1.0, approx_kl=1e-4, clip_fraction=0.1, lr=2.5e-5)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(rp, "wait_ready", return_value=True), \
                mock.patch.object(rp, "run_single_episode", side_effect=fake_single), \
                mock.patch.object(rp, "optimize", side_effect=fake_opt):
            root = Path(tmp) / "run"
            rp.run_plan(root, cfg, live=True)
            self.assertEqual(rp.load_json(root / "setup.json"),
                             rp.plan_setup_dict(cfg, rp.FrozenBC().digest))
            base = root / "redonly"
            self.assertTrue((base / "train16.zip").exists())
            self.assertFalse((base / "det1.zip").exists())
            self.assertFalse((base / "sample1.zip").exists())
            sha16 = rp.sha256(base / "train16.zip")
            self.assertEqual(rp.load_json(base / "det1.json")["sha256"], sha16)
            self.assertEqual(rp.load_json(base / "sample1.json")["sha256"], sha16)

            # Read-only verification must recompute identical checkpoints across all 18 plan items.
            summary = rp.verify_saved_dir(root, cfg)
            self.assertEqual(summary, rp.load_json(root / "progress.json"))


if __name__ == "__main__":
    unittest.main()
