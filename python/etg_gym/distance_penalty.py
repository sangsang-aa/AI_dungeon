"""Post-step supplement to the existing health-loss term. No policy inputs."""
from math import hypot, isfinite


def multiplier(distance, *, boost=.5):
    if not isfinite(boost) or not 0 <= boost <= 1:
        raise ValueError("invalid boost")
    if distance is None:
        return 1.
    if not isfinite(distance) or distance < 0:
        raise ValueError("invalid distance")
    return 1. + boost * max(0., 1. - distance / 3.)


def source_distance(before, source):
    if not source or source["kind"] not in ("enemy_bullet", "enemy_body_contact"):
        return None
    actor = source.get("actor")
    if actor is None:
        return None
    matches = [e for e in before["room"]["enemies"] if e.get("actor_id")==actor]
    if len(matches)!=1:
        return None
    p, e = before["player"], matches[0]
    return hypot(e["x"]-p["x"], e["y"]-p["y"])


def extra_reward(before, loss, *, boost=.5):
    """Only the incremental debit. Caller supplies a single verified loss."""
    amount = loss["amount"]
    if not isfinite(amount) or amount < 0:
        raise ValueError("invalid loss")
    return -amount * (multiplier(source_distance(before, loss.get("source")), boost=boost)-1.)
