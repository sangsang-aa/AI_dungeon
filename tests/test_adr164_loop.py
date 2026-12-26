from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import torch

from etg_gym import roll_loop as loop
from scripts.adr164_loop import SyntheticClient


class WholeEpisodeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.actor = loop.DirectionLoop("distance", horizon=2.8)

    def play(self, name="a", mode="train", seed=16401):
        return self.actor.run(self.root/name, mode, seed, client=SyntheticClient())

    def test_capture_and_resume_exactly_once(self):
        original = deepcopy(self.actor.model.policy.state_dict())
        result = self.play()
        self.assertGreater(result["stats"]["locks"], 0)
        self.assertGreater(result["stats"]["effective"], 0)
        self.assertGreater(result["update"]["head_change"], 0)
        self.assertGreater(result["update"]["value_change"], 0)
        self.assertGreater(result["update"]["raw_roll_change"], 0)
        self.assertTrue(loop.state_equal(original, self.actor.model.policy.state_dict()))
        other = loop.DirectionLoop("distance", horizon=2.8)
        other.restore(self.root/"a", expected=result["checkpoint"])
        self.assertTrue(loop.state_equal(other.learner.state(), self.actor.learner.state()))
        with self.assertRaisesRegex(ValueError, "parent"):
            self.actor.verify(self.root/"a", "train", 16401)
        with self.assertRaises(ValueError):
            other.restore(self.root/"a", expected=result["checkpoint"])
        with self.assertRaises(FileExistsError):
            self.play()
        second = self.play("b", seed=16402)
        clone = other.run(self.root/"clone", "train", 16402, client=SyntheticClient())
        self.assertEqual(second["files"]["episode.jsonl"], clone["files"]["episode.jsonl"])
        self.assertTrue(loop.state_equal(other.learner.state(), self.actor.learner.state()))

    def test_cannot_resume_other_arm_or_corrupt_checkpoint(self):
        result = self.play()
        other = loop.DirectionLoop("original", horizon=2.8)
        with self.assertRaisesRegex(ValueError, "experiment"):
            other.restore(self.root/"a", expected=result["checkpoint"])
        with self.assertRaisesRegex(ValueError, "Wrong checkpoint"):
            other.restore(self.root/"a", expected="0"*64)
        with (self.root/"a/checkpoint.pt").open("ab") as file:
            file.write(b"test")
        with self.assertRaisesRegex(ValueError, "Digest"):
            other.restore(self.root/"a", expected=result["checkpoint"])
        self.assertEqual(other.learner.episodes, 0)

    def test_evaluation_preserves_state_and_disables_shaping(self):
        self.play()
        before = deepcopy(self.actor.learner.state())
        for mode in ("sample", "det"):
            result = self.play(mode, mode)
            self.assertIsNone(result["update"])
            self.assertEqual(result["stats"]["survival"], result["stats"]["score"])
            self.assertTrue(loop.state_equal(before, self.actor.learner.state()))
            setup = loop.rp.load_json(self.root/mode/"setup.json")["setup"]
            self.assertEqual(setup["evaluation"]["prior"], "original")
            self.assertEqual(setup["train"]["prior"], "distance")
            self.assertEqual(setup["train"]["versions"], setup["evaluation"]["versions"])

    def test_reject_bad_frame_timeout_or_wrong_version(self):
        before = deepcopy(self.actor.learner.state())
        for fault in ("clock", "timeout", "version"):
            with self.assertRaises(RuntimeError):
                self.actor.run(self.root/fault, "train", 16401, client=SyntheticClient(fault))
            self.assertTrue(loop.state_equal(before, self.actor.learner.state()))
            self.assertTrue((self.root/fault/"failure.json").exists())
            self.assertFalse((self.root/fault/"accepted.json").exists())

    def test_replay_rejects_wrong_action_probability_lock_and_truncation(self):
        folder = self.root/"fresh"
        folder.mkdir()
        self.actor._capture(folder, "train", 16401, SyntheticClient())
        path = folder/"episode.jsonl"
        rows = loop.rp.read_rows(path)
        for key, value in (("lock", 6), ("logp", 44.), ("action", [0, 1]),
                           ("reward", 123.), ("truncated", True), ("value", 19.)):
            altered = deepcopy(rows)
            altered[1][key] = value
            path.write_text("".join(json.dumps(r)+"\n" for r in altered), encoding="utf8")
            with self.assertRaises(ValueError):
                self.actor.verify(folder, "train", 16401)
        path.write_text("".join(json.dumps(r)+"\n" for r in rows[:-1]), encoding="utf8")
        with self.assertRaisesRegex(ValueError, "complete"):
            self.actor.verify(folder, "train", 16401)
        with self.assertRaisesRegex(ValueError, "setup"):
            self.actor.verify(folder, "sample", 16401)
        self.assertEqual(self.actor.learner.episodes, 0)

    def test_roll_back_bad_kl_and_failed_save_after_real_update(self):
        self.play()
        before = deepcopy(self.actor.learner.state())
        parent = self.actor.parent
        for name, fault in (("kl", patch.object(loop, "joint_kl", return_value=.01)),
                            ("nan", patch.object(loop, "joint_kl", return_value=float("nan"))),
                            ("write", patch.object(self.actor, "_checkpoint", side_effect=OSError("test")))):
            with fault, self.assertRaises((ValueError, OSError)):
                self.play(name, seed=16402)
            self.assertTrue(loop.state_equal(before, self.actor.learner.state()))
            self.assertEqual(parent, self.actor.parent)
            self.assertFalse((self.root/name/"accepted.json").exists())

    def test_old_wire_and_dll_rejected_before_connect(self):
        with self.assertRaises(ValueError):
            self.actor.run(self.root/"wire", "train", 1, client=loop.rp.Wire([]))
        with patch.object(loop, "DLL", "0"*64), self.assertRaisesRegex(ValueError, "Digest"):
            loop.DirectionLoop("distance", synthetic=False)
        with patch.object(loop, "WEIGHTS", "0"*64), self.assertRaisesRegex(ValueError, "Digest"):
            loop.DirectionLoop("original")
        with self.assertRaises(ValueError):
            loop.DirectionLoop("overlap16")

    def test_transition_hit_is_counted_once_by_receipt(self):
        rows = [dict(raw=dict(time=0.))]
        for i in range(1, 7):
            rows.append(dict(raw=dict(time=.07*i, events=dict(roll=dict(id=1, threats=1, vulnerable=True,
                         contact=i>=4, crossed=True))), action=[2, int(i==1)],
                         info=dict(roll_started=i==1, roll_direction_locked=1<i<=5,
                                   damage_taken=.5 if i in (4, 6) else 0.)))
        event, = loop.roll_outcomes(rows)
        self.assertTrue(event["contact"])
        self.assertEqual(event["hit_acks"], [.28])
