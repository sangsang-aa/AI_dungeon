r"""ADR-071 stage 0 offline smoke: RuleBot contract (no TCP/game).

Verifies the deterministic heuristic bot on synthetic raw-obs states:
bullet avoidance, wall avoidance, determinism, move-only range, and that old
evidence hashes are unchanged. No TCP, no training, no game control.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.rule_bot import RuleBot, select_move  # noqa: E402
from etg_gym.wrappers import DIR8_VECTORS  # noqa: E402

OUT = ROOT / "artifacts" / "adr071_rule_bot" / "stage0_smoke.json"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr067_bc" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr068_bc_relabel" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr069_bc_improved" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr070_dagger" / "summary_round1.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_raw(px: float, py: float, bullets: list[dict[str, Any]] | None = None,
             enemies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    # Canonical fixed arena: base=(263,6), dims 20x20, ring walls at local 0/19.
    walls = []
    for ix in range(20):
        walls.append([ix, 0])
        walls.append([ix, 19])
    for iy in range(1, 19):
        walls.append([0, iy])
        walls.append([19, iy])
    return {
        "seq": 1,
        "time": 1.0,
        "player": {"x": px, "y": py, "vx": 0.0, "vy": 0.0, "hp": 3.0, "max_hp": 3.0},
        "room": {
            "base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
            "fixed": True, "escape_count": 0,
            "walls": walls,
            "enemies": enemies or [],
        },
        "projectiles": {"items": bullets or []},
        "events": {"death_count": 0},
    }


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    # 1) range + determinism on empty centre state
    raw0 = make_raw(273.0, 16.0)
    bot = RuleBot()
    m1 = bot.select(raw0)
    m2 = RuleBot().select(raw0)
    check("move_in_range_and_deterministic",
          isinstance(m1, int) and 0 <= m1 <= 8 and m1 == m2,
          {"m1": m1, "m2": m2})

    # 2) incoming bullet from the right: selected move must beat idle on risk
    raw_b = make_raw(273.0, 16.0, bullets=[
        {"x": 275.0, "y": 16.0, "vx": -8.0, "vy": 0.0, "radius": 0.188}
    ])
    bot_b = RuleBot()
    cands = {c["move"]: c for c in bot_b.score_moves(raw_b)}
    chosen = bot_b.select(raw_b)
    idle = cands[0]
    sel = cands[chosen]
    check("bullet_avoidance_beats_idle",
          chosen != 0 and sel["score"] > idle["score"]
          and sel["bullet_risk"] <= idle["bullet_risk"],
          {"chosen": chosen, "sel": sel, "idle": idle})

    # 3) incoming bullets from 8 directions: chosen risk <= idle risk each time
    dir_ok = True
    dir_details = []
    for d, (vx, vy) in DIR8_VECTORS.items():
        bx, by = 273.0 + vx * 2.5, 16.0 + vy * 2.5
        raw_d = make_raw(273.0, 16.0, bullets=[
            {"x": bx, "y": by, "vx": -vx * 8.0, "vy": -vy * 8.0, "radius": 0.188}
        ])
        b = RuleBot()
        cs = {c["move"]: c for c in b.score_moves(raw_d)}
        pick = b.select(raw_d)
        if not (cs[pick]["bullet_risk"] <= cs[0]["bullet_risk"] + 1e-9):
            dir_ok = False
        dir_details.append({"dir": d, "pick": pick,
                            "risk": cs[pick]["bullet_risk"],
                            "idle_risk": cs[0]["bullet_risk"]})
    check("bullet_8_directions_risk_le_idle", dir_ok, dir_details)

    # 4) wall: near right wall with no bullets, must not choose a wall-hitting move
    raw_w = make_raw(281.2, 16.0)
    bot_w = RuleBot()
    cs = {c["move"]: c for c in bot_w.score_moves(raw_w)}
    pick_w = bot_w.select(raw_w)
    picks = [c["move"] for c in bot_w.score_moves(raw_w)]
    ok_wall = (3 not in picks and pick_w != 3
               and DIR8_VECTORS[pick_w][0] <= 0.0
               and cs[pick_w]["wall_clearance"] is not None
               and cs[pick_w]["wall_clearance"] >= cs[0]["wall_clearance"])
    check("wall_avoidance_near_right_wall", ok_wall,
          {"pick": pick_w, "dir": DIR8_VECTORS[pick_w],
           "clearance": cs[pick_w]["wall_clearance"],
           "idle_clearance": cs[0]["wall_clearance"]})

    # 5) corner state: must pick a non-wall direction with positive clearance
    raw_c = make_raw(264.6, 7.6)
    bot_c = RuleBot()
    pick_c = bot_c.select(raw_c)
    cs_c = {c["move"]: c for c in bot_c.score_moves(raw_c)}
    check("corner_moves_inward",
          pick_c != 0 and cs_c[pick_c]["wall_clearance"] > cs_c[0]["wall_clearance"],
          {"pick": pick_c, "clearance": cs_c[pick_c]["wall_clearance"],
           "idle_clearance": cs_c[0]["wall_clearance"]})

    # 6) enemy contact avoidance: enemy right next to player on the right
    raw_e = make_raw(273.0, 16.0, enemies=[
        {"x": 273.9, "y": 16.0, "vx": 0.0, "vy": 0.0, "radius": 0.375, "hp": 15.0}
    ])
    bot_e = RuleBot()
    cs_e = {c["move"]: c for c in bot_e.score_moves(raw_e)}
    pick_e = bot_e.select(raw_e)
    check("enemy_avoidance_beats_idle",
          pick_e != 0 and cs_e[pick_e]["enemy_risk"] <= cs_e[0]["enemy_risk"],
          {"pick": pick_e, "enemy_risk": cs_e[pick_e]["enemy_risk"],
           "idle_enemy_risk": cs_e[0]["enemy_risk"]})

    # 7) select_move wrapper equals RuleBot
    check("select_move_wrapper", select_move(raw_b, 0) == RuleBot().select(raw_b),
          {"wrapped": select_move(raw_b, 0)})

    # 8) move-only: decision code never touches roll
    src = (ROOT / "python" / "etg_gym" / "rule_bot.py").read_text(encoding="utf-8")
    code_tail = src[src.index("def score_moves"):].lower()
    check("no_roll_in_bot", "roll" not in code_tail and "dodgeroll" not in src.lower(),
          "no 'roll' token in score_moves/select")

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-071 stage 0 offline smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[rule_bot_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
