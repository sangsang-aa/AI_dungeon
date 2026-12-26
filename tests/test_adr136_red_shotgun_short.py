"""ADR-136 stage 2 schedule, roster override protocol and paired-arm contracts."""
import inspect
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from scripts import adr135_coverage, adr135_ppo
from scripts import adr136_red_shotgun_short as short
from scripts.adr135_roll_env import Wire, arena
from etg_gym.env import BULLET_KIN_ROSTER, EtgGymEnv, RED_SHOTGUN_ROSTER
from etg_gym.ipc import EtgClient


class TestSchedule(unittest.TestCase):
    def test_paired_arms_same_seed_alternate_order(self):
        entries = list(short.plan())
        self.assertEqual(len(entries), 2 * (short.TRAIN + 4))
        self.assertEqual(short.ARMS, ("base", "red"))
        for i in range(short.TRAIN + 4):
            pair = entries[2 * i: 2 * i + 2]
            self.assertEqual(pair[0][2], pair[1][2])
            self.assertEqual({a for a, *_ in pair}, {"base", "red"})
            self.assertEqual([a for a, *_ in pair],
                             ["base", "red"] if i % 2 == 0 else ["red", "base"])
        phases = {(arm, phase) for arm, phase, *_ in entries}
        self.assertEqual(len(phases), 2 * (short.TRAIN + 4))
        for arm in short.ARMS:
            train = [(name, seed, det) for a, name, seed, tr, det in entries
                     if a == arm and tr]
            evals = [(name, seed, det) for a, name, seed, tr, det in entries
                     if a == arm and not tr]
            self.assertEqual(len(train), 8)
            self.assertEqual(len(evals), 4)
            self.assertEqual([n for n, *_ in evals], ["det1", "sample1", "det2", "sample2"])
            self.assertEqual([d for _, _, d in evals], [True, False, True, False])
        self.assertEqual(entries[0][1], "train01")


class TestRosterOverrideProtocol(unittest.TestCase):
    def test_ipc_sends_red_shotgun_only_when_requested(self):
        sent = []

        class Sock:
            def sendall(self, data):
                sent.append(json.loads(data.decode()))

        client = EtgClient()
        client.sock = Sock()
        client.send_action(move=0, roll=0, reset=1, red_shotgun=1)
        client.send_action(move=0, roll=0, reset=1, red_shotgun=0)
        client.send_action(move=0, roll=0, reset=1)
        self.assertEqual(sent[0]["red_shotgun"], 1)
        self.assertEqual(sent[1]["red_shotgun"], 0)
        self.assertNotIn("red_shotgun", sent[2])
        # ADR-137/139: roster 2 (2 Kin + 2 Red) and 3 (2 Red only) are valid; 4 rejected.
        client.send_action(move=0, roll=0, reset=1, red_shotgun=2)
        self.assertEqual(sent[3]["red_shotgun"], 2)
        client.send_action(move=0, roll=0, reset=1, red_shotgun=3)
        self.assertEqual(sent[4]["red_shotgun"], 3)
        with self.assertRaises(ValueError):
            client.send_action(move=0, roll=0, reset=1, red_shotgun=4)

    def test_env_reset_passes_flag_only_when_configured(self):
        def make(flag):
            env = EtgGymEnv(strict_arena_reset=False, reset_red_shotgun=flag)
            env.client = Mock()
            env.client.send_action.return_value = dict(seq=1)
            raw = dict(time=1.0, last_action_seq=1, reset_ack_seq=1, reset_ok=True,
                       player=dict(hp=3, max_hp=3, invuln=False, rolling=False),
                       room=dict(fixed=True, escape_count=0, enemies=[]),
                       projectiles=dict(count=0, enemy=0, items=[]),
                       events=dict(death_count=0))
            env.client.recv_obs.return_value = raw
            env._request_reset(time.monotonic() + 2)
            return env.client.send_action.call_args.kwargs

        self.assertEqual(make(True)["red_shotgun"], 1)
        self.assertEqual(make(False)["red_shotgun"], 0)
        self.assertNotIn("red_shotgun", make(None))

    def test_wire_accepts_optional_red_shotgun_on_reset_only(self):
        def send_event(**extra):
            req = dict(seq=1, reset=1, move=0, roll=0, aim=0, shoot=0, reload=0, interact=0,
                       client_time=0)
            req.update(extra)
            return dict(kind="send", request=req)

        wire = Wire([send_event(red_shotgun=1)])
        out = wire.send_action(move=0, roll=0, reset=1, red_shotgun=1)
        self.assertEqual(out["red_shotgun"], 1)
        with self.assertRaises(ValueError):
            Wire([send_event(red_shotgun=1)]).send_action(move=0, roll=0, reset=1, red_shotgun=0)
        with self.assertRaises(ValueError):
            Wire([send_event(red_shotgun=1)]).send_action(move=0, roll=0, reset=1)
        legacy = Wire([send_event()])
        out = legacy.send_action(move=0, roll=0, reset=1)
        self.assertNotIn("red_shotgun", out)

    def test_arena_arm_wiring(self):
        client = Mock()
        legacy = arena(client=client)
        self.assertIsNone(legacy.unwrapped.base.expected_enemy_guids)
        self.assertIsNone(legacy.unwrapped.base.reset_red_shotgun)
        base = arena(client=client, send_roster=True)
        self.assertEqual(base.unwrapped.base.expected_enemy_guids, BULLET_KIN_ROSTER)
        self.assertIs(base.unwrapped.base.reset_red_shotgun, False)
        red = arena(client=client, red_shotgun=True, send_roster=True)
        self.assertEqual(red.unwrapped.base.expected_enemy_guids, RED_SHOTGUN_ROSTER)
        self.assertIs(red.unwrapped.base.reset_red_shotgun, True)
        # Stage 1 evidence replays without the override field.
        stage1 = arena(client=client, red_shotgun=True)
        self.assertIsNone(stage1.unwrapped.base.reset_red_shotgun)

    def test_capture_replay_and_rejection_accept_roster_override(self):
        for fn in (adr135_ppo.capture, adr135_ppo.replay, adr135_coverage.check_rejection):
            sig = inspect.signature(fn)
            self.assertIn("send_roster", sig.parameters)
            self.assertIs(sig.parameters["send_roster"].default, False)


if __name__ == "__main__":
    unittest.main()
