"""Scripted fixed-room roll audit. No model, optimizer or training reward changes."""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path

from adr135_live import ROOT, dir8, DemoAActionWrapper, EtgGymEnv
from etg_gym.dodge import DodgeTracker
from etg_gym.outcome import outcome_step


def action(tag, raw, lead, offset, step):
    """Test stimulus only. Stand still until the first approaching shot."""
    p = raw["player"]
    if tag == "empty":
        return [3, 1]
    # The original spawn is less than a roll away from the shooters.
    # Leave room to land before they fire, without changing the arena.
    if tag.startswith("distance") and step < 9:
        return [5, 0]
    if tag == "contact":
        dx, dy = min(((e["x"] - p["x"], e["y"] - p["y"]) for e in raw["room"]["enemies"]),
                     key=lambda xy: math.hypot(*xy))
        return [dir8(dx, dy), int(math.hypot(dx, dy) <= 2.2)]
    if tag != "stand":
        for b in raw["projectiles"]["items"]:
            x, y = b["x"] - p["x"], b["y"] - p["y"]
            vx, vy = b["vx"], b["vy"]
            t = -(x * vx + y * vy) / max(.0001, vx * vx + vy * vy)
            if 0 < t <= lead and math.hypot(x + vx*t, y + vy*t) <= .6:
                return [1 + (dir8(x, y) - 1 + offset) % 8, 1]
    return [0, 0]


def audit(rows):
    start = prev = rows[0]["raw"]
    tracker = DodgeTracker(start)
    if (not start["reset_ok"] or start["reset_ack_seq"] != start["last_action_seq"]
            or start["player"]["hp"] != 3 or start["projectiles"]["count"]):
        raise ValueError("Dirty reset")
    summary = dict(tag=rows[0]["tag"], steps=len(rows)-1, loss=0., bonus=0., max_dt=0.)
    landing = None
    for index, row in enumerate(rows):
        raw = row["raw"]
        if (not raw["room"]["fixed"] or raw["room"]["escape_count"]
                or len(raw["room"]["enemies"]) != 3 or row["seq"] != raw["last_action_seq"]):
            raise ValueError("Bad arena or action receipt")
        if not index:
            continue
        if (row["tag"] != summary["tag"] or raw["seq"] != prev["seq"] + 1
                or row["seq"] != prev["last_action_seq"] + 1
                or raw["events"]["death_count"] != start["events"]["death_count"]
                or row["sent"] != [rows[index-1]["sent"][0] if prev["player"]["rolling"]
                                   else row["action"][0], row["action"][1]]
                or raw["events"]["roll"]["id"] - prev["events"]["roll"]["id"] != row["action"][1]):
            raise ValueError(f"Unexpected action, death or skipped frame {index}")
        dt = raw["time"] - prev["time"]
        result = outcome_step(prev["time"] - start["time"], dt, prev["player"]["hp"],
                              raw["player"]["hp"], False)
        dodge = tracker.step(raw, result)
        if prev["player"]["rolling"] and not raw["player"]["rolling"]:
            landing = raw["time"]
        if dodge.effective and (landing is None or raw["time"] - landing < .2 - 1e-9
                                or summary["loss"] or result.loss or summary["bonus"]):
            raise ValueError("Invalid or duplicate dodge credit")
        if result.loss and summary["bonus"]:
            print(f"{row['tag']} damage after credit, {raw['time'] - landing:.3f}s after landing")
        summary["loss"] += result.loss
        summary["max_dt"] = max(summary["max_dt"], round(dt, 4))
        summary["bonus"] += dodge.candidate_bonus
        if dodge.effective:
            summary["paid_at_step"] = index
        prev = raw
    summary.update(prev["events"]["roll"])
    summary["effective"] = tracker.effective
    return summary


def collect(path):
    base = EtgGymEnv(strict_arena_reset=True)
    env = DemoAActionWrapper(base, move_only=False, roll_enabled=True)
    cases = [("empty", 0, 0), ("contact", 0, 0), ("stand", 0, 0), ("early", .60, 0)]
    cases += [(f"aim{n}", lead, offset) for n, (lead, offset) in enumerate(
        [(.29, 0), (.20, 0), (.16, 1), (.16, -1), (.12, 2), (.12, -2)])]
    cases += [(f"distance{n}", lead, 0) for n, lead in enumerate((.32, .25, .19, .15))]
    try:
        with (path / "session.jsonl").open("x", encoding="utf8") as out:
            for tag, lead, offset in cases:
                env.reset()
                raw = base.last_raw_obs
                DodgeTracker(raw)
                rows = [dict(tag=tag, raw=raw, seq=base.client.seq)]
                follow = None
                for step in range(100):
                    a = action(tag, raw, lead, offset, step) if follow is None else [0, 0]
                    _, _, dead, truncated, info = env.step(a)
                    raw = base.last_raw_obs
                    rows.append(dict(tag=tag, raw=raw, seq=base.client.seq, action=a,
                                     sent=[info["effective_move"], info["effective_roll"]]))
                    if dead or truncated or info["dt_clipped"] or info["nonfinite_obs_fields"]:
                        out.write(json.dumps(rows, separators=(",", ":")) + "\n")
                        raise ValueError(f"Invalid step {info}")
                    if a[1]:
                        follow = 0
                    if follow is not None:
                        follow += 1
                        if follow >= 16:
                            break
                    elif raw["player"]["hp"] < 3:
                        break
                out.write(json.dumps(rows, separators=(",", ":"), allow_nan=False) + "\n")
                out.flush()
                print(audit(rows), flush=True)
            env.reset()
            DodgeTracker(base.last_raw_obs)
    finally:
        env.close()


def verify(path):
    with (path / "session.jsonl").open(encoding="utf8") as f:
        results = [audit(json.loads(line)) for line in f]
    by_tag = {r["tag"]: r for r in results}
    empty, contact, stand = (by_tag[k] for k in ("empty", "contact", "stand"))
    passed = (len(by_tag) == len(results)
              and empty["id"] == 1 and not empty["crossed"] and not empty["bonus"]
              and contact["contact"] and contact["loss"] >= .5 and not contact["bonus"]
              and not stand["id"] and stand["loss"] >= .5 and not stand["bonus"]
              and any(r["tag"].startswith(("aim", "distance")) and r["matched"] and r["bonus"] == .02
                      and not r["loss"] and not r["contact"] for r in results)
              and all(not r["bonus"] for r in results
                      if not r["matched"] or r["contact"] or not r["vulnerable"]))
    return dict(passed=passed, results=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", type=Path)
    args = parser.parse_args()
    folder = args.verify or ROOT / "artifacts/adr135_dodge" / datetime.now().strftime("%Y%m%d_%H%M%S")
    print(folder, flush=True)
    if not args.verify:
        folder.mkdir(parents=True)
        collect(folder)
    summary = verify(folder)
    evidence = folder / "summary.json"
    if args.verify:
        if summary != json.loads(evidence.read_text(encoding="utf8")):
            raise ValueError("Summary mismatch")
    else:
        evidence.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf8")
    print("passed", summary["passed"])
    raise SystemExit(0 if summary["passed"] else 1)
