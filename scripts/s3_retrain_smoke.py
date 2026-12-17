r"""ADR-051 Stage-1 offline acceptance -- no game, no TCP 8765, no training.

Verifies the arena-membership evidence chain that ADR-051 adds before S3
re-training:
  1. EtgGymEnv._info() exposes fixed / escape_count / escape_source from a new
     C# payload carrying room.fixed + room.escape_count.
  2. An old payload (no room.fixed / room.escape_count) is marked
     escape_source="unavailable" with sentinel escape_count=-1.
  3. evaluate_same_env() aggregates per-episode escape evidence from a fake
     VecEnv (additive zero / additive with escape / unavailable).
  4. eval_ppo.py's s3c_pass gate AND train_ppo.py's full-eval gate both require
     escape_source=="additive" + room_escape_count==0 + all_episodes_fixed, so
     an old DLL or an escaping episode can never pass.
  5. C# Plugin.cs carries the additive fields with schema version unchanged.

No game, no TCP 8765, no real training. Writes artifacts/s3_retrain_smoke.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.append(str(ROOT / "scripts"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from train_ppo import evaluate_same_env  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
DEFAULT_OUT = ARTIFACTS / "s3_retrain_smoke.json"


def _raw(with_escape: bool, escape_count: int, fixed: bool = True) -> dict[str, Any]:
    """Minimal v2 obs dict; `room` optionally carries ADR-051 additive fields."""
    room: dict[str, Any] = {"all": 3, "base_x": 263, "base_y": 6}
    if with_escape:
        room["fixed"] = fixed
        room["escape_count"] = escape_count
    return {
        "version": 2,
        "seq": 1,
        "time": 1.0,
        "player": {"x": 11.25, "y": 11.13, "hp": 3, "max_hp": 3},
        "room": room,
        "events": {"death_count": 0},
    }


class FakeVec:
    """VecEnv-shaped shim: N episodes, each ends on step 1 with given info."""

    def __init__(self, infos: list[dict[str, Any]]) -> None:
        self.infos = infos
        self.idx = 0
        self.obs = np.zeros((1, 3), dtype=np.float32)

    def reset(self):
        return self.obs

    def step(self, actions):
        info = self.infos[min(self.idx, len(self.infos) - 1)]
        self.idx += 1
        return self.obs, np.array([0.0]), np.array([True]), [info]


class FakeModel:
    """Minimal predict()/get_env() for evaluate_same_env()."""

    def __init__(self, infos: list[dict[str, Any]]) -> None:
        self.vec = FakeVec(infos)
        self._action = np.zeros((1,), dtype=np.int64)

    def predict(self, obs, deterministic: bool = False):
        return self._action, None

    def get_env(self):
        return self.vec


def _info(escape_count: int, source: str, fixed: bool = True) -> dict[str, Any]:
    return {
        "dt": 1 / 15,
        "damage_taken": 0.0,
        "death_delta": 0,
        "episode_reason": "timeout",
        "escape_count": escape_count,
        "escape_source": source,
        "fixed": fixed,
    }


def build_checks() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    # 1) additive payload -> parsed fields.
    info_new = EtgGymEnv._info(_raw(True, 0))
    ok = (
        info_new["escape_source"] == "additive"
        and info_new["fixed"] is True
        and info_new["escape_count"] == 0
    )
    checks.append({"id": "info_additive", "pass": bool(ok)})

    # 2) old payload -> unavailable + sentinel -1.
    info_old = EtgGymEnv._info(_raw(False, 0))
    ok = (
        info_old["escape_source"] == "unavailable"
        and info_old["escape_count"] == -1
        and info_old["fixed"] is False
    )
    checks.append({"id": "info_old_fallback", "pass": bool(ok)})

    # 3) partial payload (only fixed) -> still unavailable.
    partial = _raw(False, 0)
    partial["room"]["fixed"] = True
    ok = EtgGymEnv._info(partial)["escape_source"] == "unavailable"
    checks.append({"id": "info_partial_fallback", "pass": bool(ok)})

    # 4) evaluate_same_env: additive + zero escape -> gate inputs healthy.
    res_ok = evaluate_same_env(
        FakeModel([_info(0, "additive"), _info(0, "additive")]), 2
    )
    ok = (
        res_ok["escape_source"] == "additive"
        and res_ok["room_escape_count"] == 0
        and res_ok["all_episodes_fixed"] is True
        and res_ok["door_camping_ratio"] is None
        and res_ok["door_camping_basis"] == "not_applicable_fixed_arena_no_doors"
    )
    checks.append({"id": "eval_additive_zero", "pass": bool(ok)})

    # 5) evaluate_same_env: additive with escape -> room_escape_count>0.
    res_escape = evaluate_same_env(
        FakeModel([_info(0, "additive"), _info(3, "additive")]), 2
    )
    ok = res_escape["room_escape_count"] == 3
    checks.append({"id": "eval_additive_escape", "pass": bool(ok)})

    # 6) evaluate_same_env: unavailable -> cannot pass.
    res_old = evaluate_same_env(
        FakeModel([_info(-1, "unavailable", fixed=False), _info(-1, "unavailable", fixed=False)]), 2
    )
    ok = (
        res_old["escape_source"] == "unavailable"
        and res_old["room_escape_count"] == -1
        and res_old["all_episodes_fixed"] is False
    )
    checks.append({"id": "eval_unavailable", "pass": bool(ok)})

    # 7) s3c_pass gates in both entry points require the ADR-051 escape terms.
    esrc = Path(ROOT / "scripts" / "eval_ppo.py").read_text(encoding="utf-8")
    tsrc = Path(ROOT / "scripts" / "train_ppo.py").read_text(encoding="utf-8")
    ok = (
        'result["escape_source"] == "additive"' in esrc
        and 'result["room_escape_count"] == 0' in esrc
        and 'result["all_episodes_fixed"]' in esrc
        and 'full_v2["escape_source"] == "additive"' in tsrc
        and 'full_v2["room_escape_count"] == 0' in tsrc
        and 'door_camping_basis' in esrc
        and 'door_camping_basis' in tsrc
    )
    checks.append({"id": "s3c_pass_gate", "pass": bool(ok)})

    # 8) C# additive fields present, schema version unchanged.
    p = Path(ROOT / "game" / "EtgGym" / "Plugin.cs").read_text(encoding="utf-8")
    ok = (
        'ArenaController.IsFixedArenaReady ? "true" : "false"' in p
        and '.Append(ArenaController.ArenaEscapeCount)' in p
        and '{\\"version\\":2' in p
    )
    checks.append({"id": "csharp_additive", "pass": bool(ok)})

    summary = {
        "stage": "S3 retrain phase 1 (ADR-051)",
        "offline_only": True,
        "no_game": True,
        "no_tcp": True,
        "checks": checks,
        "pass_count": sum(int(c["pass"]) for c in checks),
        "total": len(checks),
        "pass": all(c["pass"] for c in checks),
    }
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()
    summary = build_checks()
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"[out] wrote {out}")
    return 0 if summary["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
