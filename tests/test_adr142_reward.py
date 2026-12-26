"""Unit tests for ADR-142 optional effective_bonus / effective_max_paid parameters."""
import inspect
import math
import unittest

from etg_gym.dodge import BONUS, MAX_PAID, DodgeTracker


def make_raw(event, *, hp=3.0, rolling=False, time=0.0):
    ev = dict(id=0, vulnerable=False, threats=0, crossed=False, matched=False, contact=False)
    ev.update(event)
    return {
        "reset_ack_seq": 10,
        "time": time,
        "player": {"x": 10.0, "y": 10.0, "hp": hp, "rolling": rolling, "invuln": False},
        "events": {"roll": ev},
    }


class _Outcome:
    def __init__(self, loss=0.0, terminal=False):
        self.loss = loss
        self.terminal = terminal


class EffectiveBonusParamsTest(unittest.TestCase):
    def test_defaults_unchanged_constants(self):
        self.assertEqual(BONUS, 0.02)
        self.assertEqual(MAX_PAID, 5)
        sig = inspect.signature(DodgeTracker.__init__)
        self.assertEqual(sig.parameters["effective_bonus"].default, 0.02)
        self.assertEqual(sig.parameters["effective_max_paid"].default, 5)
        # Legacy positional/keyword call signature intact.
        t = DodgeTracker(make_raw({}))
        self.assertEqual(t.effective_bonus, 0.02)
        self.assertEqual(t.effective_max_paid, 5)

    def _simulate_effective(self, tracker, n, start_time=0.0):
        total_credit = 0.0
        effective_count = 0
        now = start_time
        roll_id = tracker.event["id"]
        for _ in range(n):
            # Start roll (vulnerable, threat present)
            roll_id += 1
            now += 0.02
            r1 = tracker.step(make_raw({"id": roll_id, "vulnerable": True, "threats": 1,
                                       "crossed": False, "matched": False}, rolling=True, time=now),
                              _Outcome())
            self.assertFalse(r1.effective)
            # Cross during invulnerability
            now += 0.02
            tracker.step(make_raw({"id": roll_id, "vulnerable": True, "threats": 1,
                                   "crossed": True, "matched": True}, rolling=True, time=now),
                         _Outcome())
            # Land (rolling False) then survive LANDING_CHECK = 0.2s with same event
            now += 0.4
            tracker.step(make_raw({"id": roll_id, "vulnerable": True, "threats": 1,
                                   "crossed": True, "matched": True}, rolling=False, time=now),
                         _Outcome())
            now += 0.21
            res = tracker.step(make_raw({"id": roll_id, "vulnerable": True, "threats": 1,
                                         "crossed": True, "matched": True}, rolling=False, time=now),
                               _Outcome())
            if res.effective:
                effective_count += 1
                total_credit = round(total_credit + res.candidate_bonus, 6)
        return effective_count, total_credit

    def test_default_caps_at_five(self):
        t = DodgeTracker(make_raw({}))
        n, credit = self._simulate_effective(t, 12)
        self.assertEqual(n, 12)
        self.assertEqual(credit, 0.10)

    def test_symmetric_uncapped_pays_every_effective(self):
        t = DodgeTracker(make_raw({}), effective_bonus=0.5, effective_max_paid=None)
        n, credit = self._simulate_effective(t, 25)
        self.assertEqual(n, 25)
        self.assertEqual(credit, 12.5)

    def test_symmetric_custom_cap(self):
        t = DodgeTracker(make_raw({}), effective_bonus=0.5, effective_max_paid=3)
        n, credit = self._simulate_effective(t, 10)
        self.assertEqual(n, 10)
        self.assertEqual(credit, 1.5)

    def test_attempt_bonus_cap_independent(self):
        # attempt_bonus keeps using legacy MAX_PAID=5 even when effective cap is None.
        t = DodgeTracker(make_raw({}), attempt_bonus=0.02,
                         effective_bonus=0.5, effective_max_paid=None)
        self.assertEqual(t.attempt_bonus, 0.02)
        self.assertIsNone(t.effective_max_paid)

    def test_invalid_parameters_rejected(self):
        for bad in (-0.1, 1.5, float("nan"), float("inf"), "0.5"):
            with self.assertRaises(ValueError):
                DodgeTracker(make_raw({}), effective_bonus=bad)
        for bad in (0, -1, 2.5, True, "5"):
            with self.assertRaises(ValueError):
                DodgeTracker(make_raw({}), effective_max_paid=bad)

    def test_horizon_arena_init_validates_and_stores(self):
        # Build offline HorizonArena with a minimal stub env matching observation/action spaces
        import gymnasium as gym
        from etg_gym.mpc import WIDTH
        class _Game:
            directed_only = True
        class _Base:
            last_raw_obs = None
        class _Stub(gym.Wrapper):
            def __init__(self):
                self.game = _Game()
                self.base = _Base()
                self.action_space = gym.spaces.MultiDiscrete([9, 2])
                self.observation_space = gym.spaces.Box(-1, 1, shape=(9, WIDTH), dtype="float32")
            def reset(self, **kw):
                return self.observation_space.sample(), {"reset_ok": False}
        stub = _Stub()
        from etg_gym.horizon import HorizonArena
        hz = HorizonArena(stub, rolls=True, bonus=True, effective_bonus=0.5, effective_max_paid=None)
        self.assertEqual(hz.effective_bonus, 0.5)
        self.assertIsNone(hz.effective_max_paid)
        hz_def = HorizonArena(stub, rolls=True, bonus=True)
        self.assertEqual(hz_def.effective_bonus, 0.02)
        self.assertEqual(hz_def.effective_max_paid, 5)
        with self.assertRaises(ValueError):
            HorizonArena(stub, rolls=True, bonus=True, effective_max_paid=0)
        with self.assertRaises(ValueError):
            HorizonArena(stub, rolls=True, bonus=True, effective_bonus=2.0)

    def test_wrappers_forward_defaults(self):
        import adr135_roll_env
        import adr135_coverage
        import adr141_guided_roll as g
        import adr142_symmetric_short as s142
        for fn in (adr135_roll_env.arena, adr135_coverage.check_rejection,
                   g.guided_capture, g.guided_replay, g.guided_check_rejection):
            sig = inspect.signature(fn)
            self.assertEqual(sig.parameters["effective_bonus"].default, 0.02)
            self.assertEqual(sig.parameters["effective_max_paid"].default, 5)
        self.assertEqual(s142.EFFECTIVE_BONUS, 0.5)
        self.assertIsNone(s142.EFFECTIVE_MAX_PAID)
        self.assertEqual(s142.expected_candidate(10), 5.0)
        # Strict pairing with ADR-141 schedule and seed plan
        import adr141_guided_roll as g141
        self.assertEqual(list(s142.plan()), list(g141.plan()))
        self.assertEqual([s142.schedule(i) for i in range(24)],
                         [g141.schedule(i) for i in range(24)])


if __name__ == "__main__":
    unittest.main()
