from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
import torch

from scripts.adr100_episodes import build_buffer
from scripts import adr131_temporal_ppo as temporal
from scripts.adr131_behavior import timed_history
from scripts.adr131_temporal_ppo import TemporalArena, check_update, expand, p, plan


class TemporalPPO(unittest.TestCase):
    def test_time_diagnostic_preserves_regular_history_and_excludes_future(self):
        x = torch.rand(10, 9, 17)
        regular = expand(x, [10])
        torch.testing.assert_close(timed_history(regular, np.arange(10) / 15), regular)
        sparse = timed_history(regular, np.arange(10)*.16)
        torch.testing.assert_close(sparse[2, :, 16:32], x[2, :, :16]-x[1, :, :16])
        self.assertFalse(sparse[0, :, 16:64].any())

    def test_wall_diagnostic_keeps_original_evaluation_limit(self):
        raw = dict(player=dict(x=2, y=2), room=dict(base_x=0, base_y=0))
        def row(a, d, reason="running"):
            return dict(raw=raw, action=a, info=dict(displacement=d, damage_taken=.5, episode_reason=reason))
        rows = [{}] + [row(0, 0), row(1, 0), row(1, -1, "death")] + [row(1, .4)]*8
        wall = temporal.wall_stats(rows)
        self.assertEqual(wall, dict(moves=10, blocked=1, idle=1, blocked_hits=1, peak=2))
        stats = dict(steps=11, pinned=2/11, long_hits=0, behavior_flags=["stuck"])
        temporal.check_wall_training(stats, wall)
        with self.assertRaises(RuntimeError):
            p.check_stats(stats, True)
        with self.assertRaises(RuntimeError):
            temporal.check_wall_training(stats, dict(wall, moves=9))
        with self.assertRaises(RuntimeError):
            temporal.check_wall_training(dict(stats, behavior_flags=["stuck", "dominance"]), wall)

    def test_resume_only_unupdated_timeouts_and_keep_sources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            error = temporal.RESET_TIMEOUT
            failure = dict(name="train03", error=error, raw=None, action=None, requested=1, step=0)
            prior = dict(games=dict(train01={}, train02={}), sources=dict(train01="first"),
                         stopped_at="train03", setup={}, error=error, passed=False)
            p.save_json(root / "summary.json", prior)
            p.save_json(root / "failure.json", failure)
            sources, _ = temporal.resume_sources(root, {})
            self.assertEqual(sources, dict(train01="first", train02=root.name))
            (root / "train03.jsonl").touch()
            wire = root / "train03.wire.jsonl"
            wire.write_text('{"at_ns":1,"kind":"send","request":{"reset":1,"seq":1}}\n'
                            '{"at_ns":2,"kind":"read_error","error":"TimeoutError(\'timed out\')"}\n')
            args = root, "train03", None, 0, False, True
            self.assertEqual(temporal.verify_rejection(*args), error)
            wire.write_text(wire.read_text().replace('"reset":1', '"reset":0'))
            with self.assertRaises(AssertionError):
                temporal.verify_rejection(*args)
            (root / "train03.zip").touch()
            with self.assertRaises(AssertionError):
                temporal.resume_sources(root, {})
            self.assertFalse(temporal.recoverable("RuntimeError('Stop damage')"))

    def test_retry_keeps_seed_and_isolates_rejected_attempt(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            entry = next(temporal.plan())
            problem = RuntimeError("Invalid arena frame: info={'dt_clipped': True}")
            for name in ("failure.json", "train01.jsonl", "train01.wire.jsonl"):
                (root / name).touch()
            with patch.object(temporal, "play", side_effect=[problem, None]) as play, \
                    patch.object(temporal, "wait_ready", return_value=[{}, {}]), \
                    patch.object(temporal, "verify_rejection", return_value=repr(problem)):
                temporal.capture_episode(root, entry, None, 1)
                self.assertEqual(play.call_count, 2)
                self.assertEqual(*play.call_args_list)
                self.assertFalse((root / "failure.json").exists())
                self.assertTrue((root / "rejected/train01/1/failure.json").is_file())

    def test_never_retry_when_unfocused_or_behavior_fails(self):
        for error in ("Invalid arena frame: info={'dt_clipped': True}", "Stop damage"):
            problem = RuntimeError(error)
            with patch.object(temporal, "play", side_effect=problem) as play, \
                    patch.object(temporal, "wait_ready", return_value=None) as ready, \
                    patch.object(temporal, "verify_rejection", return_value=repr(problem)):
                with self.assertRaises(RuntimeError):
                    temporal.capture_episode(None, next(temporal.plan()), None, 3)
                play.assert_called_once()
                self.assertEqual(ready.called, error.startswith("Invalid"))

    def test_boundaries_and_lags(self):
        env = TemporalArena(p.traced_arena())
        try:
            frames = torch.rand(10, 9, 17)
            expected = expand(frames, [8, 2])
            result = []
            for i, x in enumerate(frames):
                if i in (0, 8):
                    env.history.clear()
                result.append(env.observation(x.numpy()))
            np.testing.assert_array_equal(np.stack(result), expected.numpy())
            self.assertFalse(expected[8, :, 16:-1].any())
            self.assertTrue(torch.equal(expected[7, :, 48:64], frames[7, :, :16]-frames[1, :, :16]))
            self.assertTrue(torch.equal(frames[..., -1], expected[..., -1]))
        finally:
            env.close()

    def test_only_consecutive_kl_limits_updates(self):
        check_update(dict(kl=.002, value_loss=.1, reference=dict(bc_kl=.1)))
        for v in (.0031, np.nan):
            with self.assertRaises(RuntimeError):
                check_update(dict(kl=v, value_loss=.1, reference=dict(bc_kl=0.)))

    def test_schedule_keeps_eval_out_of_training(self):
        schedule = list(plan())
        self.assertEqual(len(schedule), 86)
        self.assertEqual(len(set(s[1] for s in schedule)), 86)
        self.assertEqual([s[3] for s in schedule], [True]*64+[False]*22)
        self.assertEqual([s[2] for s in schedule[64:]], [True, False]*11)

    def test_fresh_update_learns_history_and_reloads(self):
        torch.set_num_threads(1)
        frozen = p.FrozenBC()
        model = p.new_ppo(frozen.bc, TemporalArena(p.traced_arena()))
        try:
            rows = []
            frames = expand(torch.rand(33, 9, 17), [33]).numpy()
            a = v = lp = None
            for i, x in enumerate(frames):
                if i:
                    a, v, lp = p.decision(model, frames[i-1], False)
                rows.append(dict(obs=x, action=a, value=v, logp=lp, reward=.01 if i < 32 else -.5,
                                 terminated=i == 32, truncated=False))
            buf, _ = build_buffer(model, rows)
            w = model.policy.pi_features_extractor.score[0].weight
            self.assertFalse(w[:, 16:-1].any())
            checkpoint = BytesIO()
            stats = p.update(model, buf, checkpoint, preserve_shuffle=True)
            np_state = np.random.get_state()
            expected = np.random.permutation(32)
            np.random.set_state(np_state)
            checkpoint.seek(0)
            temporal.verify_checkpoint(model, checkpoint)
            np.testing.assert_array_equal(np.random.permutation(32), expected)
            self.assertEqual(stats["total_steps"], 32)
            self.assertTrue(w[:, 16:-1].any())
            frozen.check()
        finally:
            model.env.close()
