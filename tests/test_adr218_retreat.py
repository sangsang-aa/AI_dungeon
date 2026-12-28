import unittest

from scripts.adr218_retreat import retreat, predict_proximity, SHORT


class RetreatTest(unittest.TestCase):
    def setUp(self):
        self.frame = dict(player=dict(x=10., y=10., rolling=False, invuln=False),
                          projectiles=dict(count=0),
                          room=dict(fixed=True, dims_x=20, dims_y=20, base_x=0, base_y=0,
                                    enemies=[dict(x=11.5, y=10., vx=0., vy=0.)]))

    def test_single_step_and_legal_mask(self):
        f = self.frame
        a = retreat(f, 0, free=True)
        self.assertIn(a, range(1, 9))
        self.assertGreater(predict_proximity(f, horizon=SHORT).nearest[a, 2], 2.4)
        self.assertEqual(retreat(f, 0, free=True, legal=[]), 0)
        self.assertNotEqual(retreat(f, 0, free=True, legal=set(range(1, 9))-{a}), a)
        f["room"]["enemies"][0]["x"] = 13.1
        self.assertEqual(retreat(f, 0, free=True), 0)

    def test_existing_control(self):
        f = self.frame
        for a in range(1, 17):
            self.assertEqual(retreat(f, a, free=True), a)
        self.assertEqual(retreat(f, 0, free=False), 0)
        for flag in ("invuln", "rolling"):
            f["player"][flag] = True
            self.assertEqual(retreat(f, 0, free=True), 0)
            f["player"][flag] = False
        f["projectiles"]["count"] = 1
        self.assertEqual(retreat(f, 0, free=True), 0)

    def test_second_enemy_and_wall(self):
        f = self.frame
        first = retreat(f, 0, free=True)
        f["room"]["enemies"].append(dict(x=8.5, y=10., vx=0., vy=0.))
        self.assertNotEqual(retreat(f, 0, free=True), first)
        f["room"]["enemies"].pop()
        f["player"]["x"] = 2.
        f["room"]["enemies"][0]["x"] = 3.5
        self.assertEqual(retreat(f, 0, free=True, legal=[first]), 0)
