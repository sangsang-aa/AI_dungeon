"""Conditional probability of moving after k consecutive stop commands."""
from collections import Counter
import json
import math
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from etg_gym.bc_data import reconstruct_raw
from etg_gym.mpc import paths, clearance

DATA = ROOT / "artifacts"
BANDS = ("far", "near", "contact")


def band(row):
    raw = reconstruct_raw(row)
    room = raw["room"]
    _, curves = paths(raw)
    gap = clearance(curves[:1, :1], raw["projectiles"]["items"],
                    (room["base_x"], room["base_y"]), .15).min()
    if not math.isfinite(gap):
        raise ValueError("Nonfinite projectile distance")
    return "contact" if gap <= 0 else "near" if gap < .75 else "far"


def decisions(rows):
    streak = 0
    for i, (row, nxt) in enumerate(zip(rows, rows[1:])):
        assert row["episode"] == nxt["episode"] and row["seq"] < nxt["seq"]
        streak = streak + 1 if row["action"][0] == 0 else 0
        if 1 <= streak <= 10:
            clean = streak <= i and not row["player"]["invuln"]
            yield streak, band(row), int(nxt["action"][0] != 0), clean


def count(files, expected, human):
    totals = Counter()
    events = Counter()
    for path in files:
        with path.open(encoding="utf8") as stream:
            rows = [json.loads(line) for line in stream]
        totals["steps"] += len(rows)
        streak = 0
        for row in rows:
            move, roll = row["action"]
            assert move in range(9) and roll == 0 and not row["player"]["rolling"]
            if human:
                assert move == row["info"]["human_move"]
            streak = streak + 1 if move == 0 else 0
            totals["runs"] += streak == 1
            totals["long"] += streak >= 7
        totals["end_stop"] += streak > 0
        events.update(decisions(rows))
    assert (totals["steps"], totals["runs"], totals["long"]) == expected, totals
    print(totals)
    return events


def cells(events, lo, hi, clean=False):
    def pair(risk):
        selected = Counter()
        for (k, b, moved, eligible), n in events.items():
            if lo <= k <= hi and risk in ("all", b) and (not clean or eligible):
                selected[moved] += n
        return selected[1], selected.total()
    result = [pair(b) for b in ("all", *BANDS)]
    assert result[0] == tuple(map(sum, zip(*result[1:])))
    return result


def show(pair):
    yes, n = pair
    return f"{yes}/{n} ({yes/n:.1%})" if n else "— (0)"


def main():
    human = sorted((DATA / "adr065_human_teleop/sessions").glob("*/episode_*.jsonl"))
    folder = DATA / "adr088_temperature"
    report = json.loads((folder / "eval.json").read_text(encoding="utf8"))
    model = sorted((folder / report["session"]).glob("episode_*.jsonl"))
    assert report["temperature"] == .55 and len(human) == 15 and len(model) == 20
    groups = (count(human, (12976, 921, 898), True),
              count(model, (17738, 1323, 2404), False))
    windows = [(1, 3), (4, 6), (7, 10)]
    for clean in (False, True):
        print("排除开局停步和无敌帧" if clean else "全部")
        print("| 已停步数 | 来源 | 总计 | 较远 | 靠近 | 接触 |")
        print("|---|---|---|---|---|---|")
        for lo, hi in ([] if clean else [(i, i) for i in range(1, 11)]) + windows:
            for name, events in zip(("真人", "AI"), groups):
                label = str(lo) if lo == hi else f"{lo}–{hi}"
                print(f"| {label} | {name} | " + " | ".join(map(show, cells(events, lo, hi, clean))) + " |")


if __name__ == "__main__":
    main()
