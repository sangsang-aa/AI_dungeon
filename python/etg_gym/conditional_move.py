"""A stop/move decision followed by a direction conditional on movement."""
import torch
from torch import nn


def joint_log_probs(gate, direction):
    """Return log probabilities for stop (0) and the eight movement commands."""
    g = gate.log_softmax(-1)
    return torch.cat((g[..., :1], g[..., 1:] + direction.log_softmax(-1)), dim=-1)


def choose(gate, direction):
    """Break ties in favor of stopping, then the lowest direction index."""
    return torch.where(gate[..., 1] > gate[..., 0], direction.argmax(-1) + 1, 0)


class ConditionalMove(nn.Module):
    def __init__(self):
        super().__init__()
        self.encoder = nn.Sequential(nn.Linear(16, 48), nn.Tanh(), nn.Linear(48, 32), nn.Tanh())
        self.direction = nn.Linear(32, 1)
        self.gate = nn.Sequential(nn.Linear(96, 32), nn.Tanh(), nn.Linear(32, 2))

    def forward(self, obs):
        if obs.shape[-2:] != (9, 16):
            raise ValueError("Expected 9 candidate rows with 16 features each")
        encoded = self.encoder(obs)
        moves = encoded[..., 1:, :]
        summary = torch.cat((encoded[..., 0, :], moves.mean(-2), moves.amax(-2)), dim=-1)
        return self.gate(summary), self.direction(moves).squeeze(-1)
