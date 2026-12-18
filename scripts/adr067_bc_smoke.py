r"""ADR-067 stage 0/1 offline smoke: BC data reconstruction + model contract.

Verifies replay->obs reconstruction, dataset loading (10 episodes), LOO split
integrity, baseline math, BC policy forward/backward and the pre-registered
verdict logic. No TCP, no game control, no training loop run.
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

from etg_gym.bc_data import (  # noqa: E402
    DEFAULT_HUMAN_CONSTANTS,
    N_ACTIONS,
    add_prev_action_feature,
    classification_report,
    compute_bc_verdict,
    copy_prev_baseline,
    flatten_episodes,
    leave_one_out,
    load_dataset,
    majority_baseline,
    reconstruct_obs,
    reconstruct_raw,
    relabel_warmup_idle,
)
from bc_train import BCPolicy, make_obs_space  # noqa: E402

OUT = ROOT / "artifacts" / "adr067_bc" / "stage0_smoke.json"
SESSIONS = ROOT / "artifacts" / "adr065_human_teleop" / "sessions"
OLD_EVIDENCE = [
    ROOT / "artifacts" / "adr065_human_teleop" / "human_teleop_summary.json",
    ROOT / "artifacts" / "adr065_human_teleop" / "stage1_probe_summary.json",
    ROOT / "artifacts" / "adr066_gate_fix" / "reevaluation.json",
    ROOT / "artifacts" / "adr062_threat_fix" / "s3_eval_20ep.json",
    ROOT / "artifacts" / "adr064_human_demo" / "stage0_live_invalid_diagnosis.json",
]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: Any) -> None:
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    old_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}

    row = {
        "t": 12.5,
        "player": {"x": 274.0, "y": 17.0, "vx": 3.0, "vy": 4.0, "hp": 2.5,
                   "max_hp": 3.0, "rolling": False, "invuln": False},
        "room": {"base_x": 263, "base_y": 6, "dims_x": 20, "dims_y": 20,
                 "walls": [[0, 0], [19, 19]]},
        "enemies": [{"x": 270.0, "y": 15.0, "vx": 0.0, "vy": 0.0, "hp": 6.0, "radius": 0.3},
                    {"x": 277.0, "y": 19.0, "vx": 0.0, "vy": 0.0, "hp": 6.0, "radius": 0.3},
                    {"x": 268.0, "y": 20.0, "vx": 0.0, "vy": 0.0, "hp": 6.0, "radius": 0.3}],
        "projectiles": [{"x": 273.0, "y": 16.5, "vx": -2.0, "vy": 0.0, "hp": 1.0, "radius": 0.1}],
        "info": {"human_move": 3},
    }
    raw = reconstruct_raw(row)
    raw_ok = (
        abs(raw["player"]["speed"] - 5.0) < 1e-9
        and raw["player"]["gun_id"] == 89
        and raw["room"]["all"] == 3
        and raw["room"]["clear"] == 3
        and raw["room"]["sealed"] is True
        and raw["room"]["floor"] == 1
        and raw["time"] == 12.5
        and len(raw["room"]["enemies"]) == 3
        and len(raw["projectiles"]["items"]) == 1
    )
    check("reconstruct_raw_fields", raw_ok, {k: raw["player"][k] for k in ("speed", "gun_id", "blanks")})

    obs = reconstruct_obs(row)
    obs_ok = (
        obs["grid"].shape == (7, 64, 64)
        and obs["scalars"].shape == (20,)
        and obs["rays"].shape == (32,)
        and np.isfinite(obs["grid"]).all()
        and np.isfinite(obs["scalars"]).all()
        and np.isfinite(obs["rays"]).all()
        and abs(float(obs["scalars"][0]) - 2.5 / 3.0) < 1e-3
    )
    check("reconstruct_obs_shape_and_values", bool(obs_ok),
          {"grid": list(obs["grid"].shape), "scalars": list(obs["scalars"].shape),
           "rays": list(obs["rays"].shape), "hp_norm": float(obs["scalars"][0])})

    episodes = load_dataset(SESSIONS)
    total_steps = sum(ep["steps"] for ep in episodes)
    actions = np.concatenate([ep["actions"] for ep in episodes])
    ds_ok = (
        len(episodes) >= 10
        and total_steps >= 8000
        and int(actions.min()) >= 0
        and int(actions.max()) < N_ACTIONS
        and all(ep["obs"]["grid"].shape[1:] == (7, 64, 64) for ep in episodes)
        and all(np.isfinite(ep["obs"]["scalars"]).all() for ep in episodes)
    )
    check("dataset_10_episodes_finite", bool(ds_ok),
          {"n_episodes": len(episodes), "n_steps": total_steps,
           "action_counts": np.bincount(actions, minlength=N_ACTIONS).tolist()})

    folds = leave_one_out(len(episodes))
    fold_ok = (
        len(folds) == len(episodes)
        and all(val not in train and len(train) == len(episodes) - 1
                for train, val in folds)
        and sorted(val for _, val in folds) == list(range(len(episodes)))
    )
    check("loo_no_leakage", fold_ok, {"folds": len(folds)})

    # ADR-068: leading warmup idle relabel contract (does not mutate inputs).
    fake_eps = [
        {"actions": np.array([0, 0, 3, 0, 5], dtype=np.int64)},
        {"actions": np.array([0, 0, 0], dtype=np.int64)},
        {"actions": np.array([7, 0, 2], dtype=np.int64)},
    ]
    relabeled, changed = relabel_warmup_idle(fake_eps)
    relabel_ok = (
        relabeled[0]["actions"].tolist() == [3, 3, 3, 0, 5]
        and relabeled[1]["actions"].tolist() == [0, 0, 0]
        and relabeled[2]["actions"].tolist() == [7, 0, 2]
        and changed == 2
        and fake_eps[0]["actions"].tolist() == [0, 0, 3, 0, 5]
    )
    check("relabel_warmup_idle", relabel_ok,
          {"changed": changed, "first": relabeled[0]["actions"].tolist()})

    # ADR-069: previous-action one-hot feature (20 -> 29) contract.
    pe = [{"actions": np.array([0, 3, 5, 0], dtype=np.int64),
           "obs": {"scalars": np.zeros((4, 20), dtype=np.float32),
                   "grid": np.zeros((4, 7, 64, 64), dtype=np.float32),
                   "rays": np.zeros((4, 32), dtype=np.float32)}}]
    pe2 = add_prev_action_feature(pe)
    sc = pe2[0]["obs"]["scalars"]
    feat_ok = (
        sc.shape == (4, 29)
        and np.allclose(sc[0, 20:], 0.0)
        and int(sc[1, 20 + 0]) == 1
        and int(sc[2, 20 + 3]) == 1
        and int(sc[3, 20 + 5]) == 1
        and float(np.abs(sc[:, 20:]).sum()) == 3.0
        and pe[0]["obs"]["scalars"].shape == (4, 20)
    )
    check("prev_action_feature", feat_ok, {"shape": list(sc.shape)})

    pol29 = BCPolicy(make_obs_space(29), n_actions=N_ACTIONS, features_dim=32)
    out29 = pol29({
        "grid": torch.zeros(2, 7, 64, 64),
        "scalars": torch.zeros(2, 29),
        "rays": torch.zeros(2, 32),
    })
    check("bc_policy_scalar29_forward", tuple(out29.shape) == (2, N_ACTIONS),
          list(out29.shape))

    maj = majority_baseline(actions)
    cp = copy_prev_baseline(episodes)
    check("baselines_in_range", 0.0 < maj < 1.0 and 0.0 < cp < 1.0,
          {"majority_acc": maj, "copy_prev_acc": cp})

    y_true = np.array([0, 0, 3, 7, 5])
    y_pred = np.array([0, 3, 3, 7, 0])
    rep = classification_report(y_true, y_pred)
    rep_ok = (
        rep["n"] == 5
        and abs(rep["accuracy"] - 0.6) < 1e-9
        and rep["per_class_recall"]["0"] == 0.5
        and rep["per_class_recall"]["3"] == 1.0
        and len(rep["confusion"]) == N_ACTIONS
    )
    check("classification_report", rep_ok, {k: rep[k] for k in ("accuracy", "macro_f1", "non_idle_accuracy")})

    torch.manual_seed(0)
    model = BCPolicy(make_obs_space(), n_actions=N_ACTIONS, features_dim=32)
    full = flatten_episodes(episodes, [0])
    idx = np.arange(8)
    batch = {k: torch.as_tensor(full[k][idx], dtype=torch.float32) for k in ("grid", "scalars", "rays")}
    logits = model(batch)
    loss = torch.nn.functional.cross_entropy(
        logits, torch.as_tensor(full["actions"][idx], dtype=torch.long)
    )
    loss.backward()
    opt = torch.optim.Adam(model.parameters(), lr=1e-3)
    before = float(model.head.weight.detach().abs().sum().item())
    opt.step()
    after = float(model.head.weight.detach().abs().sum().item())
    fwd_ok = (
        tuple(logits.shape) == (8, N_ACTIONS)
        and bool(torch.isfinite(logits).all())
        and float(loss.item()) > 0.0
        and after != before
    )
    check("bc_policy_forward_backward", fwd_ok,
          {"logits_shape": list(logits.shape), "loss": round(float(loss.item()), 4)})

    base_payload = {
        "frozen_split": True,
        "det_median_survival": 30.0,
        "escape_source": "additive",
        "room_escape_count": 0,
        "all_episodes_fixed": True,
        "flow": {"reconnects": 0},
        "nonfinite_obs_fields": 0,
    }
    verdict_pass = compute_bc_verdict(base_payload)
    verdict_fail_time = compute_bc_verdict(dict(base_payload, det_median_survival=29.9))
    verdict_fail_frozen = compute_bc_verdict(dict(base_payload, frozen_split=False))
    verdict_fail_escape = compute_bc_verdict(dict(base_payload, room_escape_count=1))
    verdict_ok = (
        verdict_pass["pass"] is True
        and verdict_fail_time["pass"] is False
        and verdict_fail_frozen["pass"] is False
        and verdict_fail_escape["pass"] is False
    )
    check("bc_verdict_logic", verdict_ok,
          {"pass": verdict_pass["pass"], "time": verdict_fail_time["checks"]["det_median_ge_30s"],
           "frozen": verdict_fail_frozen["checks"]["frozen_split"],
           "escape": verdict_fail_escape["checks"]["escape_additive_zero"]})

    eval_src = (ROOT / "scripts" / "eval_bc.py").read_text(encoding="utf-8")
    train_src = (ROOT / "scripts" / "bc_train.py").read_text(encoding="utf-8")
    scripts_ok = (
        "compute_bc_verdict" in eval_src
        and "frozen_split" in eval_src
        and "EtgFeaturesExtractor" in train_src
        and "leave_one_out" in train_src
    )
    check("train_eval_scripts_contract", scripts_ok,
          {"eval_bc": "eval_bc.py" in str(ROOT / "scripts" / "eval_bc.py"),
           "bc_train": "bc_train.py" in str(ROOT / "scripts" / "bc_train.py")})

    new_hashes = {str(p): sha256(p) for p in OLD_EVIDENCE if p.exists()}
    check("old_evidence_sha256_unchanged", old_hashes == new_hashes,
          {"count": len(old_hashes), "equal": old_hashes == new_hashes})

    result = {
        "stage": "ADR-067 stage 0/1 offline smoke",
        "pass": all(item["pass"] for item in checks),
        "checks": checks,
        "tcp_used": False,
        "game_control_used": False,
        "constants": DEFAULT_HUMAN_CONSTANTS,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"[adr067_smoke] {sum(c['pass'] for c in checks)}/{len(checks)} pass -> {OUT}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
