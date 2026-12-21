import unittest

from scripts.adr090_stop_damage import forecast, reconstruct_raw
from etg_gym.mpc import features, stop_guard


class TestStopDanger(unittest.TestCase):
    def test_only_redirect_imminent_avoidable_contact(self):
        threat = dict(x=8., y=10., vx=9., vy=0., radius=.375)
        raw = reconstruct_raw(dict(player=dict(x=10., y=10.), enemies=[threat],
                                   room=dict(base_x=0, base_y=0, dims_x=20, dims_y=20)))
        self.assertIn(1, stop_guard(raw))
        self.assertNotIn(7, stop_guard(raw))
        raw["player"]["invuln"] = True
        self.assertFalse(stop_guard(raw))
        raw["player"]["invuln"] = False
        raw["projectiles"]["items"] = raw["room"]["enemies"]
        raw["room"]["enemies"] = []
        self.assertIn(1, stop_guard(raw))
        threat["x"] = 7.
        self.assertFalse(stop_guard(raw))
        threat["x"] = 10.
        self.assertFalse(stop_guard(raw))

    def test_incoming_actor_without_bullets(self):
        actor = dict(x=7., y=10., vx=8., vy=0., radius=.375)
        row = dict(player=dict(x=10., y=10.), enemies=[actor], projectiles=[],
                   room=dict(base_x=0, base_y=0, dims_x=20, dims_y=20))
        risk = forecast(row)
        self.assertLess(risk["body"], 0)
        self.assertGreater(risk["bullet"], 0)
        self.assertGreater(risk["best_move"], 0)
        obs = features(reconstruct_raw(row), 0, .3)
        self.assertGreater(obs[0, 1], obs[1, 1])
        actor["vx"] = -8.
        self.assertEqual(features(reconstruct_raw(row), 0, .3)[0, 1], 0)
        actor["vx"] = 8.
        row["projectiles"] = row.pop("enemies")
        risk = forecast(row)
        self.assertLess(risk["bullet"], 0)
        self.assertGreater(risk["body"], 0)
