"""ADR-140: attempt credit gating, roll explore mixture consistency, anneal schedule."""
import math
import sys
import unittest
from pathlib import Path

import gymnasium as gym
import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.dodge import BONUS, MAX_PAID, DodgeTracker
from etg_gym.horizon import HorizonArena
from etg_gym.mpc import WIDTH
from etg_gym.outcome import HORIZON, outcome_step
from scripts import adr135_ppo as joint
from scripts import adr139_two_red_short as old_short
from scripts import adr140_roll_explore_short as short

OK = outcome_step(0., .1, 3., 3., False)
HIT = outcome_step(0., .1, 3., 2.5, False)


def frame(i, t, rolling, vulnerable=True, threats=0, crossed=False, matched=False,
          contact=False, ack=4):
    return dict(events=dict(roll=dict(id=i, vulnerable=vulnerable, threats=threats,
                                      crossed=crossed, matched=matched, contact=contact)),
                time=t, reset_ack_seq=ack,
                player=dict(rolling=rolling, invuln=bool(rolling and not vulnerable)))


def clean_reset():
    return frame(0, 0., False, vulnerable=False, threats=0)


class AttemptBonusTests(unittest.TestCase):
    def test_default_is_zero_and_legacy_values(self):
        self.assertEqual(joint.arena.__kwdefaults__["attempt_bonus"], 0.0)
        self.assertEqual(HorizonArena.__init__.__kwdefaults__["attempt_bonus"], 0.0)
        for bad in (-0.01, 0.10001, float("nan"), float("inf"), True, "0.02"):
            with self.assertRaises(ValueError, msg=bad):
                DodgeTracker(clean_reset(), attempt_bonus=bad)
        tracker = DodgeTracker(clean_reset())
        out = tracker.step(frame(1, .1, True, threats=3), OK)
        self.assertEqual(out.attempt_bonus, 0.0)
        self.assertEqual(out.candidate_bonus, 0.0)
        self.assertEqual(tracker.attempts_paid, 0)

    def test_paid_at_start_when_threat_and_vulnerable_even_if_later_hit(self):
        tracker = DodgeTracker(clean_reset(), attempt_bonus=0.02)
        start = tracker.step(frame(1, .1, True, vulnerable=True, threats=3), OK)
        self.assertFalse(start.effective)
        self.assertTrue(math.isclose(start.attempt_bonus, 0.02, abs_tol=1e-12))
        self.assertTrue(math.isclose(start.candidate_bonus, 0.02, abs_tol=1e-12))
        self.assertTrue(math.isclose(start.training_reward(OK, enabled=True),
                                     OK.reward + 0.02, abs_tol=1e-12))
        self.assertEqual(start.training_reward(OK, enabled=False), OK.reward)
        # Failing the roll later does not claw back the attempt credit; loss still bites.
        later = tracker.step(frame(1, .3, True, vulnerable=True, threats=3, crossed=True),
                             HIT)
        self.assertFalse(later.effective)
        self.assertEqual(later.attempt_bonus, 0.)
        self.assertEqual(tracker.attempts_paid, 1)
        # The HP loss itself (-0.5) dwarfs the 0.02 attempt credit: cannot farm for profit.
        step_net = (HIT.reward + 0.02) - (OK.reward + 0.02)
        self.assertLess(step_net, 0.)

    def test_not_paid_without_threat_or_when_invulnerable(self):
        for kwargs in (dict(vulnerable=True, threats=0), dict(vulnerable=False, threats=3)):
            with self.subTest(kwargs=kwargs):
                tracker = DodgeTracker(clean_reset(), attempt_bonus=0.02)
                out = tracker.step(frame(1, .1, True, crossed=False, matched=False, **kwargs), OK)
                self.assertEqual(out.attempt_bonus, 0.)
                self.assertEqual(out.candidate_bonus, 0.)
                self.assertEqual(tracker.attempts_paid, 0)

    def _clean_roll(self, tracker, tid, t0):
        out = []
        out.append(tracker.step(frame(tid, t0, True, threats=2), OK))
        out.append(tracker.step(frame(tid, t0 + .2, True, threats=2, crossed=True, matched=True), OK))
        out.append(tracker.step(frame(tid, t0 + .75, False, threats=2, crossed=True, matched=True), OK))
        out.append(tracker.step(frame(tid, t0 + .90, False, threats=2, crossed=True, matched=True), OK))
        out.append(tracker.step(frame(tid, t0 + .96, False, threats=2, crossed=True, matched=True), OK))
        return out

    def test_caps_for_attempt_and_effective_are_independent(self):
        # 6 threat rolls that never match: attempt pays 5 times, effective 0 times.
        tracker = DodgeTracker(clean_reset(), attempt_bonus=0.02)
        attempt_sum = 0.
        for k in range(6):
            rows = [tracker.step(frame(k + 1, 1 + k, True, threats=2), OK)]
            rows += [tracker.step(frame(k + 1, 1 + k + .2, False, threats=2), OK)]
            attempt_sum += sum(r.attempt_bonus for r in rows)
        self.assertTrue(math.isclose(attempt_sum, 5 * .02, abs_tol=1e-12))
        self.assertEqual(tracker.attempts_paid, 5)
        self.assertEqual(tracker.effective, 0)

        # 6 fully effective rolls under threat: both caps pay 5 times independently.
        tracker2 = DodgeTracker(clean_reset(), attempt_bonus=0.02)
        total_candidate = 0.
        total_attempt = 0.
        eff_flags = 0
        for k in range(6):
            rows = self._clean_roll(tracker2, k + 1, 1. + 2 * k)
            total_candidate += sum(r.candidate_bonus for r in rows)
            total_attempt += sum(r.attempt_bonus for r in rows)
            eff_flags += sum(r.effective for r in rows)
        self.assertEqual(eff_flags, 6)
        self.assertTrue(math.isclose(total_attempt, 5 * .02, abs_tol=1e-12))
        self.assertTrue(math.isclose(total_candidate, 10 * .02, abs_tol=1e-12))

    def test_attempt_does_not_break_landing_verification(self):
        tracker = DodgeTracker(clean_reset(), attempt_bonus=0.02)
        rows = self._clean_roll(tracker, 1, 0.1)
        self.assertEqual([i for i, r in enumerate(rows) if r.effective], [4])
        self.assertTrue(math.isclose(rows[4].candidate_bonus, BONUS, abs_tol=1e-12))
        self.assertEqual(rows[4].attempt_bonus, 0.)


class _TinyEnv(gym.Env):
    def __init__(self):
        self.observation_space = gym.spaces.Box(np.zeros((9, WIDTH), np.float32),
                                                np.ones((9, WIDTH), np.float32), dtype=np.float32)
        self.action_space = gym.spaces.MultiDiscrete([9, 2])
        self.game = type("G", (), {"directed_only": False})()


class HorizonValidationTests(unittest.TestCase):
    def test_invalid_attempt_bonus_rejected(self):
        for bad in (-0.01, 0.5, float("nan"), "0.02"):
            with self.assertRaises(ValueError, msg=bad):
                HorizonArena(_TinyEnv(), rolls=True, bonus=True, attempt_bonus=bad)
        ok = HorizonArena(_TinyEnv(), rolls=True, bonus=True, attempt_bonus=.02)
        self.assertEqual(ok.attempt_bonus, .02)
        self.assertEqual(HorizonArena(_TinyEnv(), rolls=True, bonus=True).attempt_bonus, 0.0)


class RollExploreMixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.set_num_threads(1)
        cls.model, cls.bc, _ = joint.initialize(directed=True, landing=True)
        cls.policy = cls.model.policy
        cls.policy.set_training_mode(False)
        rng = np.random.default_rng(140)
        obs_space = cls.model.observation_space
        cls.x = np.stack([obs_space.sample() for _ in range(96)]).astype(np.float32)
        cls.locks = np.array([0 if i % 4 else 3 for i in range(len(cls.x))], dtype=np.int64)

    def test_zero_lambda_matches_legacy(self):
        x = torch.from_numpy(self.x)
        m0, r0 = joint.probabilities(self.policy, x, True, 0.0)
        m1, r1 = joint.probabilities(self.policy, x, True)
        torch.testing.assert_close(m0, m1, rtol=0, atol=0)
        torch.testing.assert_close(r0, r1, rtol=0, atol=0)
        base_actions = np.array([[l if l else 2, 0] for l in self.locks], dtype=np.int64)
        with joint.sampling(self.policy, True, 0.0), self.policy.locked(self.locks):
            v0, lp0, e0 = self.policy.evaluate_actions(x, torch.tensor(base_actions))
        self.assertTrue(np.isfinite(lp0.detach().numpy()).all())

    def test_explore_lambda_keeps_move_and_raises_roll(self):
        x = torch.from_numpy(self.x)
        # Distribution consistency check via verify_distribution (raises if mismatch).
        for lam in (0.2, 0.1):
            actions = np.array([[l if l else 2, 0] for l in self.locks], dtype=np.int64)
            actions[:, 1] = [0 if l else i % 2 for i, l in enumerate(self.locks)]
            err = joint.verify_distribution(self.policy, x, torch.tensor(actions), True,
                                            locks=self.locks, roll_lambda=lam)
            self.assertLess(err, 1e-5)
        # Same RNG seed: move samples are identical between roll_lambda=0 and roll_lambda=.2;
        # roll probability on unlocked frames rises strongly.
        draws = {}
        for lam in (0.0, 0.2):
            torch.manual_seed(777)
            out = []
            with joint.sampling(self.policy, True, lam), self.policy.locked(np.zeros(64, dtype=np.int64)):
                dist = self.policy.get_distribution(torch.from_numpy(self.x[:64]))
                for _ in range(200):
                    out.append(dist.sample().numpy())
            draws[lam] = np.concatenate(out, axis=0)
        self.assertTrue(np.array_equal(draws[0.0][:, 0], draws[0.2][:, 0]))
        rate0 = draws[0.0][:, 1].mean()
        rate2 = draws[0.2][:, 1].mean()
        self.assertLess(rate0, 0.05)
        self.assertGreater(rate2, 0.06)
        self.assertLess(rate2, 0.25)
        # KL gate helper path (optimize's probability helper) must reflect explored roll dist.
        m, r = joint.probabilities(self.policy, x[:8], True, roll_lambda=0.2)
        self.assertEqual(r.shape, (8, 9, 2))
        self.assertTrue(np.allclose(r.sum(-1).numpy(), 1.0, atol=1e-6))

    def test_invalid_lambda_rejected(self):
        x = torch.from_numpy(self.x[:4])
        for bad in (-0.01, 1.0, 1.5):
            with self.assertRaises(ValueError):
                joint.probabilities(self.policy, x, True, roll_lambda=bad)
            with self.assertRaises(ValueError):
                with joint.sampling(self.policy, True, roll_lambda=bad):
                    pass

    def test_non_landing_head_rejected_by_roll_lambda_hook(self):
        dummy = type("P", (), {"action_net": torch.nn.Linear(4, 11)})()
        with joint.sampling(dummy, True, roll_lambda=0.2):
            with self.assertRaises(ValueError):
                dummy.action_net(torch.zeros(2, 4))


class ScheduleAndSummaryTests(unittest.TestCase):
    def test_schedule_stages_and_bounds(self):
        for i in range(8):
            self.assertEqual(short.schedule(i), (.02, .2))
        for i in range(8, 16):
            self.assertEqual(short.schedule(i), (.01, .1))
        for i in range(16, 24):
            self.assertEqual(short.schedule(i), (0., 0.))
        for bad in (-1, 24, 0.5, True, "1"):
            with self.assertRaises(ValueError, msg=bad):
                short.schedule(bad)
        self.assertEqual(short.episode_params("det1", False), (0., 0.))
        self.assertEqual(short.episode_params("sample1", False), (0., 0.))

    def test_plan_seed_paired_with_adr139(self):
        new, old = list(short.plan()), list(old_short.plan())
        self.assertEqual(len(new), 26)
        self.assertEqual([(a, n, s, tr, d) for a, n, s, tr, d in new],
                         [(a, n, s, tr, d) for a, n, s, tr, d in old])

    def test_attempt_summary(self):
        def row(roll_started, rolling, vuln, thr):
            return dict(info=dict(roll_started=roll_started),
                        raw=dict(player=dict(rolling=rolling),
                                 events=dict(roll=dict(id=1, vulnerable=vuln, threats=thr))))
        rows = [row(False, False, False, 0)]
        # 7 threat-eligible starts -> 5 paid; plus 1 non-threat and 1 invulnerable start.
        for _ in range(7):
            rows.append(row(True, True, True, 2))
            rows.append(row(False, False, True, 0))
        rows.append(row(True, True, True, 0))
        rows.append(row(True, True, False, 3))
        out = short.attempt_summary(rows, .02)
        self.assertEqual(out["starts"], 9)
        self.assertEqual(out["eligible"], 7)
        self.assertEqual(out["paid"], 5)
        self.assertEqual(out["credit"], 0.1)
        zero = short.attempt_summary(rows, 0.0)
        self.assertEqual(zero["paid"], 0)
        self.assertEqual(zero["credit"], 0.)


if __name__ == "__main__":
    unittest.main()


class TotalsPartialTest(unittest.TestCase):
    def test_partial_stages_do_not_keyerror_and_match_full_when_complete(self):
        stub = {k: 0 for k in ("steps", "damage", "long_hits", "requests", "starts",
                               "contacts", "roll_hits", "crossed", "matched", "effective",
                               "locked", "candidate", "attempt_paid", "attempt_eligible",
                               "attempt_credit", "max_dt_ms")}
        stub.update(reason="timeout", flags=[], rejected=[], update={"kl": 0., "base_kl": 0., "optimizer_steps": 0})
        games = {"redonly": {"train01": dict(stub)}}
        part = short.totals(games)
        self.assertEqual(part["stages"]["A"]["episodes"], 1)
        self.assertEqual(part["stages"]["B"]["episodes"], 0)
        full_games = {"redonly": {f"train{i:02d}": dict(stub) for i in range(1, 25)}}
        full = short.totals(full_games)
        self.assertEqual(full["stages"]["A"]["episodes"], 8)
        self.assertEqual(full["stages"]["B"]["episodes"], 8)
