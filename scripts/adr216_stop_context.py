"""Offline ADR-215 audit. Retain decision-time groups separately from outcomes."""
from bisect import bisect_right
from collections import Counter, defaultdict
from hashlib import sha256
import json
from math import dist, isfinite
from pathlib import Path
from statistics import median

from etg_gym.action_proximity import predict_proximity
from etg_gym.roll_prediction import TIMES

ROOT = Path("artifacts/adr215_distance/run01")
OUT = Path("artifacts/adr216_stop_context/verified.json")
EPS = 1e-6
SHORT = min(TIMES, key=lambda t: abs(t - .1444))


def nearest(frame):
    enemies = frame["room"]["enemies"]
    if len(enemies) != 3:
        raise ValueError("expected three enemies")
    p = frame["player"]
    distances = [dist((p["x"], p["y"]), (e["x"], e["y"])) for e in enemies]
    if not all(map(isfinite, distances)):
        raise ValueError("invalid enemy distance")
    return min(distances)


def classify(frame):
    if frame["projectiles"]["count"] or frame["player"]["invuln"] or frame["player"]["rolling"]:
        return None
    d = nearest(frame)
    guns = [e["gun"] for e in frame["room"]["enemies"]]
    if not all(g and g["configured"] for g in guns):
        raise ValueError("missing attack state")
    signal = any(g["prefire"] or g["firing"] for g in guns)
    band = "near" if d <= 2 else "middle" if d <= 3 else "far"
    return band + ("_signal" if signal else "_quiet")


def walk_options(frame):
    # Compare all eight constant walks with standing over the same short horizon.
    routes = predict_proximity(frame, horizon=SHORT).nearest
    start, _, hold = routes[0]
    return [i for i, (_, low, end) in enumerate(routes[1:9], 1)
            if low >= start - EPS and end > max(start, hold) + EPS]


def windows(candidates, end):
    until = float("-inf")
    for t, seq, group in candidates:
        if t + 1 > end + EPS:
            break
        if t >= until - EPS:
            yield t, seq, group
            until = t + 1


def episode(path):
    meta = json.loads(path.read_bytes())
    folder = path.parent / str(meta["attempt"])
    row = meta["row"]

    def load(name, key):
        data = (folder / name).read_bytes()
        if sha256(data).hexdigest() != row[key]:
            raise ValueError(f"hash mismatch {path} {key}")
        return data

    live = json.loads(load("live.json", "record"))
    raw = {}
    for line in load("wire.jsonl", "wire").splitlines():
        item = json.loads(line)
        if item["kind"] == "recv":
            f = item["raw"]
            if row["first"] <= f["seq"] <= row["last"]:
                if f["seq"] in raw:
                    raise ValueError(f"duplicate sequence {path}")
                raw[f["seq"]] = f
    seqs = list(range(row["first"], row["last"] + 1))
    times = [f["time"] for f in raw.values()]
    if (row["death"] or list(raw) != seqs or len(seqs) != row["steps"] + 1
            or len(live["trace"]) != row["steps"] or times[-1] - times[0] < 60 - EPS):
        raise ValueError(f"incomplete episode {path}")

    receipts = defaultdict(list)
    for incident in live["incidents"]:
        if incident["losses"]:
            receipts[incident["seq"]].extend(incident["losses"])
    hits, moves, candidates = [], [], []
    decisions = 0
    for expected, (seq, action, _, decision) in zip(seqs[1:], live["trace"], strict=True):
        before, after = raw[seq-1], raw[seq]
        t = before["time"]
        if seq != expected or not 0 < after["time"] - t <= .2 + EPS:
            raise ValueError(f"sequence or clock mismatch {path} {seq}")
        losses = receipts.pop(seq, [])
        hp = before["player"]["hp"] - after["player"]["hp"]
        if abs(hp - sum(loss["amount"] for loss in losses)) > EPS:
            raise ValueError(f"unmatched loss {path} {seq}")
        for loss in losses:
            hits.append(dict(seq=seq, time=after["time"], amount=loss["amount"],
                             source=(loss.get("source") or {}).get("kind", "unknown")))
        if decision is None:
            continue
        decisions += 1
        if action:
            moves.append((t, action, bool(before["projectiles"]["count"])))
        elif (group := classify(before)):
            candidates.append((t, seq-1, group))
    if (receipts or decisions != row["decisions"]
            or abs(sum(h["amount"] for h in hits) - row["damage"]) > EPS):
        raise ValueError(f"episode mismatch {path}")

    identity = dict(arm=path.parents[2].name, episode=path.parent.name,
                    trap=bool(meta["item"]["sides"]))
    samples = []
    for t, seq, group in windows(candidates, times[-1]):
        limit = t + 1 + EPS
        end = raw[seqs[bisect_right(times, limit) - 1]]
        move = next((m for m in moves if t < m[0] <= limit), None)
        losses = [h for h in hits if t < h["time"] <= limit]
        samples.append(dict(**identity, seq=seq, group=group, time=t, opening=seq == seqs[0],
                            distance=nearest(raw[seq]), end_distance=nearest(end),
                            walk_options=walk_options(raw[seq]),
                            move_ms=round((move[0]-t)*1000) if move else None,
                            move_action=move[1] if move else None,
                            visible_on_move=move[2] if move else None, losses=losses))
    # A separate loss-centred census includes eligible stops missed by first-in-window sampling.
    for hit in hits:
        prior = [(t, q, group) for t, q, group in candidates if 0 < hit["time"] - t <= 1 + EPS]
        hit.update(identity, contexts=sorted({group for _, _, group in prior}))
        if prior:
            t, q, group = prior[-1]
            hit.update(last_stop=q, last_group=group, lead_ms=round((hit["time"]-t)*1000),
                       last_distance=nearest(raw[q]), options=walk_options(raw[q]))
    return samples, hits


def summarize(rows):
    def med(values):
        return round(median(values), 3) if values else None

    moves = [r for r in rows if r["move_ms"] is not None]
    return dict(n=len(rows), episodes=len({(r["arm"], r["episode"]) for r in rows}),
                hurt=sum(bool(r["losses"]) for r in rows),
                moved=len(moves), visible_on_move=sum(r["visible_on_move"] for r in moves),
                median_move_ms=med([r["move_ms"] for r in moves]),
                median_delta=med([r["end_distance"] - r["distance"] for r in rows]),
                options=sum(bool(r["walk_options"]) for r in rows),
                median_options=med([len(r["walk_options"]) for r in rows]),
                opening=sum(r["opening"] for r in rows))


def main():
    result = dict(source=ROOT.as_posix(), horizon=float(SHORT), phases={})
    for phase, expected in (("eval", 12), ("train", 64)):
        rows, hits = [], []
        for arm in "ABC":
            paths = sorted((ROOT / arm / phase).glob("*/accepted.json"))
            if len(paths) != expected:
                raise ValueError(f"missing episodes {arm} {phase}")
            for path in paths:
                samples, losses = episode(path)
                rows.extend(samples)
                hits.extend(losses)
        groups = {g: [r for r in rows if r["group"] == g] for g in sorted({r["group"] for r in rows})}
        groups["near"] = [r for r in rows if r["group"].startswith("near_")]
        groups["far_quiet_later"] = [r for r in groups["far_quiet"] if not r["opening"]]
        counts = dict(total=len(hits), covered=sum(bool(h["contexts"]) for h in hits),
                      near=sum(any(g.startswith("near_") for g in h["contexts"]) for h in hits),
                      far_quiet=sum("far_quiet" in h["contexts"] for h in hits),
                      sources=dict(Counter(h["source"] for h in hits if h["contexts"])))
        summary = {g: summarize(v) for g, v in groups.items()}
        result["phases"][phase] = dict(summary=summary, coverage=counts, samples=rows, losses=hits)
        print(phase, counts)
        for g, values in summary.items():
            print(g, values)
        if phase == "eval":
            for r in groups["near"]:
                print(r)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        if json.loads(OUT.read_bytes()) != result:
            raise ValueError("report changed")
    else:
        OUT.write_text(json.dumps(result, indent=2, allow_nan=False), encoding="utf8")


if __name__ == "__main__":
    main()
