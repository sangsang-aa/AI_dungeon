"""Independent checks on ADR-152 (recalculated speed) and ADR-153 (wire speed)."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np

from etg_gym.roll_guide import OVERLAP_R, T_INV_MASK, TS, full_roll_features, threat_bullets
from etg_gym.roll_prediction import DIR, DISTANCES, HIGH, LOW, TIMES
from scripts.adr155_tail import ART, PROBE, ROOTS, rp, virtual_wire


def verify_geometry(raw):
    """Scalar closest-point and interval-duration reference, all eight directions."""
    room = raw["room"]
    base = np.array([room["base_x"], room["base_y"]])
    p = raw["player"]
    pos = np.array([p["x"], p["y"]])-base
    shots = raw["shot_probe"]["current"]["shots"]
    bullets = []
    for s, b in zip(shots, raw["projectiles"]["items"], strict=True):
        origin = np.array([b["x"], b["y"]])
        assert np.max(abs(origin-s["pos"])) < .0006
        bullets.append((s["id"], origin-base, np.array([b["vx"], b["vy"]]), OVERLAP_R+b["radius"]))
    x, transition = full_roll_features(raw)
    threats = threat_bullets(raw)
    predicted = {}
    for d in range(1, 9):
        def center(t):
            return np.clip(pos+DIR[d]*np.interp(t, TIMES, DISTANCES), LOW, HIGH)
        overlap, ids = 0, set()
        for t in TS[T_INV_MASK]:
            player = center(t)
            touched = set()
            for idx in threats:
                sid, b, v, radius = bullets[idx]
                if np.linalg.norm(player-(b+t*v)) <= radius:
                    touched.add(sid)
            ids.update(touched)
            overlap += bool(touched)
        assert abs(x[d, 0] - overlap/T_INV_MASK.sum()) < 1e-6
        predicted[d] = sorted(ids)
        for lo, hi, expected in ((.25, .40, transition[d-1]), (.40, .722, x[d, 1])):
            times = sorted({lo, hi, *(t for t in [*TIMES, .62] if lo < t < hi)})
            covered = 0.
            for start, stop in zip(times, times[1:]):
                a, z = center(start), center(stop)
                for _, b, v, radius in bullets:
                    r = a-(b+start*v)
                    delta = z-(b+stop*v)-r
                    u = min(1., max(0., -(r @ delta)/max(delta @ delta, 1e-12)))
                    if np.linalg.norm(r+u*delta) <= radius:
                        covered += stop-start
                        break
            assert abs(expected-covered/(hi-lo)) < 1e-6
    return predicted


def run(folder):
    sources, results = {}, {}
    for group, root, key in (("152", PROBE, "virtual152"), ("153", ROOTS["153"], "wire153")):
        report = folder/(group+".json")
        data = rp.load_json(report)
        sources[report.name] = rp.sha256(report)
        rows, counts = [], Counter()
        for name in ("kin", "red", "mixed"):
            path, = (root/name).glob("*/summary.json")
            wire = path.with_name("wire.jsonl")
            rel = str(wire.relative_to(ART))
            sources[rel] = rp.sha256(wire)
            assert sources[rel] == data["sources"][rel]
            events = rp.read_rows(wire)
            if group == "152":
                virtual_wire(events)
            n = data["episodes"][key+"/"+name]["frames"]
            frames = [e["raw"] for e in events if e["kind"] == "recv"][-n:]
            rolls = [r for r in data["rolls"][key] if r["name"] == name]
            starts = [i for i, f in enumerate(frames) if f["shot_probe"]["launch"] is not None]
            assert starts == [w["step"] for w in rolls]
            for w, stop in zip(rolls, starts[1:]+[n]):
                i = w["step"]
                predicted = set(verify_geometry(frames[i-1])[w["direction"]])
                incoming = set(frames[i]["shot_probe"]["launch"]["incoming"])
                crossed = set(frames[stop-1]["shot_probe"]["crossed"])
                assert bool(predicted) == bool(w["raw68"])
                assert bool(crossed) == w["crossed"] and bool(incoming & crossed) == w["matched"]
                counts.update(dict(starts=1, predicted=bool(predicted), actual=bool(crossed),
                                   same_cross=bool(predicted & crossed), matched=w["matched"],
                                   same_match=bool(predicted & incoming & crossed),
                                   effective=w["effective"],
                                   effective_match=w["effective"] and bool(predicted & incoming & crossed)))
                rows.append(dict(name=name, step=i, predicted=sorted(predicted), incoming=sorted(incoming),
                                 crossed=sorted(crossed), effective=w["effective"]))
        print(key, dict(counts))
        results[key] = dict(rows=rows, counts=dict(counts))
    return dict(results=results, sources=sources, script=rp.sha256(Path(__file__)))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    target = args.folder/"probe.json"
    if target.exists() or any(target.resolve().is_relative_to(p.resolve()) for p in [PROBE, *ROOTS.values()]):
        parser.error("Choose a fresh replay output folder")
    rp.save_new_json(target, run(args.folder))
