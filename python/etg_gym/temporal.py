"""Causal short history for the 60-second movement environment."""
from collections import deque

import gymnasium as gym
import numpy as np


LAGS = (1, 3, 6)


class TemporalArena(gym.ObservationWrapper):
    def __init__(self, env):
        super().__init__(env)
        space = env.observation_space
        if space.shape != (9, 17):
            raise ValueError("Expected 16 current features and a horizon clock")
        span = space.high[:, :16] - space.low[:, :16]
        self.observation_space = gym.spaces.Box(
            np.column_stack([space.low[:, :16], *[-span for _ in LAGS], space.low[:, -1]]),
            np.column_stack([space.high[:, :16], *[span for _ in LAGS], space.high[:, -1]]),
            dtype=np.float32)
        self.history = deque(maxlen=max(LAGS))

    def reset(self, **kwargs):
        self.history.clear()
        return super().reset(**kwargs)

    def observation(self, observation):
        current = observation[:, :16]
        if not self.history:
            self.history.extend([current.copy()]*self.history.maxlen)
        result = np.column_stack([current, *(current-self.history[-i] for i in LAGS),
                                  observation[:, -1]])
        if not self.observation_space.contains(result):
            raise RuntimeError("Invalid temporal observation")
        self.history.append(current.copy())
        return result
