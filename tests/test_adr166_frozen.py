from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import torch

from scripts import adr166_frozen as probe
from scripts import adr166_coverage as extra
from scripts.adr164_loop import SyntheticClient


class FrozenTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)/"test"
        for obj, key, value in ((probe.rp, "wait_ready", lambda *_: [{"test": True}]),
                                (probe, "EtgClient", SyntheticClient)):
            swap = patch.object(obj, key, value)
            swap.start()
            self.addCleanup(swap.stop)

    def test_frozen_collection_and_read_only_replay(self):
        with patch.object(torch.optim.Adam, "step", side_effect=AssertionError("Unexpected update")):
            for name in probe.PLAN:
                loop = probe.FrozenLoop(name)
                loop.cfg = replace(loop.cfg, horizon=3.)
                folder = self.root/name
                result = loop.run(folder)
                self.assertEqual(result, loop.audit(folder))
                self.assertEqual(result["updates"], 0)
                self.assertFalse((folder/"checkpoint.pt").exists())
                stats = result["stats"]
                self.assertEqual(stats["steps"], stats["free"]+stats["locks"])
                self.assertEqual(bool(stats["modified"]), name == "distance")
                if name in ("det", "sample"):
                    self.assertEqual(stats["score"], stats["survival"])
                with self.assertRaises(FileExistsError):
                    loop.run(folder)

    def test_supplement_seeds_and_coverage(self):
        with self.assertRaises(ValueError):
            extra.frozen(16601)
        with self.assertRaisesRegex(ValueError, "preceding"):
            extra.run(self.root, 16605)
        loop = extra.frozen(16604)
        loop.cfg = replace(loop.cfg, horizon=3.)
        loop.run(self.root)
        result = extra.coverage(loop, self.root)
        self.assertTrue(result["changes"])
        self.assertGreaterEqual(result["unlocked_hints"], len(result["changes"]))
        self.assertEqual(result["updates"], 0)

    def test_forbid_checkpoint_and_parameter_drift(self):
        loop = probe.FrozenLoop("original")
        with self.assertRaisesRegex(ValueError, "import"):
            loop.restore(self.root, expected="fake")
        loop.learner.head.gate[-1] = 1.
        with self.assertRaisesRegex(ValueError, "drift"):
            loop.run(self.root)
        self.assertFalse((self.root/"episode.jsonl").exists())

    def test_bad_clock_retains_evidence(self):
        loop = probe.FrozenLoop("distance")
        with patch.object(probe, "EtgClient", lambda: SyntheticClient("clock")):
            with self.assertRaisesRegex(RuntimeError, "dt_clipped"):
                loop.run(self.root)
        self.assertTrue((self.root/"episode.wire.jsonl").exists())
        self.assertFalse((self.root/"accepted.json").exists())
        self.assertTrue(probe.state_equal(loop.initial, loop.snapshot()))
        with self.assertRaisesRegex(ValueError, "Rejected"):
            loop.audit(self.root)
