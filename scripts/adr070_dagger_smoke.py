r"""ADR-070 stage 0 offline smoke: DAgger hybrid takeover contract (no TCP/game).

Verifies the Python half of the ADR-070 takeover contract and statically
asserts the C# source hooks. Writes a new evidence file under
artifacts/adr070_dagger/ and never touches older evidence. No game TCP
connection, no training, no deployment.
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

from etg_gym.bc_data import load_dagger_corrections  # noqa: E402
from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import pack_step  # noqa: E402
from etg_gym.wrappers import TelemetryWrapper  # noqa: E402

OUT = ROOT / "artifacts" / "adr070_dagger" / "stage0_smoke.json"
SMOKE_ROOT = ROOT / "artifacts" / "adr070_dagger" / "smoke_sessions"
SMOKE_DAGGER = ROOT / "artifacts" / "adr070_dagger" / "smoke_dagger_rows"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr067_bc" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr068_bc_relabel" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr069_bc_improved" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr065_human_teleop" / "stage0_smoke.json",
]
CS_TCP = ROOT / "game" / "EtgGym" / "Net" / "TcpServer.cs"
CS_PLUGIN = ROOT / "game" / "EtgGym" / "Plugin.cs"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class FakeSock:
    def __init__(self) -> None:
        self.payloads: list[str] = []

    def sendall(self, data: bytes) -> None:
        self.payloads.append(data.decode("utf-8"))


class DummyInner(gym.Env):
    """Offline inner env exposing last_raw_obs + info for TelemetryWrapper."""

    def __init__(self, *, human_payload: dict[str, Any] | None = None,
                 info_extra: dict[str, Any] | None = None) -> None:
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self.observation_space = spaces.Dict({})
        self.human_payload = human_payload
        self.info_extra = info_extra or {}
        self.last_raw_obs: dict[str, Any] | None = None

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self.last_raw_obs = self._raw()
        return {}, {}

    def step(self, action):
        self.last_raw_obs = self._raw()
        info: dict[str, Any] = {"episode_reason": "running"}
        if isinstance(self.last_raw_obs.get("human"), dict):
            h = self.last_raw_obs["human"]
            info.update({
                "human_active": bool(h.get("active", False)),
                "human_move": int(h.get("move", 0)),
                "human_x": float(h.get("x", 0.0)),
                "human_y": float(h.get("y", 0.0)),
                "human_roll": int(h.get("roll", 0)),
                "human_hybrid": bool(h.get("hybrid", False)),
                "human_takeover": bool(h.get("takeover", False)),
            })
        info.update(self.info_extra)
        return {}, 0.0, False, False, info

    def _raw(self) -> dict[str, Any]:
        raw: dict[str, Any] = {
            "seq": 7, "time": 3.0,
            "player": {"x": 273.25, "y": 16.5, "hp": 3.0, "max_hp": 3.0},
            "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                     "walls": [[0, 0]], "enemies": []},
            "projectiles": {"items": []},
            "events": {"death_count": 0},
        }
        if self.human_payload is not None:
            raw["human"] = dict(self.human_payload)
        return raw


def record_rows(tag: str, human_payload: dict[str, Any] | None, action: list[int]) -> list[dict[str, Any]]:
    root = SMOKE_ROOT / tag
    root.mkdir(parents=True, exist_ok=True)
    rec = SessionRecorder(enabled=True, root=root, run_kind="dagger", flush_every=1,
                          meta={"stage": "ADR-070-smoke"})
    env = TelemetryWrapper(DummyInner(human_payload=human_payload), recorder=rec)
    env.reset()
    env.step(action)
    env.close()
    files = sorted(root.glob("*/episode_0001.jsonl"))
    return SessionRecorder.read_episode(files[-1]) if files else []


def synth_row(t: float, *, takeover: bool, human_move: int, action_move: int) -> dict[str, Any]:
    return {
        "t": t,
        "player": {"x": 273.25, "y": 16.5, "vx": 0.0, "vy": 0.0, "hp": 3.0,
                   "max_hp": 3.0, "rolling": False, "invuln": False},
        "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20, "walls": [[0, 0]]},
        "enemies": [],
        "projectiles": [],
        "action": [action_move, 0],
        "info": {"human_active": True, "human_hybrid": True,
                 "human_takeover": takeover, "human_move": human_move},
    }


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    # ipc: takeover key only when enabled
    client = EtgClient()
    sock_h = FakeSock()
    client.sock = sock_h  # type: ignore[assignment]
    client.send_action(move=3, human=1, takeover=1)
    payload_h = json.loads(sock_h.payloads[-1])
    sock_p = FakeSock()
    client.sock = sock_p  # type: ignore[assignment]
    client.send_action(move=3)
    payload_p = json.loads(sock_p.payloads[-1])
    check("ipc_takeover_key_only_when_enabled",
          payload_h.get("takeover") == 1 and payload_h.get("human") == 1
          and "takeover" not in payload_p and "human" not in payload_p,
          {"hybrid_keys": sorted(payload_h), "policy_keys": sorted(payload_p)})

    # env flags
    e = EtgGymEnv()
    default_off = (e.human_teleop is False and e.human_takeover is False)
    e.set_human_teleop(True)
    pure_ok = (e.human_teleop is True and e.human_takeover is False)
    e.set_human_teleop(True, takeover=True)
    hybrid_ok = (e.human_teleop is True and e.human_takeover is True)
    e.set_human_teleop(False, takeover=True)
    off_ok = (e.human_teleop is False and e.human_takeover is False)
    e.close()
    check("env_human_takeover_flags", default_off and pure_ok and hybrid_ok and off_ok,
          {"default_off": default_off, "pure": pure_ok, "hybrid": hybrid_ok, "off": off_ok})

    # env _info parsing: old ADR-065 payload has no hybrid/takeover keys
    raw_old = {"seq": 1, "time": 1.0, "player": {}, "room": {}, "events": {},
               "human": {"active": True, "move": 3, "x": 1.0, "y": 0.0, "roll": 0}}
    info_old = EtgGymEnv._info(raw_old)
    old_ok = (info_old.get("human_active") is True
              and "human_hybrid" not in info_old and "human_takeover" not in info_old)
    raw_new = {"seq": 1, "time": 1.0, "player": {}, "room": {}, "events": {},
               "human": {"active": True, "move": 5, "x": 0.0, "y": -1.0, "roll": 0,
                         "hybrid": 1, "takeover": 1}}
    info_new = EtgGymEnv._info(raw_new)
    new_ok = (info_new.get("human_hybrid") is True
              and info_new.get("human_takeover") is True
              and info_new.get("human_move") == 5)
    check("env_info_hybrid_takeover_passthrough", old_ok and new_ok,
          {"old": {k: info_old.get(k) for k in sorted(info_old) if k.startswith("human_")},
           "new": {k: info_new.get(k) for k in sorted(info_new) if k.startswith("human_")}})

    # telemetry whitelist
    packed = pack_step(raw_new, [5, 0], 0.0, info_new, episode=1)
    packed_ok = (packed["info"].get("human_hybrid") is True
                 and packed["info"].get("human_takeover") is True)
    check("telemetry_pack_hybrid_fields", packed_ok, packed["info"])

    # TelemetryWrapper row actions
    rows_take = record_rows(
        "takeover", {"active": True, "move": 3, "x": 1.0, "y": 0.0, "roll": 0,
                     "hybrid": 1, "takeover": 1}, [5, 0])
    takeover_labelled = bool(rows_take and rows_take[0].get("action") == [3, 0]
                             and rows_take[0]["info"].get("human_takeover") is True)
    check("wrapper_relabels_takeover_row", takeover_labelled,
          rows_take[0].get("action") if rows_take else "no rows")

    rows_bc = record_rows(
        "bc_control", {"active": True, "move": 0, "x": 0.0, "y": 0.0, "roll": 0,
                       "hybrid": 1, "takeover": 0}, [5, 0])
    bc_kept = bool(rows_bc and rows_bc[0].get("action") == [5, 0]
                   and rows_bc[0]["info"].get("human_takeover") is False)
    check("wrapper_keeps_policy_action_on_bc_row", bc_kept,
          rows_bc[0].get("action") if rows_bc else "no rows")

    rows_pure = record_rows(
        "pure_teleop", {"active": True, "move": 7, "x": -1.0, "y": 0.0, "roll": 0}, [0, 0])
    pure_labelled = bool(rows_pure and rows_pure[0].get("action") == [7, 0])
    check("wrapper_pure_teleop_unchanged", pure_labelled,
          rows_pure[0].get("action") if rows_pure else "no rows")

    # load_dagger_corrections filters takeover rows and uses human_move as label
    if SMOKE_DAGGER.exists():
        for p in SMOKE_DAGGER.rglob("*.jsonl"):
            p.unlink()
    sess = SMOKE_DAGGER / "synthetic"
    sess.mkdir(parents=True, exist_ok=True)
    rows = [
        synth_row(1.0, takeover=False, human_move=0, action_move=5),
        synth_row(1.1, takeover=True, human_move=3, action_move=0),
        synth_row(1.2, takeover=False, human_move=0, action_move=5),
        synth_row(1.3, takeover=True, human_move=7, action_move=0),
    ]
    (sess / "episode_0001.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    corr = load_dagger_corrections(SMOKE_DAGGER)
    corr_ok = (len(corr) == 1 and corr[0]["steps"] == 2
               and corr[0]["source_steps"] == 4
               and corr[0]["actions"].tolist() == [3, 7])
    check("load_dagger_corrections_filters_takeover", corr_ok,
          {"episodes": len(corr),
           "steps": corr[0]["steps"] if corr else None,
           "actions": corr[0]["actions"].tolist() if corr else None})

    empty_root = SMOKE_DAGGER / "empty"
    empty_root.mkdir(parents=True, exist_ok=True)
    check("load_dagger_corrections_empty", load_dagger_corrections(empty_root) == [], "empty")

    # C# source contract
    tcp_src = CS_TCP.read_text(encoding="utf-8")
    plugin_src = CS_PLUGIN.read_text(encoding="utf-8")
    cs_checks = {
        "tcp_takeover_field": "public int Takeover;" in tcp_src
                              and '"takeover"' in tcp_src,
        "plugin_takeover_state": "_humanTakeover" in plugin_src
                                 and "_takeoverActive" in plugin_src,
        "plugin_human_priority": "wantTakeover" in plugin_src
                                 and "if (_humanTakeover)" in plugin_src
                                 and "usingForcedInput = false" in plugin_src,
        "plugin_obs_hybrid_takeover": r'\"hybrid\":' in plugin_src
                                      and r'\"takeover\":' in plugin_src,
        "plugin_reset_clears_takeover": "_humanTakeover = false;" in plugin_src
                                        and "_takeoverActive = false;" in plugin_src,
    }
    check("cs_source_contract", all(cs_checks.values()), cs_checks)

    # runner + trainer contract
    runner_src = (ROOT / "scripts" / "run_dagger.py").read_text(encoding="utf-8")
    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    script_checks = {
        "runner_sets_takeover": "set_human_teleop(True, takeover=True)" in runner_src,
        "runner_checks_field": "human_takeover" in runner_src
                               and "C# obs has no human.takeover field" in runner_src,
        "runner_records": "SessionRecorder" in runner_src,
        "trainer_flag": "--extra-dagger-root" in train_src
                        and "load_dagger_corrections" in train_src,
        "trainer_relabel_human_only": "relabel_warmup_idle(episodes)" in train_src
                                      and "episodes = episodes + corrections" in train_src,
    }
    check("scripts_contract", all(script_checks.values()), script_checks)

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-070 stage 0 offline smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr070_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
