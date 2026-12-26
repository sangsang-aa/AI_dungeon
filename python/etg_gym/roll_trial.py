"""Versioned offline direction experiment. No live client or legacy preset changes."""
from dataclasses import dataclass
import math

import numpy as np
import torch

from . import roll_ppo as rp
from .ipc import check_shot_velocity
from .mpc import features
from .roll_guide import full_roll_features
from .roll_split import SplitActions


@dataclass(frozen=True)
class DirectionTrial:
    prior: str = "original"

    def __post_init__(self):
        if self.prior not in ("original", "half", "uniform", "overlap4", "overlap16",
                              "transfer", "distance"):
            raise ValueError("Unknown direction prior")

    def versions(self):
        return dict(shot_velocity=1, walk_bounds=1, roll_window=1)

    def setup(self, cfg, *, training, weights):
        if type(training) is not bool or not weights or not cfg.bullet_geometry:
            raise ValueError("Expected explicit mode, weights and bullet geometry")
        return dict(profile="adr163", versions=self.versions(), preset=cfg.setup_dict(),
                    training=training, weights=weights, prior=self.prior if training else "original")

    def replay_env(self, wire, cfg, *, training):
        if not isinstance(wire, rp.Wire) or type(training) is not bool or not cfg.bullet_geometry:
            raise ValueError("Expected versioned offline replay")
        return rp.make_roll_env(wire, **rp._env_kwargs(cfg, training), **self.versions())

    def reconstruct(self, rows, cfg):
        """Rebuild each frame from the wire state, including reset and terminal."""
        result, history = [], []
        previous, age = 0, 0.
        start = rows[0]["raw"]["time"]
        for i, row in enumerate(rows):
            raw, info = row["raw"], row["info"]
            check_shot_velocity(raw, 1)
            for key in ("walk_bounds", "roll_window"):
                if type(info.get(key)) is not int or info[key] != 1:
                    raise ValueError("Wrong observation version: "+key)
            if i:
                sent = row["action"][0]
                dt = raw["time"]-rows[i-1]["raw"]["time"]
                age = (age if sent == previous else 0.)+dt
                previous = sent
            current = features(raw, previous, age, predictive=True, walk_bounds=1)
            history.append(current)
            diff = [current-history[max(0, i-lag)] for lag in rp.LAGS]
            seconds = max(0., cfg.horizon-(raw["time"]-start))
            if row["terminated"] and info["episode_reason"] != "death":
                seconds = 0.
            geo, transition = full_roll_features(raw)
            if info["roll_transition"] != transition.tolist():
                raise ValueError("Transition mismatch")
            clock = np.full(9, seconds/cfg.horizon, np.float32)
            result.append(np.column_stack([current, *diff, clock, rp.roll_features(raw), geo]))
        return np.stack(result)

    def distribution(self, head, obs, base, *, training):
        """Replace only the frozen conditional prior, then apply the learned correction."""
        if type(training) is not bool:
            raise ValueError("Specify sampling or evaluation")
        if not training or self.prior == "original":
            return head.distribution(obs, base)
        hint = obs[:, 1:, 68] > 0
        if self.prior in ("transfer", "distance"):
            # Move only a fraction of unhinted mass. At least 25% stays on each donor.
            weights = hint.to(base.roll)
            if self.prior == "distance":
                weights *= (obs[:, 1:, 67].to(base.roll)*10-1).clamp(0, 1)
            fraction = .75*weights.amax(1, keepdim=True)
            keep = base.roll + torch.log1p(-fraction*(~hint))
            donors = base.roll.masked_fill(hint, -torch.inf).logsumexp(1, keepdim=True)
            allocation = weights/weights.sum(1, keepdim=True).clamp_min(1e-15)
            added = donors + (fraction*allocation).log()
            prior = base.replace_roll(torch.logaddexp(keep, added))
        else:
            scale = {"half": 1, "uniform": 1, "overlap4": 4, "overlap16": 16}[self.prior]
            logits = hint.to(base.roll)*math.log(scale)
            prior = base.replace_roll(logits, .5 if self.prior == "half" else 1.)
        return head.distribution(obs, base, prior=prior, explore=hint.any(1))

    def sample(self, head, obs, base):
        with torch.no_grad():
            dist = self.distribution(head, obs, base, training=True)
            actions = dist.sample()
            frozen = SplitActions(*(x.detach().clone() for x in (base.branch, base.walk, base.roll)))
            return DirectionSample(self.prior, actions, dist.log_prob(actions), obs.detach().clone(), frozen)

    def loss(self, head, sample, advantages, *, clip):
        """PPO actor loss only. Caller supplies a fresh sample and prepared advantages."""
        if sample.prior != self.prior:
            raise ValueError("Different direction prior from collection")
        dist = self.distribution(head, sample.obs, sample.base, training=True)
        lp = dist.log_prob(sample.actions)
        if (advantages.shape != lp.shape or sample.logp.shape != lp.shape or not 0 < clip < 1
                or not torch.isfinite(advantages).all() or not torch.isfinite(sample.logp).all()
                or not torch.isfinite(lp).all()):
            raise ValueError("Invalid direction batch")
        ratio = (lp-sample.logp.detach()).exp()
        if not torch.isfinite(ratio).all():
            raise ValueError("Nonfinite importance ratio")
        adv = advantages.detach()
        return -torch.minimum(adv*ratio, adv*ratio.clamp(1-clip, 1+clip)).mean(), ratio


@dataclass(frozen=True)
class DirectionSample:
    prior: str
    actions: torch.Tensor
    logp: torch.Tensor
    obs: torch.Tensor
    base: SplitActions
