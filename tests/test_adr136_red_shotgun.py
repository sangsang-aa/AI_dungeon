"""ADR-136 stage 0: configured enemy rosters (3 Bullet Kin + optional red shotgun)."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

from etg_gym.env import (  # noqa: E402
    BULLET_KIN_GUID,
    BULLET_KIN_ROSTER,
    EtgGymEnv,
    RED_SHOTGUN_GUID,
    RED_SHOTGUN_ROSTER,
)
from scripts.adr098_preflight import frame_ok  # noqa: E402


def raw_enemies(guids):
    return [dict(guid=g, hp=15, x=float(i), y=10.0) for i, g in enumerate(guids)]


def raw_frame(guids, *, time=1.0, seq=1, shots=0):
    enemies = raw_enemies(guids)
    shots = [dict(x=0.0, y=0.0)] * shots
    return dict(
        time=time, last_action_seq=seq, reset_ack_seq=seq, reset_ok=True,
        player=dict(x=11.25, y=11.125, hp=3, max_hp=3, invuln=False, rolling=False),
        room=dict(fixed=True, escape_count=0, enemies=enemies),
        projectiles=dict(count=len(shots), enemy=len(shots), items=shots),
        events=dict(death_count=seq),
    )


class TestAdr136RosterValidation(unittest.TestCase):
    def env(self, expected, raw):
        env = EtgGymEnv(strict_arena_reset=True, expected_enemy_guids=expected)
        env.client = Mock()
        env.client.recv_obs.return_value = raw
        env.client.send_action.return_value = dict(seq=1)
        env._pack_obs = lambda r: r
        return env

    def test_default_keeps_legacy_three_enemy_count(self):
        # Synthetic frames without guid still pass under the default path.
        self.env(None, raw_frame([None] * 3)).reset()
        with self.assertRaisesRegex(RuntimeError, "Invalid fixed arena start"):
            self.env(None, raw_frame([BULLET_KIN_GUID] * 3 + [RED_SHOTGUN_GUID])).reset()

    def test_red_roster_accepts_three_kin_plus_one_red_in_any_order(self):
        orders = [
            [BULLET_KIN_GUID] * 3 + [RED_SHOTGUN_GUID],
            [RED_SHOTGUN_GUID, BULLET_KIN_GUID, BULLET_KIN_GUID, BULLET_KIN_GUID],
        ]
        for guids in orders:
            with self.subTest(order=guids):
                env = self.env(RED_SHOTGUN_ROSTER, raw_frame(guids))
                raw, info = env.reset()
                self.assertEqual(info["reset_wait_s"], 0.)
                self.assertEqual(len(raw["room"]["enemies"]), 4)
                self.assertEqual(env.expected_enemy_guids, RED_SHOTGUN_ROSTER)

    def test_red_roster_rejects_wrong_composition(self):
        bad = {
            "missing_red": [BULLET_KIN_GUID] * 3,
            "blue_instead_of_red": [BULLET_KIN_GUID] * 3
                                   + ["b54d89f9e802455cbb2b8a96a31e8259"],
            "two_red_one_kin": [BULLET_KIN_GUID, BULLET_KIN_GUID,
                                RED_SHOTGUN_GUID, RED_SHOTGUN_GUID],
            "extra_kin": [BULLET_KIN_GUID] * 4,
            "five_enemies": [BULLET_KIN_GUID] * 3 + [RED_SHOTGUN_GUID, BULLET_KIN_GUID],
            "missing_guid": [BULLET_KIN_GUID] * 3 + [""],
        }
        for name, guids in bad.items():
            with self.subTest(name=name), self.assertRaisesRegex(
                    RuntimeError, "Invalid fixed arena start"):
                self.env(RED_SHOTGUN_ROSTER, raw_frame(guids)).reset()

    def test_red_roster_keeps_other_strict_checks(self):
        raw = raw_frame(RED_SHOTGUN_ROSTER)
        raw["projectiles"] = dict(count=1, enemy=1, items=[dict(x=1.0, y=1.0)])
        with self.assertRaisesRegex(RuntimeError, "Invalid fixed arena start"):
            self.env(RED_SHOTGUN_ROSTER, raw).reset()

    def test_invalid_expected_roster_argument(self):
        for bad in ([], ("",), ("ok", 3), "not-a-tuple-of-guids"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                EtgGymEnv(expected_enemy_guids=bad)

    def test_default_and_kin_roster_constants(self):
        self.assertEqual(len(BULLET_KIN_ROSTER), 3)
        self.assertEqual(BULLET_KIN_ROSTER, (BULLET_KIN_GUID,) * 3)
        self.assertEqual(RED_SHOTGUN_ROSTER, BULLET_KIN_ROSTER + (RED_SHOTGUN_GUID,))
        # Configured three-kin roster also rejects a 4th red enemy.
        with self.assertRaisesRegex(RuntimeError, "Invalid fixed arena start"):
            self.env(BULLET_KIN_ROSTER, raw_frame(RED_SHOTGUN_ROSTER)).reset()


class TestAdr136FrameOk(unittest.TestCase):
    def test_default_frame_ok_keeps_three_count(self):
        frame_ok(raw_frame([None] * 3))
        with self.assertRaisesRegex(RuntimeError, "Unexpected enemy"):
            frame_ok(raw_frame(RED_SHOTGUN_ROSTER))

    def test_configured_frame_ok_checks_guid_multiset(self):
        raw = raw_frame(RED_SHOTGUN_ROSTER)
        frame_ok(raw, expected_enemy_guids=RED_SHOTGUN_ROSTER)
        for guids in (
            BULLET_KIN_ROSTER,
            [BULLET_KIN_GUID] * 3 + ["b54d89f9e802455cbb2b8a96a31e8259"],
            [BULLET_KIN_GUID, BULLET_KIN_GUID, RED_SHOTGUN_GUID, RED_SHOTGUN_GUID],
            [],
        ):
            with self.subTest(guids=guids), self.assertRaisesRegex(
                    RuntimeError, "Unexpected enemy roster"):
                frame_ok(raw_frame(guids), expected_enemy_guids=RED_SHOTGUN_ROSTER)

    def test_configured_frame_ok_still_checks_projectile_tally(self):
        raw = raw_frame(RED_SHOTGUN_ROSTER)
        raw["projectiles"]["enemy"] = 1
        with self.assertRaisesRegex(RuntimeError, "Unexpected enemy or projectile count"):
            frame_ok(raw, expected_enemy_guids=RED_SHOTGUN_ROSTER)


class TestAdr136RollArenaWiring(unittest.TestCase):
    def test_red_shotgun_flag_reaches_env_roster(self):
        from scripts.adr135_roll_env import arena

        client = Mock()
        default_env = arena(client=client)
        self.assertIsNone(default_env.unwrapped.base.expected_enemy_guids)
        red_env = arena(client=client, red_shotgun=True)
        self.assertEqual(red_env.unwrapped.base.expected_enemy_guids, RED_SHOTGUN_ROSTER)


if __name__ == "__main__":
    unittest.main()
