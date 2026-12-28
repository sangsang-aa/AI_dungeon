import unittest
from etg_gym.distance_penalty import extra_reward, multiplier


class DistanceTest(unittest.TestCase):
    def setUp(self):
        self.before = dict(player=dict(x=0., y=0.), room=dict(enemies=[
            dict(actor_id=7, x=1., y=0.), dict(actor_id=9, x=0., y=4.)]))

    def penalty(self, kind, actor, amount=.5):
        return extra_reward(self.before, dict(amount=amount,source=dict(kind=kind,actor=actor)))

    def test_only_the_source(self):
        self.assertEqual(self.penalty("enemy_bullet",9),0)
        self.assertEqual(self.penalty("trap_bullet",7),0)
        self.assertEqual(self.penalty("enemy_bullet",8),0)
        self.assertEqual(self.penalty("enemy_body_contact",7,0),0)
        self.assertAlmostEqual(self.penalty("enemy_bullet",7),-1/6)
        self.assertAlmostEqual(self.penalty("enemy_body_contact",7,1),-1/3)

    def test_bounds(self):
        self.assertEqual(multiplier(3),1)
        self.assertEqual(multiplier(0),1.5)
        self.assertEqual(multiplier(0,boost=0),1)
        self.assertEqual(multiplier(None),1)
        for invalid in (-1,float("nan")):
            with self.assertRaises(ValueError):
                multiplier(invalid)
