r"""ADR-064 stage 0 offline smoke: human demo helpers + recorder (no TCP/game).

Writes a new evidence file under artifacts/adr064_human_demo/ and never touches
ADR-059~063 artifacts. No pygame display and no game TCP connection.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import gymnasium as gym
from gymnasium import spaces

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.human_demo import (  # noqa: E402
    MIN_EPISODES,
    build_demo_info,
    classify_episode,
    compute_gate,
    keys_to_move,
)
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper  # noqa: E402

OUT = ROOT / "artifacts" / "adr064_human_demo" / "stage0_smoke.json"
SMOKE_ROOT = ROOT / "artifacts" / "adr064_human_demo" / "smoke_sessions"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr062_threat_fix" / "s3_eval_20ep.json",
    ROOT / "artifacts" / "adr062_threat_fix" / "adr062_stage_b_prime_verdict.json",
    ROOT / "artifacts" / "adr060_wall_escape" / "adr060_stage1_ab_diagnosis.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class DummyEnv(gym.Env):
    """Offline env shell so DemoAActionWrapper can be constructed without TCP."""

    def __init__(self) -> None:
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self.observation_space = spaces.Dict({})

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        return {}, {}

    def step(self, action):
        return {}, 0.0, False, False, {}


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    mappings = {
        (): 0,
        ("w",): 1,
        ("up",): 1,
        ("s",): 5,
        ("d",): 3,
        ("right",): 3,
        ("a",): 7,
        ("w", "d"): 2,
        ("s", "d"): 4,
        ("s", "a"): 6,
        ("w", "a"): 8,
        ("w", "s"): 0,
        ("a", "d"): 0,
        ("space", "enter", "escape"): 0,
    }
    mapping_bad = {str(k): (keys_to_move(k), v) for k, v in mappings.items() if keys_to_move(k) != v}
    check("keys_to_move_dir8", not mapping_bad, mapping_bad or "13/13 mappings ok")

    wrapper = DemoAActionWrapper(DummyEnv(), roll_enabled=False, move_only=True)
    check("move_only_nvec", wrapper.action_space.nvec.tolist() == [9, 1],
          wrapper.action_space.nvec.tolist())
    roll_leak = []
    for move in range(9):
        delivered = wrapper.action([move, 0]).tolist()
        if delivered[0] != move or delivered[3] != 0:
            roll_leak.append({"move": move, "delivered": delivered})
    check("move_only_no_roll", not roll_leak,
          roll_leak or "9/9 moves delivered as [move,0,0,0,0,0]")

    episodes = [
        {"index": 1, "outcome": "success", "survival_s": 60.0, "reason": "timeout",
         "death_delta": 0, "escape_count": 0, "fixed": True, "interrupted": False},
        {"index": 2, "outcome": "success", "survival_s": 60.0, "reason": "timeout",
         "death_delta": 0, "escape_count": 0, "fixed": True, "interrupted": False},
        {"index": 3, "outcome": "success", "survival_s": 60.0, "reason": "timeout",
         "death_delta": 0, "escape_count": 0, "fixed": True, "interrupted": False},
        {"index": 4, "outcome": "failure", "survival_s": 12.4, "reason": "death",
         "death_delta": 1, "escape_count": 0, "fixed": True, "interrupted": False},
        {"index": 5, "outcome": "failure", "survival_s": 7.8, "reason": "aborted_failure",
         "death_delta": 0, "escape_count": 0, "fixed": True, "interrupted": False},
    ]
    gate = compute_gate(episodes)
    check("gate_pass_3_success_2_failure", gate["pass"], gate)

    bad_gate = compute_gate(episodes[:4])
    check("gate_reject_incomplete", not bad_gate["pass"], bad_gate)

    classifications = {
        "success": classify_episode(episodes[0]),
        "failure": classify_episode(episodes[3]),
        "interrupted": classify_episode({
            "reason": "user_abort", "death_delta": 0, "escape_count": 0,
            "fixed": True, "survival_s": 9.0, "interrupted": True,
        }),
        "invalid_arena": classify_episode({
            "reason": "timeout", "death_delta": 0, "escape_count": 1,
            "fixed": True, "survival_s": 60.0, "interrupted": False,
        }),
    }
    check("classify_episode", classifications == {
        "success": "success", "failure": "failure",
        "interrupted": "interrupted", "invalid_arena": "invalid_arena",
    }, classifications)

    SMOKE_ROOT.mkdir(parents=True, exist_ok=True)
    recorder = SessionRecorder(
        enabled=True, root=SMOKE_ROOT, run_kind="human_demo", flush_every=1,
        meta={"stage": "ADR-064-stage0-smoke", "action_space": "move_only"},
    )
    session_dir = recorder.start_session()
    recorder.on_episode_start()
    raw = {
        "seq": 42,
        "time": 10.0,
        "player": {"x": 273.25, "y": 16.5, "hp": 3.0, "max_hp": 3.0},
        "room": {
            "base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
            "walls": [[0, 0], [19, 19]],
            "enemies": [{"x": 277.0, "y": 16.0, "vx": 0.1, "vy": 0.0,
                         "hp": 3.0, "radius": 0.3}],
        },
        # live raw-obs shape from ADR-062: projectiles are container-wrapped.
        "projectiles": {"items": [{"x": 274.0, "y": 16.5, "vx": -0.2, "vy": 0.0,
                                   "hp": 1.0, "radius": 0.1}]},
        "events": {"death_count": 0},
    }
    info = build_demo_info(3, 1, wall_time=100.0, unix_time=1700000000.0)
    info.update({
        "episode_reason": "running", "death_count": 0,
        "fixed": True, "escape_count": 0, "escape_source": "additive",
    })
    written = recorder.write_step(raw, [3, 0], 0.0667, info, episode=1)
    recorder.close()
    check("recorder_write_step", written and session_dir is not None,
          str(session_dir) if session_dir else None)

    rows = SessionRecorder.read_episode(SessionRecorder.list_episodes(session_dir)[0])
    if rows:
        row = rows[0]
        schema_ok = (
            row.get("schema") == "etggym.step.v1"
            and row.get("type") == "step"
            and row.get("episode") == 1
            and row.get("action") == [3, 0]
            and row.get("info", {}).get("demo_source") == "human"
            and row.get("info", {}).get("demo_move") == 3
            and row.get("info", {}).get("demo_roll_forced") == 0
            and row.get("info", {}).get("demo_timestamp_unix") == 1700000000.0
            and len(row.get("projectiles") or []) == 1
            and len((row.get("room") or {}).get("walls") or []) == 2
        )
    else:
        schema_ok = False
    check("jsonl_schema_and_additive_fields", schema_ok,
          rows[0] if rows else "no rows")

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-064 stage 0 human demo smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
        "gate_reference": gate,
        "min_episodes": MIN_EPISODES,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[human_demo_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
