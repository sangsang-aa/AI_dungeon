"""ADR-139: 2 Red only roster (no Bullet Kin), 24-episode single-arm stage 2."""
import inspect
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from etg_gym.env import (BULLET_KIN_GUID, EtgGymEnv, MIXED_ROSTER, RED_SHOTGUN_GUID,
                         TWO_RED_ROSTER)
from etg_gym.ipc import EtgClient
from scripts import adr135_ppo, adr137_long_live, adr139_two_red_live, adr139_two_red_short
from scripts.adr135_roll_env import Wire, arena

ROOT = Path(__file__).resolve().parents[1]


class TestTwoRedRoster(unittest.TestCase):
    def test_constants(self):
        self.assertEqual(TWO_RED_ROSTER, (RED_SHOTGUN_GUID, RED_SHOTGUN_GUID))
        self.assertNotIn(BULLET_KIN_GUID, TWO_RED_ROSTER)
        self.assertNotEqual(TWO_RED_ROSTER, MIXED_ROSTER)

    def test_env_accepts_roster3_only(self):
        self.assertEqual(EtgGymEnv(reset_red_shotgun=3).reset_red_shotgun, 3)
        for bad in (4, -1, "3", 3.0):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    EtgGymEnv(reset_red_shotgun=bad)

    def test_ipc_and_wire_roster3(self):
        sent = []

        class Sock:
            def sendall(self, data):
                sent.append(json.loads(data.decode()))

        client = EtgClient()
        client.sock = Sock()
        client.send_action(move=0, roll=0, reset=1, red_shotgun=3)
        self.assertEqual(sent[0]["red_shotgun"], 3)
        with self.assertRaises(ValueError):
            client.send_action(move=0, roll=0, reset=1, red_shotgun=4)
        req = dict(seq=1, reset=1, move=0, roll=0, aim=0, shoot=0, reload=0, interact=0,
                   client_time=0, red_shotgun=3)
        out = Wire([dict(kind="send", request=req)]).send_action(
            move=0, roll=0, reset=1, red_shotgun=3)
        self.assertEqual(out["red_shotgun"], 3)
        with self.assertRaises(ValueError):
            Wire([dict(kind="send", request=dict(req))]).send_action(
                move=0, roll=0, reset=1, red_shotgun=2)

    def test_arena_roster3_and_horizon(self):
        env = arena(client=Mock(), roster=3, horizon=180.)
        base = env.unwrapped.base
        self.assertEqual(base.expected_enemy_guids, TWO_RED_ROSTER)
        self.assertEqual(base.reset_red_shotgun, 3)
        self.assertEqual(base.max_episode_seconds, 180.)
        self.assertEqual(env.env.horizon, 180.)
        with self.assertRaises(ValueError):
            arena(client=Mock(), roster=4)
        self.assertEqual(adr135_ppo.roster_guids(roster=3), TWO_RED_ROSTER)


class TestStage2TwoRed(unittest.TestCase):
    def test_single_arm_schedule(self):
        entries = list(adr139_two_red_short.plan())
        self.assertEqual(adr139_two_red_short.ARMS, ("redonly",))
        self.assertEqual(adr139_two_red_short.ROSTERS, {"redonly": 3})
        self.assertEqual(adr139_two_red_short.TRAIN, 24)
        self.assertEqual(adr139_two_red_short.HORIZON, 180.)
        self.assertEqual([e[1] for e in entries],
                         [f"train{i:02d}" for i in range(1, 25)] + ["det1", "sample1"])
        self.assertTrue(all(e[0] == "redonly" for e in entries))
        self.assertEqual([e[2] for e in entries],
                         [entries[0][2] + i for i in range(26)])
        self.assertTrue(all(e[3] for e in entries[:24]))
        self.assertEqual([e[4] for e in entries[24:]], [True, False])

    def test_live_probe_constants(self):
        self.assertEqual(adr139_two_red_live.ROSTER, 3)
        self.assertEqual(adr139_two_red_live.HORIZON, 180.)
        self.assertEqual(adr137_long_live.ROSTERS[3], TWO_RED_ROSTER)
        self.assertEqual(inspect.signature(adr135_ppo.capture).parameters["roster"].default, None)

    def test_csharp_contract(self):
        arena_src = (ROOT / "game/EtgGym/Arena/ArenaController.cs").read_text(encoding="utf-8")
        plugin_src = (ROOT / "game/EtgGym/Plugin.cs").read_text(encoding="utf-8")
        tcp_src = (ROOT / "game/EtgGym/Net/TcpServer.cs").read_text(encoding="utf-8")
        self.assertIn("if (RosterMode == 2 || RosterMode == 3)", arena_src)
        self.assertIn("bool withKin = RosterMode == 2;", arena_src)
        self.assertIn("TwoRedOffsets", arena_src)
        self.assertIn("[S1-D] roster mode=3 (2 Red only)", plugin_src)
        self.assertIn("ArenaController.RosterMode = 3;", plugin_src)
        self.assertIn('Clamp(JsonInt(line, "red_shotgun", -1), -1, 3)', tcp_src)


class TestTwoRedAnalysis(unittest.TestCase):
    @staticmethod
    def _row(t, guids, bullets, remaining=180.0, clock=1.0):
        raw = dict(time=t,
                   player=dict(hp=3, max_hp=3, invuln=False, rolling=False),
                   room=dict(fixed=True, escape_count=0,
                             enemies=[dict(guid=g, hp=30, x=float(i), y=0.0)
                                      for i, g in enumerate(guids)]),
                   projectiles=dict(count=len(bullets), items=bullets),
                   events=dict(death_count=0))
        obs = np.zeros((9, 68), dtype=np.float32)
        obs[:, 64] = clock
        return dict(raw=raw, info=dict(remaining_s=remaining), obs=obs,
                    terminated=False, truncated=False, action=None)

    def test_two_red_rows_and_volley(self):
        bullets = [dict(x=5.0, y=5.0, vx=float(i) - 2, vy=-6.0, radius=0.18) for i in range(5)]
        rows = [self._row(0.0, TWO_RED_ROSTER, [], clock=1.0),
                self._row(0.1, TWO_RED_ROSTER, bullets, remaining=179.9, clock=179.9 / 180.)]
        out = adr137_long_live.analyze_rows(rows, 3)
        self.assertTrue(out["roster_guids_always_ok"])
        self.assertEqual(out["enemy_count_values"], [2])
        self.assertEqual(out["red_count_per_frame"], [2])
        self.assertEqual(out["shotgun_volley_clusters"], 1)
        self.assertEqual(out["shotgun_volley_sizes"], [5])
        self.assertEqual(out["new_bullets"], 5)
        self.assertTrue(out["clock_monotone_ok"])
        bad = [self._row(0.0, MIXED_ROSTER, []), self._row(0.1, MIXED_ROSTER, [])]
        self.assertFalse(adr137_long_live.analyze_rows(bad, 3)["roster_guids_always_ok"])


if __name__ == "__main__":
    unittest.main()
