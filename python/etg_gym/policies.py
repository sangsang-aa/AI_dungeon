"""S3-B policy plumbing: custom feature extractor for the frozen Dict obs.

The S2/S3 observation is ``grid (7,64,64) float32 + scalars (20,) + rays (32,)``.
SB3 only treats 1/3/4-channel uint8 spaces as images, so a 7-channel float grid
would be flattened and lose all spatial structure. ``EtgFeaturesExtractor`` is
the explicit ADR-035 fix: a small CNN for the grid and an MLP for the vector
parts, concatenated into a fixed-size feature vector for ``MultiInputPolicy``.

No game dependency: this module can be imported and exercised headlessly.
"""

from __future__ import annotations

import numpy as np
import torch as th
from gymnasium import spaces
from stable_baselines3.common.torch_layers import BaseFeaturesExtractor
from torch import nn

GRID_KEY = "grid"
VECTOR_KEYS = ("scalars", "rays")


class EtgFeaturesExtractor(BaseFeaturesExtractor):
    """7-channel grid CNN + scalars/rays MLP -> ``features_dim`` features.

    Parameters
    ----------
    observation_space:
        The frozen ``EtgGymEnv`` Dict space. Must contain ``grid``, ``scalars``
        and ``rays`` Box spaces.
    features_dim:
        Output width (ADR-035 freezes 256). The hidden width is also 256 so a
        single ``features_dim`` value is enough to reproduce the network.
    """

    def __init__(
        self,
        observation_space: spaces.Dict,
        features_dim: int = 256,
    ) -> None:
        super().__init__(observation_space, features_dim=int(features_dim))

        if not isinstance(observation_space, spaces.Dict):
            raise TypeError("EtgFeaturesExtractor requires a Dict observation space")
        missing = [k for k in (GRID_KEY, *VECTOR_KEYS) if k not in observation_space.spaces]
        if missing:
            raise KeyError(f"EtgFeaturesExtractor missing observation keys: {missing}")

        grid_space = observation_space.spaces[GRID_KEY]
        if len(grid_space.shape) != 3:
            raise ValueError(
                f"expected grid shape (C,H,W), got {tuple(grid_space.shape)}"
            )
        # ADR-075: derive the channel count from the declared space so both the
        # archived v2 (7ch) and new v3 (4ch) observations are supported.
        grid_channels = int(grid_space.shape[0])

        self.cnn = nn.Sequential(
            nn.Conv2d(grid_channels, 32, kernel_size=3, stride=2),
            nn.ReLU(),
            nn.Conv2d(32, 64, kernel_size=3, stride=2),
            nn.ReLU(),
            nn.Conv2d(64, 64, kernel_size=3, stride=2),
            nn.ReLU(),
            nn.Flatten(),
        )

        # Derive the flattened CNN width from the declared space instead of
        # hardcoding 64*7*7; a different grid resolution stays consistent.
        with th.no_grad():
            sample = th.zeros(
                (1,) + tuple(grid_space.shape),
                dtype=th.float32,
            )
            cnn_out_dim = int(self.cnn(sample).shape[1])

        vector_dim = sum(
            int(np.prod(observation_space.spaces[key].shape)) for key in VECTOR_KEYS
        )
        self.vector_dim = vector_dim
        self.cnn_out_dim = cnn_out_dim
        hidden_dim = 256
        self.mlp = nn.Sequential(
            nn.Linear(cnn_out_dim + vector_dim, hidden_dim),
            nn.ReLU(),
            nn.Linear(hidden_dim, self.features_dim),
            nn.ReLU(),
        )

    def forward(self, observations: dict[str, th.Tensor]) -> th.Tensor:
        """Return a ``(batch, features_dim)`` float tensor, always finite."""
        grid = observations[GRID_KEY]
        if not th.is_tensor(grid):
            grid = th.as_tensor(grid, dtype=th.float32)
        grid = grid.float()

        vector_parts: list[th.Tensor] = []
        for key in VECTOR_KEYS:
            part = observations[key]
            if not th.is_tensor(part):
                part = th.as_tensor(part, dtype=th.float32)
            part = part.float()
            if part.device != grid.device:
                part = part.to(grid.device)
            vector_parts.append(part.reshape(part.shape[0], -1))

        cnn_features = self.cnn(grid)
        combined = th.cat([cnn_features, *vector_parts], dim=1)
        return self.mlp(combined)
