"""Conditional Demo A policy. Roll locks are controller state, never actor inputs."""
from contextlib import contextmanager

import gymnasium as gym
import numpy as np
import torch
from torch.distributions import Categorical
from stable_baselines3.common.buffers import RolloutBuffer
from stable_baselines3.common.distributions import MultiCategoricalDistribution
from stable_baselines3.common.policies import ActorCriticPolicy
from .mpc import DirectionScores


class DirectedDistribution(MultiCategoricalDistribution):
    """P(move) P(button | move). A locked frame has one possible output."""

    def __init__(self, logits, locks):
        super().__init__([9, 2])
        self.proba_distribution(logits)
        self.locks = locks
        self.move, self.roll = self.distribution
        if locks is not None:
            if locks.shape != (len(logits),) or not ((locks >= 0) & (locks <= 8)).all():
                raise ValueError("Invalid direction locks")
            choices = torch.arange(9, device=logits.device)
            invalid = (locks[:, None] != 0) & (locks[:, None] != choices)
            self.move = Categorical(logits=logits[:, :9].masked_fill(invalid, -torch.inf))
            self.distribution[0] = self.move

    def available(self, direction):
        return direction != 0 if self.locks is None else (direction != 0) & (self.locks == 0)

    def sample(self):
        direction = self.move.sample()
        # Keep both RNG draws per step for comparison with the frozen baseline.
        allowed = self.available(direction)
        logits = self.roll.logits.clone()
        logits[:, 1] = logits[:, 1].masked_fill(~allowed, -torch.inf)
        return torch.stack((direction, Categorical(logits=logits).sample()), dim=1)

    def joint(self):
        free = torch.ones_like(self.move.probs, dtype=torch.bool)
        free[:, 0] = False
        if self.locks is not None:
            free = free & (self.locks[:, None] == 0)
        yes = self.roll.probs[:, 1:2] * free
        no = torch.where(free, self.roll.probs[:, :1], 1.)
        return self.move.probs[:, :, None] * torch.stack((no, yes), dim=-1)

    def mode(self):
        idx = self.joint().flatten(1).argmax(1)
        return torch.stack((idx // 2, idx % 2), dim=1)

    def log_prob(self, actions):
        direction, button = actions.unbind(1)
        free = self.available(direction)
        forced = torch.where(button == 0, 0., -torch.inf)
        return self.move.log_prob(direction) + torch.where(free, self.roll.log_prob(button), forced)

    def entropy(self):
        mass = self.move.probs[:, 1:].sum(1)
        if self.locks is not None:
            mass = mass * (self.locks == 0)
        return self.move.entropy() + mass * self.roll.entropy()


class DirectedPolicy(ActorCriticPolicy):
    _locks = None

    @contextmanager
    def locked(self, locks):
        prior = self._locks
        self._locks = torch.as_tensor(locks, device=self.device, dtype=torch.long)
        try:
            yield
        finally:
            self._locks = prior

    def _get_action_dist_from_latent(self, latent_pi):
        return DirectedDistribution(self.action_net(latent_pi), self._locks)


class LandingScores(DirectionScores):
    """Retain the BC scorer and expose the eight roll geometries to both heads."""
    def __init__(self, observation_space, fixed_penalty=False):
        if observation_space.shape != (9, 68):
            raise ValueError("Expected 9x68 roll observations")
        super().__init__(observation_space, fixed_penalty)
        self._features_dim = 9 + 8*3

    def forward(self, x):
        return torch.cat((super().forward(x), x[:, 1:, 65:].flatten(1)), dim=1)


class LandingDistribution(DirectedDistribution):
    """Nine move logits and eight conditional log odds, one per nonzero direction."""
    def __init__(self, logits, locks):
        MultiCategoricalDistribution.__init__(self, [9, 2])
        self.locks = locks
        move = logits[:, :9]
        odds = torch.nn.functional.pad(logits[:, 9:], (1, 0))
        if locks is not None:
            if locks.shape != (len(logits),) or not ((locks >= 0) & (locks <= 8)).all():
                raise ValueError("Invalid direction locks")
            cols = torch.arange(9, device=logits.device)
            move = move.masked_fill((locks[:, None] != 0) & (locks[:, None] != cols), -torch.inf)
        self.move = Categorical(logits=move)
        self.roll = Categorical(logits=torch.stack((torch.zeros_like(odds), odds), dim=-1))
        self.distribution = [self.move, self.roll]

    def buttons(self, direction):
        idx = torch.arange(len(direction), device=direction.device)
        logits = self.roll.logits[idx, direction.long()].clone()
        logits[:, 1] = logits[:, 1].masked_fill(~self.available(direction), -torch.inf)
        return Categorical(logits=logits)

    def sample(self):
        direction = self.move.sample()
        return torch.stack((direction, self.buttons(direction).sample()), dim=1)

    def joint(self):
        free = torch.arange(9, device=self.move.probs.device)[None, :] != 0
        if self.locks is not None:
            free = free & (self.locks[:, None] == 0)
        forced = self.roll.probs.new_tensor([1., 0.])
        return self.move.probs[:, :, None] * torch.where(free[:, :, None], self.roll.probs, forced)

    def log_prob(self, actions):
        direction, button = actions.unbind(1)
        return self.move.log_prob(direction) + self.buttons(direction).log_prob(button)

    def entropy(self):
        weighted = (self.move.probs[:, 1:] * self.roll.entropy()[:, 1:]).sum(1)
        if self.locks is not None:
            weighted = weighted * (self.locks == 0)
        return self.move.entropy() + weighted


class LandingPolicy(DirectedPolicy):
    def _build(self, lr_schedule):
        super()._build(lr_schedule)
        self.action_net = torch.nn.Linear(self.mlp_extractor.latent_dim_pi, 9 + 8)
        self.optimizer = self.optimizer_class(self.parameters(), lr=lr_schedule(1), **self.optimizer_kwargs)

    def _get_action_dist_from_latent(self, latent_pi):
        return LandingDistribution(self.action_net(latent_pi), self._locks)


class BulletRollScores(DirectionScores):
    """DirectionScores on first 68 cols + 8x(3 landing + 3 bullet-geometry) features."""

    def __init__(self, observation_space, fixed_penalty=False):
        if observation_space.shape != (9, 71):
            raise ValueError("Expected 9x71 observation space for bullet roll features")
        box68 = gym.spaces.Box(observation_space.low[:, :68], observation_space.high[:, :68])
        super().__init__(box68, fixed_penalty)
        self._features_dim = 9 + 8 * 6

    def forward(self, x):
        return torch.cat((super().forward(x[..., :68]), x[:, 1:, 65:].flatten(1)), dim=1)


def _mixture_logits(logits):
    """Exact expression from legacy c.mixture: log(0.25*p + 0.75*softmax(6*logits))."""
    return torch.logaddexp(logits.log_softmax(-1) + np.log(.25),
                           (6 * logits).log_softmax(-1) + np.log(.75))


class RollPolicy(LandingPolicy):
    """LandingPolicy with explicit mix/roll_lambda attributes (no forward hook).

    Class defaults keep state_dict and pickled loading compatible with old models.
    """

    mix = False
    roll_lambda = 0.0

    @contextmanager
    def mixed(self, mix=True, roll_lambda=0.0):
        if not 0. <= float(roll_lambda) < 1.:
            raise ValueError("Invalid roll_lambda")
        prev_mix, prev_lambda = self.mix, self.roll_lambda
        self.mix, self.roll_lambda = bool(mix), float(roll_lambda)
        try:
            yield
        finally:
            self.mix, self.roll_lambda = prev_mix, prev_lambda

    def _get_action_dist_from_latent(self, latent_pi):
        z = self.action_net(latent_pi)
        if self.mix:
            move_logits = _mixture_logits(z[:, :9])
            if self.roll_lambda:
                q1 = (1. - self.roll_lambda) * torch.sigmoid(z[:, 9:]) + .5 * self.roll_lambda
                roll_logits = torch.logit(q1)
            else:
                roll_logits = z[:, 9:]
            z = torch.cat((move_logits, roll_logits), -1)
        elif self.roll_lambda:
            raise ValueError("roll_lambda requires mix=True")
        return LandingDistribution(z, self._locks)


class DirectedBuffer(RolloutBuffer):
    """Apply the recorded pre-action locks in exactly the PPO minibatch order."""

    def bind(self, policy, locks):
        if self.n_envs != 1 or len(locks) != self.buffer_size:
            raise ValueError("Expected one lock per recorded action")
        self.policy = policy
        self.locks = np.asarray(locks, dtype=np.int64).copy()

    def _get_samples(self, batch_inds, env=None):
        self._batch_locks = self.locks[batch_inds]
        return super()._get_samples(batch_inds, env)

    def get(self, batch_size=None):
        for batch in super().get(batch_size):
            with self.policy.locked(self._batch_locks):
                yield batch
