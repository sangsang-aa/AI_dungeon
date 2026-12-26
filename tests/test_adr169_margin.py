import unittest

import torch

from scripts.adr169_margin import margins, transfer


class MarginTests(unittest.TestCase):
    def test_tied_best_and_switching_competitor(self):
        x = torch.tensor([[3., 3., 1., 0., 0., 0., 0., 0.],
                          [4., 2., 3., 0., 0., 0., 0., 0.],
                          [4., 5., 3., 0., 0., 0., 0., 0.]])
        gap = margins(x.log_softmax(1))
        torch.testing.assert_close(gap[:, 0], torch.tensor([0., 1., -1.]))
        torch.testing.assert_close(gap[:, 2], torch.tensor([-2., -1., -2.]))
        self.assertEqual((gap > 0).sum(1).tolist(), [0, 1, 1])

    def test_transfer_vetoes_common_directions_and_contacts(self):
        c = {i: dict(margin=1. if i < 2 else 0., direction=i+1) for i in range(5)}
        quiet = dict(wins=[4, 0, 0, 0, 0, 0, 0, 0], n=10)
        state = dict(cases=c, counts=dict(quiet=quiet))
        args = state, [0, 1], [2, 3, 4]
        self.assertTrue(transfer(*args))
        quiet["wins"][0] = 5
        self.assertFalse(transfer(*args))
        quiet["wins"][0] = 1
        c[4]["margin"] = .00001
        self.assertFalse(transfer(*args))
        c[4]["margin"] = c[0]["margin"] = 0.
        self.assertFalse(transfer(*args))
