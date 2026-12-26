"""ADR-137 stage 0 offline smoke: 3-minute horizon and 2 Kin + 2 Red roster.

Headless checks (no TCP / game / training):
- default 60s horizon unchanged (old evidence replayable), LONG_HORIZON = 180;
- outcome_step boundary/reward at 180s;
- HorizonArena(horizon=180) clock 1->0 and timeout at 180s;
- MIXED_ROSTER = 2 Bullet Kin + 2 red shotgun GUIDs, env validation;
- ipc / Wire accept roster value 2 and reject out-of-range values;
- arena(roster=2, horizon=180) wiring; legacy default unchanged;
- capture/replay/check_rejection signatures accept roster & horizon;
- C# source contract for roster 2 and TcpServer clamp;
- old evidence SHA256 unchanged.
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

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

from etg_gym.env import (  # noqa: E402
    BULLET_KIN_GUID,
    EtgGymEnv,
    MIXED_ROSTER,
    RED_SHOTGUN_GUID,
)
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.outcome import HORIZON, LONG_HORIZON, outcome_step  # noqa: E402
from scripts import adr135_coverage, adr135_ppo  # noqa: E402
from scripts.adr096_horizon import HorizonArena  # noqa: E402
from scripts.adr135_roll_env import Wire, arena  # noqa: E402
from tests.test_horizon import Source  # noqa: E402

OUT = ROOT / "artifacts/adr137_long_pressure/stage0_smoke.json"
OLD_EVIDENCE = [
    ROOT / "artifacts/adr136_red_shotgun/stage1_20261224_182926/report.json",
    ROOT / "artifacts/adr136_red_shotgun/short_20261224/progress.json",
    ROOT / "artifacts/adr135_short/20261224_pair8/progress.json",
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

    # 1) default horizon unchanged
    out = outcome_step(59.95, .1, 3., 3., False)
    check("horizon_defaults_unchanged",
          HORIZON == 60. and LONG_HORIZON == 180. and out.terminal
          and abs(out.seconds - .05) < 1e-9,
          {"HORIZON": HORIZON, "LONG": LONG_HORIZON, "tail": (out.seconds, out.terminal)})

    # 2) 180s boundary + reward
    end = outcome_step(179.8, .2, 3., 2.5, False, horizon=LONG_HORIZON)
    tail = outcome_step(179.9, .2, 3., 3., False, horizon=LONG_HORIZON)
    mid = outcome_step(0., .2, 3., 3., False, horizon=LONG_HORIZON)
    bad = 0
    for kwargs in (dict(elapsed=0., dt=.1, horizon=0.),
                   dict(elapsed=180., dt=.1, horizon=180.),
                   dict(elapsed=0., dt=.1, horizon=4000.)):
        try:
            outcome_step(kwargs["elapsed"], kwargs["dt"], 3., 3., False,
                         horizon=kwargs["horizon"])
        except ValueError:
            bad += 1
    check("outcome_180_boundary",
          end.terminal and abs(end.seconds - .2) < 1e-9 and abs(end.reward - (.02 - .5)) < 1e-9
          and tail.terminal and abs(tail.seconds - .1) < 1e-9 and abs(tail.reward - .01) < 1e-9
          and not mid.terminal and bad == 3,
          {"end": (end.seconds, end.reward), "tail": (tail.seconds, tail.reward), "bad": bad})

    # 3) HorizonArena 180s clock and timeout
    source = Source()
    env = HorizonArena(source, horizon=LONG_HORIZON)
    x, info = env.reset()
    ok = info["remaining_s"] == 180. and float(x[0, -1]) == 1.
    source.dt = .2
    x, _, done, trunc, info = env.step(1)
    ok = ok and not (done or trunc) and abs(info["remaining_s"] - 179.8) < 1e-9 \
        and abs(float(x[0, -1]) - 179.8 / 180.) < 1e-6
    for _ in range(898):
        x, _, done, trunc, info = env.step(1)
    ok = ok and not (done or trunc) and abs(info["remaining_s"] - .2) < 1e-6
    source.trunc = True
    x, reward, done, trunc, info = env.step(1)
    ok = ok and done and not trunc and info["episode_reason"] == "timeout" \
        and abs(info["remaining_s"]) < 1e-9 and abs(float(x[0, -1])) < 1e-9 \
        and abs(reward - .02) < 1e-9
    check("horizon_arena_180_clock_timeout", ok,
          {"remaining": info["remaining_s"], "reason": info["episode_reason"]})

    # 4) roster constants + env validation
    env_ok = (len(MIXED_ROSTER) == 4 and MIXED_ROSTER.count(BULLET_KIN_GUID) == 2
              and MIXED_ROSTER.count(RED_SHOTGUN_GUID) == 2
              and EtgGymEnv(reset_red_shotgun=2).reset_red_shotgun == 2
              and EtgGymEnv(reset_red_shotgun=True).reset_red_shotgun is True)
    rejected = 0
    for bad_value in (4, -1, "2", 1.0):
        try:
            EtgGymEnv(reset_red_shotgun=bad_value)
        except ValueError:
            rejected += 1
    check("roster_two_env_validation", env_ok and rejected == 4,
          {"roster": list(MIXED_ROSTER), "rejected": rejected})

    # 5) ipc / Wire
    sent: list[dict[str, Any]] = []

    class Sock:
        def sendall(self, data):
            sent.append(json.loads(data.decode()))

    client = EtgClient()
    client.sock = Sock()
    client.send_action(move=0, roll=0, reset=1, red_shotgun=2)
    ipc_bad = 0
    try:
        client.send_action(move=0, roll=0, reset=1, red_shotgun=4)
    except ValueError:
        ipc_bad = 1
    req = dict(seq=1, reset=1, move=0, roll=0, aim=0, shoot=0, reload=0, interact=0,
               client_time=0, red_shotgun=2)
    wire = Wire([dict(kind="send", request=req)])
    wire_out = wire.send_action(move=0, roll=0, reset=1, red_shotgun=2)
    wire_bad = 0
    try:
        Wire([dict(kind="send", request=dict(req))]).send_action(
            move=0, roll=0, reset=1, red_shotgun=1)
    except ValueError:
        wire_bad = 1
    check("ipc_wire_roster_two",
          sent and sent[0]["red_shotgun"] == 2 and ipc_bad == 1
          and wire_out["red_shotgun"] == 2 and wire_bad == 1,
          {"sent": sent[:1], "ipc_bad": ipc_bad, "wire_bad": wire_bad})

    # 6) arena wiring (roster + horizon) and legacy unchanged
    mock = Mock()
    mixed = arena(client=mock, roster=2, horizon=LONG_HORIZON)
    base = mixed.unwrapped.base
    legacy = arena(client=mock)
    check("arena_roster_horizon_wiring",
          base.expected_enemy_guids == MIXED_ROSTER and base.reset_red_shotgun == 2
          and base.max_episode_seconds == 180. and mixed.env.horizon == 180.
          and legacy.unwrapped.base.expected_enemy_guids is None
          and legacy.unwrapped.base.reset_red_shotgun is None
          and legacy.unwrapped.base.max_episode_seconds == 60.
          and legacy.env.horizon == 60.,
          {"mixed": (base.expected_enemy_guids, base.reset_red_shotgun, mixed.env.horizon)})

    # 7) signatures
    sig_ok = True
    for fn in (adr135_ppo.capture, adr135_ppo.replay, adr135_coverage.check_rejection):
        params = inspect.signature(fn).parameters
        sig_ok = sig_ok and "roster" in params and "horizon" in params \
            and params["roster"].default is None and params["horizon"].default is None
    check("signatures_roster_horizon", sig_ok, {})

    # 8) C# source contract
    arena_src = (ROOT / "game/EtgGym/Arena/ArenaController.cs").read_text(encoding="utf-8")
    plugin_src = (ROOT / "game/EtgGym/Plugin.cs").read_text(encoding="utf-8")
    tcp_src = (ROOT / "game/EtgGym/Net/TcpServer.cs").read_text(encoding="utf-8")
    arena_ok = all(s in arena_src for s in (
        "public static int RosterMode = -1;", "RosterMode == 2", "TwoKinOffsets",
        "TwoRedOffsets", "new Vector2(-3f, 6f)", "new Vector2(3f, 6f)",
        "public static bool RedShotgunEnabled;", "if (RedShotgunEnabled)"))
    plugin_ok = all(s in plugin_src for s in (
        "ArenaController.RosterMode = 2;", "ArenaController.RosterMode = -1;",
        "[S1-D] roster mode=2"))
    tcp_ok = 'Clamp(JsonInt(line, "red_shotgun", -1), -1, 3)' in tcp_src
    gate_ok = all(x in plugin_src for x in (
        "private int _lastPublishedActionSeq = int.MinValue;",
        "if (appliedSeq != _lastPublishedActionSeq || resetWaitFrames)",
        "bool resetWaitFrames = _hasLastAction && _lastAction.Reset != 0;",
        "_lastPublishedActionSeq = appliedSeq;"))
    check("csharp_source_contract", arena_ok and plugin_ok and tcp_ok and gate_ok,
          {"arena": arena_ok, "plugin": plugin_ok, "tcp": tcp_ok, "publish_gate": gate_ok})

    # 9) old evidence unchanged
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
