"""ADR-135 live short test: roll inputs, direction lock, enemy contact, reset residue.

No training / model loads. Uses the unchanged fixed-room env
(EtgGymEnv strict reset + DemoAActionWrapper move_only=False, roll_enabled=True) and
writes per-step evidence to artifacts/adr135_live/<session>/.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper  # noqa: E402

OUT_ROOT = ROOT / "artifacts" / "adr135_live"
DT_CAP = 0.2 + 1e-9


def dir8(dx: float, dy: float) -> int:
    """Same mapping as Plugin.QuantizeDir8: 1=up, 2=up-right, 3=right, ... 8=up-left."""
    if dx * dx + dy * dy < 1e-12:
        return 0
    angle = math.degrees(math.atan2(dy, dx))
    sector = int(round(angle / 45.0)) % 8
    return {0: 3, 1: 2, 2: 1, 3: 8, 4: 7, 5: 6, 6: 5, 7: 4}[sector]


def snapshot(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not raw:
        return {}
    p = raw.get("player") or {}
    room = raw.get("room") or {}
    shots = raw.get("projectiles") or {}
    bx = float(room.get("base_x", 0.0))
    by = float(room.get("base_y", 0.0))
    x = float(p.get("x", 0.0)) - bx
    y = float(p.get("y", 0.0)) - by
    enemies = room.get("enemies") or []
    nearest = None
    if enemies:
        nearest = min(
            math.hypot(float(e.get("x", 0.0)) - float(p.get("x", 0.0)),
                       float(e.get("y", 0.0)) - float(p.get("y", 0.0)))
            for e in enemies
        )
    clearance = min(x - 1.0, 19.0 - x, y - 1.0, 19.0 - y)
    return {
        "x": round(x, 4), "y": round(y, 4),
        "px": round(float(p.get("x", 0.0)), 4), "py": round(float(p.get("y", 0.0)), 4),
        "vx": p.get("vx"), "vy": p.get("vy"), "speed": p.get("speed"),
        "hp": p.get("hp"), "rolling": bool(p.get("rolling", False)),
        "invuln": bool(p.get("invuln", False)), "dodge_cd": p.get("dodge_cd"),
        "enemy_count": len(enemies),
        "enemies": [
            {"guid": e.get("guid"), "x": e.get("x"), "y": e.get("y"),
             "hp": e.get("hp"), "max_hp": e.get("max_hp")}
            for e in enemies
        ],
        "nearest_enemy": None if nearest is None else round(nearest, 4),
        "wall_clearance": round(clearance, 4),
        "projectiles": shots.get("count"),
        "seq": raw.get("seq"), "reset_ok": bool(raw.get("reset_ok", False)),
        "reset_ack_seq": raw.get("reset_ack_seq"),
        "last_action_seq": raw.get("last_action_seq"),
    }


class Runner:
    def __init__(self, out_dir: Path):
        self.out_dir = out_dir
        self.env = EtgGymEnv(strict_arena_reset=True)
        self.wrap = DemoAActionWrapper(self.env, move_only=False, roll_enabled=True)
        self.rows: list[dict[str, Any]] = []
        self._f = (out_dir / "session.jsonl").open("x", encoding="utf-8")
        self.last: dict[str, Any] = {}
        self.counter = 0

    def close(self) -> None:
        self._f.close()
        try:
            self.wrap.close()
        except Exception:
            pass

    def _emit(self, row: dict[str, Any]) -> None:
        self.rows.append(row)
        self._f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        self._f.flush()

    def reset(self, tag: str) -> dict[str, Any]:
        entry: dict[str, Any] = {"type": "reset", "tag": tag, "t": round(time.time(), 3)}
        try:
            obs, info = self.wrap.reset()
            state = snapshot(self.wrap.last_raw_obs)
            entry.update(ok=True, error=None, info={
                k: info.get(k) for k in (
                    "reset_ok", "reset_ack_seq", "last_action_seq", "seq", "fixed",
                    "escape_count", "dt", "episode_reason", "reset_wait_s")
            })
            entry.update(state)
            entry["state"] = state
        except Exception as exc:  # live record, do not mask
            raw = None
            try:
                raw = self.env._recv_obs()  # latest frame after the failed validation
            except Exception:
                raw = self.wrap.last_raw_obs
            st = snapshot(raw)
            entry.update(ok=False, error=repr(exc), state=st)
            entry.update(st)
        self._emit(entry)
        self.last = entry
        return entry

    def step(self, tag: str, move: int, roll: int) -> dict[str, Any]:
        self.counter += 1
        action = np.array([int(move), int(roll)], dtype=np.int64)
        obs, reward, terminated, truncated, info = self.wrap.step(action)
        raw = self.wrap.last_raw_obs
        state = snapshot(raw)
        entry: dict[str, Any] = {
            "type": "step", "tag": tag, "n": self.counter, "t": round(time.time(), 3),
            "action": [int(move), int(roll)],
            "requested_roll": info.get("requested_roll"),
            "effective_roll": info.get("effective_roll"),
            "roll_disabled": info.get("roll_disabled"), "move_only": info.get("move_only"),
            "reward": float(reward), "terminated": bool(terminated), "truncated": bool(truncated),
            "dt": info.get("dt"), "dt_clipped": bool(info.get("dt_clipped", False)),
            "damage_taken": float(info.get("damage_taken", 0.0)),
            "game_time": info.get("game_time"), "episode_reason": info.get("episode_reason"),
            "fixed": info.get("fixed"), "escape_count": info.get("escape_count"),
        }
        entry.update(state)
        entry["dt_le_0.2"] = bool(float(info.get("dt", 0.0)) <= DT_CAP)
        self._emit(entry)
        self.last = entry
        return entry

    def recover(self, tag: str, tries: int = 3) -> dict[str, Any]:
        last: dict[str, Any] = {}
        for i in range(tries):
            time.sleep(0.4)
            last = self.reset(f"{tag}:recover{i}")
            if last.get("ok"):
                return last
        return last


def rolling_started(rows: list[dict[str, Any]]) -> bool:
    return any(r.get("rolling") for r in rows if r.get("type") == "step")


def wait_landed(R: Runner, tag: str, move: int, roll: int = 0, limit: int = 20) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for _ in range(limit):
        r = R.step(tag, move, roll)
        rows.append(r)
        if not r.get("rolling") and (rolling_started(rows) or len(rows) >= 4):
            # landed at least once or never started (bounded by limit)
            if rolling_started(rows):
                break
        if r.get("terminated") or r.get("truncated"):
            break
    return rows


def scenario_basic(R: Runner) -> dict[str, Any]:
    """move, press roll, hold, release, press again, then soft reset after landing."""
    r0 = R.reset("basic:reset")
    rows: list[dict[str, Any]] = []
    for _ in range(5):
        rows.append(R.step("basic:move_right", 3, 0))
    for _ in range(2):
        rows.append(R.step("basic:stop", 0, 0))
    rows.append(R.step("basic:press", 3, 1))
    for _ in range(4):
        rows.append(R.step("basic:hold", 3, 1))
    # release and wait until landed
    for _ in range(20):
        r = R.step("basic:release", 3, 0)
        rows.append(r)
        if not r.get("rolling") and rolling_started(rows):
            break
        if r.get("terminated") or r.get("truncated"):
            break
    # a short settle, then press again with roll=1
    rows.append(R.step("basic:settle", 3, 0))
    rows.append(R.step("basic:press2", 3, 1))
    for _ in range(8):
        rows.append(R.step("basic:hold2_release", 3, 0))
    landed_reset = R.reset("basic:reset_after_roll")
    return {"reset": r0, "steps": rows, "reset_after_roll": landed_reset}


def scenario_direction(R: Runner) -> dict[str, Any]:
    """Roll right [3,1], then feed [3,0] / [0,0] / [7,0]; record trajectory until landing."""
    results: dict[str, Any] = {}
    for name, follow in (("follow_right", (3, 0)), ("follow_stop", (0, 0)), ("follow_left", (7, 0))):
        r0 = R.reset(f"dir:{name}:reset")
        rows: list[dict[str, Any]] = []
        rows.append(R.step(f"dir:{name}:roll", 3, 1))
        for _ in range(20):
            r = R.step(f"dir:{name}:{follow[0]}_{follow[1]}", follow[0], follow[1])
            rows.append(r)
            if r.get("terminated") or r.get("truncated"):
                break
            if rolling_started(rows) and not r.get("rolling"):
                break
        results[name] = {"reset": r0, "steps": rows}
    return results


def scenario_enemy(R: Runner) -> dict[str, Any]:
    """Approach the nearest enemy and roll into it; track enemy hp/count/guid."""
    reset = R.reset("enemy:reset")
    if not reset.get("ok"):
        return {"reset": reset, "steps": [], "error": "reset failed"}
    rows: list[dict[str, Any]] = []
    hit_events: list[dict[str, Any]] = []

    def hps(entry: dict[str, Any]) -> list[float]:
        # All three Bullet Kin share one EnemyGuid; compare the hp multiset.
        return sorted(float(e.get("hp") or 0.0) for e in (entry.get("enemies") or []))

    prev = hps(reset)

    def note(row: dict[str, Any]) -> None:
        nonlocal prev
        cur = hps(row)
        if sum(cur) < sum(prev) - 1e-9:
            hit_events.append({
                "step": row.get("n"), "tag": row.get("tag"),
                "before": prev, "after": cur,
                "drop": round(sum(prev) - sum(cur), 3),
                "count": len(row.get("enemies") or []),
                "rolling": row.get("rolling"),
            })
        prev = cur

    rolls = 0
    for step in range(90):
        if step and rows and (rows[-1].get("terminated") or rows[-1].get("truncated")):
            break
        cur = rows[-1] if rows else reset
        px, py = float(cur.get("px", 0.0)), float(cur.get("py", 0.0))
        enemies = [e for e in (cur.get("enemies") or []) if e.get("hp", 0) > 0]
        if not enemies:
            break
        nearest = min(enemies, key=lambda e: math.hypot(float(e["x"]) - px,
                                                         float(e["y"]) - py))
        # enemy x/y and player px/py are both world coordinates
        ex, ey = float(nearest["x"]), float(nearest["y"])
        dx, dy = ex - px, ey - py
        dist = math.hypot(dx, dy)
        direction = dir8(dx, dy) or 3
        rolling = bool(cur.get("rolling", False))
        if not rolling and dist <= 2.2 and rolls < 3:
            rolls += 1
            r = R.step("enemy:roll", direction, 1)
            rows.append(r); note(r)
            for _ in range(12):
                r = R.step("enemy:roll_follow", direction, 0)
                rows.append(r); note(r)
                if not r.get("rolling") and any(x.get("rolling") for x in rows[-8:]):
                    break
                if r.get("terminated") or r.get("truncated"):
                    break
        else:
            r = R.step("enemy:approach", direction, 0)
            rows.append(r); note(r)
        if hit_events:
            break
    return {"reset": reset, "steps": rows, "hit_events": hit_events}


def scenario_residue(R: Runner) -> dict[str, Any]:
    """Reset while rolling (immediately) and after landing."""
    out: dict[str, Any] = {}
    # mid-roll reset
    r0 = R.reset("residue:reset")
    rows1 = [R.step("residue:roll", 3, 1)]
    # one more step to make sure the roll is observed as active, unless it ended
    if not rows1[-1].get("rolling"):
        for _ in range(3):
            rows1.append(R.step("residue:roll2", 3, 0))
            if rows1[-1].get("rolling"):
                break
    mid = R.reset("residue:mid_roll_reset")
    if not mid.get("ok"):
        mid_recover = R.recover("residue:mid")
    else:
        mid_recover = None
    out["mid_roll"] = {"reset_before": r0, "roll_steps": rows1,
                       "reset_while_rolling": mid, "recovery": mid_recover}
    # landed reset
    r1 = R.reset("residue2:reset")
    rows2 = [R.step("residue2:roll", 3, 1)]
    for _ in range(20):
        r = R.step("residue2:release", 3, 0)
        rows2.append(r)
        if rolling_started(rows2) and not r.get("rolling"):
            break
        if r.get("terminated") or r.get("truncated"):
            break
    landed = R.reset("residue2:landed_reset")
    out["landed"] = {"reset_before": r1, "roll_steps": rows2, "reset_after_land": landed}
    return out


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    steps = [r for r in rows if r.get("type") == "step"]
    resets = [r for r in rows if r.get("type") == "reset"]

    def count_edges(seq):
        edges = 0
        prev = 0
        for v in seq:
            v = int(v or 0)
            if v == 1 and prev == 0:
                edges += 1
            prev = v
        return edges

    roll = [int(r.get("action", [0, 0])[1]) for r in steps]
    rolling = [bool(r.get("rolling")) for r in steps]
    starts = sum(1 for a, b in zip([False] + rolling[:-1], rolling) if b and not a)
    # per-step rising roll requests vs observed rises
    untriggered = 0
    for i, r in enumerate(steps):
        prev_roll = steps[i - 1].get("action", [0, 0])[1] if i > 0 else 0
        if r.get("action", [0, 0])[1] == 1 and int(prev_roll) == 0:
            window = rolling[i:i + 3]
            if not any(window):
                untriggered += 1
    dmg = [{"n": r.get("n"), "tag": r.get("tag"), "damage": r.get("damage_taken"),
            "hp": r.get("hp"), "game_time": r.get("game_time")}
           for r in steps if float(r.get("damage_taken", 0) or 0) > 0]
    max_dt = max((float(r.get("dt", 0) or 0) for r in steps), default=0.0)
    return {
        "steps": len(steps), "resets": len(resets), "reset_failures": sum(1 for r in resets if not r.get("ok")),
        "requested_roll_sum": sum(int(r.get("requested_roll") or 0) for r in steps),
        "effective_roll_sum": sum(int(r.get("effective_roll") or 0) for r in steps),
        "roll_rising_edges": count_edges(roll),
        "observed_roll_starts": starts,
        "untriggered_requests": untriggered,
        "damage_events": dmg,
        "dt_clipped_steps": sum(1 for r in steps if r.get("dt_clipped")),
        "max_dt": round(max_dt, 4), "dt_le_0.2": bool(max_dt <= DT_CAP),
        "fixed_all": all(bool(r.get("fixed")) for r in steps),
        "escape_all_zero": all(r.get("escape_count") == 0 for r in steps),
        "roll_disabled_all_false": all(not r.get("roll_disabled") for r in steps),
        "move_only_all_false": all(not r.get("move_only") for r in steps),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.out or (OUT_ROOT / ts)
    out_dir.mkdir(parents=True, exist_ok=False)
    R = Runner(out_dir)
    summary: dict[str, Any] = {"session": out_dir.name, "started": datetime.now().isoformat(timespec="seconds")}
    try:
        basic = scenario_basic(R)
        summary["basic"] = summarize(R.rows)
        summary["basic"].update({
            "reset_state": {k: basic["reset"].get(k) for k in
                            ("x", "y", "hp", "rolling", "invuln", "enemy_count", "projectiles", "reset_ok")},
            "reset_after_roll_state": {k: basic["reset_after_roll"].get(k) for k in
                                       ("x", "y", "hp", "rolling", "invuln", "enemy_count", "projectiles", "reset_ok")},
            "roll_steps_observed": sum(1 for r in basic["steps"] if r.get("rolling")),
        })

        dir_start = len(R.rows)
        direction = scenario_direction(R)
        summary["direction"] = {}
        for name, block in direction.items():
            s = summarize([block["reset"]] + block["steps"])
            s["reset_ok"] = bool(block["reset"].get("ok"))
            s["roll_steps_observed"] = sum(1 for r in block["steps"] if r.get("rolling"))
            rows = block["steps"]
            # displacement from reset point to the last step
            if rows:
                x0, y0 = float(block["reset"].get("x", 0)), float(block["reset"].get("y", 0))
                last = rows[-1]
                s["delta_x"] = round(float(last.get("x", 0)) - x0, 4)
                s["delta_y"] = round(float(last.get("y", 0)) - y0, 4)
                roll_rows = [r for r in rows if r.get("rolling")]
                if roll_rows:
                    s["roll_first"] = {"x": roll_rows[0].get("x"), "y": roll_rows[0].get("y"),
                                       "vx": roll_rows[0].get("vx"), "vy": roll_rows[0].get("vy")}
                    s["roll_last"] = {"x": roll_rows[-1].get("x"), "y": roll_rows[-1].get("y"),
                                      "vx": roll_rows[-1].get("vx"), "vy": roll_rows[-1].get("vy")}
                    vx_values = [float(r.get("vx") or 0) for r in roll_rows]
                    vy_values = [float(r.get("vy") or 0) for r in roll_rows]
                    s["roll_vx_minmax"] = [round(min(vx_values), 3), round(max(vx_values), 3)]
                    s["roll_vy_minmax"] = [round(min(vy_values), 3), round(max(vy_values), 3)]
                    s["roll_x_minmax"] = [min(float(r.get("x", 0)) for r in roll_rows),
                                          max(float(r.get("x", 0)) for r in roll_rows)]
                    s["min_wall_clearance"] = round(min(float(r.get("wall_clearance", 99)) for r in rows), 3)
                    s["min_nearest_enemy"] = round(min(float(r.get("nearest_enemy", 99)) for r in rows), 3)
            summary["direction"][name] = s

        enemy = scenario_enemy(R)
        summary["enemy"] = {
            "reset_ok": bool(enemy["reset"].get("ok")),
            "hit_events": enemy.get("hit_events", []),
            "steps": len(enemy.get("steps", [])),
            "rolls_attempted": sum(1 for r in enemy.get("steps", []) if r.get("action", [0, 0])[1] == 1),
            "observed_roll_starts": sum(1 for a, b in zip([False] + [bool(r.get("rolling")) for r in enemy.get("steps", [])[:-1]],
                                                          [bool(r.get("rolling")) for r in enemy.get("steps", [])]) if b and not a),
            "damage_events": [r.get("n") for r in enemy.get("steps", []) if float(r.get("damage_taken", 0) or 0) > 0],
            "enemy_count_changes": [
                {"n": r.get("n"), "count": r.get("enemy_count")}
                for r in enemy.get("steps", [])
                if r.get("enemy_count") not in (3,)
            ],
            "max_dt": max((float(r.get("dt", 0) or 0) for r in enemy.get("steps", [])), default=0.0),
            "dt_clipped": sum(1 for r in enemy.get("steps", []) if r.get("dt_clipped")),
        }

        residue = scenario_residue(R)
        summary["residue"] = {}
        for key in ("mid_roll", "landed"):
            block = residue[key]
            state = block["reset_while_rolling"] if key == "mid_roll" else block["reset_after_land"]
            summary["residue"][key] = {
                "reset_ok": bool(state.get("ok")), "error": state.get("error"),
                "post_reset": {k: state.get(k) for k in
                               ("x", "y", "hp", "rolling", "invuln", "enemy_count", "projectiles",
                                "reset_ack_seq", "last_action_seq", "reset_ok")},
                "reset_after_failure": (block.get("recovery") or {}).get("ok") if key == "mid_roll" else None,
            }
        summary["all"] = summarize(R.rows)
        summary["finished"] = datetime.now().isoformat(timespec="seconds")
    except Exception as exc:
        summary["fatal"] = repr(exc)
        summary["all"] = summarize(R.rows)
        raise
    finally:
        (out_dir / "summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        R.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
