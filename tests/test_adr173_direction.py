from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import torch

from etg_gym import ipc
from etg_gym.roll_split import SplitActions
from scripts import adr173_direction as t
from scripts.adr164_loop import SyntheticClient


class DirectionTests(unittest.TestCase):
    def setUp(self):
        self.x = torch.zeros((4, 9, 71))
        self.x[:2, 1, 68] = .25
        self.x[:, 1, 67] = .2

    def test_source_isolation_and_exploration(self):
        loop = t.Pilot("independent", "test")
        branch = torch.tensor([[.8, .2]]*3+[[1., 0.]], dtype=torch.double).log()
        walk = torch.zeros(4, 9, dtype=torch.double).log_softmax(1)
        roll = torch.arange(8, dtype=torch.double).expand(4, -1).log_softmax(1)
        for training in (True, False):
            results = []
            for anchor in (roll, roll.flip(1)):
                old = SplitActions(branch, walk, anchor)
                with patch.object(t.timing.Pilot, "base", return_value=old):
                    base = loop.base(self.x, [0, 0, 0, 2], training)
                d = loop.trial.distribution(loop.learner.head, self.x, base, training=training)
                torch.testing.assert_close(d.branch, branch)
                self.assertTrue(torch.equal(d.walk, walk))
                self.assertEqual(d.joint()[3, :, 1].sum(), 0)
                self.assertEqual(bool(d.roll[0, 0] > d.roll[0, 1]), training)
                torch.testing.assert_close(d.roll[2].exp(), torch.full_like(roll[2], .125))
                results.append(d.joint())
            self.assertTrue(torch.equal(*results))

    def test_direction_and_gate_gradients(self):
        loop = t.Pilot("independent", "test")
        head = loop.learner.head
        base = loop.base(self.x, [0]*4, False)
        d = head.distribution(self.x, base)
        d.roll[0, 0].backward()
        self.assertIsNone(head.gate.grad)
        self.assertGreater(float(head.weight.grad[3]), 0.)
        head.zero_grad(set_to_none=True)
        head.distribution(self.x, base).branch[0, 1].backward()
        self.assertIsNone(head.weight.grad)
        self.assertGreater(float(head.gate.grad[0]), 0.)

    def test_init_and_ratio(self):
        for training in (True, False):
            pairs = []
            for arm in t.ARMS:
                loop = t.Pilot(arm, "test")
                x = torch.rand((12, 9, 71), generator=torch.Generator().manual_seed(173))
                locks = [0]*11+[3]
                b = loop.base(x, locks, training)
                head = loop.learner.head
                dist = loop.trial.distribution(head, x, b, training=training)
                if training:
                    s = loop.trial.sample(head, x, b)
                    _, ratio = loop.trial.loss(head, s, torch.ones(12), clip=.1)
                    torch.testing.assert_close(ratio, torch.ones_like(ratio))
                self.assertEqual(dist.mode()[-1].tolist(), [3, 0])
                pairs.append(dist)
            a, b = pairs
            torch.testing.assert_close(a.branch, b.branch)
            torch.testing.assert_close(a.walk, b.walk)
            self.assertFalse(torch.equal(a.roll, b.roll))

    def test_fresh_replay_and_arm_mismatch(self):
        with TemporaryDirectory() as tmp, patch.object(t.rp, "wait_ready", return_value=True), \
                patch.object(ipc, "EtgClient", SyntheticClient):
            for arm in t.ARMS:
                def new(name):
                    loop = t.Pilot(name, "fixture")
                    loop.cfg = replace(loop.cfg, horizon=4.)
                    return loop
                folder = Path(tmp)/arm
                loop = new(arm)
                result = loop.run(folder, "train", 17301)
                self.assertEqual(result, t.replay(new(arm), folder, "train", 17301))
                other = new(next(a for a in t.ARMS if a != arm))
                with self.assertRaisesRegex(ValueError, "Different setup"):
                    t.replay(other, folder, "train", 17301)
                for mode in ("det", "sample"):
                    frozen = loop.run(folder/mode, mode, 17309)
                    self.assertIsNone(frozen["update"])
                    self.assertEqual(frozen, t.replay(loop, folder/mode, mode, 17309))

    def test_schedule(self):
        self.assertEqual(len(list(t.schedule())), 24)
        for arm in t.ARMS:
            items = [(m, s) for a, _, m, s in t.schedule() if a == arm]
            self.assertEqual(items, list(zip(["train"]*8+["det", "sample"]*2, range(17301, 17313))))
