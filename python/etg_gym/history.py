"""ADR-079 obs v3h: shared history-window construction for BC train and eval.

The game env still emits single-frame v3 obs (grid 4x64x64, scalars 16,
rays 80). This module stacks the last K vector frames into the model input
(scalars 16K, rays 80K) while keeping the current-frame grid. The same
``HistoryBuffer`` is used offline (training datasets) and online (eval
inference), so the network sees identical window semantics in both paths.

No game dependency: can be exercised headlessly.
"""

from __future__ import annotations

from typing import Any

import numpy as np

Frame = dict[str, Any]


class HistoryBuffer:
    """Pad-and-stack the last ``k`` vector observations.

    Episode start is padded by repeating the first frame; windows never cross
    episode boundaries (the caller resets at each episode).
    """

    def __init__(self, k: int) -> None:
        k = int(k)
        if k < 1:
            raise ValueError("HistoryBuffer k must be >= 1")
        self.k = k
        self.reset()

    def reset(self) -> None:
        self._frames: list[tuple[np.ndarray, np.ndarray]] = []

    def push(self, obs: Frame) -> Frame:
        """Consume one single-frame obs and return the stacked model obs."""
        scalars = np.asarray(obs["scalars"], dtype=np.float32).reshape(-1)
        rays = np.asarray(obs["rays"], dtype=np.float32).reshape(-1)
        self._frames.append((scalars, rays))
        if len(self._frames) > self.k:
            self._frames = self._frames[-self.k:]
        window = self._frames
        pad = self.k - len(window)
        if pad:
            first_s, first_r = window[0]
            scalars_window = [first_s.copy()] * pad + [f[0] for f in window]
            rays_window = [first_r.copy()] * pad + [f[1] for f in window]
        else:
            scalars_window = [f[0] for f in window]
            rays_window = [f[1] for f in window]
        return {
            "grid": obs["grid"],
            "scalars": np.concatenate(scalars_window).astype(np.float32),
            "rays": np.concatenate(rays_window).astype(np.float32),
        }


def apply_history(episodes: list[dict[str, Any]], k: int) -> list[dict[str, Any]]:
    """Apply the K-frame window independently to every episode."""
    k = int(k)
    if k < 1:
        raise ValueError("apply_history k must be >= 1")
    out: list[dict[str, Any]] = []
    for ep in episodes:
        buf = HistoryBuffer(k)
        scalars: list[np.ndarray] = []
        rays: list[np.ndarray] = []
        for i in range(int(ep["steps"])):
            stacked = buf.push({
                "grid": ep["obs"]["grid"][i],
                "scalars": ep["obs"]["scalars"][i],
                "rays": ep["obs"]["rays"][i],
            })
            scalars.append(stacked["scalars"])
            rays.append(stacked["rays"])
        new_ep = dict(ep)
        new_ep["obs"] = dict(ep["obs"])
        new_ep["obs"]["scalars"] = np.stack(scalars).astype(np.float32)
        new_ep["obs"]["rays"] = np.stack(rays).astype(np.float32)
        new_ep["history_k"] = k
        out.append(new_ep)
    return out
