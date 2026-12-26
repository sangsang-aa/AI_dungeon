"""Unit tests for ADR-141 geometric roll guide and guided_decide (pure offline)."""
import sys
import unittest
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "python"), str(ROOT / "scripts")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import adr135_ppo as joint
import adr141_guided_roll as g
import adr141_guided_short as short141
from etg_gym.mpc import DIR
from etg_gym.roll_guide import (MAX_WALL_CLIP_LOSS, POST_MAX_T, choose_guided,
                               score_rolls, threat_bullets)
from etg_gym.roll_prediction import DISTANCES, HIGH, LOW, TIMES


def make_raw(bullets=(), enemies=(), **pkw):
    player = dict(x=273.0, y=16.0, dodge_cd=0.0, rolling=False, invuln=False)
    player.update(pkw)
    return {
        "player": player,
        "room": {"base_x": 263, "base_y": 6, "fixed": True, "dims_x": 20, "dims_y": 20,
                 "enemies": [{"x": float(e[0]), "y": float(e[1])} for e in enemies]},
        "projectiles": {"items": [dict(x=float(b[0]), y=float(b[1]), vx=float(b[2]),
                                      vy=float(b[3]), radius=float(b[4] if len(b) > 4 else 0.15))
                                 for b in bullets]},
    }


# Threatening bullet: at (272.0, 16.15) moving right at 8 tiles/s -> good_match directions {7, 8}.
GOOD_MATCH_BULLET = [(272.0, 16.15, 8.0, 0.0)]


def landing_xy(m):
    pos = np.array([273.0 - 263, 16.0 - 6])
    d_end = float(np.interp(POST_MAX_T, TIMES, DISTANCES))
    end = np.clip(pos + DIR[m] * d_end, LOW, HIGH)
    return float(end[0] + 263), float(end[1] + 6)


class ThreatBulletsTest(unittest.TestCase):
    def test_approaching_vs_receding(self):
        raw = make_raw(bullets=[(274.0, 16.0, -5.0, 0.0), (274.0, 16.0, 5.0, 0.0),
                                (275.0, 16.0, -5.0, 0.0)])
        # Bullet 2 is at dx=2, arrives after 0.4s threshold? half=0.41 -> enter at 1.59/5=0.318s <=0.4.
        # Use a clearly late bullet instead:
        raw = make_raw(bullets=[(274.0, 16.0, -5.0, 0.0), (274.0, 16.0, 5.0, 0.0),
                                (275.0, 16.0, -5.0, 0.0), (273.0, 16.0, 0.0, 0.0)])
        idx = threat_bullets(raw)
        self.assertIn(0, idx)
        self.assertNotIn(1, idx)  # receding: x*vx > 0
        self.assertNotIn(3, idx)  # stationary: x*vx + y*vy == 0 not < 0

    def test_outside_horizon_excluded(self):
        raw = make_raw(bullets=[(278.0, 16.0, -5.0, 0.0)])  # enter t=(5-0.41)/5=0.918s > 0.4s
        self.assertEqual(threat_bullets(raw), [])

    def test_close_static_xy_slab_with_velocity(self):
        # Perpendicular motion within half width still hits slab (C# allows one axis |pos|<=half).
        raw = make_raw(bullets=[(273.1, 16.0, 0.0, 5.0)])
        # x*vx + y*vy = 0 -> excluded; move bullet slightly above with vy<0
        raw2 = make_raw(bullets=[(273.1, 17.0, 0.0, -5.0)])
        self.assertEqual(threat_bullets(raw), [])
        self.assertEqual(threat_bullets(raw2), [0])


class ScoreRollsTest(unittest.TestCase):
    def test_good_match_labels_and_fields(self):
        raw = make_raw(bullets=GOOD_MATCH_BULLET)
        sc = score_rolls(raw)
        self.assertEqual(sorted(sc), list(range(1, 9)))
        self.assertEqual({m for m, s in sc.items() if s["good_match"]}, {7, 8})
        for m, s in sc.items():
            expected_gm = s["matched"] and not s["post_hit"] and s["wall_loss"] <= MAX_WALL_CLIP_LOSS
            self.assertEqual(s["good_match"], expected_gm)

    def test_landing_enemy_excluded(self):
        e7 = landing_xy(7)
        e8 = landing_xy(8)
        sc = score_rolls(make_raw(bullets=GOOD_MATCH_BULLET, enemies=[e7]))
        self.assertFalse(sc[7]["good_match"])
        self.assertTrue(sc[7]["post_hit"])
        self.assertTrue(sc[8]["good_match"])
        # Both match directions land next to an enemy -> no good_match left.
        raw2 = make_raw(bullets=GOOD_MATCH_BULLET, enemies=[e7, e8])
        sc2 = score_rolls(raw2)
        self.assertFalse(any(s["good_match"] for s in sc2.values()))

    def test_wall_clip_loss(self):
        # Player very close to right wall: rolling right is heavily clipped.
        raw = make_raw(bullets=GOOD_MATCH_BULLET, x=263.0 + 18.5)
        sc = score_rolls(raw)
        self.assertGreater(sc[3]["wall_loss"], MAX_WALL_CLIP_LOSS)
        self.assertFalse(sc[3]["good_match"])

    def test_empty_bullets_and_nonfixed_room(self):
        sc = score_rolls(make_raw())
        self.assertFalse(any(s["matched"] for s in sc.values()))
        bad = make_raw(bullets=GOOD_MATCH_BULLET)
        bad["room"]["fixed"] = False
        with self.assertRaises(ValueError):
            score_rolls(bad)


class ChooseGuidedTest(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)

    def test_no_threat_returns_none_without_rng_draws(self):
        raw = make_raw(bullets=[(278.0, 16.0, 5.0, 0.0)])
        torch.manual_seed(123)
        before = torch.get_rng_state().clone()
        self.assertIsNone(choose_guided(raw, 0))
        self.assertTrue(torch.equal(before, torch.get_rng_state()))

    def test_state_gates_return_none(self):
        raw = make_raw(bullets=GOOD_MATCH_BULLET)
        self.assertIsNone(choose_guided(raw, 3))  # locked
        self.assertIsNone(choose_guided(make_raw(bullets=GOOD_MATCH_BULLET, dodge_cd=0.2), 0))
        self.assertIsNone(choose_guided(make_raw(bullets=GOOD_MATCH_BULLET, rolling=True), 0))
        self.assertIsNone(choose_guided(make_raw(bullets=GOOD_MATCH_BULLET, invuln=True), 0))

    def test_good_match_uniform_pick(self):
        raw = make_raw(bullets=GOOD_MATCH_BULLET)
        seen = set()
        for seed in range(30):
            torch.manual_seed(seed)
            m, b, tag = choose_guided(raw, 0)
            self.assertIn(m, (7, 8))
            self.assertEqual((b, tag), (1, "match"))
            seen.add(m)
        self.assertEqual(seen, {7, 8})

    def test_no_good_match_fallback_off_by_default(self):
        e7, e8 = landing_xy(7), landing_xy(8)
        raw = make_raw(bullets=GOOD_MATCH_BULLET, enemies=[e7, e8])
        for seed in range(10):
            torch.manual_seed(seed)
            self.assertIsNone(choose_guided(raw, 0))
            self.assertIsNone(choose_guided(raw, 0, fallback_avoid_prob=0.0))

    def test_invalid_params(self):
        with self.assertRaises(ValueError):
            choose_guided(make_raw(), 0, guide_mode="other")
        with self.assertRaises(ValueError):
            choose_guided(make_raw(), 9)


class GuidedDecideTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.model, cls.bc, _ = joint.initialize(directed=True, landing=True)

    @classmethod
    def tearDownClass(cls):
        if cls.model.env is not None:
            cls.model.env.close()

    def test_p0_identical_to_native_decision_including_rng(self):
        raw = make_raw(bullets=GOOD_MATCH_BULLET)
        x = np.random.RandomState(0).rand(9, 68).astype(np.float32)
        for lock in (0, 3):
            torch.manual_seed(777)
            with joint.sampling(self.model.policy, True, 0.0):
                a1, v1, l1 = g.guided_decide(self.model, x, False, lock, raw, 0.0)
            state1 = torch.get_rng_state().clone()
            torch.manual_seed(777)
            with joint.sampling(self.model.policy, True, 0.0):
                a2, v2, l2 = joint.decision(self.model, x, False, lock)
            self.assertEqual((a1, v1, l1), (a2, v2, l2))
            self.assertTrue(torch.equal(state1, torch.get_rng_state()))

    def test_guided_actions_pass_verify_distribution_and_respect_lock(self):
        raw = make_raw(bullets=GOOD_MATCH_BULLET)
        rng = np.random.RandomState(1)
        xs = rng.rand(12, 9, 68).astype(np.float32)
        acts, trace = [], []
        torch.manual_seed(99)
        with joint.sampling(self.model.policy, True, 0.0):
            for i in range(12):
                a, v, lp = g.guided_decide(self.model, xs[i], False, 0, raw, 1.0, trace=trace)
                acts.append((a, v, lp))
        self.assertTrue(all(t == "match" for t in trace))
        self.assertTrue(all(a[0] in (7, 8) and a[1] == 1 for a, _, _ in acts))
        a_t = torch.tensor([a for a, _, _ in acts])
        rows = [dict()] + [dict(logp=lp, value=v) for _, v, lp in acts]
        err = joint.verify_distribution(self.model.policy, torch.from_numpy(xs), a_t,
                                        True, rows, torch.zeros(12, dtype=torch.long),
                                        roll_lambda=0.0)
        self.assertLess(err, 1e-5)

    def test_locked_frame_falls_back_to_locked_policy_action(self):
        raw = make_raw(bullets=GOOD_MATCH_BULLET)
        x = np.zeros((9, 68), dtype=np.float32)
        torch.manual_seed(5)
        with joint.sampling(self.model.policy, True, 0.0):
            a, _, _ = g.guided_decide(self.model, x, False, 5, raw, 1.0)
        self.assertEqual(a[0], 5)
        self.assertEqual(a[1], 0)

    def test_invalid_p_guide(self):
        with self.assertRaises(ValueError):
            g.guided_decide(self.model, np.zeros((9, 68), np.float32), False, 0,
                            make_raw(), -0.1)


class ScheduleAndWiringTest(unittest.TestCase):
    def test_anneal_schedule(self):
        self.assertEqual([short141.schedule(i) for i in (0, 7, 8, 15, 16, 23)],
                         [0.8, 0.8, 0.4, 0.4, 0.0, 0.0])
        for bad in (-1, 24, 1.5):
            with self.assertRaises(ValueError):
                short141.schedule(bad)
        self.assertEqual(short141.episode_params("det1", False), 0.0)
        self.assertEqual(short141.episode_params("sample1", False), 0.0)
        self.assertEqual(short141.episode_params("train09", True), 0.4)

    def test_r1_defaults_in_modules(self):
        self.assertEqual(joint.arena.__kwdefaults__["attempt_bonus"], 0.0)
        self.assertEqual(short141.schedule(16), 0.0)
        self.assertEqual(g.FALLBACK_AVOID_PROB, 0.0)
        self.assertEqual(g.STAGE1_P_GUIDE, 0.8)


if __name__ == "__main__":
    unittest.main()
