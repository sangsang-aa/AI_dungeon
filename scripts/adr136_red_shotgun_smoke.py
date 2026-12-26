"""ADR-136 stage 0 offline smoke: red shotgun enemy roster switch.

Verifies (headless, no TCP / game / training):
- roster constants: 3 Bullet Kin + 1 red BulletShotgunMan GUID;
- default env path keeps legacy three-enemy count (synthetic no-guid frames OK,
  four enemies rejected);
- configured red roster accepts 3 Kin + 1 red in any order and rejects missing,
  wrong (blue) or extra enemies;
- strict reset wait/ack path still works with the configured red roster;
- preflight frame_ok default vs configured roster and projectile tally;
- RollArena / arena(red_shotgun=True) wires RED_SHOTGUN_ROSTER into EtgGymEnv;
- C# source contract: default-off config, GetOrLoadByGuid, spawned/cleared list,
  original three offsets unchanged;
- old evidence SHA256 unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

from etg_gym.env import (  # noqa: E402
    BULLET_KIN_GUID,
    BULLET_KIN_ROSTER,
    EtgGymEnv,
    RED_SHOTGUN_GUID,
    RED_SHOTGUN_ROSTER,
)
from scripts.adr098_preflight import frame_ok  # noqa: E402
from scripts.adr135_roll_env import arena  # noqa: E402

OUT = ROOT / "artifacts/adr136_red_shotgun/stage0_smoke.json"
BLUE_GUID = "b54d89f9e802455cbb2b8a96a31e8259"
OLD_EVIDENCE = [
    ROOT / "artifacts/adr135_short/20261224_pair8/setup.json",
    ROOT / "artifacts/adr135_short/20261224_pair8/progress.json",
    ROOT / "artifacts/adr135_landing/20261224_p01/setup.json",
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def raw_frame(guids, *, time=1.0, seq=1, shots=0, roll=False):
    shots = [dict(x=0.0, y=0.0)] * shots
    return dict(
        time=time, last_action_seq=seq, reset_ack_seq=seq, reset_ok=True,
        player=dict(x=11.25, y=11.125, hp=3, max_hp=3, invuln=False, rolling=roll),
        room=dict(fixed=True, escape_count=0,
                  enemies=[dict(guid=g, hp=15, x=float(i), y=10.0) for i, g in enumerate(guids)]),
        projectiles=dict(count=len(shots), enemy=len(shots), items=shots),
        events=dict(death_count=seq),
    )


def mock_env(expected, *frames):
    env = EtgGymEnv(strict_arena_reset=True, expected_enemy_guids=expected)
    env.client = Mock()
    env.client.recv_obs.side_effect = list(frames)
    env.client.send_action.side_effect = [dict(seq=i) for i in range(1, 8)]
    env._pack_obs = lambda raw: raw
    return env


def raises(fn, text):
    try:
        fn()
    except RuntimeError as exc:
        return text in str(exc)
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    # 1) constants
    check("roster_constants",
          BULLET_KIN_GUID == "01972dee89fc4404a5c408d50007dad5"
          and RED_SHOTGUN_GUID == "128db2f0781141bcb505d8f00f9e4d47"
          and BULLET_KIN_ROSTER == (BULLET_KIN_GUID,) * 3
          and RED_SHOTGUN_ROSTER == BULLET_KIN_ROSTER + (RED_SHOTGUN_GUID,),
          {"kin": BULLET_KIN_GUID, "red": RED_SHOTGUN_GUID, "red_roster": list(RED_SHOTGUN_ROSTER)})

    # 2) default env legacy behavior
    legacy_ok = mock_env(None, raw_frame([None] * 3))
    legacy_ok.reset()
    legacy_reject = mock_env(None, raw_frame(RED_SHOTGUN_ROSTER))
    check("default_env_legacy_three_count",
          raises(lambda: legacy_reject.reset(), "Invalid fixed arena start")
          and legacy_ok.expected_enemy_guids is None,
          {"three_passed": True, "four_rejected": True})

    # 3) configured red roster accepts 4 enemies in any order
    orders = [
        [BULLET_KIN_GUID] * 3 + [RED_SHOTGUN_GUID],
        [RED_SHOTGUN_GUID, BULLET_KIN_GUID, BULLET_KIN_GUID, BULLET_KIN_GUID],
    ]
    accepted = []
    for guids in orders:
        env = mock_env(RED_SHOTGUN_ROSTER, raw_frame(guids))
        raw, info = env.reset()
        accepted.append(len(raw["room"]["enemies"]) == 4 and info["reset_wait_s"] == 0.
                        and env.client.send_action.call_count == 1)
    check("red_roster_accepts_four_any_order", all(accepted) and len(accepted) == 2,
          {"orders": len(orders), "accepted": accepted})

    # 4) wrong compositions rejected
    bad_sets = {
        "missing_red": [BULLET_KIN_GUID] * 3,
        "blue_instead_of_red": [BULLET_KIN_GUID] * 3 + [BLUE_GUID],
        "two_red": [BULLET_KIN_GUID, BULLET_KIN_GUID, RED_SHOTGUN_GUID, RED_SHOTGUN_GUID],
        "extra_kin": [BULLET_KIN_GUID] * 4,
        "five_enemies": [BULLET_KIN_GUID] * 3 + [RED_SHOTGUN_GUID, BULLET_KIN_GUID],
        "missing_guid": [BULLET_KIN_GUID] * 3 + [""],
    }
    rejected = {}
    for name, guids in bad_sets.items():
        env = mock_env(RED_SHOTGUN_ROSTER, raw_frame(guids))
        rejected[name] = raises(env.reset, "Invalid fixed arena start")
    check("red_roster_rejects_wrong_composition",
          all(rejected.values()) and len(rejected) == len(bad_sets), rejected)

    # 5) configured roster + reset wait path (rolling residue waits, one more reset)
    env = mock_env(
        RED_SHOTGUN_ROSTER,
        raw_frame(RED_SHOTGUN_ROSTER, time=1.0, seq=1, roll=True),
        raw_frame(RED_SHOTGUN_ROSTER, time=1.1, seq=1, roll=False),
        raw_frame(RED_SHOTGUN_ROSTER, time=2.0, seq=2),
    )
    raw, info = env.reset()
    check("reset_wait_preserved_with_red_roster",
          abs(info["reset_wait_s"] - 0.1) < 1e-9 and env.client.send_action.call_count == 2
          and raw["reset_ack_seq"] == 2 and len(raw["room"]["enemies"]) == 4,
          {"reset_wait_s": info["reset_wait_s"], "sends": env.client.send_action.call_count})

    # 6) preflight frame_ok default vs configured
    raw_red = raw_frame(RED_SHOTGUN_ROSTER)
    default_rejects_four = raises(lambda: frame_ok(raw_red), "Unexpected enemy")
    frame_ok(raw_frame([None] * 3))  # legacy default still accepts 3
    frame_ok(raw_red, expected_enemy_guids=RED_SHOTGUN_ROSTER)
    bad_frame_rejects = all(
        raises(lambda guids=guids: frame_ok(raw_frame(guids), expected_enemy_guids=RED_SHOTGUN_ROSTER),
               "Unexpected enemy roster")
        for guids in (BULLET_KIN_ROSTER, [BULLET_KIN_GUID] * 3 + [BLUE_GUID])
    )
    raw_bad_tally = raw_frame(RED_SHOTGUN_ROSTER)
    raw_bad_tally["projectiles"]["enemy"] = 1
    tally_rejects = raises(
        lambda: frame_ok(raw_bad_tally, expected_enemy_guids=RED_SHOTGUN_ROSTER),
        "Unexpected enemy or projectile count")
    check("preflight_frame_ok_roster",
          default_rejects_four and bad_frame_rejects and tally_rejects,
          {"default_rejects_four": default_rejects_four, "bad_roster_rejected": bad_frame_rejects,
           "tally_rejected": tally_rejects})

    # 7) RollArena / arena wiring
    client = Mock()
    default_env = arena(client=client)
    red_env = arena(client=client, red_shotgun=True)
    check("roll_arena_roster_wiring",
          default_env.unwrapped.base.expected_enemy_guids is None
          and red_env.unwrapped.base.expected_enemy_guids == RED_SHOTGUN_ROSTER,
          {"default": default_env.unwrapped.base.expected_enemy_guids,
           "red": list(red_env.unwrapped.base.expected_enemy_guids)})

    # 8) C# source contract (stage 0 switch, default off)
    arena_src = (ROOT / "game/EtgGym/Arena/ArenaController.cs").read_text(encoding="utf-8")
    plugin_src = (ROOT / "game/EtgGym/Plugin.cs").read_text(encoding="utf-8")
    arena_contract = all(s in arena_src for s in (
        'RedShotgunGuid = "128db2f0781141bcb505d8f00f9e4d47"',
        'RedShotgunPrefab = "BulletShotgunMan"',
        "public static bool RedShotgunEnabled;",
        "RedShotgunOffset = new Vector2(0f, 6f);",
        "EnemyDatabase.GetOrLoadByGuid(RedShotgunGuid)",
        "Spawned.Add(redActor);",
        "if (RedShotgunEnabled)",
        "new Vector2(-3f, 3f)", "new Vector2(0f, 4f)", "new Vector2(3f, 3f)",
    ))
    plugin_contract = all(s in plugin_src for s in (
        'Config.Bind("Training", "RedShotgunEnemy", false',
        "ArenaController.RedShotgunEnabled = redShotgunEnemy;",
    ))
    check("csharp_source_contract", arena_contract and plugin_contract,
          {"arena": arena_contract, "plugin": plugin_contract})

    # 9) old evidence unchanged by this offline smoke
    now_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_unchanged", now_hashes == old_hashes, {"files": len(old_hashes)})

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"checks": checks,
                                    "all_pass": all(c["pass"] for c in checks)},
                                   ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for c in checks:
        print(("PASS" if c["pass"] else "FAIL"), c["name"])
    print(f"all_pass={all(c['pass'] for c in checks)} ({sum(c['pass'] for c in checks)}/{len(checks)})")
    return 0 if all(c["pass"] for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
