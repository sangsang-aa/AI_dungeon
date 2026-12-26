"""Offline roll-only residual. The caller chooses the sampling prior explicitly."""
import math

import torch

from .roll_split import RollDirectionHead, SplitActions


class ResidualRollHead(RollDirectionHead):
    """A zero-start correction of frozen roll log odds, sharing weights across directions."""

    def distribution(self, obs, base: SplitActions, *, prior=None, temperature=1., explore=None):
        if not math.isfinite(temperature) or temperature < 1:
            raise ValueError("Expected finite exploration temperature >= 1")
        source = base if prior is None else prior
        if (source.roll.shape != base.roll.shape or len(obs) != len(base.branch)
                or not torch.equal(source.branch.isfinite(), base.branch.isfinite())
                or not torch.equal(source.walk.isfinite(), base.walk.isfinite())):
            raise ValueError("Different batch or action locks")
        # Temper only the prior. An identical sampling configuration must be
        # used for collecting and re-evaluating actions. Evaluation uses defaults.
        scores = self(obs.detach()).to(base.roll)
        if not torch.isfinite(scores).all():
            raise ValueError("Nonfinite roll corrections")
        anchor = source.roll.detach()/temperature
        if explore is not None:
            if explore.dtype != torch.bool or explore.shape != (len(obs),):
                raise ValueError("Expected one exploration flag per observation")
            anchor = torch.where(explore[:, None], anchor, base.roll.detach())
        logits = anchor + scores
        frozen = SplitActions(base.branch.detach(), base.walk.detach(), base.roll.detach())
        return frozen.replace_roll(logits)
