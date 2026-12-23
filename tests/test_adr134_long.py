import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import torch

from scripts import adr134_long as r
from scripts.adr100_episodes import build_buffer


class LongRun(unittest.TestCase):
    def test_timeout_requires_one_unanswered_action_after_valid_prefix(self):
        raw = dict(reset_ack_seq=1)
        rows = [dict(raw=raw, seq=1, terminated=False, truncated=False)]
        failure = dict(raw=raw, requested=2, step=1, action=3)
        request = dict(seq=2, move=3, reset=0, shoot=0, roll=0, reload=0, interact=0, aim=0)
        events = [dict(kind="recv", raw=raw, status="reset", requested=1, at_ns=1),
                  dict(kind="send", request=request, at_ns=2),
                  dict(kind="read_error", error="TimeoutError('timed out')", at_ns=3)]
        with patch.object(r.p, "read_rows", return_value=events):
            r.t.verify_step_timeout(None, rows, failure)
            for obj, change in [(request, dict(seq=3)), (request, dict(move=4)),
                                (rows[0], dict(terminated=True)), (events[-1], dict(error="disconnect")),
                                (failure, dict(raw=None)), (events[-1], dict(at_ns=1))]:
                with patch.dict(obj, change), self.assertRaises(AssertionError):
                    r.t.verify_step_timeout(None, rows, failure)
            rows.append(dict(rows[0], seq=2))
            request.update(seq=3)
            failure.update(requested=3, step=2)
            with patch.object(r.p, "verify_wire", return_value=dict(pending_events=["send", "read_error"])):
                r.t.verify_step_timeout(None, rows, failure)
            with patch.object(r.p, "verify_wire", return_value=dict(
                    pending_events=["send", "old", "read_error"])), self.assertRaises(AssertionError):
                r.t.verify_step_timeout(None, rows, failure)

    def test_phases_and_seeds(self):
        entries = list(r.plan())
        self.assertEqual(len(set(e[1] for e in entries)), 628)
        self.assertEqual(sum(e[3] for e in entries), 512)
        for i in range(8):
            block = entries[66*i:66*(i+1)]
            self.assertTrue(all(e[3] for e in block[:64]))
            self.assertEqual([e[2:] for e in block[64:]], [(True, False), (False, False)])
        self.assertEqual([e[2:] for e in entries[-100:]], [(True, False), (False, False)]*50)

    def test_no_early_stop_for_single_bad_episode(self):
        good = dict(reason="timeout", changes=10, dominant=.4, long_hits=0, peak_stop_hits=0,
                    wall=dict(moves=50, blocked=0))
        bad = dict(good, long_hits=2)
        self.assertIsNone(r.stop_reason([bad]+[good]*31))
        self.assertIsNone(r.stop_reason([bad]*16+[good]*16))
        self.assertIsNotNone(r.stop_reason([bad, good]*16))
        self.assertIsNotNone(r.stop_reason([dict(good, changes=0)]*3))

    def test_resume_reproduces_optimizer_and_next_minibatches(self):
        torch.set_num_threads(1)
        bc = r.p.FrozenBC()
        def fresh():
            model = r.p.new_ppo(bc.bc, r.t.TemporalArena(r.p.traced_arena()))
            r.m.configure(model)
            return model
        def step(model, path):
            torch.manual_seed(17)
            frames = r.t.expand(torch.rand(151, 9, 17), [151])
            rows = [dict(obs=frames[0].numpy(), terminated=False, truncated=False)]
            with r.c.sampling(model.policy, "mix"):
                for i in range(150):
                    a, v, lp = r.p.decision(model, frames[i].numpy(), False)
                    rows.append(dict(obs=frames[i+1].numpy(), action=a, value=v, logp=lp,
                                     reward=.01 if i < 149 else -.5, terminated=i == 149, truncated=False))
            buf, _ = build_buffer(model, rows)
            with patch.object(r.p, "drift", return_value=dict(bc_kl=0.)):
                return r.m.optimize(model, buf, path, None, [])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = fresh()
            step(model, root/"first.zip")
            r.write(root/"rng.json", r.shuffle())
            expected = step(model, root/"second.zip")
            restored = fresh()
            r.restore(restored, root/"first.zip", r.p.load(root/"rng.json"))
            self.assertEqual(expected, step(restored, root/"resumed.zip"))
            r.t.verify_checkpoint(restored, root/"second.zip")
            model.env.close()
            restored.env.close()
