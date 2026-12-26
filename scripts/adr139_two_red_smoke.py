"""ADR-139 stage 0 offline smoke: 2 Red only roster (no Bullet Kin), 180s.

Checks (headless, no TCP/game/training):
- TWO_RED_ROSTER holds two red shotgun GUIDs and no Bullet Kin;
- env/ipc/Wire accept roster 3 and reject 4; roster_guids(3) resolves;
- arena(roster=3, horizon=180) wiring; legacy default unchanged;
- C# source contract: mode 3 spawns only two red at TwoRedOffsets,
  Plugin logs mode=3, TcpServer clamps to [-1, 3];
- stage 2 schedule: single arm redonly, 24 training + det1/sample1;
- ADR-137 old evidence SHA256 unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import (  # noqa: E402
    BULLET_KIN_GUID,
    EtgGymEnv,
    RED_SHOTGUN_GUID,
    TWO_RED_ROSTER,
)
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.outcome import LONG_HORIZON  # noqa: E402
from scripts import adr135_ppo, adr139_two_red_live, adr139_two_red_short  # noqa: E402
from scripts.adr135_roll_env import Wire, arena  # noqa: E402

OUT = ROOT / "artifacts/adr139_two_red/stage0_smoke.json"
OLD_EVIDENCE = [
    ROOT / "artifacts/adr137_long_pressure/stage1_20261224_195217/report.json",
    ROOT / "artifacts/adr137_long_pressure/short_20261224/progress.json",
    ROOT / "artifacts/adr137_long_pressure/short_20261224/setup.json",
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})
        print(("PASS" if ok else "FAIL"), name, detail if not ok else "")

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    # 1) constants
    check("two_red_roster_constants",
          TWO_RED_ROSTER == (RED_SHOTGUN_GUID, RED_SHOTGUN_GUID)
          and BULLET_KIN_GUID not in TWO_RED_ROSTER and len(TWO_RED_ROSTER) == 2,
          {"roster": list(TWO_RED_ROSTER)})

    # 2) env + ipc + Wire
    env_ok = EtgGymEnv(reset_red_shotgun=3).reset_red_shotgun == 3
    rejected = 0
    for bad in (4, -1, "3", 3.0):
        try:
            EtgGymEnv(reset_red_shotgun=bad)
        except ValueError:
            rejected += 1
    sent: list[dict[str, Any]] = []

    class Sock:
        def sendall(self, data):
            sent.append(json.loads(data.decode()))

    client = EtgClient()
    client.sock = Sock()
    client.send_action(move=0, roll=0, reset=1, red_shotgun=3)
    ipc_bad = 0
    try:
        client.send_action(move=0, roll=0, reset=1, red_shotgun=4)
    except ValueError:
        ipc_bad = 1
    req = dict(seq=1, reset=1, move=0, roll=0, aim=0, shoot=0, reload=0, interact=0,
               client_time=0, red_shotgun=3)
    wire = Wire([dict(kind="send", request=req)])
    wire_out = wire.send_action(move=0, roll=0, reset=1, red_shotgun=3)
    wire_bad = 0
    try:
        Wire([dict(kind="send", request=dict(req))]).send_action(
            move=0, roll=0, reset=1, red_shotgun=2)
    except ValueError:
        wire_bad = 1
    check("env_ipc_wire_roster3",
          env_ok and rejected == 4 and sent[0]["red_shotgun"] == 3 and ipc_bad == 1
          and wire_out["red_shotgun"] == 3 and wire_bad == 1,
          {"env_ok": env_ok, "rejected": rejected, "ipc_bad": ipc_bad, "wire_bad": wire_bad})

    # 3) arena wiring
    mock = Mock()
    two = arena(client=mock, roster=3, horizon=LONG_HORIZON)
    base = two.unwrapped.base
    legacy = arena(client=mock)
    check("arena_roster3_wiring",
          base.expected_enemy_guids == TWO_RED_ROSTER and base.reset_red_shotgun == 3
          and base.max_episode_seconds == 180. and two.env.horizon == 180.
          and legacy.unwrapped.base.expected_enemy_guids is None
          and legacy.unwrapped.base.reset_red_shotgun is None
          and legacy.unwrapped.base.max_episode_seconds == 60.,
          {"expected": base.expected_enemy_guids, "reset": base.reset_red_shotgun})

    # 4) adapter mapping + signature defaults
    check("roster_guids_three",
          adr135_ppo.roster_guids(roster=3) == TWO_RED_ROSTER
          and adr135_ppo.roster_guids(roster=2) != TWO_RED_ROSTER
          and inspect.signature(adr135_ppo.capture).parameters["roster"].default is None,
          {})

    # 5) C# contract
    arena_src = (ROOT / "game/EtgGym/Arena/ArenaController.cs").read_text(encoding="utf-8")
    plugin_src = (ROOT / "game/EtgGym/Plugin.cs").read_text(encoding="utf-8")
    tcp_src = (ROOT / "game/EtgGym/Net/TcpServer.cs").read_text(encoding="utf-8")
    arena_ok = all(s in arena_src for s in (
        "if (RosterMode == 2 || RosterMode == 3)",
        "bool withKin = RosterMode == 2;",
        "TwoRedOffsets",
        "ADR-139: roster 3 = two red shotgun enemies only (no Bullet Kin).",
        "public static int RosterMode = -1;",
        "if (RedShotgunEnabled)"))
    plugin_ok = all(s in plugin_src for s in (
        "[S1-D] roster mode=3 (2 Red only)",
        "[S1-D] roster mode=2 (2 Kin + 2 Red)",
        "ArenaController.RosterMode = 3;"))
    tcp_ok = 'Clamp(JsonInt(line, "red_shotgun", -1), -1, 3)' in tcp_src
    check("csharp_roster3_contract", arena_ok and plugin_ok and tcp_ok,
          {"arena": arena_ok, "plugin": plugin_ok, "tcp": tcp_ok})

    # 6) schedule + script wiring
    entries = list(adr139_two_red_short.plan())
    phases = [e[1] for e in entries]
    sched_ok = (adr139_two_red_short.ARMS == ("redonly",)
                and adr139_two_red_short.ROSTERS == {"redonly": 3}
                and adr139_two_red_short.TRAIN == 24
                and adr139_two_red_short.HORIZON == 180.
                and phases == [f"train{i:02d}" for i in range(1, 25)] + ["det1", "sample1"]
                and len(entries) == 26
                and all(e[0] == "redonly" and e[2] == entries[0][2] + i
                        for i, e in enumerate(entries))
                and adr139_two_red_short.initialize_arms is not None)
    short_src = (ROOT / "scripts/adr139_two_red_short.py").read_text(encoding="utf-8")
    live_src = (ROOT / "scripts/adr139_two_red_live.py").read_text(encoding="utf-8")
    wiring_ok = all(s in short_src for s in (
        'ROSTERS = {"redonly": 3}', "TRAIN = 24", "roster=roster, horizon=HORIZON",
        "roster=roster, horizon=HORIZON")) and all(s in live_src for s in (
        "ROSTER = 3", "TWO_RED_ROSTER", 'ROSTER_LOG_MARK = "[S1-D] roster mode=3"'))
    check("stage2_schedule_wiring", sched_ok and wiring_ok,
          {"phases": phases[:3] + phases[-2:], "len": len(entries), "wiring": wiring_ok})

    # 7) stage 1 helper registration
    import scripts.adr137_long_live as live137
    check("live_helper_registers_roster3",
          live137.ROSTERS.get(3) == TWO_RED_ROSTER and adr139_two_red_live.ROSTER == 3,
          {})

    # 8) old evidence unchanged
    now_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_unchanged", now_hashes == old_hashes, {"files": len(old_hashes)})

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"checks": checks,
                                    "all_pass": all(c["pass"] for c in checks)},
                                   ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"all_pass={all(c['pass'] for c in checks)} "
          f"({sum(c['pass'] for c in checks)}/{len(checks)})")
    return 0 if all(c["pass"] for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
