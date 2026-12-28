"""Opt-in reset and post-execution audit, separate from the archived policy client."""
import json
from math import isfinite
import time

from .damage_receipt import Event, Ledger, Source
from .ipc import EtgClient
from .red_layout import encode
from .red_trap import trap_code


class DamageClient(EtgClient):
    """Only this diagnostic client requests the extension. Normal actions use the original protocol."""

    def __init__(self, sites, sides=False, *, body=False):
        super().__init__()
        if type(body) is not bool:
            raise ValueError("expected boolean body flag")
        self.body = body
        if len(sites) != 3 or (sides is not False and type(sides) is not str):
            raise ValueError("expected three red sites, optionally with a four-sided plan")
        self.layout, self.trap = encode(sites), trap_code(sides)

    def send_action(self, **kwargs):
        if not kwargs.get("reset"):
            return super().send_action(**kwargs)
        if (any(kwargs.pop(k, None) != v for k, v in (("reset", 1), ("shot_velocity", 1), ("red_shotgun", 3)))
                or any(kwargs.values())):
            raise ValueError("expected stationary diagnostic reset")
        if self.sock is None:
            raise ConnectionError("missing socket")
        self.seq += 1
        request = dict(seq=self.seq, move=0, aim=0, shoot=0, roll=0, reload=0, interact=0, reset=1,
                       client_time=int(time.time()*1000), shot_velocity=1, red_shotgun=3, red_layout=self.layout,
                       attack_probe=1, damage_probe=1)
        if self.trap:
            request["red_trap"] = self.trap
        if self.body:
            request["body_probe"] = 1
        self.sock.sendall((json.dumps(request, separators=(",", ":"))+"\n").encode())
        return request


def _require(condition, reason):
    if not condition:
        raise ValueError(reason)


def _number(x):
    return type(x) in (int, float) and isfinite(x)


def _point(pair):
    return isinstance(pair, list) and len(pair) == 2 and all(_number(x) for x in pair)


def _envelope(raw):
    data = raw.get("damage_probe")
    _require(isinstance(data, dict) and type(data.get("version")) is int and data["version"] == 1,
             "missing or unknown damage probe")
    _require("error" in data and data["error"] is None, f"invalid probe: {data.get('error')}")
    _require(all(type(data.get(k)) is int for k in ("episode", "reset", "player", "seq"))
             and data["episode"] > 0 and data["player"] != 0 and data["reset"] > 0
             and raw.get("reset_ok") is True and raw.get("reset_ack_seq") == data["reset"]
             and raw.get("seq") == data["seq"] and type(raw.get("frame")) is int
             and _number(raw.get("time")), "wrong damage envelope")
    _require(isinstance(data.get("events"), list) and len(data["events"]) <= 256
             and isinstance(data.get("shots"), list), "invalid damage buffers")
    ids = set()
    for pair in data["shots"]:
        _require(isinstance(pair, list) and len(pair) == 2 and all(type(i) is int for i in pair)
                 and pair[0] != 0 and pair[1] >= 0 and pair[0] not in ids, "bad shot generation")
        ids.add(pair[0])
    if "projectiles" in raw:
        expected = [b.get("shot_id", b.get("course_id")) for b in raw["projectiles"]["items"]]
        _require(len(expected) == len(ids) and set(expected) == ids, "visible shots mismatch")
    return data, (data["episode"], data["reset"], data["player"])


def _event(row, episode, seq):
    kind, call = row.get("kind"), row.get("call")
    _require("call" in row and (call is None or (type(call) is int and call > 0)), "invalid call")
    if kind == "damaged":
        _require("source" not in row and type(row.get("category")) is str
                 and all(_number(row.get(k)) and row[k] >= 0 for k in ("armor_before", "armor_after")),
                 "invalid damage amounts")
        return Event(episode, seq, call, kind, category=row["category"],
                     before=row.get("before"), after=row.get("after"))
    _require(kind in ("contact", "projectile", "hit"), "bad callback")
    if kind != "hit":
        for key in ("source_box", "player_box"):
            box = row.get(key)
            _require(key in row and (box is None or (isinstance(box, dict)
                     and type(box.get("layer")) is int and _point(box.get("min"))
                     and _point(box.get("size")))), "invalid collider")
        if kind == "contact" or "contact" in row or "source_normal" in row:
            _require(_point(row.get("contact")) and _point(row.get("source_normal")), "bad contact")
    src = row.get("source")
    _require(isinstance(src, dict) and isinstance(src.get("kind"), str)
             and all(type(v) is int for k, v in src.items() if k != "kind")
             and set(src) <= {"kind", "actor", "shot", "generation"}, "bad source")
    return Event(episode, seq, call, kind, source=Source(**src))


class DamageAudit:
    """Start on the final clean reset snapshot. One instance per episode."""

    def __init__(self, first):
        data, self.identity = _envelope(first)
        _require(not data["events"], "unclean reset")
        self.ledger = Ledger(str(data["episode"]), data["seq"], first["player"]["hp"])
        self.frame, self.time = first["frame"], first["time"]

    def step(self, raw):
        data, identity = _envelope(raw)
        _require(identity == self.identity, "player or episode changed")
        frame, time = self.frame, self.time
        _require(frame <= raw["frame"] and time <= raw["time"], "clock reversed")
        events = []
        for row in data["events"]:
            # The wire snapshot uses three decimals, events use float round-trip precision.
            _require(isinstance(row, dict) and type(row.get("action")) is int and row["action"] > 0
                     and type(row.get("rolling")) is bool and type(row.get("vulnerable")) is bool
                     and type(row.get("frame")) is int and frame <= row["frame"] <= raw["frame"]
                     and _number(row.get("time")) and time - .001 <= row["time"] <= raw["time"] + .001,
                     "event outside observation window")
            frame, time = row["frame"], row["time"]
            events.append(_event(row, self.ledger.episode, data["seq"]))
        losses = self.ledger.step(data["seq"], raw["player"]["hp"], events)
        self.frame, self.time = raw["frame"], raw["time"]
        return losses
