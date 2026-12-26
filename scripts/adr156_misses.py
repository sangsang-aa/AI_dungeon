"""Check which filter removed a historical column-68 prediction; no relabeling."""
import argparse
import json
from pathlib import Path

from etg_gym.roll_guide import full_roll_features, threat_bullets
from scripts.adr155_tail import ART, ROOTS, inputs, rp, scale_raw
from scripts.adr156_window import REFERENCE


def inspect(raw, direction):
    # A frame-local index identifies the same input bullet before and after scaling.
    bullets = []
    ids = threat_bullets(raw)
    for idx, shot in enumerate(raw["projectiles"]["items"]):
        single = dict(raw, projectiles=dict(raw["projectiles"], items=[shot]))
        x, early = full_roll_features(single)
        values = [float(x[direction, 0]), float(early[direction-1]), float(x[direction, 1])]
        if idx in ids or any(values):
            bullets.append(dict(index=idx, threat=idx in ids, col68=values[0],
                                transition=values[1], col69=values[2]))
    return dict(threats=ids, bullets=bullets)


def run(folder):
    scale = rp.load_json(REFERENCE)["scale"]
    sources = {str(REFERENCE.relative_to(ART)): rp.sha256(REFERENCE)}
    records = []
    for group in ("147", "149"):
        path = folder/(group+".json")
        report = rp.load_json(path)
        sources[path.name] = rp.sha256(path)
        missed = [w for batch in report["rolls"].values() for w in batch
                  if w["effective"] and w["raw68"] and not w["check68"]]
        checked = 0
        for name, _, src, _, _ in inputs(group):
            cases = {r["step"]-1: r for r in missed if r["name"] == name}
            if not cases:
                continue
            key = str(src.relative_to(ART))
            sources[key] = rp.sha256(src)
            assert sources[key] == report["sources"][key]
            with src.open(encoding="utf8") as stream:
                for i, line in enumerate(stream):
                    if i not in cases:
                        continue
                    w = cases[i]
                    raw = json.loads(line)["raw"]
                    orig = inspect(raw, w["direction"])
                    alt = inspect(scale_raw(raw, scale), w["direction"])
                    assert any(b["col68"] for b in orig["bullets"])
                    assert not any(b["col68"] for b in alt["bullets"])
                    assert bool(w["check_transition"]) == any(b["transition"] for b in alt["bullets"])
                    records.append(dict(group=group, name=name, step=i+1, original=orig, scaled=alt))
                    checked += 1
        assert checked == len(missed)
    return dict(scale=scale, sources=sources, records=records, script=rp.sha256(Path(__file__)))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    target = args.folder/"misses.json"
    if target.exists() or any(target.resolve().is_relative_to(p.resolve()) for p in ROOTS.values()):
        parser.error("Use a new replay folder")
    result = run(args.folder)
    rp.save_new_json(target, result)
    print(len(result["records"]), "historical effective rolls lost their column-68 signal")
