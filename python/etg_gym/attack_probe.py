"""ADR-193. Diagnostic fields only. Never add IDs or future labels to policy input."""
import math
from .env import RED_SHOTGUN_GUID


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def _id(value):
    return type(value) is int and value != 0


def inspect_frame(raw, enabled=True, *, timed=False):
    enemies = raw["room"]["enemies"]
    shots = raw["projectiles"]["items"]
    if not enabled:
        if ("attack_version" in raw or any("actor_id" in e or "gun" in e or "facing" in e for e in enemies)
                or any("shot_id" in b or "source_id" in b for b in shots)):
            raise ValueError("attack data in ordinary observation")
        return
    if (type(raw.get("attack_version")) is not int or raw["attack_version"] != 1
            or len(enemies) != 3 or ("course" in raw)!=timed):
        raise ValueError("unexpected attack probe or course")
    actors = {}
    for e in enemies:
        uid = e["actor_id"]
        if not _id(uid) or uid in actors or e["guid"] != RED_SHOTGUN_GUID:
            raise ValueError("invalid red actor")
        actors[uid] = e
        if e["facing"] is not None and not _number(e["facing"]):
            raise ValueError("invalid facing")
        g = e["gun"]
        if g is not None:
            if (not all(_number(g[k]) for k in ("x","y","angle"))
                    or type(g["configured"]) is not bool or type(g["firing"]) is not bool
                    or (g["prefire"] is not None and (type(g["prefire"]) is not bool or not g["configured"]))):
                raise ValueError("invalid gun")
    if len(shots) != raw["projectiles"]["count"]:
        raise ValueError("incomplete shot list")
    bullets = {}
    for b in shots:
        if timed and "course_id" in b:
            if "shot_id" in b or "source_id" in b or not _id(b["course_id"]):
                raise ValueError("ambiguous trap projectile")
            continue  # TimedRows independently validates every trap ID and velocity.
        uid, source = b["shot_id"], b["source_id"]
        if (not _id(uid) or uid in bullets or not _id(source) or source not in actors
                or "course_id" in b or not all(_number(b[k]) for k in ("x","y","vx","vy"))):
            raise ValueError("invalid shot or owner")
        bullets[uid] = b
    return actors, bullets


def strip_probe(raw):
    def drop(obj, keys):
        return {k:v for k,v in obj.items() if k not in keys}
    result = drop(raw, ("attack_version",))
    result["room"] = dict(raw["room"], enemies=[
        drop(e, ("actor_id","gun","facing")) for e in raw["room"]["enemies"]])
    result["projectiles"] = dict(raw["projectiles"], items=[
        drop(b, ("shot_id","source_id")) for b in raw["projectiles"]["items"]])
    return result
