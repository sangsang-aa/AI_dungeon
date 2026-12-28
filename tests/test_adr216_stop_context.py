import unittest

from scripts import adr216_stop_context as audit


class StopContextTest(unittest.TestCase):
    def test_overlap_and_tail(self):
        rows = [(t, i, "quiet") for i, t in enumerate([0., .99, 1., 2.01])]
        self.assertEqual(list(audit.windows(rows, 3.)), [rows[0], rows[2]])

    def test_distinct_attack_source_and_exclusions(self):
        frame = dict(player=dict(x=0, y=0, invuln=False, rolling=False),
                     projectiles=dict(count=0),
                     room=dict(enemies=[dict(x=x, y=0, gun=dict(configured=True,
                                    prefire=False, firing=False)) for x in (2., 5., 6.)]))
        enemies = frame["room"]["enemies"]
        self.assertEqual(audit.classify(frame), "near_quiet")
        enemies[2]["gun"]["firing"] = True
        self.assertEqual(audit.classify(frame), "near_signal")
        enemies[0]["x"] = 3.
        self.assertEqual(audit.classify(frame), "middle_signal")
        enemies[0]["x"] = 3.01
        self.assertEqual(audit.classify(frame), "far_signal")
        frame["player"]["invuln"] = True
        self.assertIsNone(audit.classify(frame))
        frame["player"]["invuln"] = False
        frame["projectiles"]["count"] = 1
        self.assertIsNone(audit.classify(frame))

    def test_real_damage_before_next_action(self):
        rows, _ = audit.episode(audit.ROOT / "B/eval/05/accepted.json")
        row = next(r for r in rows if r["seq"] == 339126)
        self.assertEqual(row["group"], "near_quiet")
        self.assertEqual(row["losses"][0]["seq"], 339138)
        self.assertEqual(row["losses"][0]["last_stop"], 339137)
        self.assertEqual(row["move_ms"], 810)
        self.assertTrue(row["visible_on_move"])
        self.assertEqual(row["walk_options"], [5, 6, 7, 8])
