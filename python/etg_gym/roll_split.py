"""Offline factorization of the 17 legal move/roll probabilities. No policy registration."""
import math

import torch
from torch import nn
from torch.distributions import Categorical


class RollDirectionHead(nn.Module):
    """Score each of the eight rows independently of the legacy movement policy."""

    def __init__(self):
        super().__init__()
        self.weight = nn.Parameter(torch.zeros(71))

    def forward(self, obs):
        if obs.ndim != 3 or obs.shape[1:] != (9, 71):
            raise ValueError("Expected batched 9x71 observations")
        return obs[:, 1:] @ self.weight


class SplitActions:
    """Log probabilities of branch, conditional walk and conditional roll respectively."""

    def __init__(self, branch, walk, roll):
        self.branch = branch
        self.walk = walk
        self.roll = roll

    @classmethod
    def from_legacy(cls, dist):
        # Read the original logits in log space. In particular, never recover
        # a rare walk via 1 - P(roll) or take log of an underflowed joint.
        move = dist.move.logits.detach().double()
        button = dist.roll.logits.detach().double()
        if move.shape[1:] != (9,) or button.shape != (*move.shape, 2):
            raise ValueError("Expected a direction-conditional roll policy")
        free = (torch.ones(len(move), dtype=torch.bool, device=move.device)
                if dist.locks is None else dist.locks == 0)
        walk = torch.cat((move[:, :1], move[:, 1:]+button[:, 1:, 0]), 1)
        walk = torch.where(free[:, None], walk, move)
        roll = move[:, 1:]+button[:, 1:, 1]
        gate = torch.stack((walk.logsumexp(1), roll.logsumexp(1).masked_fill(~free, -torch.inf)), 1)
        # The roll branch is unreachable on locks. Give it a finite placeholder.
        return cls(gate.log_softmax(1), walk.log_softmax(1),
                   torch.where(free[:, None], roll, 0.).log_softmax(1))

    def replace_roll(self, logits, fraction=1.):
        if (logits.shape != self.roll.shape or not torch.isfinite(logits).all()
                or not 0 <= fraction <= 1):
            raise ValueError("Invalid roll direction replacement")
        if fraction == 0:
            return self
        new = logits.to(self.roll).log_softmax(1)
        if fraction < 1:
            new = torch.logaddexp(self.roll + math.log1p(-fraction), new + math.log(fraction))
        return SplitActions(self.branch, self.walk, new)

    def log_joint(self):
        no = self.walk + self.branch[:, :1]
        yes = nn.functional.pad(self.roll + self.branch[:, 1:], (1, 0), value=-torch.inf)
        return torch.stack((no, yes), dim=2)

    def joint(self):
        return self.log_joint().exp()

    def log_prob(self, actions):
        if (actions.shape != (len(self.branch), 2) or actions.dtype != torch.long
                or (actions < 0).any() or (actions[:, 0] > 8).any() or (actions[:, 1] > 1).any()):
            raise ValueError("Expected [direction, roll] long actions")
        return self.log_joint().flatten(1).gather(1, (2*actions[:, :1]+actions[:, 1:])).squeeze(1)

    def entropy(self):
        def h(logp):
            return -(logp.exp()*logp.masked_fill(logp.isneginf(), 0.)).sum(1)
        p = self.branch.exp()
        return h(self.branch) + p[:, 0]*h(self.walk) + p[:, 1]*h(self.roll)

    def sample(self):
        button = Categorical(logits=self.branch).sample()
        walk = Categorical(logits=self.walk).sample()
        roll = Categorical(logits=self.roll).sample()+1
        return torch.stack((torch.where(button.bool(), roll, walk), button), dim=1)

    def mode(self):
        idx = self.log_joint().flatten(1).argmax(1)
        return torch.stack((idx//2, idx%2), dim=1)
