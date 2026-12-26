from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import torch

from etg_gym import ipc
from etg_gym.roll_split import SplitActions
from etg_gym.roll_trial import DirectionTrial
from scripts import adr171_split as t
from scripts.adr164_loop import SyntheticClient


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.x = torch.zeros((3, 9, 71))
        self.x[0, 1, 68] = self.x[2, 1, 68] = .25
        self.x[:, 1, 67] = .2
        self.branch = torch.tensor([[.8, .2], [.8, .2], [1., 0.]], dtype=torch.double).log()
        self.base = SplitActions(self.branch, torch.zeros(3, 9, dtype=torch.double).log_softmax(1),
                                 torch.zeros(3, 8, dtype=torch.double).log_softmax(1))

    def test_split_placement_and_safety(self):
        for typ in (t.TimingHead, t.SplitHead):
            h = typ()
            torch.testing.assert_close(h.distribution(self.x, self.base).joint(), self.base.joint())
            with torch.no_grad():
                h.gate.fill_(8/t.GATE_SCALE)
            d = h.distribution(self.x, self.base)
            self.assertTrue(torch.isneginf(d.branch[2, 1]))
            torch.testing.assert_close(d.joint()[1:], self.base.joint()[1:])
            self.assertGreater(float(d.branch[0, 1].detach().exp()), .2)
            self.assertEqual(bool(d.roll[0, 0] > d.roll[0, 1]), not h.split)
            if h.split:
                torch.testing.assert_close(d.roll, self.base.roll)
            with torch.no_grad():
                h.weight[2] = 1/t.DIR_SCALE
            e = h.distribution(self.x, self.base)
            self.assertGreater(float(e.roll[0, 0].detach()), float(d.roll[0, 0].detach()))
            self.assertTrue(torch.equal(e.walk, self.base.walk))
            trial = DirectionTrial("distance")
            a = trial.distribution(h, self.x, self.base, training=True)
            torch.testing.assert_close(a.branch, e.branch)
            self.assertFalse(torch.equal(a.roll, e.roll))

    def test_split_gradients(self):
        h = t.SplitHead()
        d = h.distribution(self.x, self.base)
        d.roll[0, 0].backward()
        self.assertIsNone(h.gate.grad)
        self.assertGreater(float(h.weight.grad.abs().sum()), 0.)
        h.zero_grad(set_to_none=True)
        h.distribution(self.x, self.base).branch[0, 1].backward()
        self.assertIsNone(h.weight.grad)
        self.assertGreater(float(h.gate.grad.abs().sum()), 0.)

    def test_schedule(self):
        self.assertEqual(len(list(t.schedule())), 24)
        for arm in t.ARMS:
            items = [(m, s) for a, _, m, s in t.schedule() if a == arm]
            self.assertEqual(items, list(zip(["train"]*8+["det", "sample"]*2, range(17101, 17113))))

    def test_fresh_episode_and_independent_replay(self):
        with TemporaryDirectory() as tmp, patch.object(t.rp, "wait_ready", return_value=True), \
                patch.object(ipc, "EtgClient", SyntheticClient):
            for arm in t.ARMS:
                def new():
                    obj = t.Pilot(arm, "fixture")
                    obj.cfg = replace(obj.cfg, horizon=4.)
                    return obj
                folder = Path(tmp)/arm
                loop = new()
                result = loop.run(folder, "train", 17101)
                self.assertEqual(result, t.replay(new(), folder, "train", 17101))
                frozen = loop.run(folder/"eval", "det", 17109)
                self.assertIsNone(frozen["update"])
                self.assertEqual(frozen, t.replay(loop, folder/"eval", "det", 17109))
