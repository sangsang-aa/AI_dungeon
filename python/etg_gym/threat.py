"""ADR-081 obs v4: episode-level hurt-hotspot tracker.

The single-frame threat features (bullet ETA/urgency/threat, damage proxy)
live in ``obs.pack_obs_v4``. This module adds the four cross-frame scalars:

    hp_loss, hot_dx, hot_dy, hot_freshness

It deliberately derives everything from the packed ``scalars`` vector, not
from the raw game obs, so the exact same class runs in two places:

  * offline -- ``apply_threat`` walks a reconstructed replay episode;
  * online  -- ``eval_bc`` pushes each live step obs before ``HistoryBuffer``.

Hurt events are inferred from HP drops between consecutive frames. The room is
fixed-size, and ``scalars[10:12]`` carry the player's offset from room centre
(normalised), which gives a stable within-episode coordinate for the hotspot.
No future information is used; a fresh episode must call ``reset()``.

No game dependency: headless-testable.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .obs import V4_MODEL_SCALAR_DIM, V4_ETA_SCALE

# position of fields inside the packed scalars vector (v3 layout, preserved in v4)
_HP_IDX = 0
_CX_IDX = 10
_CY_IDX = 11
# hp scalar is hp/max_hp -> multiply by this to recover a comparable drop signal
_HIT_EPS = 0.05          # ignore sub-0.15hp drops (noise / regen)
_FRESH_DECAY = 60.0      # frames; freshness = exp(-age / 60), ~0.6s half-life


class ThreatTracker:
    """Append 4 hurt scalars to a v4 single-frame obs (19 -> 23 scalars)."""

    def __init__(self, center_scale: float = 10.0) -> None:
        self.center_scale = float(center_scale)
        self.reset()

    def reset(self) -> None:
        self._prev_hp: float | None = None
        self._hot_x = 0.0
        self._hot_y = 0.0
        self._hot_age = 10 ** 9

    def push(self, obs: dict[str, Any]) -> dict[str, Any]:
        """Consume one single-frame v4 obs, return obs with 23 scalars."""
        scalars = np.asarray(obs["scalars"], dtype=np.float32).reshape(-1)
        if scalars.shape[0] != 19:
            raise ValueError(
                f"[ThreatTracker] expected 19 scalars (v4 single-frame), got {scalars.shape[0]}"
            )
        hp = float(scalars[_HP_IDX])
        px_norm = float(scalars[_CX_IDX])
        py_norm = float(scalars[_CY_IDX])

        hp_loss = 0.0
        if self._prev_hp is not None:
            drop = self._prev_hp - hp
            if drop > _HIT_EPS:
                hp_loss = drop
                self._hot_x = px_norm
                self._hot_y = py_norm
                self._hot_age = 0
        self._prev_hp = hp

        if self._hot_age < 10 ** 9:
            self._hot_age += 1
            dx = float(np.clip(self._hot_x - px_norm, -1.0, 1.0))
            dy = float(np.clip(self._hot_y - py_norm, -1.0, 1.0))
            freshness = float(np.exp(-self._hot_age / _FRESH_DECAY))
        else:
            dx = dy = freshness = 0.0

        extra = np.asarray([hp_loss, dx, dy, freshness], dtype=np.float32)
        extra = np.clip(extra, -1.0, 1.0)
        stacked = np.concatenate([scalars, extra]).astype(np.float32)
        if stacked.shape[0] != V4_MODEL_SCALAR_DIM:
            raise RuntimeError(
                f"[ThreatTracker] scalar dim mismatch: {stacked.shape[0]} != {V4_MODEL_SCALAR_DIM}"
            )
        return {
            "grid": obs["grid"],
            "scalars": stacked,
            "rays": obs["rays"],
        }


def apply_threat(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply the hurt tracker independently to every reconstructed episode."""
    out: list[dict[str, Any]] = []
    for ep in episodes:
        tracker = ThreatTracker()
        scalars: list[np.ndarray] = []
        for i in range(int(ep["steps"])):
            pushed = tracker.push({
                "grid": ep["obs"]["grid"][i],
                "scalars": ep["obs"]["scalars"][i],
                "rays": ep["obs"]["rays"][i],
            })
            scalars.append(pushed["scalars"])
        new_ep = dict(ep)
        new_ep["obs"] = dict(ep["obs"])
        new_ep["obs"]["scalars"] = np.stack(scalars).astype(np.float32)
        new_ep["threat_applied"] = True
        out.append(new_ep)
    return out
