import unittest

import torch

from scripts.adr111_paired_bc import batch_plan, bc_loss, paired_stops


class PairedBC(unittest.TestCase):
    def test_zero_gradient_and_original_denominator(self):
        logp = torch.tensor([-2., -3., -4.], requires_grad=True)
        prev, target = torch.tensor([0, 0, 7]), torch.tensor([0, 3, 7])
        loss = bc_loss(logp, prev, target, torch.tensor([False, True, True]))
        loss.backward()
        torch.testing.assert_close(loss, torch.tensor(13./3))
        torch.testing.assert_close(logp.grad, torch.tensor([0., -1., -1./3]))
        full = bc_loss(logp, prev, target, torch.ones(3, dtype=torch.bool))
        self.assertEqual(full.item(), 5.)

    def test_epoch_keeps_original_slots_including_last_batch(self):
        keep = torch.arange(8594) >= 206
        with torch.random.fork_rng(devices=[]):
            torch.manual_seed(20261221)
            batches, info = batch_plan(keep)
        self.assertEqual(info["zero_weight_uses"], 206*20)
        for i in range(20):
            epoch = batches[68*i:68*(i+1)]
            self.assertEqual(len(epoch[-1]), 18)
            self.assertTrue(torch.equal(torch.cat(epoch).sort().values, torch.arange(8594)))

    def test_stop_counts_exclude_true_stops_and_direction_changes(self):
        before = torch.tensor([0, 1, 0, 2, 1, 0])
        after = torch.tensor([0, 0, 1, 2, 0, 1])
        prev = torch.tensor([1, 1, 1, 1, 1, 0])
        y = torch.tensor([1, 1, 1, 1, 2, 0])
        self.assertEqual(paired_stops(before, after, prev, y),
                         dict(n=4, both=1, added=1, removed=1, neither=1))
