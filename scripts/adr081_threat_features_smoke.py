r"""ADR-081 stage 0 offline smoke: obs v4 threat-forward features.

Verifies (headless, no TCP / game / training):
- v4 single-frame obs dims: grid (4,64,64), scalars 19, rays 104;
- bullet_eta: approaching bullet has finite ETA, fleeing bullet is inf,
  overlapping is 0;
- urgency ordering keeps a fast lethal bullet in the top-12 slots even when a
  dozen slow far bullets occupy nearer positions (AiTerra ProjJson rationale);
- damage proxy = 0.5 / hp grows as HP drops;
- ThreatTracker appends 4 scalars (19 -> 23), infers a hurt from an HP drop,
  and offline apply_threat() == online per-frame push() exactly;
- hurt hotspots never cross episode boundaries (reset between episodes);
- bc_train / eval_bc / env wiring for v4 is present;
- the K=8 v4 window actually fits the extractor (train dim mismatch regression);
- old evidence SHA256 unchanged.
"""

from __future__ import annotations

import argparse
import hashlib
import io as _io
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym import obs as obs_mod  # noqa: E402
from etg_gym.bc_data import load_bot_relabel_dataset  # noqa: E402
from etg_gym.obs import (  # noqa: E402
    V4_BULLET_DAMAGE,
    V4_RAYS_DIM,
    V4_SCALAR_DIM,
    bullet_eta,
    pack_obs,
    v4_bullet_rows,
)
from etg_gym.threat import ThreatTracker, apply_threat  # noqa: E402

OUT = ROOT / "artifacts" / "adr081_threat_obs_v4" / "stage0_smoke.json"
REPLAY = ROOT / "artifacts" / "adr075_obs_v3" / "sessions" / "eval_20ep"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr079_history_v3" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr079_history_v3" / "bc_train_evidence.json",
    ROOT / "artifacts" / "adr078_dagger_v3_round3" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def base_raw() -> dict[str, Any]:
    return {
        "time": 0.0,
        "player": {"x": 0.0, "y": 0.0, "hp": 3.0, "max_hp": 3.0,
                   "vx": 0.0, "vy": 0.0},
        "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                 "all": 3, "clear": 3, "sealed": True, "walls": [],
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

    # 1) dims
    o = pack_obs(base_raw(), version="v4")
    check("v4_dims",
          o["grid"].shape == (4, 64, 64)
          and o["scalars"].shape == (V4_SCALAR_DIM,)
          and o["rays"].shape == (V4_RAYS_DIM,),
          {"grid": list(o["grid"].shape), "scalars": int(o["scalars"].shape[0]),
           "rays": int(o["rays"].shape[0])})

    # 2) ETA semantics
    eta_in = bullet_eta(2.0, 0.0, -1.0, 0.0, 0.15, 0.0, 0.0)
    eta_out = bullet_eta(2.0, 0.0, 1.0, 0.0, 0.15, 0.0, 0.0)
    eta_hit = bullet_eta(0.0, 0.0, -1.0, 0.0, 0.15, 0.0, 0.0)
    check("eta_direction",
          np.isfinite(eta_in) and eta_in > 0 and np.isinf(eta_out) and eta_hit == 0.0,
          {"approaching": eta_in, "fleeing": eta_out, "overlap": eta_hit})

    # 3) urgency ordering: fast lethal bullet must survive a crowd of slow far ones
    raw = base_raw()
    bullets = []
    # 20 slow bullets at moderate distance heading in (urgency moderate, fill slots)
    for i in range(20):
        bullets.append({"x": 1.5, "y": -2.0 + i * 0.2, "vx": -0.2, "vy": 0.0, "radius": 0.15})
    # one fast bullet farther away but arriving sooner
    bullets.append({"x": 3.0, "y": 0.0, "vx": -3.0, "vy": 0.0, "radius": 0.15})
    raw["projectiles"]["items"] = bullets
    rows = v4_bullet_rows(raw, 0.0, 0.0, 0.5 / 3.0)
    top_idx = [r[1] for r in rows[:12]]
    fastest_in = 20 in top_idx
    check("urgency_sort_keeps_lethal", fastest_in,
          {"fastest_slot": top_idx.index(20) if fastest_in else None,
           "top_urgency": [round(r[0], 3) for r in rows[:3]]})

    # 4) damage proxy grows as HP drops
    check("damage_proxy",
          abs(pack_obs(base_raw(), "v4")["scalars"][18] - V4_BULLET_DAMAGE / 3.0) < 1e-5
          and pack_obs({**base_raw(), "player": {**base_raw()["player"], "hp": 0.5}}, "v4")[
              "scalars"][18] > pack_obs(base_raw(), "v4")["scalars"][18],
          {"hp3": round(float(pack_obs(base_raw(), "v4")["scalars"][18]), 4),
           "hp05": round(float(pack_obs(
               {**base_raw(), "player": {**base_raw()["player"], "hp": 0.5}}, "v4")["scalars"][18]), 4)})

    # 5) tracker: hurt inferred from an HP drop; offline == online
    eps = load_bot_relabel_dataset(REPLAY, obs_version="v4")[:2]
    ep0 = eps[0]
    n = int(ep0["steps"])
    check("replay_v4_loaded", len(eps) == 2 and n > 100,
          {"episodes": len(eps), "steps_ep0": n,
           "scalar_dim": int(ep0["obs"]["scalars"].shape[1]),
           "rays_dim": int(ep0["obs"]["rays"].shape[1])})

    tracked = apply_threat([ep0])[0]
    online = ThreatTracker()
    mismatch = 0
    for i in range(n):
        got = online.push({
            "grid": ep0["obs"]["grid"][i],
            "scalars": ep0["obs"]["scalars"][i],
            "rays": ep0["obs"]["rays"][i],
        })
        if not np.array_equal(got["scalars"], tracked["obs"]["scalars"][i]):
            mismatch += 1
    check("offline_eq_online", mismatch == 0,
          {"steps": n, "mismatch": mismatch,
           "tracked_dim": int(tracked["obs"]["scalars"].shape[1])})

    # 6) hurt event actually detected somewhere in a real episode (hp drops exist)
    hp_seq = ep0["obs"]["scalars"][:, 0]
    drops = int(np.sum((hp_seq[:-1] - hp_seq[1:]) > 0.05))
    loss_max = float(np.max(tracked["obs"]["scalars"][:, 19]))
    check("hurt_detected", drops > 0 and loss_max > 0,
          {"hp_drops": drops, "max_hp_loss_scalar": round(loss_max, 4)})

    # 7) reset isolates episodes: fresh tracker starts with zero extra scalars
    t = ThreatTracker()
    fresh = t.push({"grid": ep0["obs"]["grid"][0],
                    "scalars": ep0["obs"]["scalars"][0],
                    "rays": ep0["obs"]["rays"][0]})["scalars"]
    check("episode_reset", np.allclose(fresh[19:], 0.0),
          {"first_extra": [round(float(x), 4) for x in fresh[19:]]})

    # 8) wiring contracts in source
    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    eval_src = (ROOT / "scripts" / "eval_bc.py").read_text(encoding="utf-8")
    env_src = (ROOT / "python" / "etg_gym" / "env.py").read_text(encoding="utf-8")
    check("wiring",
          '"v4"' in train_src and "apply_threat" in train_src
          and "threat_features" in train_src
          and "ThreatTracker" in eval_src and "threat_features" in eval_src
          and 'obs_version == "v4"' in env_src,
          {"bc_train": all(x in train_src for x in ('"v4"', "apply_threat")),
           "eval_bc": all(x in eval_src for x in ("ThreatTracker", "threat_features")),
           "env": 'obs_version == "v4"' in env_src})

    # 9) regression for the ADR-081 train crash: v4 + K=8 must produce an
    # obs_space whose vector dims equal the flattened dataset dims, and the
    # extractor must actually forward that batch.
    import torch
    sys.path.insert(0, str(ROOT / "scripts"))
    from bc_train import make_obs_space  # noqa: E402
    from etg_gym.bc_data import flatten_episodes  # noqa: E402
    from etg_gym.history import apply_history  # noqa: E402
    from etg_gym.policies import EtgFeaturesExtractor  # noqa: E402

    windowed = apply_history(apply_threat([ep0]), 8)[0]
    window_ds = flatten_episodes([windowed])
    scalar_dim = int(windowed["obs"]["scalars"].shape[1])
    rays_dim = int(windowed["obs"]["rays"].shape[1])
    space = make_obs_space(scalar_dim, grid_channels=4, rays_dim=rays_dim)
    extractor = EtgFeaturesExtractor(space, features_dim=256)
    with torch.no_grad():
        features = extractor({
            k: torch.as_tensor(window_ds[k][:2], dtype=torch.float32)
            for k in ("grid", "scalars", "rays")
        })
    check("history_obs_space_alignment",
          scalar_dim == 184 and rays_dim == 832
          and tuple(features.shape) == (2, 256)
          and scalar_dim == int(window_ds["scalars"].shape[1])
          and rays_dim == int(window_ds["rays"].shape[1])
          and tuple(window_ds["grid"].shape[1:]) == (4, 64, 64),
          {"dataset_scalars": int(window_ds["scalars"].shape[1]),
           "space_scalars": int(space.spaces["scalars"].shape[0]),
           "dataset_rays": int(window_ds["rays"].shape[1]),
           "space_rays": int(space.spaces["rays"].shape[0]),
           "features": list(features.shape)})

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
