"""ADR-148. A payout and a second launch can share one receipt."""
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
import unittest

import gymnasium as gym
import numpy as np

from etg_gym import roll_ppo as rp

CFG = rp.preset_config("adr148_base")


def row(rid, *, start=False, settle=(), other=0., terminal=False):
    paid = sum(e["credit"] for e in settle)
    return dict(terminated=terminal, truncated=False, reward=other + paid,
                obs=[[0.]], action=[1, int(start)], value=.123, logp=-1.,
                raw=dict(events=dict(roll=dict(id=rid))),
                info=dict(roll_started=start, roll_direction_locked=False,
                          roll_settlements=list(settle), effective_dodge=bool(settle),
                          candidate_bonus=paid, applied_bonus=paid))


def payment(rid, credit=.5, native=True):
    return dict(roll_id=rid, credit=credit, native=native)


def timeline(rows, cfg=CFG, *, trace=None, train=True, bonus=True):
    if trace is None:
        trace = ["native"] * (len(rows) - 1)
    return rp.training_rewards(rows, cfg, train=train, bonus=bonus, trace=trace)


class LaunchCreditTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row(0), row(1, start=True, other=-.005), row(1),
                     row(2, start=True, settle=[payment(1)], other=.25), row(2, terminal=True)]

    def test_same_frame_credit_and_unchanged_source(self):
        before = deepcopy(self.rows)
        rewards, transfers = timeline(self.rows)
        self.assertEqual(rewards, [0., .495, 0., .25, 0.])
        self.assertEqual(transfers, [dict(roll_id=1, launch=1, settled=3, amount=.5)])
        self.assertEqual(before, self.rows)

    def test_multiple_payments_with_a_zero_credit(self):
        rows = [row(0), row(1, start=True), row(2, start=True), row(3, start=True),
                row(3, settle=[payment(1), payment(2, 0.), payment(3)], other=-.125),
                row(3, terminal=True)]
        rewards, transfers = timeline(rows)
        self.assertEqual(rewards, [0., .5, 0., .5, -.125, 0.])
        self.assertEqual([t["roll_id"] for t in transfers], [1, 3])

    def test_injected_unpaid(self):
        self.rows[3] = row(2, start=True, settle=[payment(1, 0., False)])
        self.assertEqual(timeline(self.rows, trace=["match", "native", "native", "native"])[1], [])

    def test_evaluation_and_legacy_bypass(self):
        for cfg in (rp.preset_config("adr147_base"), rp.preset_config("adr147_mix")):
            self.assertNotIn("credit_at_launch", rp.plan_setup_dict(cfg, "bc"))
            self.assertEqual(timeline(self.rows, cfg), ([r["reward"] for r in self.rows], []))
        self.rows[3]["info"]["applied_bonus"] = 0.
        self.rows[3]["reward"] = .25
        for train, bonus in ((False, False), (True, False)):
            self.assertEqual(timeline(self.rows, train=train, bonus=bonus),
                             ([r["reward"] for r in self.rows], []))

    def test_bad_settlement(self):
        for events in ([payment(1), payment(1)], [payment(2)], [payment(9)],
                       [payment(1, .1)], [payment(1, native=False)]):
            with self.subTest(events=events), self.assertRaises(ValueError):
                timeline(self.rows[:3] + [row(2, start=True, settle=events), self.rows[-1]])
        with self.assertRaises(ValueError):
            timeline(self.rows, trace=["avoid", "native", "native", "native"])
        with self.assertRaises(ValueError):
            timeline(self.rows, trace=[])
        self.rows[3]["info"]["applied_bonus"] = 0.
        with self.assertRaises(ValueError):
            timeline(self.rows)

    def test_terminal_or_duplicate_launch(self):
        with self.assertRaises(ValueError):
            timeline(self.rows[:-1])
        with self.assertRaises(ValueError):
            timeline(self.rows[:3] + [row(1, settle=[payment(1)], terminal=True)])
        self.rows[2] = row(1, start=True)
        with self.assertRaises(ValueError):
            timeline(self.rows)

    def test_config_and_plan(self):
        for field in ("independent_settlement", "native_only_bonus"):
            with self.assertRaises(ValueError):
                replace(CFG, **{field: False})
        with self.assertRaises(ValueError):
            replace(CFG, attempt_bonus=.01)
        for arm in ("mix", "base"):
            cfg = rp.preset_config("adr148_" + arm)
            self.assertEqual(cfg, replace(rp.preset_config("adr147_" + arm),
                                          name=cfg.name, credit_at_launch=True))
            self.assertTrue(cfg.setup_dict()["credit_at_launch"])
            self.assertTrue(rp.plan_setup_dict(cfg, "bc")["credit_at_launch"])

    def test_buffer_receives_exactly_one_bonus_at_launch(self):
        model = SimpleNamespace(observation_space=gym.spaces.Box(-1., 1., (1, 1)),
                                action_space=gym.spaces.MultiDiscrete([9, 2]),
                                gamma=1., gae_lambda=.95, policy=object())
        rewards, _ = timeline(self.rows)
        locks = [0, 1, 0, 1]
        paid, _ = rp.build_buffer(model, self.rows, locks, rewards=rewards)
        none, _ = rp.build_buffer(model, self.rows, locks, rewards=[0., -.005, 0., .25, 0.])
        np.testing.assert_allclose((paid.advantages - none.advantages).ravel(), [.5, 0., 0., 0.],
                                   rtol=0, atol=1e-6)
        np.testing.assert_array_equal(paid.locks, locks)
        with self.assertRaises(ValueError):
            rp.build_buffer(model, self.rows, locks, rewards=rewards[1:])
