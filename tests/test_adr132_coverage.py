import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import torch

from scripts.adr132_coverage import (aggregate, clipped_wire, eligible, mixture, old_ack_wire, opportunities,
                                     p, plan, sampling, PAIRS)
from scripts.adr132_report import prior_ms


class Coverage(unittest.TestCase):
    def test_prior_time_excludes_the_current_action(self):
        rows = [dict(action=a, raw=dict(time=clock)) for a, clock in
                zip([None, 2, 0, 0, 0, 0, 0, 0, 4], [0, .1, .2, .3, .4, .5, .65, .8, .98])]
        self.assertEqual(prior_ms(rows, dict(start=2, step=8, action=4)), 700)

    def test_old_ack_only_allows_a_clean_rejected_tail(self):
        def raw(i, ack):
            return dict(seq=10+i, frame=20+i, time=.06*i, last_action_seq=ack, reset_ok=True,
                        reset_ack_seq=1, room=dict(fixed=True, escape_count=0, enemies=[1, 2, 3]),
                        projectiles=dict(enemy=0, items=[]), events=dict(death_count=2),
                        player=dict(hp=3, rolling=False))
        before, stale, after = raw(0, 5), raw(1, 5), raw(2, 6)
        rows = [dict(raw=before, seq=5), dict(raw=after, seq=6, action=4)]
        events = [dict(raw=before, at_ns=1), dict(request=dict(move=4, reset=0, seq=6), at_ns=2),
                  dict(raw=stale, at_ns=3, kind="recv", requested=6, gap=False),
                  dict(raw=after, at_ns=4, kind="recv", requested=6, gap=False)]
        with patch.object(p, "read_rows", return_value=events), patch.object(
                p, "verify_wire", side_effect=lambda *_: dict(pending_events=["send", "old", "match"])):
            self.assertEqual(old_ack_wire(None, rows)["rejected_tail"], ["send", "old", "match"])
            prefix = [dict(seq=4)] + rows
            with self.assertRaises(AssertionError):
                clipped_wire(None, prefix)
            with patch.dict(after, time=.21):
                self.assertEqual(clipped_wire(None, prefix)["rejected_tail"], ["send", "old", "match"])
                with self.assertRaises(AssertionError):
                    old_ack_wire(None, rows)
                with patch.object(p, "verify_wire", return_value=dict(
                        pending_events=["send", "old", "old", "match"])), self.assertRaises(AssertionError):
                    clipped_wire(None, prefix)
                for change in (dict(seq=12), dict(last_action_seq=6), dict(player=dict(hp=2.5, rolling=False))):
                    with patch.dict(stale, change), self.assertRaises(AssertionError):
                        clipped_wire(None, prefix)
            for change in (dict(seq=12), dict(last_action_seq=6), dict(reset_ack_seq=2),
                           dict(player=dict(hp=2.5, rolling=False)), dict(time=.15)):
                with patch.dict(stale, change), self.assertRaises(AssertionError):
                    old_ack_wire(None, rows)

    def test_pairs_balance_order_and_share_only_within_pair(self):
        entries = list(plan())
        self.assertEqual(len(entries), 2*PAIRS)
        self.assertEqual(len(set(seed for _, seed, _ in entries)), PAIRS)
        for i, (left, right) in enumerate(zip(entries[::2], entries[1::2])):
            self.assertEqual(left[1], right[1])
            self.assertEqual(left[2], "mix" if i % 2 else "base")
            self.assertNotEqual(left[2], right[2])

    def test_mixture_has_exploration_and_gradients(self):
        x = torch.tensor([[1., 2., 3.], [0., 0., 0.], [120., -110., -111.]], requires_grad=True)
        logq = mixture(x)
        self.assertTrue(torch.isfinite(logq).all())
        self.assertTrue((logq.exp()+1e-7 >= .25*x.softmax(-1)).all())
        torch.testing.assert_close(logq.exp().sum(1), torch.ones(3))
        torch.testing.assert_close(logq.exp(), .25*x.softmax(-1) + .75*(6*x).softmax(-1))
        logq[:, 0].sum().backward()
        self.assertTrue(torch.isfinite(x.grad).all() and x.grad.abs().sum() > 0)

    def test_hook_removed_even_on_failure(self):
        policy = SimpleNamespace(action_net=torch.nn.Identity())
        x = torch.arange(9, dtype=torch.float32)
        with self.assertRaises(RuntimeError):
            with sampling(policy, "mix"):
                torch.testing.assert_close(policy.action_net(x), mixture(x))
                raise RuntimeError("abort")
        self.assertIs(policy.action_net(x), x)

    def test_no_double_count_and_no_cross_episode_merge(self):
        d = dict(age=np.array([5, 6, 7, 8, 0]), near=np.array([1, 1, 0, 1, 1], bool),
                 action=np.array([0, 0, 0, 3, 4]), loss=np.array([0, .5, 0, 0, 0]))
        events = opportunities(d, [119, 120, 121, 151, 152])
        self.assertEqual([e["step"] for e in events], [2, 4])
        self.assertEqual(events[0]["start"], events[1]["start"])
        g = dict(mode="mix", events=events, seconds=30., steps=200, changes=4, damage=.5,
                 hits=1, stop_hits=1, long_hits=1, stops=8, long_steps=2, reason="death",
                 max_dt_ms=152, peak_stop=8, error=0, bins=[0, 20, 178, 2],
                 wall=dict(peak=1, idle=1, moves=192, blocked=0, blocked_hits=0))
        s = aggregate({"a": g, "b": g})["mix"]
        self.assertEqual((s["runs"], s["held_runs"], s["moved_runs"]), (2, 2, 2))
        self.assertEqual((s["near"], s["held_hits"], s["near_games"]), (4, 2, 2))
        self.assertEqual((s["per_k"], s["per_min"]), (10, 4))
        self.assertEqual(s["near_bins"], [0, 2, 0, 2])

    def test_coverage_alone_is_insufficient(self):
        a = dict(games=PAIRS, per_k=1., per_min=.5, runs_min=.4, deaths=1, damage_min=1.)
        b = dict(a, per_k=2., per_min=1., runs_min=.5, runs=8, near_games=5,
                 held_runs=3, moved_runs=5, damage_min=1.25)
        self.assertTrue(eligible(dict(base=a, mix=b)))
        for change in (dict(games=PAIRS-1), dict(per_min=.99), dict(deaths=2), dict(held_runs=2),
                       dict(near_games=4), dict(damage_min=1.251), dict(runs=7)):
            self.assertFalse(eligible(dict(base=a, mix=dict(b, **change))))
