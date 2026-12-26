"""ADR-136 stage 1 live probe helpers: offline analysis, contracts, frozen entry."""
import inspect
import math
import unittest
from pathlib import Path

from scripts import adr100_episodes, adr135_ppo
from scripts import adr136_red_shotgun_live as live
from etg_gym.env import BULLET_KIN_GUID, RED_SHOTGUN_GUID, RED_SHOTGUN_ROSTER

KIN = BULLET_KIN_GUID
RED = RED_SHOTGUN_GUID


def raw_row(t, *, guids=None, bullets=None, red_hp=15.0, player=(274.25, 17.125)):
    guids = list(RED_SHOTGUN_ROSTER if guids is None else guids)
    positions = [(271.25, 20.719), (274.25, 21.719), (277.25, 20.719), (274.25, 23.125)]
    enemies = [dict(guid=g, x=positions[i][0], y=positions[i][1], vx=0.0, vy=0.0,
                    hp=red_hp if g == RED else 15.0, max_hp=15.0, radius=0.375)
               for i, g in enumerate(guids)]
    items = list(bullets or [])
    return dict(
        time=t,
        player=dict(x=player[0], y=player[1], hp=3.0, max_hp=3.0, invuln=False, rolling=False),
        room=dict(fixed=True, escape_count=0, enemies=enemies),
        projectiles=dict(count=len(items), enemy=len(items), items=items),
        events=dict(death_count=0, roll=dict(id=0, vulnerable=False, threats=0, crossed=False,
                                             matched=False, contact=False)),
    )


class TestAnalyzeRows(unittest.TestCase):
    def test_attributes_new_bullet_moving_from_red_enemy(self):
        b1 = dict(x=274.25, y=23.0, vx=0.0, vy=-6.0, radius=0.18)
        b2 = dict(x=274.25, y=23.0 - 6.0 * 0.1, vx=0.0, vy=-6.0, radius=0.18)
        b3 = dict(x=274.25, y=23.0 - 6.0 * 0.2, vx=0.0, vy=-6.0, radius=0.18)
        rows = [dict(raw=raw_row(0.0)), dict(raw=raw_row(0.1, bullets=[b1])),
                dict(raw=raw_row(0.2, bullets=[b2])), dict(raw=raw_row(0.3, bullets=[b3]))]
        out = live.analyze_rows(rows)
        self.assertEqual(out["new_bullets"], 1)
        self.assertEqual(out["attributed_new_bullets"][RED], 1)
        self.assertEqual(out["attributed_new_bullets"][KIN], 0)
        self.assertEqual(out["unmatched_new_bullets"], 0)
        self.assertEqual(out["max_volley_per_step"][RED], 1)
        self.assertEqual(out["projectile_frames"], 3)
        self.assertEqual(out["projectile_max"], 1)
        self.assertEqual(out["enemy_count_values"], [4])
        self.assertTrue(out["red_always_present"])
        self.assertEqual(out["red_hp_initial"], 15.0)
        self.assertEqual(out["red_hp_min"], 15.0)
        self.assertFalse(out["red_damaged"])
        self.assertEqual(out["shotgun_volleys"], 0)
        self.assertEqual(out["shotgun_volley_sizes"], [])

    def test_unmatched_new_bullet_is_not_attributed(self):
        far = dict(x=270.0, y=15.0, vx=0.0, vy=0.0, radius=0.18)
        out = live.analyze_rows([dict(raw=raw_row(0.0)), dict(raw=raw_row(0.1, bullets=[far]))])
        self.assertEqual(out["new_bullets"], 1)
        self.assertEqual(out["unmatched_new_bullets"], 1)
        self.assertEqual(out["attributed_new_bullets"][RED], 0)
        self.assertEqual(out["attributed_new_bullets"]["unknown"], 1)

    def test_red_damage_and_missing_red_detected(self):
        rows = [dict(raw=raw_row(0.0, red_hp=15.0)), dict(raw=raw_row(0.1, red_hp=12.0))]
        out = live.analyze_rows(rows)
        self.assertTrue(out["red_damaged"])
        self.assertEqual(out["red_hp_min"], 12.0)
        missing = [dict(raw=raw_row(0.0, guids=[KIN] * 3)),
                   dict(raw=raw_row(0.1, guids=[KIN] * 3))]
        out2 = live.analyze_rows(missing)
        self.assertFalse(out2["red_always_present"])
        self.assertEqual(out2["enemy_count_values"], [3])

    def test_volley_counts_per_step(self):
        bullets = [dict(x=274.25, y=23.0, vx=float(i), vy=-6.0, radius=0.18)
                   for i in range(5)]
        rows = [dict(raw=raw_row(0.0)), dict(raw=raw_row(0.1, bullets=bullets))]
        out = live.analyze_rows(rows)
        self.assertEqual(out["max_volley_per_step"][RED], 5)
        self.assertEqual(out["attributed_new_bullets"][RED], 5)
        self.assertEqual(out["shotgun_volleys"], 1)
        self.assertEqual(out["shotgun_volley_sizes"], [5])
        self.assertEqual(out["shotgun_volley_times"], [0.1])


class TestEpisodeValidation(unittest.TestCase):
    def stats(self, det=True):
        return dict(steps=10, reason="timeout", seconds=60.0, damage=0.0, starts=0,
                    effective=0, roll_hits=0, contacts=0, max_dt_ms=80.0, reset_wait_s=0.0,
                    deterministic=det, training=False, bonus_enabled=False)

    def rows(self):
        raw = raw_row(0.0)
        raw["player"].update(hp=3.0, max_hp=3.0, invuln=False, rolling=False)
        raw["projectiles"].update(count=0, enemy=0, items=[])
        end = raw_row(1.0)
        end["player"]["hp"] = 2.5
        return [dict(raw=raw, action=None, terminated=False, truncated=False),
                dict(raw=end, action=[3, 0], terminated=True, truncated=False)]

    def test_valid_episode_summary(self):
        rows = self.rows()
        analysis = live.analyze_rows(rows)
        s = live.validate_episode("e", 1, True, rows, self.stats(True), analysis)
        self.assertEqual(s["reset"]["enemy_guids"], sorted(RED_SHOTGUN_ROSTER))
        self.assertTrue(s["replay_verified"])

    def test_dirty_reset_or_roster_change_rejected(self):
        base_rows = self.rows()
        analysis = live.analyze_rows(base_rows)
        bad = self.rows()
        bad[0]["raw"]["player"]["hp"] = 2.5
        with self.assertRaisesRegex(RuntimeError, "dirty reset"):
            live.validate_episode("e", 1, True, bad, self.stats(True), analysis)
        bad2 = self.rows()
        bad2[0]["raw"]["room"]["enemies"] = bad2[0]["raw"]["room"]["enemies"][:3]
        with self.assertRaisesRegex(RuntimeError, "roster mismatch"):
            live.validate_episode("e", 1, True, bad2, self.stats(True),
                                  live.analyze_rows(bad2))
        bad3 = self.rows()
        bad3[-1]["terminated"] = False
        with self.assertRaisesRegex(RuntimeError, "terminate"):
            live.validate_episode("e", 1, True, bad3, self.stats(True), analysis)

    def test_metadata_and_dt_checked(self):
        rows = self.rows()
        analysis = live.analyze_rows(rows)
        with self.assertRaisesRegex(RuntimeError, "metadata"):
            live.validate_episode("e", 1, True, rows, self.stats(False), analysis)
        st = self.stats(True)
        st["max_dt_ms"] = 250.0
        with self.assertRaisesRegex(RuntimeError, "dt exceeded"):
            live.validate_episode("e", 1, True, rows, st, analysis)


class TestContracts(unittest.TestCase):
    def test_episode_schedule(self):
        self.assertEqual(len(live.EPISODES), 2)
        self.assertEqual(len({s for _, s, _ in live.EPISODES}), 2)
        self.assertEqual([d for _, _, d in live.EPISODES], [True, False])

    def test_capture_replay_and_collect_accept_roster(self):
        for fn in (adr135_ppo.capture, adr135_ppo.replay):
            sig = inspect.signature(fn)
            self.assertIn("red_shotgun", sig.parameters)
            self.assertIs(sig.parameters["red_shotgun"].default, False)
        self.assertIn("expected_enemy_guids", inspect.signature(adr100_episodes.collect).parameters)
        from scripts import adr135_coverage
        cov = inspect.signature(adr135_coverage.check_rejection)
        self.assertIn("red_shotgun", cov.parameters)
        self.assertIs(cov.parameters["red_shotgun"].default, False)

    def test_frozen_weight_matches_record(self):
        if live.WEIGHT.exists() and live.WEIGHT_RECORD.exists():
            record = live.p.load(live.WEIGHT_RECORD)
            self.assertEqual(live.sha256(live.WEIGHT), record["sha256"])


if __name__ == "__main__":
    unittest.main()
