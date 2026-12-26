"""Offline tests for ADR-146 cross-potential x landing-safety reward shaping (stage 0)."""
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
from etg_gym.mpc import DIR, RADIUS
from etg_gym.roll_env import Wire, make_roll_env
from etg_gym.roll_guide import (CP_RISK_HORIZON, CP_SUB_T, CP_T_GRID, CP_W_TIME,
                               OVERLAP_R, T_INV, cross_potential_factor,
                               threat_bullets)
from etg_gym.roll_prediction import DISTANCES, HIGH, LOW, TIMES

R145_DIR = Path("artifacts/adr145_native_consolidation/train_20261225_134335/redonly")
R144_DIR = Path("artifacts/adr144_bullet_native_aux/train_20261225_122029/redonly")


def ref_cross_potential_factor(raw, m) -> float:
    """Independent reference implementation (explicit loop swept segments, mpc risk)."""
    room, pl = raw["room"], raw["player"]
    ox, oy = room["base_x"], room["base_y"]
    pos = np.array([pl["x"] - ox, pl["y"] - oy], dtype=float)
    items = raw["projectiles"]["items"]
    tb = threat_bullets(raw)

    c_cross = 0.0
    if tb:
        md = float("inf")
        for idx in tb:
            b = items[idx]
            bpos = np.array([b["x"] - ox, b["y"] - oy], dtype=float)
            bvel = np.array([b["vx"], b["vy"]], dtype=float)
            bthr = OVERLAP_R + b["radius"]
            ppath = np.array([np.clip(pos + DIR[m].astype(float) * float(np.interp(t, TIMES, DISTANCES)),
                                      LOW, HIGH) for t in CP_SUB_T])
            bpath = np.array([bpos + t * bvel for t in CP_SUB_T])
            seg_d = []
            for k in range(len(CP_SUB_T) - 1):
                rel0 = ppath[k] - bpath[k]
                drel = (ppath[k + 1] - ppath[k]) - (bpath[k + 1] - bpath[k])
                u = min(1.0, max(0.0, -float(np.dot(rel0, drel)) / max(float(np.dot(drel, drel)), 1e-12)))
                seg_d.append(float(np.linalg.norm(rel0 + u * drel)))
            md_b = min(seg_d)
            md = min(md, md_b - bthr)
        c_cross = float(np.clip(1.0 - md / 0.35, 0.0, 1.0))

    # mpc-style risk_roll_92 for direction m (t loop, independent of vectorized code)
    enemies = room.get("enemies") or []
    risk = 0.0
    for ti, t in enumerate(CP_T_GRID):
        ppos = np.clip(pos + DIR[m].astype(float) * float(np.interp(t, TIMES, DISTANCES)), LOW, HIGH)
        db = 0.0
        if t > T_INV + 1e-9:
            for b in items:
                fut = np.array([b["x"] - ox, b["y"] - oy]) + t * np.array([b["vx"], b["vy"]])
                gap = float(np.linalg.norm(ppos - fut)) - (RADIUS + b["radius"])
                db = max(db, min(1.0, max(0.0, 1.0 - gap / 0.75)))
        de = 0.0
        for e in enemies:
            fut = np.array([e["x"] - ox, e["y"] - oy]) + t * np.array([e.get("vx", 0.0), e.get("vy", 0.0)])
            gap = float(np.linalg.norm(ppos - fut)) - (RADIUS + (e.get("radius") or 0.38))
            de = max(de, min(1.0, max(0.0, 1.0 - gap / 1.1)))
        risk = max(risk, max(db, de) * float(CP_W_TIME[ti]))
    safe = max(0.0, 1.0 - risk / 0.5)
    return c_cross * safe


class Adr146ConfigTests(unittest.TestCase):
    def test_preset_plan_setup_and_legacy_isolation(self):
        cfg = rp.preset_config("adr146")
        self.assertEqual(cfg.train_episodes, 16)
        self.assertEqual(cfg.seed_offset, 18000)
        self.assertEqual(cfg.stages, ((0, 16, 0.0),))
        self.assertEqual(cfg.aux_stages, ((0, 16, 0.0, 0.0),))
        self.assertTrue(cfg.native_only_bonus and cfg.bullet_geometry)
        self.assertEqual(cfg.effective_bonus, 0.5)
        self.assertIsNone(cfg.effective_max_paid)
        self.assertEqual(cfg.roll_lambda, 0.0)
        self.assertEqual(cfg.attempt_bonus, 0.0)
        self.assertEqual(cfg.wall_pin_rate, 0.10)
        self.assertEqual(cfg.idle_roll_penalty, 0.005)
        self.assertEqual(cfg.idle_roll_max_count, 200)
        self.assertEqual(cfg.cross_potential_bonus, 0.5)
        self.assertEqual(cfg.cross_potential_max_paid, 10)
        self.assertEqual(cfg.init_sha256,
                         "9f482f03d705763ff21e16f6bbeb9654815ccb65881ed0ba552bc707439e4827")
        p_init = rp.ROOT / cfg.init_from
        self.assertTrue(p_init.is_file())
        self.assertEqual(rp.sha256(p_init), cfg.init_sha256)

        plan = list(cfg.plan())
        self.assertEqual(len(plan), 18)
        self.assertEqual([p[1] for p in plan],
                         [f"train{i:02d}" for i in range(1, 17)] + ["det1", "sample1"])
        self.assertEqual([(p[3], p[4]) for p in plan],
                         [(True, False)] * 16 + [(False, True), (False, False)])
        seeds = [p[2] for p in plan]
        self.assertEqual(len(set(seeds)), 18)
        # ADR-145 seeds are SEED+17000+i -> no overlap with ADR-146 SEED+18000+i
        self.assertTrue(set(seeds).isdisjoint(p[2] for p in rp.preset_config("adr145").plan()))
        for _, name, _, train, _ in plan:
            self.assertEqual(cfg.episode_p_guide(name, train), 0.0)
            self.assertEqual(cfg.episode_aux_budget(name, train), (0.0, 0.0))

        env_kw = rp._env_kwargs(cfg, True)
        self.assertEqual(env_kw["cross_potential_bonus"], 0.5)
        self.assertEqual(env_kw["cross_potential_max_paid"], 10)

        d = rp.plan_setup_dict(cfg, "bcsha")
        self.assertEqual(d["cross_potential_bonus"], 0.5)
        self.assertEqual(d["cross_potential_max_paid"], 10)
        self.assertEqual(d["init_sha256"], cfg.init_sha256)
        cc = d["cross_potential_constants"]
        self.assertEqual(cc["risk_horizon"], CP_RISK_HORIZON)
        np.testing.assert_allclose(cc["t_grid"], CP_T_GRID, rtol=0, atol=0)
        np.testing.assert_allclose(cc["w_time"], CP_W_TIME, rtol=0, atol=0)
        np.testing.assert_allclose(cc["sub_t"], CP_SUB_T, rtol=0, atol=0)
        sd = cfg.setup_dict()
        self.assertEqual(sd["cross_potential_bonus"], 0.5)

        for legacy in ("adr141", "adr142", "adr144", "adr145"):
            lc = rp.preset_config(legacy)
            self.assertEqual(lc.cross_potential_bonus, 0.0)
            self.assertEqual(lc.cross_potential_max_paid, 10)
            self.assertNotIn("cross_potential_bonus", rp.plan_setup_dict(lc, "bcsha"))
            self.assertNotIn("cross_potential_bonus", lc.setup_dict())
            self.assertEqual(rp._env_kwargs(lc, True)["cross_potential_bonus"], 0.0)

    def test_parameter_validation(self):
        for bad in (-0.1, float("nan"), float("inf"), 1.5):
            with self.assertRaises(ValueError):
                make_roll_env(Wire([]), cross_potential_bonus=bad)
        for bad in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                make_roll_env(Wire([]), cross_potential_max_paid=bad)
        for bad_m in (0, 9, -1, True, 1.5):
            with self.assertRaises(ValueError):
                cross_potential_factor({"player": {}, "room": {}, "projectiles": {}}, bad_m)


class Adr146FormulaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = rp.read_rows(R145_DIR / "train01" / "0" / "train01.jsonl")
        cls.t15 = rp.read_rows(R144_DIR / "train15" / "0" / "train15.jsonl")

    def test_matches_independent_reference(self):
        checked = 0
        for rows in (self.rows, self.t15):
            starts = [k for k in range(1, len(rows)) if rows[k]["info"]["roll_started"]]
            for k in starts:
                raw = rows[k]["raw"]
                m = int(rows[k]["action"][0])
                got = cross_potential_factor(raw, m)
                exp = ref_cross_potential_factor(raw, m)
                self.assertAlmostEqual(got, exp, places=11)
                self.assertGreaterEqual(got, 0.0)
                self.assertLessEqual(got, 1.0)
                self.assertIs(type(got), float)
                checked += 1
        self.assertGreater(checked, 200)

    def test_no_threat_bullets_yields_zero(self):
        raw = json.loads(json.dumps(self.rows[200]["raw"]))
        raw["projectiles"]["items"] = []
        raw["projectiles"]["enemy"] = 0
        for m in range(1, 9):
            self.assertEqual(cross_potential_factor(raw, m), 0.0)


class Adr146EnvTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cfg145 = rp.preset_config("adr145")
        cls.cfg146 = rp.preset_config("adr146")
        name = "train01"
        cls.rows = rp.read_rows(R145_DIR / name / "0" / f"{name}.jsonl")
        cls.wire = rp.read_rows(R145_DIR / name / "0" / f"{name}.wire.jsonl")

    def _replay(self, cfg, bonus, extra_env=None, force_non_native=False):
        kw = dict(rp._env_kwargs(cfg, bonus))
        if extra_env:
            kw.update(extra_env)
        env = make_roll_env(Wire(list(self.wire)), **kw)
        out = []
        try:
            env.reset()
            for r in self.rows[1:]:
                env.origin_native = False if force_non_native else True
                x, rew, done, trunc, info = env.step(r["action"])
                out.append((x, rew, done, trunc, info, env.last_raw,
                            env._cp_paid_count, env._roll_native))
                if done:
                    break
        finally:
            env.close()
        return out

    def test_default_zero_byte_identical_and_no_info_key(self):
        out = self._replay(self.cfg145, True)
        self.assertEqual(len(out), len(self.rows) - 1)
        for (x, rew, done, trunc, info, raw, cp_cnt, _), r in zip(out, self.rows[1:]):
            self.assertEqual(info, r["info"])
            self.assertEqual(rew, r["reward"])
            self.assertNotIn("cross_potential_bonus", info)
            np.testing.assert_array_equal(x, np.asarray(r["obs"], dtype=np.float32))
        self.assertTrue(all(o[6] == 0 for o in out))

    def test_enabled_formula_gates_obs_unchanged_and_reward_delta(self):
        base = self._replay(self.cfg145, True)
        shaped = self._replay(self.cfg146, True)
        self.assertEqual(len(shaped), len(base))
        cp_sum = 0.0
        n_paid = 0
        prev_cnt = 0
        for (xb, rb, db, _, ib, raw_b, _, _), (x, rew, done, _, info, raw, cp_cnt, native_flag) \
                in zip(base, shaped):
            np.testing.assert_array_equal(x, xb)
            self.assertEqual(done, db)
            self.assertEqual(info["wall_pin_penalty"], ib["wall_pin_penalty"])
            self.assertEqual(info["idle_roll_penalty"], ib["idle_roll_penalty"])
            self.assertEqual(info["applied_bonus"], ib["applied_bonus"])
            self.assertIn("cross_potential_bonus", info)
            cp = info["cross_potential_bonus"]
            self.assertIs(type(cp), float)
            self.assertAlmostEqual((rew - rb), cp, places=9)
            ev = raw.get("events", {}).get("roll") or {}
            eligible = (info["roll_started"] and native_flag
                        and ev.get("vulnerable") is True and ev.get("threats", 0) > 0)
            if cp > 0.0:
                self.assertTrue(eligible)
                self.assertEqual(cp_cnt, prev_cnt + 1)
                self.assertLessEqual(cp, 0.5 + 1e-12)
                expected = 0.5 * cross_potential_factor(raw, int(info["effective_move"]))
                self.assertAlmostEqual(cp, expected, places=12)
                n_paid += 1
            else:
                self.assertEqual(cp_cnt, prev_cnt)
                self.assertEqual(cp, 0.0)
                if eligible and prev_cnt < self.cfg146.cross_potential_max_paid:
                    self.assertLessEqual(
                        0.5 * cross_potential_factor(raw, int(info["effective_move"])), 1e-6)
            prev_cnt = cp_cnt
            cp_sum += cp
        self.assertEqual(n_paid, out_count_paid(shaped))
        self.assertGreater(cp_sum, 0.0)  # train01 pays 0.4604 under corrected coordinates
        self.assertLessEqual(cp_sum, self.cfg146.cross_potential_max_paid * 0.5 + 1e-9)
        self.assertLessEqual(shaped[-1][6], self.cfg146.cross_potential_max_paid)

    def test_eval_bonus_false_and_non_native_are_zero(self):
        base_eval = self._replay(self.cfg145, False)
        eval_env_out = self._replay(self.cfg146, False)
        for (xb, rb, db, _, ib, _, _, _), (x, r, d, _, info, _, cp_cnt, _) \
                in zip(base_eval, eval_env_out):
            self.assertEqual(r, rb)
            self.assertEqual(d, db)
            self.assertEqual(info["cross_potential_bonus"], 0.0)
            self.assertEqual(cp_cnt, 0)
            np.testing.assert_array_equal(x, xb)

        non_native = self._replay(self.cfg146, True, force_non_native=True)
        self.assertGreater(sum(o[4]["idle_roll_penalty"] > 0 for o in non_native), 0)
        for (_, _, _, _, _, _, _, _), (_, _, _, _, info, _, cp_cnt, _) \
                in zip(base_eval, non_native):
            # cross-potential reward must never pay on non-native rolls
            self.assertEqual(info["cross_potential_bonus"], 0.0)
            self.assertEqual(cp_cnt, 0)
            self.assertEqual(info["applied_bonus"], 0.0)

    def test_cap_exact_on_adr144_c_train23(self):
        name = "train23"
        rows = rp.read_rows(R144_DIR / name / "0" / f"{name}.jsonl")
        wire = rp.read_rows(R144_DIR / name / "0" / f"{name}.wire.jsonl")

        def run_with_cap(cap):
            cfg = replace(self.cfg146, cross_potential_max_paid=cap)
            env = make_roll_env(Wire(list(wire)), **rp._env_kwargs(cfg, True))
            cps = []
            try:
                env.reset()
                for r in rows[1:]:
                    env.origin_native = True
                    _, rew, done, _, info = env.step(r["action"])
                    cps.append(info["cross_potential_bonus"])
                    if done:
                        break
                final_count = env._cp_paid_count
            finally:
                env.close()
            return cps, final_count

        uncapped, cnt_unc = run_with_cap(100)
        cap2, cnt_2 = run_with_cap(2)
        self.assertGreaterEqual(sum(v > 0 for v in uncapped), 3)
        self.assertEqual(cnt_unc, sum(v > 0 for v in uncapped))
        self.assertEqual(cnt_2, 2)
        self.assertEqual(sum(v > 0 for v in cap2), 2)
        self.assertLessEqual(sum(cap2), 1.0 + 1e-12)
        self.assertLessEqual(sum(cap2), 1.0 + 1e-12)


def out_count_paid(out):
    return sum(1 for o in out if o[4]["cross_potential_bonus"] > 0.0)


class Adr146InitAndIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)

    def test_build_initial_model_weights_and_sha(self):
        cfg = rp.preset_config("adr146")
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

    def test_real_run_single_episode_replay_optimize_accounting(self):
        cfg = rp.preset_config("adr146")
        name = "train01"
        folder = R145_DIR / name / "0"
        orig_rows = rp.read_rows(folder / f"{name}.jsonl")
        wire_rows = rp.read_rows(folder / f"{name}.wire.jsonl")
        meta = json.loads((R145_DIR / f"{name}.json").read_text(encoding="utf-8"))

        env = make_roll_env(Wire(list(wire_rows)), **rp._env_kwargs(cfg, True))
        new_rows = []
        try:
            x0, info0 = env.reset()
            new_rows.append(dict(orig_rows[0], obs=x0.tolist(), reward=0.0, info=info0))
            for r in orig_rows[1:]:
                env.origin_native = True
                x, rew, done, trunc, info = env.step(r["action"])
                new_rows.append(dict(r, obs=x.tolist(), reward=rew, info=info))
        finally:
            env.close()

        cp_sum = sum(float(r["info"]["cross_potential_bonus"]) for r in new_rows[1:])
        self.assertAlmostEqual(cp_sum, 0.4603847184080207, places=9)
        # ADR-145 train01 was generated from ADR-145's init_from (ADR-144 train24.zip):
        cfg145 = rp.preset_config("adr145")
        pre_w145 = PPO.load(str(rp.ROOT / cfg145.init_from), device="cpu")
        pre_state = pre_w145.policy.state_dict()

        with tempfile.TemporaryDirectory() as tmp:
            folder_t = Path(tmp) / "redonly" / name / "0"
            folder_t.mkdir(parents=True)
            (folder_t / f"{name}.wire.jsonl").write_bytes(
                (folder / f"{name}.wire.jsonl").read_bytes())
            with (folder_t / f"{name}.jsonl").open("w", encoding="utf8") as f:
                for row in new_rows:
                    f.write(json.dumps(row, allow_nan=False) + "\n")

            def fresh_pre():
                m, _ = rp.build_roll_model(cfg)
                m.policy.load_state_dict(pre_state)
                m.policy.mix, m.policy.roll_lambda = False, 0.0
                return m

            m_single = fresh_pre()
            st_single, _, _ = rp.run_single_episode(
                Path(tmp) / "redonly", name, "redonly", m_single, int(meta["seed"]),
                True, False, False, cfg)
            self.assertAlmostEqual(st_single["cross_potential_paid"], round(cp_sum, 6), places=5)
            self.assertAlmostEqual(
                st_single["score"] - st_single["survival"] - st_single["candidate"]
                - st_single["cross_potential_paid"],
                -sum(float(r["info"]["wall_pin_penalty"] + r["info"]["idle_roll_penalty"])
                     for r in new_rows[1:]),
                delta=1e-4)
            m_single.env.close()

            def run_once():
                m = fresh_pre()
                stats, buf, _ = rp.replay_episode(
                    folder_t, name, m, int(meta["seed"]), False, True, True, cfg, 0.0)
                self.assertAlmostEqual(stats["cross_potential_paid"], round(cp_sum, 6), places=5)
                np.random.seed(int(meta["seed"]) + 1000)
                u = rp.optimize(m, buf, cfg, aux_budget=(0.0, 0.0))
                return m, stats, u

            m1, s1, u1 = run_once()
            m2, s2, u2 = run_once()
            self.assertEqual(s1, s2)
            self.assertEqual(u1, u2)
            self.assertLess(u1["kl"], rp.EPISODE_KL)
            self.assertNotIn("aux_base_kl", u1)
            for p1, p2 in zip(m1.policy.parameters(), m2.policy.parameters()):
                self.assertTrue(torch.equal(p1, p2))
            for m in (m1, m2):
                m.env.close()


class Adr146PlanPlumbingTests(unittest.TestCase):
    def test_run_plan_and_verify_saved_dir_16_plus_2(self):
        cfg = rp.preset_config("adr146")

        def fake_single(base, name, arm, model, seed, train, det, live, c):
            self.assertEqual(cfg.episode_p_guide(name, train), 0.0)
            cp_paid = 0.5 if train and name in ("train01", "train09") else 0.0
            d = dict(seconds=180.0, reason="timeout", damage=1.0, long_hits=0, requests=2,
                     starts=2, contacts=0, roll_hits=0, crossed=0, matched=0, effective=0,
                     native_effective=1 if train and name == "train01" else 0,
                     injected_effective=0,
                     locked=1, candidate=0.5 if train and name == "train01" else 0.0,
                     flags=[], rejected=[], max_dt_ms=60.0,
                     peak_stop_hits=0, changes=100, dominant=0.3,
                     wall={"moves": 100, "blocked": 0, "blocked_hits": 0,
                           "idle": 0, "peak": 0},
                     steps=100, score=17.5 + cp_paid, survival=17.0)
            d["cross_potential_paid"] = cp_paid
            return d, object(), base / name / "0"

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
            root = Path(tmp) / "run_adr146"
            rp.run_plan(root, cfg, live=True)
            setup = rp.load_json(root / "setup.json")
            self.assertEqual(setup, rp.plan_setup_dict(cfg, rp.FrozenBC().digest))
            self.assertEqual(setup["cross_potential_bonus"], 0.5)
            base = root / "redonly"
            self.assertTrue((base / "train16.zip").exists())
            self.assertFalse((base / "det1.zip").exists())
            self.assertFalse((base / "sample1.zip").exists())
            sha16 = rp.sha256(base / "train16.zip")
            self.assertEqual(rp.load_json(base / "det1.json")["sha256"], sha16)
            self.assertEqual(rp.load_json(base / "sample1.json")["sha256"], sha16)
            summary = rp.verify_saved_dir(root, cfg)
            self.assertEqual(summary, rp.load_json(root / "progress.json"))


if __name__ == "__main__":
    unittest.main()
