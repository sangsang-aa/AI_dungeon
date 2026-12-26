"""ADR-137: 3-minute horizon parameter and 2 Bullet Kin + 2 Red roster wiring."""
import inspect
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from etg_gym.env import (BULLET_KIN_GUID, BULLET_KIN_ROSTER, MIXED_ROSTER,
                         RED_SHOTGUN_GUID, RED_SHOTGUN_ROSTER, EtgGymEnv)
from etg_gym.ipc import EtgClient
from etg_gym.outcome import HORIZON, LONG_HORIZON, outcome_step
from scripts import adr135_coverage, adr135_ppo
from scripts.adr096_horizon import HorizonArena
from scripts.adr135_roll_env import Wire, arena
from tests.test_horizon import Source

ROOT = Path(__file__).resolve().parents[1]


class TestHorizonParameter(unittest.TestCase):
    def test_defaults_unchanged(self):
        self.assertEqual(HORIZON, 60.)
        self.assertEqual(LONG_HORIZON, 180.)
        # default outcome_step still behaves as the 60s task
        out = outcome_step(0., .1, 3., 3., False)
        self.assertAlmostEqual(out.seconds, .1)
        self.assertFalse(out.terminal)
        out = outcome_step(59.95, .1, 3., 3., False)
        self.assertTrue(out.terminal)
        self.assertAlmostEqual(out.seconds, .05)
        self.assertAlmostEqual(out.reward, .005)

    def test_180_boundary_and_reward(self):
        self.assertEqual(HORIZON, 60.)  # default untouched
        out = outcome_step(179.8, .2, 3., 2.5, False, horizon=LONG_HORIZON)
        self.assertTrue(out.terminal)
        self.assertAlmostEqual(out.seconds, .2)
        self.assertAlmostEqual(out.reward, .02 - .5)
        out = outcome_step(179.9, .2, 3., 3., False, horizon=LONG_HORIZON)
        self.assertTrue(out.terminal)
        self.assertAlmostEqual(out.seconds, .1)
        self.assertAlmostEqual(out.reward, .01)
        out = outcome_step(0., .2, 3., 3., False, horizon=LONG_HORIZON)
        self.assertFalse(out.terminal)
        self.assertAlmostEqual(out.seconds, .2)
        with self.assertRaises(ValueError):
            outcome_step(0., .1, 3., 3., False, horizon=0.)
        with self.assertRaises(ValueError):
            outcome_step(180., .1, 3., 3., False, horizon=LONG_HORIZON)
        with self.assertRaises(ValueError):
            outcome_step(0., .1, 3., 3., False, horizon=4000.)

    def test_horizon_arena_clock_runs_to_180(self):
        source = Source()
        env = HorizonArena(source, horizon=LONG_HORIZON)
        x, info = env.reset()
        self.assertEqual(info["remaining_s"], 180.)
        np.testing.assert_array_equal(x[:, -1], 1.)
        source.dt = .2
        x, _, done, trunc, info = env.step(1)
        self.assertFalse(done or trunc)
        self.assertAlmostEqual(info["remaining_s"], 179.8)
        self.assertAlmostEqual(float(x[0, -1]), 179.8 / 180.)
        for _ in range(898):  # 899 steps total => 179.8s
            x, _, done, trunc, info = env.step(1)
            self.assertFalse(done or trunc)
        self.assertAlmostEqual(info["remaining_s"], .2)
        source.trunc = True
        x, reward, done, trunc, info = env.step(1)
        self.assertTrue(done and not trunc)
        self.assertEqual(info["episode_reason"], "timeout")
        self.assertAlmostEqual(info["remaining_s"], 0.)
        np.testing.assert_array_equal(x[:, -1], 0.)
        self.assertAlmostEqual(reward, .02)

    def test_horizon_arena_rejects_bad_horizon(self):
        with self.assertRaises(ValueError):
            HorizonArena(Source(), horizon=0.)
        with self.assertRaises(ValueError):
            HorizonArena(Source(), horizon=float("nan"))


class TestRosterTwoKinTwoRed(unittest.TestCase):
    def test_roster_constants(self):
        self.assertEqual(len(MIXED_ROSTER), 4)
        self.assertEqual(MIXED_ROSTER.count(BULLET_KIN_GUID), 2)
        self.assertEqual(MIXED_ROSTER.count(RED_SHOTGUN_GUID), 2)
        self.assertEqual(BULLET_KIN_ROSTER, (BULLET_KIN_GUID,) * 3)
        self.assertEqual(RED_SHOTGUN_ROSTER, (BULLET_KIN_GUID,) * 3 + (RED_SHOTGUN_GUID,))

    def test_env_accepts_roster_two_only(self):
        self.assertIs(EtgGymEnv(reset_red_shotgun=2).reset_red_shotgun, 2)
        self.assertIs(EtgGymEnv(reset_red_shotgun=3).reset_red_shotgun, 3)
        self.assertIs(EtgGymEnv(reset_red_shotgun=True).reset_red_shotgun, True)
        self.assertIs(EtgGymEnv(reset_red_shotgun=False).reset_red_shotgun, False)
        for bad in (4, -1, "2", 1.0):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    EtgGymEnv(reset_red_shotgun=bad)

    def test_ipc_and_wire_accept_roster_two(self):
        sent = []

        class Sock:
            def sendall(self, data):
                sent.append(json.loads(data.decode()))

        client = EtgClient()
        client.sock = Sock()
        client.send_action(move=0, roll=0, reset=1, red_shotgun=2)
        self.assertEqual(sent[0]["red_shotgun"], 2)
        with self.assertRaises(ValueError):
            client.send_action(move=0, roll=0, reset=1, red_shotgun=4)
        req = dict(seq=1, reset=1, move=0, roll=0, aim=0, shoot=0, reload=0, interact=0,
                   client_time=0, red_shotgun=2)
        wire = Wire([dict(kind="send", request=req)])
        out = wire.send_action(move=0, roll=0, reset=1, red_shotgun=2)
        self.assertEqual(out["red_shotgun"], 2)
        with self.assertRaises(ValueError):
            Wire([dict(kind="send", request=req)]).send_action(
                move=0, roll=0, reset=1, red_shotgun=1)

    def test_arena_wiring_with_roster_and_horizon(self):
        client = Mock()
        env = arena(client=client, roster=2, horizon=LONG_HORIZON)
        base = env.unwrapped.base
        self.assertEqual(base.expected_enemy_guids, MIXED_ROSTER)
        self.assertEqual(base.reset_red_shotgun, 2)
        self.assertEqual(base.max_episode_seconds, 180.)
        self.assertEqual(env.env.horizon, 180.)
        # Legacy defaults unchanged (60s, no roster override).
        legacy = arena(client=client)
        self.assertIsNone(legacy.unwrapped.base.expected_enemy_guids)
        self.assertIsNone(legacy.unwrapped.base.reset_red_shotgun)
        self.assertEqual(legacy.unwrapped.base.max_episode_seconds, 60.)
        self.assertEqual(legacy.env.horizon, 60.)
        with self.assertRaises(ValueError):
            arena(client=client, roster=4)
        with self.assertRaises(ValueError):
            arena(client=client, roster=True)

    def test_capture_replay_rejection_signatures(self):
        for fn in (adr135_ppo.capture, adr135_ppo.replay, adr135_coverage.check_rejection):
            sig = inspect.signature(fn)
            self.assertIn("roster", sig.parameters)
            self.assertIn("horizon", sig.parameters)
            self.assertIsNone(sig.parameters["roster"].default)
            self.assertIsNone(sig.parameters["horizon"].default)
        self.assertEqual(adr135_ppo.roster_guids(roster=2), MIXED_ROSTER)
        self.assertEqual(adr135_ppo.roster_guids(red_shotgun=True, send_roster=True),
                         RED_SHOTGUN_ROSTER)
        self.assertIsNone(adr135_ppo.roster_guids())


class TestCSharpSourceContract(unittest.TestCase):
    def test_roster_two_and_horizon_sources(self):
        arena_src = (ROOT / "game/EtgGym/Arena/ArenaController.cs").read_text(encoding="utf-8")
        plugin_src = (ROOT / "game/EtgGym/Plugin.cs").read_text(encoding="utf-8")
        tcp_src = (ROOT / "game/EtgGym/Net/TcpServer.cs").read_text(encoding="utf-8")
        for snippet in ("public static int RosterMode = -1;",
                        "RosterMode == 2",
                        "TwoKinOffsets",
                        "TwoRedOffsets",
                        "new Vector2(-3f, 6f)",
                        "new Vector2(3f, 6f)",
                        # ADR-136 legacy contract stays intact
                        "public static bool RedShotgunEnabled;",
                        "if (RedShotgunEnabled)"):
            self.assertIn(snippet, arena_src)
        for snippet in ("ArenaController.RosterMode = 2;",
                        "ArenaController.RosterMode = -1;",
                        "[S1-D] roster mode=2"):
            self.assertIn(snippet, plugin_src)
        self.assertIn('Clamp(JsonInt(line, "red_shotgun", -1), -1, 3)', tcp_src)


class TestStage2Schedule(unittest.TestCase):
    def test_plan_180s_two_arms(self):
        from scripts import adr137_long_short as short
        entries = list(short.plan())
        self.assertEqual(short.ARMS, ("base", "red2"))
        self.assertEqual(short.ROSTERS, {"base": 0, "red2": 2})
        self.assertEqual(short.HORIZON, 180.)
        self.assertEqual(short.TRAIN, 6)
        self.assertEqual(len(entries), 2 * (short.TRAIN + 2))
        for i in range(short.TRAIN + 2):
            pair = entries[2 * i: 2 * i + 2]
            self.assertEqual(pair[0][2], pair[1][2])
            self.assertEqual({a for a, *_ in pair}, {"base", "red2"})
            self.assertEqual([a for a, *_ in pair],
                             ["base", "red2"] if i % 2 == 0 else ["red2", "base"])
        for arm in short.ARMS:
            train = [(n, s) for a, n, s, tr, det in entries if a == arm and tr]
            evals = [(n, det) for a, n, s, tr, det in entries if a == arm and not tr]
            self.assertEqual([n for n, _ in train], [f"train{i:02d}" for i in range(1, 7)])
            self.assertEqual(evals, [("det1", True), ("sample1", False)])


class TestStage1Analysis(unittest.TestCase):
    @staticmethod
    def _row(t, guids, bullets, remaining=180.0, clock=1.0):
        raw = dict(time=t,
                   player=dict(hp=3, max_hp=3, invuln=False, rolling=False),
                   room=dict(fixed=True, escape_count=0,
                             enemies=[dict(guid=g, hp=15, x=float(i), y=0.0)
                                      for i, g in enumerate(guids)]),
                   projectiles=dict(count=len(bullets), items=bullets),
                   events=dict(death_count=0))
        obs = np.zeros((9, 68), dtype=np.float32)
        obs[:, 64] = clock
        return dict(raw=raw, info=dict(remaining_s=remaining), obs=obs,
                    terminated=False, truncated=False, action=None)

    def test_roster_check_and_volley_cluster(self):
        from scripts import adr137_long_live as live
        bullets = [dict(x=5.0, y=5.0, vx=float(i) - 2, vy=-6.0, radius=0.18) for i in range(5)]
        rows = [self._row(0.0, MIXED_ROSTER, [], clock=1.0),
                self._row(0.1, MIXED_ROSTER, bullets, remaining=179.9, clock=179.9 / 180.)]
        out = live.analyze_rows(rows, 2)
        self.assertTrue(out["roster_guids_always_ok"])
        self.assertEqual(out["enemy_count_values"], [4])
        self.assertEqual(out["red_count_per_frame"], [2])
        self.assertEqual(out["shotgun_volley_clusters"], 1)
        self.assertEqual(out["shotgun_volley_sizes"], [5])
        self.assertEqual(out["new_bullets"], 5)
        self.assertTrue(out["clock_monotone_ok"])
        self.assertEqual((out["remaining_first"], out["remaining_last"]), (180.0, 179.9))
        # Wrong roster for the arm is detected.
        bad = [self._row(0.0, (BULLET_KIN_GUID,) * 3, []),
               self._row(0.1, (BULLET_KIN_GUID,) * 3, [])]
        self.assertFalse(live.analyze_rows(bad, 2)["roster_guids_always_ok"])
        self.assertTrue(live.analyze_rows(bad, 0)["roster_guids_always_ok"])


class TestAdr138PublishGate(unittest.TestCase):
    def test_plugin_only_publishes_once_per_applied_action(self):
        src = (ROOT / "game/EtgGym/Plugin.cs").read_text(encoding="utf-8")
        for snippet in ("private int _lastPublishedActionSeq = int.MinValue;",
                        "int appliedSeq = _hasLastAction ? _lastAction.Seq : -1;",
                        "if (appliedSeq != _lastPublishedActionSeq || resetWaitFrames)",
                        "bool resetWaitFrames = _hasLastAction && _lastAction.Reset != 0;",
                        "_lastPublishedActionSeq = appliedSeq;"):
            self.assertIn(snippet, src)
        self.assertGreaterEqual(src.count("_lastPublishedActionSeq = int.MinValue;"), 2)


class TestAdr137CollectCap(unittest.TestCase):
    def test_collect_step_cap_scales_with_horizon(self):
        from scripts import adr100_episodes
        self.assertEqual(adr135_ppo.step_cap(), 2001)
        self.assertEqual(adr135_ppo.step_cap(60), 2001)
        self.assertEqual(adr135_ppo.step_cap(LONG_HORIZON), 2702)
        params = inspect.signature(adr100_episodes.collect).parameters
        self.assertIn("max_steps", params)
        self.assertEqual(params["max_steps"].default, 2001)
        from scripts import adr098_preflight
        sig = inspect.signature(adr098_preflight.summarize)
        self.assertIn("horizon", sig.parameters)
        self.assertEqual(sig.parameters["horizon"].default, 60.)
        dsig = inspect.signature(adr135_ppo.diagnostics)
        self.assertIn("horizon", dsig.parameters)
        self.assertIsNone(dsig.parameters["horizon"].default)


if __name__ == "__main__":
    unittest.main()
