r"""ADR-082 stage 0 offline smoke: obs v4.1 enemy threat-forward features.

Verifies (headless, no TCP / game / training):
- dims: grid (4,64,64), scalars 19, rays 112 (draft said 116: corrected),
  K=8 history -> rays 896, scalars 184;
- enemy_eta: approaching enemy finite ETA, fleeing is inf, overlapping is 0;
- urgency ordering keeps a fast approaching enemy in slot 0 even when a dozen
  nearer slow enemies occupy the front (ADR-081 bullet lesson applied to enemies);
- damage proxy grows as HP drops (fixed 0.5/hp), and the reserved 1.0-damage
  special-projectile interface via item["damage"] works without touching C#;
- enemy_threat is finite and bounded in [0, 1];
- empty enemies / missing vx,vy / NaN inputs do not crash and do not leak NaN;
- offline (load_bot_relabel_dataset) == online (reconstruct_raw + pack_obs_v4_1)
  ray arrays are identical for real replay frames;
- wiring contracts present (obs.py / env.py / OBS_VERSIONS / pack_obs);
- old evidence SHA256 unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym import obs as obs_mod  # noqa: E402
from etg_gym.bc_data import load_bot_relabel_dataset, reconstruct_raw  # noqa: E402
from etg_gym.obs import (  # noqa: E402
    V4_BULLET_DAMAGE,
    V4_SCALAR_DIM,
    V4_1_RAYS_DIM,
    V4_1_SPECIAL_DAMAGE,
    entity_damage,
    enemy_eta,
    pack_obs,
    v4_1_enemy_rows,
)

OUT = ROOT / "artifacts" / "adr082_enemy_threat_obs_v41" / "stage0_smoke.json"
REPLAY = ROOT / "artifacts" / "adr075_obs_v3" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr081_threat_obs_v4" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr081_threat_obs_v4" / "bc_train_evidence.json",
    ROOT / "artifacts" / "adr079_history_v3" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def base_raw() -> dict[str, Any]:
    return {
        "time": 0.0,
        "player": {"x": 0.0, "y": 0.0, "hp": 3.0, "max_hp": 3.0,
                   "vx": 0.0, "vy": 0.0},
        "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                 "all": 0, "clear": 0, "sealed": False, "walls": [],
                 "enemies": []},
        "projectiles": {"items": []},
        "events": {"death_count": 0},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUT,
                        help="smoke report path (pass a fresh path to avoid overwriting evidence)")
    out_path = parser.parse_args().out
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    # 1) dims (corrected: 112 / 896, NOT the draft's 116 / 928)
    o = pack_obs(base_raw(), version="v4.1")
    check("v41_dims",
          o["grid"].shape == (4, 64, 64)
          and o["scalars"].shape == (V4_SCALAR_DIM,)
          and o["rays"].shape == (V4_1_RAYS_DIM,)
          and V4_1_RAYS_DIM == 112,
          {"grid": list(o["grid"].shape), "scalars": int(o["scalars"].shape[0]),
           "rays": int(o["rays"].shape[0]), "expect": 112})

    # 2) enemy ETA semantics
    eta_in = enemy_eta(2.0, 0.0, -1.0, 0.0, 0.0, 0.0)
    eta_out = enemy_eta(2.0, 0.0, 1.0, 0.0, 0.0, 0.0)
    eta_hit = enemy_eta(0.0, 0.0, -1.0, 0.0, 0.0, 0.0)
    check("enemy_eta_direction",
          np.isfinite(eta_in) and eta_in > 0 and np.isinf(eta_out) and eta_hit == 0.0,
          {"approaching": eta_in, "fleeing": eta_out, "overlap": eta_hit})

    # 3) urgency ordering: fast approaching enemy (farther away) must take slot 0
    raw = base_raw()
    enemies: list[dict[str, float]] = []
    for i in range(20):
        enemies.append({"x": 1.5, "y": -2.0 + i * 0.2, "vx": -0.2, "vy": 0.0})
    enemies.append({"x": 3.0, "y": 0.0, "vx": -3.0, "vy": 0.0})
    raw["room"]["enemies"] = enemies
    rows = v4_1_enemy_rows(raw, 0.0, 0.0, 3.0)
    top_idx = [r[1] for r in rows[:4]]
    fast_in = 20 in top_idx
    check("urgency_sort_keeps_fast_enemy", fast_in and top_idx[0] == 20,
          {"fastest_slot": top_idx.index(20) if fast_in else None,
           "top_urgency": [round(r[0], 3) for r in rows[:3]]})

    # 4) damage proxy grows as HP drops (through the packed rays, not just rows)
    one_enemy = base_raw(); one_enemy["room"]["enemies"] = [{"x": 2.0, "y": 0.0, "vx": -1.0, "vy": 0.0}]
    hp3_raw = dict(one_enemy)
    hp05_raw = {**one_enemy, "player": {**one_enemy["player"], "hp": 0.5}}
    ray_hp3 = float(pack_obs(hp3_raw, "v4.1")["rays"][84 + 6])
    ray_hp05 = float(pack_obs(hp05_raw, "v4.1")["rays"][84 + 6])
    r3 = v4_1_enemy_rows(hp3_raw, 0.0, 0.0, 3.0)[0][7]
    r05 = v4_1_enemy_rows(hp05_raw, 0.0, 0.0, 0.5)[0][7]
    check("damage_proxy_grows_as_hp_drops",
          ray_hp05 > ray_hp3 and r05 > r3
          and abs(r3 - (1.0 / (1.0 + 1.3)) * (0.5 / 3.0)) < 1e-4
          and abs(entity_damage({}) - V4_BULLET_DAMAGE) < 1e-6
          and abs(entity_damage({"damage": V4_1_SPECIAL_DAMAGE}) - V4_1_SPECIAL_DAMAGE) < 1e-6,
          {"ray_hp3": round(ray_hp3, 5), "ray_hp05": round(ray_hp05, 5),
           "row_hp3": round(r3, 5), "row_hp05": round(r05, 5),
           "default_damage": entity_damage({}), "special_damage": entity_damage({"damage": V4_1_SPECIAL_DAMAGE})})

    # 5) special damage field actually flows into threat (reserved, not in current training)
    special = base_raw(); special["room"]["enemies"] = [{"x": 2.0, "y": 0.0, "vx": -1.0, "vy": 0.0, "damage": 1.0}]
    special_threat = v4_1_enemy_rows(special, 0.0, 0.0, 3.0)[0][7]
    check("special_damage_reserved", abs(special_threat - r3 * 2.0) < 1e-4,
          {"normal_threat": round(r3, 5), "special_threat": round(special_threat, 5),
           "ratio": round(special_threat / r3, 3) if r3 else None})

    # 6) enemy_threat bounded; NaN / missing fields safe
    nan_raw = base_raw(); nan_raw["room"]["enemies"] = [
        {"x": float("nan"), "y": 0.0, "vx": 1.0, "vy": 0.0},
        {"x": 1.0, "y": 0.0},                       # no vx/vy
        {"vx": -1.0, "vy": 0.0},                    # no x/y
    ]
    nan_out = pack_obs(nan_raw, "v4.1")["rays"]
    check("finite_bounded_robust",
          bool(np.all(np.isfinite(nan_out))) and bool(np.all(np.abs(nan_out) <= 1.0)),
          {"finite": bool(np.all(np.isfinite(nan_out))), "max_abs": float(np.max(np.abs(nan_out)))})

    # 7) offline == online on real replay frames
    eps = load_bot_relabel_dataset(REPLAY, obs_version="v4.1")[:1]
    ep0 = eps[0]
    n = int(ep0["steps"])
    # load_bot_relabel_dataset returns packed obs; reconstruct the raw from the
    # same replay rows and pack online to assert identical arrays.
    import json as _json
    ep_file = Path(ep0["file"])
    if not ep_file.is_absolute():
        ep_file = REPLAY / str(ep0["session"]) / ep_file.name
    with ep_file.open(encoding="utf-8") as fh:
        rows = [_json.loads(line) for _, line in zip(range(n), fh)]
    mismatch = 0
    for i, row in enumerate(rows):
        online = pack_obs(reconstruct_raw(row), "v4.1")
        for key in ("rays", "scalars", "grid"):
            if not np.array_equal(online[key], ep0["obs"][key][i]):
                mismatch += 1
                break
    check("offline_eq_online", n > 100 and mismatch == 0,
          {"episodes": len(eps), "steps": n, "mismatch": mismatch,
           "rays_dim": int(ep0["obs"]["rays"].shape[1])})

    # 8) K=8 history dims (corrected: 896) and obs_space alignment regression
    import torch
    sys.path.insert(0, str(ROOT / "scripts"))
    from bc_train import make_obs_space  # noqa: E402
    from etg_gym.bc_data import flatten_episodes  # noqa: E402
    from etg_gym.history import apply_history  # noqa: E402
    from etg_gym.policies import EtgFeaturesExtractor  # noqa: E402
    from etg_gym.threat import apply_threat  # noqa: E402

    windowed = apply_history(apply_threat([ep0]), 8)[0]
    scalar_dim = int(windowed["obs"]["scalars"].shape[1])
    rays_dim = int(windowed["obs"]["rays"].shape[1])
    window_ds = flatten_episodes([windowed])
    space = make_obs_space(scalar_dim, grid_channels=4, rays_dim=rays_dim)
    extractor = EtgFeaturesExtractor(space, features_dim=256)
    with torch.no_grad():
        features = extractor({
            k: torch.as_tensor(window_ds[k][:2], dtype=torch.float32)
            for k in ("grid", "scalars", "rays")
        })
    check("history_obs_space_alignment",
          scalar_dim == 184 and rays_dim == 896 and tuple(features.shape) == (2, 256)
          and scalar_dim == int(window_ds["scalars"].shape[1])
          and rays_dim == int(window_ds["rays"].shape[1]),
          {"dataset_scalars": scalar_dim, "space_scalars": int(space.spaces["scalars"].shape[0]),
           "dataset_rays": rays_dim, "space_rays": int(space.spaces["rays"].shape[0]),
           "features": list(features.shape)})

    # 9) wiring contracts in source
    obs_src = (ROOT / "python" / "etg_gym" / "obs.py").read_text(encoding="utf-8")
    env_src = (ROOT / "python" / "etg_gym" / "env.py").read_text(encoding="utf-8")
    check("wiring",
          all(x in obs_src for x in ('"v4.1"', "V4_1_RAYS_DIM", "def entity_damage", "def enemy_eta"))
          and 'OBS_VERSIONS = ("v2", "v3", "v4", "v4.1")' in obs_src
          and 'obs_version == "v4.1"' in env_src,
          {"obs": '"v4.1"' in obs_src and "V4_1_RAYS_DIM" in obs_src,
           "env": 'obs_version == "v4.1"' in env_src})

    # 10) old evidence unchanged
    now_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_unchanged", now_hashes == old_hashes,
          {"files": len(old_hashes)})

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"checks": checks,
                                    "all_pass": all(c["pass"] for c in checks)},
                                   ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    for c in checks:
        print(("PASS" if c["pass"] else "FAIL"), c["name"],
              "" if c["pass"] else c["detail"])
    return 0 if all(c["pass"] for c in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
