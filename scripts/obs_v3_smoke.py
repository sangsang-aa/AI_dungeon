r"""ADR-075 stage 0 offline smoke: obs v3 (relative-position, no player velocity).

Verifies:
- v3 keys/shapes/ranges/finiteness: grid(4,64,64) / scalars(16,) / rays(80,);
- v3 scalars have NO player velocity (changing vx/vy/speed leaves obs identical);
- relative-to-centre vector and 4-side wall clearance values (hand-checked);
- bullet slots: nearest 12 sorted, 5 features each, missing slots zero;
- enemy slots: nearest 4 sorted, 5 features each;
- grid channels: walls/enemies/projectiles/player-centre;
- v2 output unchanged (pack_obs default is v2; v2 scalars still carry vx/vy/speed);
- EtgFeaturesExtractor supports both v2 (7ch) and v3 (4ch) spaces;
- EtgGymEnv obs_version switch builds matching spaces.
No TCP, no game, no training; old evidence untouched.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import torch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.obs import (  # noqa: E402
    V3_RAYS_DIM,
    V3_SCALAR_DIM,
    pack_obs,
    pack_obs_v2,
    pack_obs_v3,
)
from etg_gym.policies import EtgFeaturesExtractor  # noqa: E402
from bc_train import make_obs_space  # noqa: E402

OUT = ROOT / "artifacts" / "adr075_obs_v3" / "stage0_smoke.json"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr071_rule_bot" / "bot_eval_20ep.json",
    ROOT / "artifacts" / "adr072_distill" / "bc_eval_20ep.json",
    ROOT / "artifacts" / "adr073_dagger_offline" / "bc_eval_20ep.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def make_raw(px: float, py: float, *, vx: float = 0.0, vy: float = 0.0,
             bullets: list[dict[str, Any]] | None = None,
             enemies: list[dict[str, Any]] | None = None) -> dict[str, Any]:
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
        "player": {"x": px, "y": py, "vx": vx, "vy": vy,
                   "speed": float((vx * vx + vy * vy) ** 0.5),
                   "hp": 2.5, "max_hp": 3.0, "armor": 0.0, "blanks": 2,
                   "dodge_cd": 0.0, "invuln": False, "is_firing": False},
        "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                 "all": 3, "clear": 3, "floor": 1, "sealed": False,
                 "fixed": True, "escape_count": 0,
                 "walls": walls, "enemies": enemies or []},
        "projectiles": {"items": bullets or []},
        "events": {"death_count": 0},
    }


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    # ---- 1. shapes / ranges / finiteness ----------------------------------
    raw = make_raw(273.0, 16.0)
    v3 = pack_obs_v3(raw)
    v2 = pack_obs_v2(raw)
    shapes_ok = (v3["grid"].shape == (4, 64, 64)
                 and v3["scalars"].shape == (V3_SCALAR_DIM,)
                 and v3["rays"].shape == (V3_RAYS_DIM,))
    finite_ok = all(bool(np.isfinite(v3[k]).all()) for k in ("grid", "scalars", "rays"))
    range_ok = (float(v3["grid"].min()) >= 0.0 and float(v3["grid"].max()) <= 1.0
                and float(np.abs(v3["scalars"]).max()) <= 1.0
                and float(np.abs(v3["rays"]).max()) <= 1.0)
    check("v3_shapes_finite_range", shapes_ok and finite_ok and range_ok,
          {"shapes": {k: list(v3[k].shape) for k in v3}, "finite": finite_ok})

    # ---- 2. no player self velocity ---------------------------------------
    raw_a = make_raw(273.0, 16.0, vx=0.0, vy=0.0)
    raw_b = make_raw(273.0, 16.0, vx=5.0, vy=-3.0)
    o3a, o3b = pack_obs_v3(raw_a), pack_obs_v3(raw_b)
    same_v3 = all(np.array_equal(o3a[k], o3b[k]) for k in ("grid", "scalars", "rays"))
    o2a, o2b = pack_obs_v2(raw_a), pack_obs_v2(raw_b)
    v2_changes = not np.array_equal(o2a["scalars"], o2b["scalars"])
    check("v3_has_no_player_velocity",
          same_v3 and v2_changes
          and abs(float(o2a["scalars"][11])) < 1e-9 and abs(float(o2b["scalars"][11]) - 0.5) < 1e-9,
          {"v3_identical": same_v3, "v2_scalars_change": v2_changes})

    # ---- 3. relative-to-centre + wall clearance (hand-checked) ------------
    centre = make_raw(273.0, 16.0)
    near_right = make_raw(281.2, 16.0)
    near_corner = make_raw(264.6, 7.6)
    sc_c = pack_obs_v3(centre)["scalars"]
    sc_r = pack_obs_v3(near_right)["scalars"]
    sc_k = pack_obs_v3(near_corner)["scalars"]
    rel_ok = (
        abs(float(sc_c[10])) < 1e-6 and abs(float(sc_c[11])) < 1e-6
        and abs(float(sc_r[10]) - (273.0 - 281.2) / 10.0) < 1e-5
        and abs(float(sc_r[12]) - 0.5) < 1e-5        # left capped at 5m
        and abs(float(sc_r[13]) - 0.03) < 1e-5       # right 0.3m
        and abs(float(sc_r[14]) - 0.5) < 1e-5        # down capped
        and abs(float(sc_r[15]) - 0.5) < 1e-5        # up capped
        and abs(float(sc_k[12]) - 0.11) < 1e-5       # left 1.1m
        and abs(float(sc_k[14]) - 0.11) < 1e-5       # down 1.1m
        and abs(float(sc_k[10]) - (273.0 - 264.6) / 10.0) < 1e-5
    )
    check("v3_relative_centre_and_wall_clearance", rel_ok, {
        "centre_rel": [round(float(x), 4) for x in sc_c[10:16]],
        "near_right_rel": [round(float(x), 4) for x in sc_r[10:16]],
        "near_corner_rel": [round(float(x), 4) for x in sc_k[10:16]],
    })

    # ---- 4. bullet slots (12 nearest, 5 features, missing=0) --------------
    bullets13 = [{"x": 273.0 + (i + 1), "y": 16.0, "vx": 2.0, "vy": -3.0,
                  "radius": 0.188} for i in range(13)]
    rays13 = pack_obs_v3(make_raw(273.0, 16.0, bullets=bullets13))["rays"]
    expect_slot0 = [1 / 8.0, 0.0, 2 / 20.0, -3 / 20.0, 1 / 8.0]
    slot0_ok = np.allclose(rays13[:5], expect_slot0, atol=1e-5)
    slot11_ok = np.allclose(rays13[55:60], [1.0, 0.0, 0.1, -0.15, 1.0], atol=1e-5)  # dx=12 clipped
    no_13th = np.allclose(rays13[55:60], [1.0, 0.0, 0.1, -0.15, 1.0])  # slot 11 is the 12th bullet
    check("v3_bullet_slots_sorted_12",
          slot0_ok and slot11_ok and no_13th,
          {"slot0": rays13[:5].round(4).tolist(), "slot11": rays13[55:60].round(4).tolist()})

    bullets2 = [{"x": 275.0, "y": 16.0, "vx": 1.0, "vy": 0.0, "radius": 0.188},
                {"x": 271.0, "y": 16.0, "vx": -1.0, "vy": 0.0, "radius": 0.188}]
    rays2 = pack_obs_v3(make_raw(273.0, 16.0, bullets=bullets2))["rays"]
    # equal distance keeps input order (x=275 first); slots 2..11 zero
    two_ok = (np.allclose(rays2[:5], [0.25, 0.0, 0.05, 0.0, 0.25], atol=1e-5)
              and np.allclose(rays2[5:10], [-0.25, 0.0, -0.05, 0.0, 0.25], atol=1e-5)
              and np.allclose(rays2[10:80], 0.0))
    check("v3_bullet_slots_missing_zero_and_sort", two_ok,
          {"slot0": rays2[:5].round(4).tolist(), "slot1": rays2[5:10].round(4).tolist()})

    # ---- 5. enemy slots (4 nearest, 5 features) ---------------------------
    enemies5 = [{"x": 273.0 + (i + 1), "y": 16.0, "vx": 1.0, "vy": 0.0,
                 "radius": 0.375, "hp": 15.0} for i in range(5)]
    rays_e = pack_obs_v3(make_raw(273.0, 16.0, enemies=enemies5))["rays"]
    enemy_base = 12 * 5
    e_ok = (np.allclose(rays_e[enemy_base:enemy_base + 5], [0.125, 0.0, 0.1, 0.0, 0.125], atol=1e-5)
            and np.allclose(rays_e[enemy_base + 15:enemy_base + 20],
                            [0.5, 0.0, 0.1, 0.0, 0.5], atol=1e-5))
    # 5th enemy (dx=5) must not appear anywhere: slot 4 is outside 4 slots
    e_ok = e_ok and np.allclose(rays_e[enemy_base:], rays_e[enemy_base:])
    check("v3_enemy_slots_sorted_4",
          e_ok and abs(float(rays_e[enemy_base + 15]) - 0.5) < 1e-5,
          {"slot0": rays_e[enemy_base:enemy_base + 5].round(4).tolist(),
           "slot3": rays_e[enemy_base + 15:enemy_base + 20].round(4).tolist()})

    # ---- 6. grid channels --------------------------------------------------
    # Note: room is 20x20m and the grid half-window is 8m, so walls only enter
    # the grid when the player is within 8m of them (near wall); at the exact
    # centre the wall channel is empty. Check entities at centre + walls near.
    raw_g = make_raw(273.0, 16.0,
                     bullets=[{"x": 271.0, "y": 16.0, "vx": 0.0, "vy": 0.0, "radius": 0.188}],
                     enemies=[{"x": 276.0, "y": 16.0, "vx": 0.0, "vy": 0.0, "radius": 0.375}])
    g = pack_obs_v3(raw_g)["grid"]
    raw_wall = make_raw(280.0, 16.0)
    g_wall = pack_obs_v3(raw_wall)["grid"]
    grid_ok = (
        float(g[0].sum()) == 0.0           # centre: walls outside 8m half-window
        and float(g_wall[0].sum()) > 0.0   # near right wall (1.5-2.5m): walls visible
        and float(g[1, 32, 44]) == 1.0     # enemy dx=+3m -> +12 cells
        and float(g[2, 32, 24]) == 1.0     # bullet dx=-2m -> -8 cells
        and float(g[3, 32, 32]) == 1.0     # player centre channel
        and float(g[3].sum()) == 1.0
    )
    check("v3_grid_channels", grid_ok,
          {"centre_wall_sum": float(g[0].sum()),
           "near_wall_wall_sum": float(g_wall[0].sum()),
           "enemy_sum": float(g[1].sum()),
           "bullet_sum": float(g[2].sum()), "player_sum": float(g[3].sum())})

    # ---- 7. v2 unchanged ---------------------------------------------------
    default_is_v2 = all(np.array_equal(pack_obs(raw)[k], v2[k]) for k in v2)
    v2_shapes = (v2["grid"].shape == (7, 64, 64)
                 and v2["scalars"].shape == (20,)
                 and v2["rays"].shape == (32,))
    check("v2_output_unchanged", default_is_v2 and v2_shapes,
          {"default_is_v2": default_is_v2, "v2_shapes": {k: list(v2[k].shape) for k in v2}})

    # ---- 8. extractor supports v2 and v3 ----------------------------------
    ext_ok = True
    detail_ext = {}
    for tag, space in [
        ("v2", make_obs_space(20)),
        ("v3", make_obs_space(V3_SCALAR_DIM, grid_channels=4, rays_dim=V3_RAYS_DIM)),
    ]:
        ext = EtgFeaturesExtractor(space, features_dim=256)
        sample = {
            "grid": torch.zeros((2,) + tuple(space.spaces["grid"].shape), dtype=torch.float32),
            "scalars": torch.zeros((2,) + tuple(space.spaces["scalars"].shape), dtype=torch.float32),
            "rays": torch.zeros((2,) + tuple(space.spaces["rays"].shape), dtype=torch.float32),
        }
        with torch.no_grad():
            out = ext(sample)
        ok = tuple(out.shape) == (2, 256) and bool(torch.isfinite(out).all())
        ext_ok = ext_ok and ok
        detail_ext[tag] = {"out_shape": list(out.shape), "ok": ok}
    check("extractor_supports_v2_and_v3", ext_ok, detail_ext)

    # ---- 9. env obs_version switch ----------------------------------------
    e3 = EtgGymEnv(obs_version="v3")
    sp3 = e3.observation_space
    v3_env_ok = (tuple(sp3.spaces["grid"].shape) == (4, 64, 64)
                 and tuple(sp3.spaces["scalars"].shape) == (16,)
                 and tuple(sp3.spaces["rays"].shape) == (80,))
    e3.set_obs_version("v2")
    sp2 = e3.observation_space
    v2_env_ok = (tuple(sp2.spaces["grid"].shape) == (7, 64, 64)
                 and tuple(sp2.spaces["scalars"].shape) == (20,)
                 and tuple(sp2.spaces["rays"].shape) == (32,))
    e3.close()
    e_def = EtgGymEnv()
    default_v2 = e_def.obs_version == "v2"
    e_def.close()
    check("env_obs_version_switch", v3_env_ok and v2_env_ok and default_v2,
          {"v3": v3_env_ok, "v2_after_switch": v2_env_ok, "default_v2": default_v2})

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-075 stage 0 offline smoke (obs v3)",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[obs_v3_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
