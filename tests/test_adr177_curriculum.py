import unittest
from scripts.adr177_curriculum import Ack, Score, Task


def frame(n, **overrides):
    values = dict(episode="a", seq=n+2, time=3+n*.1, pos=(10.,10. if n else 9.), move=0,
                  rolling=False, damage=0., dead=False, hazards=())
    values.update(overrides)
    return Ack(**values)


class CurriculumTests(unittest.TestCase):
    def test_goal_and_absence(self):
        vec = [Score(t).feed(frame(0)) for t in (
            Task("reach",(12,10)),Task("evade",(8,10)),Task("survive",None))]
        self.assertEqual([len(v) for v in vec],[7]*3)
        self.assertEqual([v[1] for v in vec],[.1,-.1,0])
        self.assertEqual(vec[2][:4],(0,0,0,0))

    def test_stop_hold_and_damage(self):
        for damage, outcome in [(0,"arrived_clean"),(.5,"arrived_hurt")]:
            s = Score(Task("reach",(10,10),.4))
            for i in range(5):
                self.assertEqual(s.finish(),"incomplete")
                s.feed(frame(i,damage=damage if i==4 else 0))
            self.assertEqual(s.finish(),outcome)
            with self.assertRaises(ValueError):
                s.feed(frame(5))

    def test_depart_or_roll(self):
        for kwargs in (dict(pos=(11.,10.)),dict(rolling=True),dict(move=1)):
            s = Score(Task("choice",(10,10),.4))
            for i in range(5):
                s.feed(frame(i,**(kwargs if i==2 else {})))
            self.assertEqual(s.finish(),"timeout")

    def test_death_first(self):
        s = Score(Task("reach",(10,10),.4))
        for i in range(5):
            s.feed(frame(i,dead=i==4))
        self.assertEqual(s.finish(),"death")

    def test_no_roll_needed(self):
        for active, end in [(True,"arrived_clean"),(False,"invalid_inactive")]:
            s = Score(Task("cross",(10,10)))
            for i in range(5):
                s.feed(frame(i,hazards=("fixture",),active=active))
            self.assertEqual(s.finish(),end)

    def test_data_errors(self):
        for kwargs in [dict(seq=2),dict(seq=6),dict(episode="b"),dict(hazards=None),
                       dict(time=4.),dict(time=3.),dict(pos=(float("nan"),0))]:
            s = Score(Task("reach",(10,10)))
            s.feed(frame(0))
            with self.assertRaises(ValueError):
                s.feed(frame(1,**kwargs))
        with self.assertRaises(ValueError):
            Score(Task("cross",(10,10))).feed(frame(0))

    def test_spawn_on_goal(self):
        with self.assertRaisesRegex(ValueError,"spawn inside"):
            Score(Task("reach",(10,9))).feed(frame(0))

    def test_repeatable_survival(self):
        def run():
            s = Score(Task("survive",None,.4))
            vectors = [s.feed(frame(i)) for i in range(5)]
            return vectors, s.finish()
        self.assertEqual(run(),run())
        self.assertEqual(run()[1],"survived")
