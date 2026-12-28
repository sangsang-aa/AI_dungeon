"""Offline body geometry for current snapshots. No policy, class IDs or event data."""
from dataclasses import dataclass
import json
import time

import numpy as np

from .course_survival import OFFSETS, TIMES_ALL
from .ipc import EtgClient
from .mpc import PILOT_HIGH, PILOT_LOW
from .roll_prediction import DURATION

VERSION = 1
LANDING_START = TIMES_ALL[19]
EPS = 1e-10


class BodyClient(EtgClient):
    """Independent opt-in for ordinary arena resets. No layout, attack or damage probe required."""
    def send_action(self, **kwargs):
        if not kwargs.get("reset"):
            return super().send_action(**kwargs)
        roster = kwargs.pop("red_shotgun", None)
        velocity = kwargs.pop("shot_velocity", 0)
        if (kwargs.pop("reset") != 1 or any(kwargs.values())
                or (roster is not None and (type(roster) is not int or roster not in range(4)))
                or type(velocity) is not int or velocity not in (0,1)):
            raise ValueError("expected stationary body reset")
        if self.sock is None:
            raise ConnectionError("missing socket")
        self.seq += 1
        request = dict(seq=self.seq,reset=1,body_probe=1,client_time=int(time.time()*1000))
        if roster is not None:
            request["red_shotgun"] = roster
        if velocity:
            request["shot_velocity"] = velocity
        self.sock.sendall((json.dumps(request,separators=(",",":"))+"\n").encode())
        return request


@dataclass(frozen=True)
class Collision:
    """One row per action in policy order. Times are seconds, gaps are axis clearances in tiles.

    Infinite first_contact denotes no intersection in the modeled window. Infinite
    gaps denote an explicitly empty pair set. Missing snapshots return None instead.
    """
    first_contact: np.ndarray
    travel_gap: np.ndarray
    landing_gap: np.ndarray
    end_gap: np.ndarray
    pairs: int


def _vec(value):
    if not isinstance(value, (tuple, list)) or len(value) != 2 or any(
            type(v) not in (float, int) for v in value):
        raise ValueError("expected coordinate pair")
    result = np.asarray(value, dtype=float)
    if not np.isfinite(result).all():
        raise ValueError("nonfinite coordinate")
    return result


def _boxes(actor):
    boxes = actor["body"]
    if not isinstance(boxes, list):
        raise ValueError("invalid collider list")
    result = []
    for box in boxes:
        if (not isinstance(box, dict) or type(box.get("layer")) is not int
                or type(box.get("enabled")) is not bool or type(box.get("trigger")) is not bool):
            raise ValueError("invalid collider flags")
        if not box["enabled"] or box["trigger"]:
            result.append(None)
            continue
        lo, size = _vec(box.get("min")), _vec(box.get("size"))
        if np.any(size <= 0):
            raise ValueError("nonpositive collider")
        result.append((lo + size/2, size/2))
    if "body_center" in actor or "center_box" in actor:
        center = _vec(actor.get("body_center"))
        slot = actor.get("center_box")
        if type(slot) is not int or not -1 <= slot < len(boxes):
            raise ValueError("invalid center index")
        if np.any(abs(center-_vec([actor.get("x"),actor.get("y")])) > .001):
            raise ValueError("center disagrees with actor position")
        if slot >= 0 and result[slot] is not None and np.any(abs(center-result[slot][0]) > .001):
            raise ValueError("center disagrees with collider units")
    return result


def _pairs(raw):
    """Use the game's positive pair list, never infer compatibility from enemy identity."""
    player = _boxes(raw["player"])
    result = []
    for owner,enemy in enumerate(raw["room"]["enemies"]):
        boxes = _boxes(enemy)
        allowed = enemy["body_pairs"]
        if not isinstance(allowed, list):
            raise ValueError("invalid pair list")
        seen = set()
        for pair in allowed:
            if not isinstance(pair, list) or len(pair)!=2 or any(type(i) is not int for i in pair):
                raise ValueError("invalid collider indices")
            i,j = pair
            if not (0 <= i < len(player) and 0 <= j < len(boxes)) or (i,j) in seen:
                raise ValueError("unknown or repeated collider pair")
            seen.add((i,j))
            if player[i] is None or boxes[j] is None:
                raise ValueError("ineligible collider in active pair list")
            pc, ph = player[i]
            ec, eh = boxes[j]
            result.append((owner, ec-pc, ph+eh, _vec([enemy.get("vx"),enemy.get("vy")])))
    return result


def _paths(raw):
    """Insert exact wall crossing times before clipping the existing linear action segments."""
    p, room = raw["player"], raw["room"]
    if not room["fixed"] or (room["dims_x"],room["dims_y"]) != (20,20):
        raise ValueError("requires fixed arena")
    pos = _vec([p["x"],p["y"]]) - _vec([room["base_x"],room["base_y"]])
    start = pos + OFFSETS[:,:-1]
    change = np.diff(OFFSETS,axis=1)
    times = [TIMES_ALL]
    low, high = np.minimum(PILOT_LOW,pos), np.maximum(PILOT_HIGH,pos)
    for wall in (low, high):
        fraction = np.divide(wall-start,change,out=np.zeros_like(change),where=abs(change)>EPS)
        a,k,axis = np.where((fraction>EPS)&(fraction<1-EPS))
        times.append(TIMES_ALL[k] + fraction[a,k,axis]*np.diff(TIMES_ALL)[k])
    t = np.unique(np.concatenate(times))
    k = np.searchsorted(TIMES_ALL[1:], t, side="left")
    u = (t-TIMES_ALL[k])/np.diff(TIMES_ALL)[k]
    path = start[:,k]+change[:,k]*u[None,:,None]
    # Preserve measured start even when the rounded pilot calibration is slightly off.
    path = np.clip(path,low,high)
    return t, path-pos


def segments(start, end, half):
    """Minimum signed axis gap and first fraction of contact on each relative line segment.

    The separating axes of a segment and an axis-aligned rectangle are X, Y and
    the segment normal. Uniformly growing both half-extents by g changes the
    normal projection by g*(|dx|+|dy|). The largest required growth over all
    axes is min_t max(|x(t)|-hx, |y(t)|-hy), including negative values inside.
    """
    start, end, half = np.broadcast_arrays(*(np.asarray(x,dtype=float) for x in (start,end,half)))
    if (start.shape[-1:] != (2,) or not all(np.isfinite(x).all() for x in (start,end,half))
            or np.any(half<=0)):
        raise ValueError("invalid segment")
    delta = end-start
    axis_gap = np.maximum(np.minimum(start,end), -np.maximum(start,end)) - half
    # If an axis crosses zero its smallest absolute value is zero.
    gap = np.maximum(axis_gap,-half).max(axis=-1)
    dx,dy = delta[...,0],delta[...,1]
    width = abs(dx)+abs(dy)
    normal = abs(start[...,0]*dy-start[...,1]*dx) - half[...,0]*abs(dy)-half[...,1]*abs(dx)
    gap = np.maximum(gap,np.divide(normal,width,out=np.full_like(width,-np.inf),where=width>0))
    gap = np.where(abs(gap)<=EPS,0.,gap)

    # Intersect the time intervals on both axes; touching counts as a candidate.
    moving = delta!=0
    den = np.where(moving,delta,1.)
    enter = np.where(moving,(-np.sign(delta)*half-start)/den,-np.inf).max(axis=-1)
    leave = np.where(moving,(np.sign(delta)*half-start)/den,np.inf).min(axis=-1)
    hit = (gap<=0) & (np.maximum(enter,0.) <= np.minimum(leave,1.)+EPS)
    return gap,np.where(hit,np.clip(enter,0.,1.),np.inf)


def predict(raw, *, per_enemy=False):
    """17 actions. Optional per-enemy tuple follows current snapshot order, never GUID order."""
    version = raw.get("body_version")
    if version is None:
        return None
    if type(version) is not int or version!=VERSION:
        raise ValueError("unsupported body version")
    if raw["room"].get("all",len(raw["room"]["enemies"])) != len(raw["room"]["enemies"]):
        return None
    if raw["player"].get("body") is None or any(
            e.get("body") is None or e.get("body_pairs") is None for e in raw["room"]["enemies"]):
        return None
    pairs = _pairs(raw)
    def empty():
        return Collision(*(np.full(len(OFFSETS),np.inf) for _ in range(4)),pairs=0)
    if not pairs:
        return tuple(empty() for _ in raw["room"]["enemies"]) if per_enemy else empty()
    t, path = _paths(raw)
    owners, relative, half, velocity = (np.array(x) for x in zip(*pairs))
    delta = relative + t[None,:,None,None]*velocity - path[:,:,None,:]
    gap,fraction = segments(delta[:,:-1],delta[:,1:],half)
    first = (t[:-1,None] + np.diff(t)[:,None]*fraction).min(axis=1)
    travel = gap[:,t[1:]<=DURATION].min(axis=1)
    landing = gap[:,t[:-1]>=LANDING_START].min(axis=1)
    end = (abs(delta[:,-1])-half).max(axis=-1)
    def reduce_pairs(mask):
        return Collision(*(x[:,mask].min(axis=1,initial=np.inf) for x in (first,travel,landing,end)),
                         pairs=int(mask.sum()))
    if per_enemy:
        return tuple(reduce_pairs(owners==k) for k in range(len(raw["room"]["enemies"])))
    return reduce_pairs(np.ones(len(pairs),dtype=bool))
