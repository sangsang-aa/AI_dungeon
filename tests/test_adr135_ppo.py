"""ADR-135 joint environment tests, no live game or recorded artifacts needed."""
from itertools import product
from types import SimpleNamespace
import unittest

import gymnasium as gym
import numpy as np

from scripts.adr135_ppo import bonus_signal, build_buffer, roll_breakdown
from scripts.adr135_roll_env import Wire, arena, stimulus_wire


def example():
    rows = []
    for i in range(7):
        rolling = i in (1, 2)
        roll = dict(id=int(i > 0), vulnerable=bool(i), crossed=i >= 2, matched=i >= 2,
                    contact=False, threats=int(i > 0))
        raw = dict(seq=100+i, last_action_seq=i+1, reset_ack_seq=1, reset_ok=True, time=i*.1,
                   room=dict(fixed=True, escape_count=0, base_x=0, base_y=0, dims_x=20, dims_y=20,
                             enemies=[dict(x=x, y=16) for x in (7, 10, 13)]),
                   player=dict(x=10.+min(i, 3)*.5, y=10., hp=3., max_hp=3., armor=0.,
                               rolling=rolling, invuln=rolling),
                   events=dict(death_count=0, roll=roll), projectiles=dict(count=0, enemy=0, items=[]))
        rows.append(dict(seq=i+1, raw=raw, action=[3 if i == 1 else 0, int(i == 1)],
                         sent=[3 if 0 < i <= 3 else 0, int(i == 1)]))
    return rows


class JointTests(unittest.TestCase):
    def test_new_roll_between_samples_uses_locked_direction(self):
        rows = example()[:4]
        rows[3]["raw"]["events"]["roll"].update(id=2, crossed=False, matched=False)
        rows[3]["raw"]["player"].update(rolling=True, invuln=True)
        rows[3].update(action=[1, 1], sent=[3, 1])
        env = arena(Wire(stimulus_wire(rows)), bonus=True)
        env.reset()
        for row in rows[1:]:
            _, _, _, _, info = env.step(row["action"])
            row["info"] = info
        self.assertTrue(info["roll_started"] and info["roll_direction_locked"])
        self.assertEqual(info["effective_move"], 3)
        self.assertEqual(info["candidate_bonus"], 0.)
        self.assertEqual(roll_breakdown(rows)["chained"]["starts"], 1)
        env.close()

    def test_roll_group_is_selected_at_start_and_damage_only_counted_once(self):
        def step(i, move, start=False, locked=False, loss=0., paid=False):
            event = dict(id=i, threats=1, crossed=True, matched=True, contact=False)
            return dict(action=[move, int(start)], raw=dict(events=dict(roll=event)),
                        info=dict(roll_started=start, roll_direction_locked=locked,
                                  damage_taken=loss, effective_dodge=paid))

        rows = [{}, step(1, 0, start=True), step(1, 3, locked=True, loss=.5),
                step(1, 5, locked=True, loss=.5), step(2, 3, start=True),
                step(2, 0, locked=True), step(2, 0, paid=True), step(2, 0, loss=.5)]
        result = roll_breakdown(rows)
        self.assertEqual(result["fallback"]["hurt"], 1)
        self.assertEqual(result["fallback"]["effective"], 0)
        self.assertEqual(result["directed"]["hurt"], 0)
        self.assertEqual(result["directed"]["effective"], 1)
        self.assertEqual(result["directed"]["crossed"], 1)

    def test_locked_history_and_delayed_credit(self):
        rows = example()
        for bonus in (False, True):
            wire = Wire(stimulus_wire(rows))
            env = arena(wire, bonus=bonus)
            obs = [env.reset()[0]]
            credit = []
            for i, row in enumerate(rows[1:], 1):
                x, reward, done, trunc, info = env.step(row["action"])
                self.assertFalse(done or trunc)
                self.assertEqual(x.shape, (9, 65))
                self.assertEqual(info["roll_direction_locked"], i in (2, 3))
                self.assertEqual(info["effective_move"], row["sent"][0])
                self.assertEqual(x[0, 15], float(i > 3))
                self.assertEqual(info["effective_dodge"], i == 5)
                self.assertAlmostEqual(reward, .01 + .02 * (bonus and i == 5))
                credit.append(reward - info["survival_reward"])
                obs.append(x)
            wire.finish()
            if bonus:
                cfg = SimpleNamespace(observation_space=env.observation_space,
                                      action_space=env.action_space, gamma=1., gae_lambda=.95)
                delay, signal = bonus_signal(cfg, rows, obs, np.array(credit))
                self.assertEqual(delay, 4)
                self.assertAlmostEqual(signal, .02*.95**4)
            env.close()

    def test_bad_wire_and_inconsistent_roll_abort(self):
        for field in ("ack", "wrong_move", "gap", "late", "missing", "timeout",
                      "extraneous", "unrequested", "repeated"):
            with self.subTest(field=field):
                rows = example()
                if field == "unrequested":
                    rows[1]["sent"][1] = rows[1]["action"][1] = 0
                events = list(stimulus_wire(rows))
                bad = events[3]
                if field == "ack":
                    bad["raw"]["last_action_seq"] += 1
                if field == "wrong_move":
                    events[2]["request"]["move"] = 7
                if field == "extraneous":
                    events[2]["request"]["shoot"] = 1
                if field == "gap":
                    bad["raw"]["seq"] += 1
                if field == "late":
                    bad["raw"]["time"] = .201
                if field == "missing":
                    del bad["raw"]["events"]["roll"]
                if field == "timeout":
                    events[3] = dict(kind="read_error", error="TimeoutError('timed out')")
                if field == "repeated":
                    events[5]["raw"]["events"]["roll"]["id"] = 2
                env = arena(Wire(events))
                env.reset()
                with self.assertRaises((RuntimeError, ValueError)):
                    env.step(rows[1]["action"])
                    if field == "repeated":
                        env.step(rows[2]["action"])
                with self.assertRaises(gym.error.ResetNeeded):
                    env.step([0, 0])
                env.close()

    def test_buffer_keeps_request_pairs_and_rejects_partial(self):
        env = arena(Wire([]))
        cfg = SimpleNamespace(observation_space=env.observation_space,
                              action_space=env.action_space, gamma=1., gae_lambda=.95)
        actions = list(product(range(9), range(2)))
        rows = [dict(obs=np.zeros((9, 65), np.float32), terminated=False, truncated=False,
                     action=a, reward=0., logp=-3., value=0.) for a in [None, *actions]]
        with self.assertRaises(ValueError):
            build_buffer(cfg, rows)
        rows[-1]["terminated"] = True
        buf, error = build_buffer(cfg, rows)
        np.testing.assert_array_equal(buf.actions[:, 0], actions)
        self.assertEqual(error, 0.)
        env.close()
