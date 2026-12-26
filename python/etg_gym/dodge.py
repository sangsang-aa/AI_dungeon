"""ADR-135. Audit confirmed TCP rolls separately from the survival score."""
from collections import deque
from dataclasses import dataclass
import math

from .outcome import Outcome

LANDING_CHECK = .2
BONUS = .02
MAX_PAID = 5
MAX_ATTEMPT_BONUS = .1


@dataclass(frozen=True)
class Settlement:
    roll_id: int
    native: bool
    credit: float


@dataclass(frozen=True)
class DodgeResult:
    effective: bool = False
    candidate_bonus: float = 0.
    attempt_bonus: float = 0.
    settlements: tuple[Settlement, ...] = ()

    def training_reward(self, outcome: Outcome, *, enabled: bool = False) -> float:
        return outcome.reward + (self.candidate_bonus if enabled else 0.)


def _event(raw):
    event = raw.get("events", {}).get("roll")
    if not isinstance(event, dict):
        raise ValueError("Missing events.roll, check EtgGym plugin version")
    if (any(type(event.get(k)) is not bool for k in ("vulnerable", "crossed", "matched", "contact"))
            or any(type(event.get(k)) is not int or event[k] < 0 for k in ("id", "threats"))
            or event["matched"] and not (event["crossed"] and event["threats"])
            or not event["id"] and any(event.values())):
        raise ValueError(f"Inconsistent roll evidence: {event}")
    return event


class DodgeTracker:
    """Create at the final clean reset ACK, after strict frame validation."""

    def __init__(self, raw, attempt_bonus: float = 0., effective_bonus: float = BONUS,
                 effective_max_paid=MAX_PAID, *, independent_settlement=False,
                 native_only_bonus=False):
        # ADR-140: default 0 keeps every legacy reward and replay byte-identical.
        if (type(attempt_bonus) not in (int, float) or not math.isfinite(attempt_bonus)
                or not 0. <= attempt_bonus <= MAX_ATTEMPT_BONUS):
            raise ValueError(f"Invalid attempt bonus: {attempt_bonus}")
        # ADR-142: default BONUS/MAX_PAID keeps legacy 0.02 per effective capped at 5 identical.
        # Passing effective_max_paid=None explicitly disables the per-episode count cap.
        if (type(effective_bonus) not in (int, float) or not math.isfinite(effective_bonus)
                or not 0. <= effective_bonus <= 1.0):
            raise ValueError(f"Invalid effective bonus: {effective_bonus}")
        if effective_max_paid is not None and (type(effective_max_paid) is not int
                                              or effective_max_paid < 1):
            raise ValueError(f"Invalid effective_max_paid: {effective_max_paid}")
        self.effective_bonus = float(effective_bonus)
        self.effective_max_paid = effective_max_paid
        self.attempt_bonus = float(attempt_bonus)
        self.attempts_paid = 0
        self.independent_settlement = independent_settlement
        self.native_only_bonus = native_only_bonus
        self.waiting = deque()
        self.native = True
        self.eligible = 0
        self.event = _event(raw)
        if self.event["id"] or raw["player"]["rolling"] or raw["player"]["invuln"]:
            raise ValueError("Dirty roll state at reset")
        self.ack = raw["reset_ack_seq"]
        self.pending = False
        self.landed_at = None
        self.effective = 0
        self.terminal = False

    def step(self, raw, outcome: Outcome, *, native=True) -> DodgeResult:
        event = _event(raw)
        now = raw["time"]
        rolling = raw["player"]["rolling"]
        if self.terminal or raw["reset_ack_seq"] != self.ack or not math.isfinite(now):
            raise ValueError("Dodge tracker requires a new clean reset")
        change = event["id"] - self.event["id"]
        attempt_credit = 0.
        if change == 1 and rolling:
            if not self.independent_settlement:
                self.waiting.clear()  # Reproduce the pre-147 reward timeline.
            self.native = bool(native)
            self.pending = event["vulnerable"]
            self.landed_at = None
            # ADR-140: attempt credit at roll start only under threat while vulnerable.
            if (self.attempt_bonus and self.attempts_paid < MAX_PAID
                    and event["vulnerable"] and event["threats"] > 0):
                self.attempts_paid += 1
                attempt_credit = self.attempt_bonus
        elif (change or any(event[k] != self.event[k] for k in ("vulnerable", "threats"))
              or any(self.event[k] and not event[k] for k in ("crossed", "matched", "contact"))
              or rolling and (not event["id"] or self.landed_at is not None)
              or self.landed_at is not None and event != self.event):
            raise ValueError("Discontinuous roll evidence")
        self.event = event
        self.terminal = outcome.terminal
        if event["contact"] or outcome.loss > 0 or self.terminal:
            self.pending = False
            self.waiting.clear()  # Veto even on the first ACK at the deadline.
        if event["id"] and not rolling and self.landed_at is None:
            self.landed_at = now
            if self.pending and event["matched"]:
                self.waiting.append((now, event["id"], self.native))
            self.pending = False

        settled = []
        while self.waiting and now - self.waiting[0][0] >= LANDING_CHECK - 1e-9:
            _, rid, origin = self.waiting.popleft()
            self.effective += 1
            credit = 0.
            if origin or not self.native_only_bonus:
                self.eligible += 1
                if self.effective_max_paid is None or self.eligible <= self.effective_max_paid:
                    credit = self.effective_bonus
            settled.append(Settlement(rid, origin, credit))
        total = attempt_credit + sum(s.credit for s in settled)
        return DodgeResult(bool(settled), total, attempt_credit, tuple(settled))
