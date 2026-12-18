r"""ADR-065 stage 0 offline smoke: C#-side human teleop contract (no TCP/game).

Verifies the Python half of the ADR-065 contract and statically asserts the C#
source hooks. Writes a new evidence file under artifacts/adr065_human_teleop/
and never touches older evidence. No game TCP connection, no training.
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

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.human_demo import (  # noqa: E402
    compute_gate_v2,
    quantize_move,
)
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import pack_step  # noqa: E402
from etg_gym.wrappers import TelemetryWrapper  # noqa: E402

OUT = ROOT / "artifacts" / "adr065_human_teleop" / "stage0_smoke.json"
SMOKE_ROOT = ROOT / "artifacts" / "adr065_human_teleop" / "smoke_sessions"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr062_threat_fix" / "s3_eval_20ep.json",
    ROOT / "artifacts" / "adr062_threat_fix" / "adr062_stage_b_prime_verdict.json",
    ROOT / "artifacts" / "adr064_human_demo" / "stage0_live_invalid_diagnosis.json",
    ROOT / "artifacts" / "adr064_human_demo" / "stage0_smoke.json",
]
CS_TCP = ROOT / "game" / "EtgGym" / "Net" / "TcpServer.cs"
CS_PLUGIN = ROOT / "game" / "EtgGym" / "Plugin.cs"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class DummyInner(gym.Env):
    """Offline inner env exposing last_raw_obs for TelemetryWrapper."""

    def __init__(self, *, human: bool = True) -> None:
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self.observation_space = spaces.Dict({})
        self.human = human
        self.last_raw_obs: dict[str, Any] | None = None

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.last_raw_obs = self._raw()
        return {}, {}

    def step(self, action):
        self.last_raw_obs = self._raw()
        info: dict[str, Any] = {"episode_reason": "running"}
        raw = self.last_raw_obs or {}
        if isinstance(raw.get("human"), dict):
            info.update({
                "human_active": bool(raw["human"].get("active", False)),
                "human_move": int(raw["human"].get("move", 0)),
                "human_x": float(raw["human"].get("x", 0.0)),
                "human_y": float(raw["human"].get("y", 0.0)),
                "human_roll": int(raw["human"].get("roll", 0)),
            })
        return {}, 0.0, False, False, info

    def _raw(self) -> dict[str, Any]:
        raw: dict[str, Any] = {
            "seq": 7,
            "time": 3.0,
            "player": {"x": 273.25, "y": 16.5, "hp": 3.0, "max_hp": 3.0},
            "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                     "walls": [[0, 0]], "enemies": []},
            "projectiles": {"items": []},
            "events": {"death_count": 0},
        }
        if self.human:
            raw["human"] = {"active": True, "move": 3, "x": 1.0, "y": 0.0, "roll": 0}
        return raw


class FakeSock:
    def __init__(self) -> None:
        self.payloads: list[str] = []

    def sendall(self, data: bytes) -> None:
        self.payloads.append(data.decode("utf-8"))


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    expected = {
        (0.0, 0.0): 0,
        (0.1, 0.1): 0,      # below deadzone 0.20
        (0.2, 0.0): 3,      # boundary is inclusive -> +x
        (1.0, 0.0): 3,
        (0.7, 0.7): 2,
        (0.0, 1.0): 1,
        (-0.7, 0.7): 8,
        (-1.0, 0.0): 7,
        (-0.7, -0.7): 6,
        (0.0, -1.0): 5,
        (0.7, -0.7): 4,
    }
    q_bad = {str(k): (quantize_move(*k), v) for k, v in expected.items()
             if quantize_move(*k) != v}
    check("quantize_move_dir8", not q_bad, q_bad or "11/11 vectors ok")

    raw = {
        "seq": 1, "time": 5.0,
        "player": {"x": 273.25, "y": 16.5, "hp": 3.0},
        "room": {"fixed": True, "escape_count": 0, "base_x": 263, "base_y": 6,
                 "dims_x": 20, "dims_y": 20, "walls": [], "enemies": []},
        "events": {"death_count": 0},
        "human": {"active": True, "move": 3, "x": 1.0, "y": 0.0, "roll": 0},
    }
    info = EtgGymEnv._info(raw)
    human_ok = (
        info.get("human_active") is True
        and info.get("human_move") == 3
        and info.get("human_x") == 1.0
        and info.get("human_y") == 0.0
        and info.get("human_roll") == 0
    )
    check("env_info_human_passthrough", human_ok,
          {k: info.get(k) for k in ("human_active", "human_move", "human_x",
                                    "human_y", "human_roll")})

    raw_no_human = {k: v for k, v in raw.items() if k != "human"}
    info_no_human = EtgGymEnv._info(raw_no_human)
    check("env_info_human_absent_when_off",
          not any(k.startswith("human_") for k in info_no_human),
          sorted(k for k in info_no_human if k.startswith("human_")))

    payload = pack_step(raw, [3, 0], 0.0, info, episode=1)
    packed_ok = (
        payload["info"].get("human_active") is True
        and payload["info"].get("human_move") == 3
        and payload["info"].get("human_x") == 1.0
        and payload["info"].get("human_y") == 0.0
        and payload["info"].get("human_roll") == 0
    )
    check("telemetry_pack_human_fields", packed_ok, payload["info"])

    SMOKE_ROOT.mkdir(parents=True, exist_ok=True)
    recorder = SessionRecorder(
        enabled=True, root=SMOKE_ROOT, run_kind="human_teleop", flush_every=1,
        meta={"stage": "ADR-065-stage0-smoke"},
    )
    env = TelemetryWrapper(DummyInner(human=True), recorder=recorder)
    session_dir = env.reset()
    env.step([0, 0, 0, 0, 0, 0])
    env.close()
    sessions = sorted(SMOKE_ROOT.glob("*/episode_0001.jsonl"))
    rows = SessionRecorder.read_episode(sessions[-1]) if sessions else []
    if rows:
        row = rows[0]
        rec_ok = (
            row.get("action") == [3, 0]
            and row.get("info", {}).get("human_move") == 3
            and row.get("info", {}).get("human_active") is True
        )
    else:
        rec_ok = False
    check("telemetry_wrapper_records_human_action", rec_ok,
          rows[0] if rows else "no rows")

    env2 = TelemetryWrapper(DummyInner(human=False), recorder=SessionRecorder(
        enabled=True, root=SMOKE_ROOT, run_kind="policy", flush_every=1))
    env2.reset()
    env2.step([5, 3, 0, 0, 0, 0])
    env2.close()
    rows2 = SessionRecorder.read_episode(sorted(SMOKE_ROOT.glob("*/episode_0001.jsonl"))[-1])
    raw2_ok = bool(rows2 and rows2[0].get("action") == [5, 3, 0, 0, 0, 0])
    check("policy_action_unchanged_when_human_off", raw2_ok,
          rows2[0].get("action") if rows2 else None)

    episodes_pass = [
        {"index": i, "outcome": "success", "survival_s": 60.0, "reason": "timeout",
         "death_delta": 0, "escape_count": 0, "fixed": True, "interrupted": False,
         "roll_steps": 0, "nonzero_action_steps": 40}
        for i in (1, 2, 3)
    ] + [
        {"index": 4, "outcome": "failure", "survival_s": 12.0, "reason": "death",
         "death_delta": 1, "escape_count": 0, "fixed": True, "interrupted": False,
         "roll_steps": 0, "nonzero_action_steps": 30},
        {"index": 5, "outcome": "failure", "survival_s": 8.0, "reason": "death",
         "death_delta": 1, "escape_count": 0, "fixed": True, "interrupted": False,
         "roll_steps": 0, "nonzero_action_steps": 20},
    ]
    gate_pass = compute_gate_v2(episodes_pass)
    check("gate_v2_pass_5ep_3s_2f", gate_pass["pass"], gate_pass)

    gate_roll = compute_gate_v2([
        dict(e, roll_steps=(1 if e["index"] == 2 else 0)) for e in episodes_pass
    ])
    check("gate_v2_reject_human_roll", not gate_roll["pass"],
          gate_roll["checks"])

    gate_zero = compute_gate_v2([dict(e, nonzero_action_steps=0) for e in episodes_pass])
    check("gate_v2_reject_all_zero_actions", not gate_zero["pass"],
          gate_zero["checks"])

    # ADR-066: "at least 3/5 successes, at most 2/5 failures" — 5/5 successes
    # must pass, 2 successes + 3 failures must fail.
    episodes_all_success = [
        dict(e, outcome="success", reason="timeout", survival_s=60.0, death_delta=0)
        for e in episodes_pass
    ]
    gate_all_success = compute_gate_v2(episodes_all_success)
    check("gate_v2_pass_5_successes_0_failures", gate_all_success["pass"],
          gate_all_success)

    episodes_three_failures = [
        dict(e, outcome=("success" if i < 2 else "failure"),
             reason=("timeout" if i < 2 else "death"),
             survival_s=(60.0 if i < 2 else 10.0),
             death_delta=(0 if i < 2 else 1))
        for i, e in enumerate(episodes_pass)
    ]
    gate_three_failures = compute_gate_v2(episodes_three_failures)
    check("gate_v2_reject_3_failures", not gate_three_failures["pass"],
          gate_three_failures["checks"])

    client = EtgClient()
    fake_human = FakeSock()
    client.sock = fake_human  # type: ignore[assignment]
    client.send_action(move=0, human=1)
    first = json.loads(fake_human.payloads[-1])
    fake_policy = FakeSock()
    client.sock = fake_policy  # type: ignore[assignment]
    client.send_action(move=0)
    second = json.loads(fake_policy.payloads[-1])
    check("ipc_human_negotiation_key",
          first.get("human") == 1 and "human" not in second,
          {"human": first.get("human"), "policy_keys": sorted(second.keys())})

    base_env = EtgGymEnv()
    default_off = base_env.human_teleop is False
    base_env.set_human_teleop(True)
    check("env_human_flag_default_off", default_off and base_env.human_teleop is True,
          {"default": default_off, "after_set": base_env.human_teleop})
    base_env.close()

    tcp_src = CS_TCP.read_text(encoding="utf-8")
    plugin_src = CS_PLUGIN.read_text(encoding="utf-8")
    cs_checks = {
        "tcp_human_field": "public int Human;" in tcp_src and '"human"' in tcp_src,
        "plugin_human_mode": "HumanTeleop=" in plugin_src and "_humanTeleop" in plugin_src,
        "plugin_quantize": "QuantizeDir8" in plugin_src and "HumanDeadzone" in plugin_src,
        "plugin_sample_input": "SampleHumanInput" in plugin_src
                               and "DodgeRollAction" in plugin_src
                               and "ActiveActions" in plugin_src,
        "plugin_skip_forced_input_branch": "if (_humanTeleop)" in plugin_src
                                           and "SampleHumanInput(player);" in plugin_src,
        "plugin_human_obs_field": r'\"human\":{\"active\":true' in plugin_src,
        "plugin_timescale_target": "ActiveTimescaleTarget" in plugin_src,
        "plugin_focus_keeper_guard": "never steal focus from a human player" in plugin_src,
    }
    check("cs_source_contract", all(cs_checks.values()), cs_checks)

    recorder_src = (ROOT / "scripts" / "record_human_teleop.py").read_text(encoding="utf-8")
    check(
        "recorder_abort_hotkey",
        "GetAsyncKeyState" in recorder_src and "aborted_failure" in recorder_src,
        {
            "GetAsyncKeyState": "GetAsyncKeyState" in recorder_src,
            "aborted_failure": "aborted_failure" in recorder_src,
        },
    )

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-065 stage 0 offline smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
        "gate_reference": gate_pass,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr065_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
