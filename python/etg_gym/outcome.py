"""Finite-horizon candidate for the unarmored, no-healing Pilot."""
from dataclasses import dataclass
import math

HORIZON = 60.
LONG_HORIZON = 180.  # ADR-137: three-minute target; default stays 60 for old evidence.
GAMMA = 1.


@dataclass(frozen=True)
class Outcome:
    reward: float
    loss: float
    seconds: float
    terminal: bool


def outcome_step(elapsed: float, dt: float, before: float, after: float, death: bool,
                 horizon: float = HORIZON) -> Outcome:
    """Use the real death event even when the plugin already restored HP.

    elapsed is measured *before* the transition from the final reset ACK.
    The horizon is a task endpoint, so neither terminal case bootstraps.
    """
    if not (0 < horizon <= 3600.):
        raise ValueError("Invalid task horizon")
    if not (0 <= elapsed < horizon and 0 < dt <= .2 + 1e-9):
        raise ValueError("Invalid episode clock")
    if not (0 < before <= 3 and 0 <= after <= 3):
        raise ValueError("Invalid Pilot health")
    if not death and not 0 < after <= before:
        raise ValueError("Unexpected healing or missing death event")
    loss = before if death else before - after
    seconds = min(dt, horizon - elapsed)
    reward = .1 * seconds - loss - (3. if death else 0.)
    return Outcome(reward, loss, seconds, death or elapsed + dt >= horizon
                   or math.isclose(elapsed + dt, horizon, rel_tol=0, abs_tol=1e-9))
