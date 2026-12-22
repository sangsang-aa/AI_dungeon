import unittest

from scripts.adr115_ppo import plan
from scripts.adr116_sampling import N, check_sample, first_decisions, follow, schedule, total, verify_stop


def game(name, events, complete=True):
    return dict(name=name, complete=complete, steps=80, events=events, reason="timeout",
                groups={"risk": {"steps": len(events)}}, max_dt_ms=80., damage=0.,
                hits=0, stop_hits=0, long_hits=0, long_steps=0)


def sample(actions, losses, i=0):
    data = dict(age=[6+j for j in range(len(actions))], loss=losses, action=actions)
    return dict(follow(data, i, [.25 if a else 0 for a in actions]), top=0)


class BatchSampling(unittest.TestCase):
    def test_supplement_uses_exact_remaining_seeds(self):
        jobs = schedule(True)
        self.assertEqual(schedule()[:34] + jobs, schedule())
        self.assertEqual(jobs[0], ("ep035", 20264255))
        self.assertEqual(jobs[-1], ("ep064", 20264284))
        verify_stop([], "lost", dict(name="ep035", error="lost"), True)

    def test_only_supplement_accepts_verified_death(self):
        death = dict(game("ep035", []), behavior_flags=["survival"], reason="death")
        check_sample(death, True)
        self.assertEqual(death["behavior_flags"], ["survival"])
        with self.assertRaises(RuntimeError):
            check_sample(death, False)
        for change in (dict(complete=False), dict(reason="timeout"), dict(long_hits=2),
                       dict(behavior_flags=["survival", "changes"])):
            with self.assertRaises(RuntimeError):
                check_sample(dict(death, **change), True)
        verify_stop([dict(death, name=name) for name, _ in schedule(True)], None, None, True)

    def test_complete_death_must_explain_batch_stop(self):
        ok = dict(game("ep001", []), behavior_flags=[])
        dead = dict(game("ep002", []), behavior_flags=["survival"], reason="death")
        error = repr(RuntimeError("Behavior checks failed: ['survival']"))
        verify_stop([ok, dead], error, None)
        for games, reason in (([ok], error), ([ok, dead], "other"), ([dead, ok], error)):
            with self.assertRaises(AssertionError):
                verify_stop(games, reason, None)

    def test_interrupted_episode_needs_matching_failure(self):
        partial = game("ep001", [], complete=False)
        failure = dict(name="ep001", error="interrupted")
        verify_stop([partial], "interrupted", failure)
        with self.assertRaises(AssertionError):
            verify_stop([partial], "interrupted", None)
        with self.assertRaises(AssertionError):
            verify_stop([partial], "interrupted", dict(failure, name="ep002"))

    def test_seed_plan_separate_from_training_and_eval(self):
        seeds = {s for _, s in schedule()}
        self.assertEqual(len(seeds), N)
        self.assertEqual(len(dict(schedule())), N)
        self.assertFalse(seeds & {s for _, s, _, _ in plan()+plan(True)})

    def test_same_hit_multiple_decisions_and_distinct_episodes(self):
        events = [sample([0, 0, 0], [0, 0, .5], i) for i in (0, 1)]
        r = total([game("a", events), game("b", events)])
        self.assertEqual((r["near"], r["near_runs"], r["held_hit_runs"]), (4, 2, 2))
        self.assertEqual(r["held_hit_steps"], [["a", 3], ["b", 3]])
        self.assertFalse(r["coverage"])

    def test_stop_attribution_ends_at_restart(self):
        for hits in ([0, .5, 0], [0, 0, .5]):
            e = sample([0, 3, 0], hits)
            self.assertEqual(e["first_move"], 2)
            self.assertFalse(e["held_hits"])
        self.assertEqual(sample([0, 0, 1], [0, .5, 0])["held_hits"], [2])
        self.assertFalse(sample([0]*4, [0, 0, 0, .5])["hits"])

    def test_short_tail_and_partial_are_not_complete_games(self):
        a = game("a", [sample([0], [0])])
        b = game("b", [sample([1], [0])], complete=False)
        self.assertFalse(total([a, b])["coverage"])
        self.assertEqual(total([b])["episodes"], 0)
        self.assertIsNone(total([b])["near_per_1000"])
        b["complete"] = True
        result = total([a, b])
        self.assertTrue(result["coverage"])
        self.assertEqual(result["incomplete_three"], 2)
        self.assertEqual(result["moved_displaced"], 1)

    def test_first_decision_attributes_damage_once(self):
        a = game("a", [sample([0, 0, 1], [0, 0, .5], i) for i in range(3)])
        b = game("b", [sample([0, 1, 1], [0, 0, .5])])
        c = game("c", [sample([0], [0])])
        d = game("d", [sample([0, 1], [.5, 0])])
        ignored = game("e", [sample([0], [.5])], complete=False)
        runs = first_decisions([a, b, c, d, ignored])
        self.assertEqual([r["outcome"] for r in runs],
                         ["hit_at_start", "hit_after_start", "incomplete", "hit_held"])
        self.assertEqual(runs[0]["first_move"], 3)
