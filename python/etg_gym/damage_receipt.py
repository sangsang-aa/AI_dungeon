"""Offline damage audit only. One ledger per player and reset, never a policy input."""
from dataclasses import dataclass
from math import isfinite

VERSION = "damage-receipt-v1"


@dataclass(frozen=True)
class Source:
    kind: str
    actor: int | None = None
    shot: int | None = None
    generation: int | None = None

    def valid_for(self, category):
        actor = type(self.actor) is int and self.actor != 0
        if self.kind == "enemy_body_contact":
            return (actor and self.shot is None and self.generation is None
                    and category in ("Collision", "BlackBullet"))
        if (category not in ("Normal", "BlackBullet")
                or type(self.shot) is not int or self.shot == 0
                or type(self.generation) is not int or self.generation <= 0):
            return False
        # Trap membership must be verified by the collector, never inferred from a null Owner.
        return ((self.kind == "trap_bullet" and self.actor is None)
                or (self.kind == "enemy_bullet" and actor))


@dataclass(frozen=True)
class Event:
    episode: str
    seq: int  # Closing observation, not the action number.
    call: int | None  # Unique player ApplyDamage invocation. None for unbound evidence.
    kind: str
    source: Source | None = None
    category: str | None = None
    before: float | None = None
    after: float | None = None


@dataclass(frozen=True)
class Loss:
    call: int | None
    amount: float
    source: Source | None
    reason: str


def _attribute(events, damage):
    """Require the unique caller in this transaction and game callback order."""
    evidence = [e for e in events if e.kind != "damaged"]
    kinds = [e.kind for e in events]
    if not evidence:
        return None, "no_caller"
    source = evidence[0].source
    if source is None or any(e.source != source for e in evidence):
        return None, "ambiguous"
    if not source.valid_for(damage.category):
        return None, "incomplete_or_inconsistent"
    expected = (["contact", "damaged"] if source.kind == "enemy_body_contact"
                else ["projectile", "damaged", "hit"])
    if kinds != expected:
        return None, "missing_or_unordered"
    return source, "linked"


def _validate_hp(hp):
    if type(hp) not in (int, float) or not isfinite(hp) or hp < 0:
        raise ValueError("invalid hp")


class Ledger:
    """Fixed-room windows without healing or resets. Reject partial or inconsistent streams."""

    def __init__(self, episode: str, seq: int, hp: float):
        _validate_hp(hp)
        self.episode, self.seq, self.hp = episode, seq, hp
        self.closed = set()
        self.legacy = None

    def step(self, seq: int, hp: float, events: list[Event] | None) -> list[Loss]:
        """None means a legacy snapshot. An empty list asserts complete event coverage."""
        _validate_hp(hp)
        if seq != self.seq + 1 or hp > self.hp:
            raise ValueError("gap, healing or reset")
        if self.legacy is not None and self.legacy != (events is None):
            raise ValueError("receipt coverage changed within episode")
        losses = []
        groups = {}
        current = self.hp
        if events is None:
            if current > hp:
                losses.append(Loss(None, current - hp, None, "legacy_net_delta"))
        else:
            # Exact repeated callbacks within the same call collapse, distinct calls do not.
            ordered = list(dict.fromkeys(events))
            for e in ordered:
                if e.episode != self.episode or e.seq != seq:
                    raise ValueError("wrong receipt window")
                if e.kind not in ("contact", "projectile", "damaged", "hit"):
                    raise ValueError("unknown event")
                if e.call is None and e.kind != "damaged":
                    continue
                if type(e.call) is not int or e.call <= 0 or e.call in self.closed:
                    raise ValueError("missing or reused damage call")
                groups.setdefault(e.call, []).append(e)
            for e in ordered:
                if e.kind != "damaged":
                    continue
                _validate_hp(e.before)
                _validate_hp(e.after)
                group = groups[e.call]
                if (sum(x.kind == "damaged" for x in group) != 1 or e.source is not None
                        or current != e.before or e.after > current):
                    raise ValueError("conflicting damage callback or broken hp chain")
                if current > e.after:
                    source, reason = _attribute(group, e)
                    losses.append(Loss(e.call, current - e.after, source, reason))
                current = e.after
            if current != hp:
                raise ValueError("unreconciled hp")
        self.closed.update(groups)
        self.legacy = events is None
        self.seq, self.hp = seq, hp
        return losses
