import unittest

from scripts.adr109_human import episode, follow, outcome, summarize


def tape(actions, hits=(), shifts=()):
    x, hp = 0., 3.
    rows = []
    for i, a in enumerate(actions):
        x += .125 * (i in shifts)
        hp -= .5 * (i in hits)
        rows.append(dict(episode=1, seq=100+i, t=i*.07, action=[a, 0],
                         player=dict(x=x, y=0., hp=hp, rolling=False),
                         info=dict(human_move=a, human_active=True, death_count=4,
                                   episode_reason="timeout" if i == len(actions)-1 else "running")))
    return rows


class FollowUp(unittest.TestCase):
    def test_windows_and_hit_deduplication(self):
        rows = tape([0]*10+[3]+[0]*12, hits=[7], shifts=[9, 10])
        events = episode(rows, lambda r: r["seq"] in {104, 105, 106, 109, 116})["alerts"]
        self.assertEqual([e["seq"] for e in events], [105, 106, 109, 116])
        self.assertEqual([e["first_in_run"] for e in events], [True, False, False, True])
        self.assertEqual([e["first_in_window"] for e in events], [True, False, True, True])
        self.assertEqual([e["opening"] for e in events], [True, True, True, False])
        totals = summarize([dict(e, session=1, episode=1) for e in events])
        self.assertEqual(totals["frames"]["unique_hits_six"], 1)
        self.assertEqual(totals["frames"]["six"]["hit_before_start"], 2)
        self.assertEqual(events[0]["command"], 5)
        self.assertEqual(events[0]["displacement"], 4)
        self.assertEqual(events[2]["command"], 1)

    def test_displacement_alone_is_not_a_command(self):
        e = follow(tape([0]*8, shifts=[2], hits=[1]), 0)
        self.assertIsNone(e["command"])
        self.assertEqual((e["displacement"], e["hit"]), (2, 1))
        self.assertEqual(outcome(e, 6), "hit_before_start")

    def test_horizons_and_order(self):
        for hit, status in [(3, "hit_before_start"), (4, "hit_at_start"), (5, "hit_after_start")]:
            e = follow(tape([0]*4+[1]*3, hits=[hit], shifts=[4]), 0)
            self.assertEqual(outcome(e, 6), status)
            self.assertEqual(e["command_ms"], 280)
            if hit > 3:
                self.assertEqual(outcome(e, 3), "held_unhurt")

    def test_incomplete_and_broken_boundary(self):
        rows = tape([0]*7+[1])
        event, = episode(rows, lambda r: r["seq"] == 106)["alerts"]
        self.assertEqual(outcome(event, 3), "incomplete")
        for key in ("episode", "seq"):
            bad = rows[:-1]+[dict(rows[-1], **{key: 42})]
            with self.assertRaises(AssertionError):
                episode(bad, lambda r: True)
        rows[-1]["info"]["death_count"] += 1
        with self.assertRaises(AssertionError):
            episode(rows, lambda r: True)
