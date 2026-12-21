r"""ADR-067 stage 1: behavior cloning on human teleop episodes (move-only).

- Loads all human-teleop episodes under artifacts/adr065_human_teleop/sessions
  and reconstructs the frozen Dict obs (``obs.pack_obs``) from replay rows.
- LOO 10-fold offline evaluation (train 9 episodes, validate on the held-out one).
- Final model trained on all episodes with the LOO-selected epoch count and
  saved as ``bc_policy.pt`` for ``eval_bc.py`` (20-episode frozen eval).

Offline only: no TCP, no game control, no reward/obs/action-space changes.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import random
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from torch import nn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.bc_data import (  # noqa: E402
    DEFAULT_HUMAN_CONSTANTS,
    N_ACTIONS,
    VELOCITY_SCALAR_COLS,
    add_prev_action_feature,
    classification_report,
    copy_prev_baseline,
    flatten_episodes,
    leave_one_out,
    load_bot_dataset,
    load_bot_relabel_dataset,
    load_dagger_corrections,
    load_dataset,
    majority_baseline,
    mask_velocity,
    relabel_warmup_idle,
)
from etg_gym.obs import (  # noqa: E402
    GRID_CHANNELS,
    GRID_SIZE,
    RADAR_CELLS,
    V3_GRID_CHANNELS,
    V3_RAYS_DIM,
    V3_SCALAR_DIM,
    V4_MODEL_SCALAR_DIM,
    V4_RAYS_DIM,
    V4_SCALAR_DIM,
    V4_1_RAYS_DIM,
)
from etg_gym.history import apply_history  # noqa: E402
from etg_gym.threat import apply_threat  # noqa: E402
from etg_gym.policies import EtgFeaturesExtractor  # noqa: E402

from gymnasium import spaces  # noqa: E402

SCALAR_DIM = 20
SCALAR_DIM_PREV_ACTION = 20 + N_ACTIONS  # ADR-069: + one-hot(9)
SCALARS_LOW = -1.0
SCALARS_HIGH = 1.0


def make_obs_space(
    scalar_dim: int = SCALAR_DIM,
    *,
    grid_channels: int = GRID_CHANNELS,
    rays_dim: int = RADAR_CELLS * 4,
) -> spaces.Dict:
    return spaces.Dict({
        "grid": spaces.Box(0.0, 1.0, shape=(int(grid_channels), GRID_SIZE, GRID_SIZE), dtype=np.float32),
        "scalars": spaces.Box(SCALARS_LOW, SCALARS_HIGH, shape=(int(scalar_dim),), dtype=np.float32),
        "rays": spaces.Box(-1.0, 1.0, shape=(int(rays_dim),), dtype=np.float32),
    })


class BCPolicy(nn.Module):
    """EtgFeaturesExtractor(256) + 9-way move head (ADR-067, compatible with PPO)."""

    def __init__(self, observation_space: spaces.Dict, n_actions: int = N_ACTIONS,
                 features_dim: int = 256) -> None:
        super().__init__()
        self.extractor = EtgFeaturesExtractor(observation_space, features_dim=features_dim)
        self.head = nn.Linear(features_dim, n_actions)

    def forward(self, obs: dict[str, torch.Tensor]) -> torch.Tensor:
        return self.head(self.extractor(obs))


def resolve_device(requested: str) -> torch.device:
    if requested == "cpu":
        return torch.device("cpu")
    if requested in ("cuda", "auto"):
        if torch.cuda.is_available():
            return torch.device("cuda")
        if requested == "cuda":
            raise SystemExit("[bc_train] --device cuda requested but CUDA unavailable")
        return torch.device("cpu")
    return torch.device(requested)


def batch_tensors(ds: dict[str, np.ndarray], idx: np.ndarray, device: torch.device) -> dict[str, torch.Tensor]:
    return {
        key: torch.as_tensor(ds[key][idx], dtype=torch.float32, device=device)
        for key in ("grid", "scalars", "rays")
    }


def evaluate_model(
    model: BCPolicy,
    ds: dict[str, np.ndarray],
    device: torch.device,
    batch_size: int = 512,
) -> dict[str, Any]:
    model.eval()
    preds: list[np.ndarray] = []
    with torch.no_grad():
        n = int(len(ds["actions"]))
        for start in range(0, n, batch_size):
            idx = np.arange(start, min(start + batch_size, n))
            logits = model(batch_tensors(ds, idx, device))
            preds.append(logits.argmax(dim=1).cpu().numpy())
    pred = np.concatenate(preds) if preds else np.zeros((0,), dtype=np.int64)
    return classification_report(ds["actions"], pred)


def train_model(
    observation_space: spaces.Dict,
    train_ds: dict[str, np.ndarray],
    val_ds: dict[str, np.ndarray] | None,
    *,
    device: torch.device,
    features_dim: int,
    lr: float,
    batch_size: int,
    epochs: int,
    patience: int,
    seed: int,
    class_weight: torch.Tensor | None = None,
) -> tuple[BCPolicy, dict[str, Any]]:
    """Train one BC model; early-stop on val acc when val_ds is provided."""
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)

    model = BCPolicy(observation_space, N_ACTIONS, features_dim).to(device)
    opt = torch.optim.Adam(model.parameters(), lr=lr)
    n = int(len(train_ds["actions"]))

    best_state = copy.deepcopy(model.state_dict())
    best_acc = -1.0
    best_epoch = 0
    best_val_loss = float("inf")
    no_improve = 0
    epochs_run = 0

    for epoch in range(1, epochs + 1):
        epochs_run = epoch
        model.train()
        perm = np.random.permutation(n)
        for start in range(0, n, batch_size):
            idx = perm[start:start + batch_size]
            obs = batch_tensors(train_ds, idx, device)
            y = torch.as_tensor(train_ds["actions"][idx], dtype=torch.long, device=device)
            logits = model(obs)
            loss = F.cross_entropy(logits, y, weight=class_weight)
            opt.zero_grad()
            loss.backward()
            opt.step()

        if val_ds is None:
            continue

        report = evaluate_model(model, val_ds, device)
        val_loss = float(evaluate_loss(model, val_ds, device))
        acc = float(report["accuracy"])
        improved = (acc > best_acc) or (acc == best_acc and val_loss < best_val_loss)
        if improved:
            best_acc = acc
            best_val_loss = val_loss
            best_epoch = epoch
            best_state = copy.deepcopy(model.state_dict())
            no_improve = 0
        else:
            no_improve += 1
            if no_improve >= patience:
                break

    if val_ds is not None and best_epoch > 0:
        model.load_state_dict(best_state)
        final_report = evaluate_model(model, val_ds, device)
        return model, {
            "best_epoch": int(best_epoch),
            "epochs_run": int(epochs_run),
            "val_loss": round(float(best_val_loss), 6),
            "val": final_report,
        }
    model.eval()
    return model, {"epochs_run": int(epochs_run), "val": None}


def evaluate_loss(model: BCPolicy, ds: dict[str, np.ndarray], device: torch.device) -> float:
    model.eval()
    total_loss = 0.0
    total_n = 0
    with torch.no_grad():
        n = int(len(ds["actions"]))
        for start in range(0, n, 512):
            idx = np.arange(start, min(start + 512, n))
            logits = model(batch_tensors(ds, idx, device))
            y = torch.as_tensor(ds["actions"][idx], dtype=torch.long, device=device)
            loss = F.cross_entropy(logits, y, reduction="sum")
            total_loss += float(loss.item())
            total_n += int(len(idx))
    return total_loss / max(total_n, 1)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sessions-root", type=Path,
                    default=ROOT / "artifacts" / "adr065_human_teleop" / "sessions")
    ap.add_argument("--out-dir", type=Path,
                    default=ROOT / "artifacts" / "adr067_bc")
    ap.add_argument("--epochs", type=int, default=60, help="max epochs per LOO fold")
    ap.add_argument("--patience", type=int, default=10)
    ap.add_argument("--batch-size", type=int, default=128)
    ap.add_argument("--lr", type=float, default=3e-4)
    ap.add_argument("--features-dim", type=int, default=256)
    ap.add_argument("--seed", type=int, default=20261218)
    ap.add_argument("--device", default="auto", help="auto | cuda | cpu")
    ap.add_argument("--relabel-warmup-idle", action="store_true",
                    help="ADR-068: relabel leading all-zero (warmup) steps to the "
                         "episode's first nonzero move; raw JSONL untouched")
    ap.add_argument("--prev-action-feature", action="store_true",
                    help="ADR-069: append previous-action one-hot(9) to BC scalars (20->29)")
    ap.add_argument("--idle-weight", type=float, default=1.0,
                    help="ADR-069: CE class weight for action 0 (idle); default 1.0")
    ap.add_argument("--extra-dagger-root", type=Path, default=None,
                    help="ADR-070: DAgger session root; only human_takeover rows are "
                         "appended as correction episodes (label = human_move)")
    ap.add_argument("--bot-root", type=Path, default=None,
                    help="ADR-072: rule-bot demo root (episode_*.jsonl with action=[move,0])")
    ap.add_argument("--bot-only", action="store_true",
                    help="ADR-072: distill from bot demos only (skip human sessions)")
    ap.add_argument("--mask-velocity", action="store_true",
                    help="ADR-072: zero player velocity scalars (vx, vy, speed) in BC inputs")
    ap.add_argument("--bot-relabel-root", type=Path, action="append", default=None,
                    help="ADR-073/077: on-policy replay root relabelled by RuleBot "
                         "(repeatable; DAgger aggregate states); only with --bot-only")
    ap.add_argument("--obs-version", choices=["v2", "v3", "v4", "v4.1"], default="v2",
                    help="ADR-075/081/082: observation schema (v2 archived, v3 relative, "
                         "v4 threat-forward, v4.1 enemy threat-forward)")
    ap.add_argument("--history-k", type=int, default=0,
                    help="ADR-079: stack last K vector frames (scalars/rays); 0=off, v3 only")
    args = ap.parse_args()

    if args.bot_only and args.bot_root is None:
        raise SystemExit("[bc_train] --bot-only requires --bot-root")
    if args.obs_version == "v3" and args.mask_velocity:
        raise SystemExit("[bc_train] ADR-075: --mask-velocity is v2-only; "
                         "obs v3 has no player velocity columns")
    if args.history_k < 0:
        raise SystemExit("[bc_train] --history-k must be >= 0")
    if args.history_k and args.obs_version not in ("v3", "v4", "v4.1"):
        raise SystemExit("[bc_train] ADR-079/081/082: --history-k requires --obs-version v3/v4/v4.1")
    if args.history_k and args.prev_action_feature:
        raise SystemExit("[bc_train] ADR-079: --history-k and --prev-action-feature "
                         "are mutually exclusive (ADR-069 idle lock)")
    if args.bot_only and args.obs_version == "v2" and args.mask_velocity is False:
        print("[bc_train] warning: ADR-072 bot distillation without --mask-velocity "
              "keeps the ADR-070 velocity shortcut risk", file=sys.stderr)
    obs_version = args.obs_version
    history_k = int(args.history_k)
    if obs_version in ("v4", "v4.1"):
        base_scalar_dim = V4_SCALAR_DIM
        grid_channels = V3_GRID_CHANNELS
        rays_dim = V4_1_RAYS_DIM if obs_version == "v4.1" else V4_RAYS_DIM
    elif obs_version == "v3":
        base_scalar_dim = V3_SCALAR_DIM
        grid_channels = V3_GRID_CHANNELS
        rays_dim = V3_RAYS_DIM
    else:
        base_scalar_dim = SCALAR_DIM
        grid_channels = GRID_CHANNELS
        rays_dim = RADAR_CELLS * 4
    if history_k:
        base_scalar_dim *= history_k
        rays_dim *= history_k
        print(f"[bc_train] ADR-079 history_k={history_k}: "
              f"scalars={base_scalar_dim} rays={rays_dim}")
    print(f"[bc_train] obs_version={obs_version} grid_ch={grid_channels} "
          f"base_scalar={base_scalar_dim} rays={rays_dim}")

    device = resolve_device(args.device)
    relabeled_steps = 0
    dagger_steps = 0
    dagger_episodes = 0
    bot_episodes = 0
    bot_steps = 0
    relabel_episodes = 0
    relabel_steps = 0
    if args.bot_only:
        episodes = load_bot_dataset(args.bot_root, obs_version=obs_version)
        bot_episodes = len(episodes)
        bot_steps = sum(int(ep["steps"]) for ep in episodes)
        print(f"[bc_train] ADR-072 bot-only dataset: {bot_episodes} episodes "
              f"{bot_steps} steps from {args.bot_root}")
        if args.bot_relabel_root:
            for relabel_root in args.bot_relabel_root:
                relabeled = load_bot_relabel_dataset(relabel_root, obs_version=obs_version)
                n = len(relabeled)
                s = sum(int(ep["steps"]) for ep in relabeled)
                episodes = episodes + relabeled
                relabel_episodes += n
                relabel_steps += s
                print(f"[bc_train] ADR-073/077 DAgger relabel: {n} episodes "
                      f"{s} steps from {relabel_root}")
    else:
        episodes = load_dataset(args.sessions_root, obs_version=obs_version)
        if len(episodes) < 3:
            raise SystemExit(f"[bc_train] need at least 3 human episodes, found {len(episodes)}")
        if args.relabel_warmup_idle:
            episodes, relabeled_steps = relabel_warmup_idle(episodes)
            print(f"[bc_train] ADR-068 relabeled leading warmup-idle steps: {relabeled_steps}")
        if args.extra_dagger_root is not None:
            corrections = load_dagger_corrections(args.extra_dagger_root, obs_version=obs_version)
            dagger_episodes = len(corrections)
            dagger_steps = sum(int(ep["steps"]) for ep in corrections)
            episodes = episodes + corrections
            print(f"[bc_train] ADR-070 dagger corrections: {dagger_episodes} episodes "
                  f"{dagger_steps} human-takeover steps from {args.extra_dagger_root}")
        if args.bot_root is not None:
            bot_eps = load_bot_dataset(args.bot_root, obs_version=obs_version)
            bot_episodes = len(bot_eps)
            bot_steps = sum(int(ep["steps"]) for ep in bot_eps)
            episodes = episodes + bot_eps
            print(f"[bc_train] ADR-072 bot demos appended: {bot_episodes} episodes "
                  f"{bot_steps} steps from {args.bot_root}")
    if len(episodes) < 3:
        raise SystemExit(f"[bc_train] need at least 3 episodes, found {len(episodes)}")
    if args.mask_velocity:
        episodes = mask_velocity(episodes)
        print(f"[bc_train] ADR-072 mask-velocity on: scalars {VELOCITY_SCALAR_COLS} zeroed")
    prev_action_feature = bool(args.prev_action_feature)
    if prev_action_feature:
        episodes = add_prev_action_feature(episodes)
        print(f"[bc_train] ADR-069 prev-action feature on: scalars "
              f"{base_scalar_dim}->{base_scalar_dim + N_ACTIONS}")
    if obs_version in ("v4", "v4.1"):
        episodes = apply_threat(episodes)
        print(f"[bc_train] ADR-081/082 threat tracker applied: "
              f"scalars {base_scalar_dim}->{V4_MODEL_SCALAR_DIM}")
        base_scalar_dim = V4_MODEL_SCALAR_DIM
    if history_k:
        episodes = apply_history(episodes, history_k)
        # ADR-081 fix: v4 resets base_scalar_dim to the *single-frame* 23 after
        # the history dims were computed above. Re-derive both vector widths
        # from the actual episodes so obs_space matches the tensors we train on.
        base_scalar_dim = int(episodes[0]["obs"]["scalars"].shape[1])
        rays_dim = int(episodes[0]["obs"]["rays"].shape[1])
        print(f"[bc_train] ADR-079 history windows applied: k={history_k}, "
              f"scalars={int(episodes[0]['obs']['scalars'].shape[1])}, "
              f"rays={int(episodes[0]['obs']['rays'].shape[1])}")
    actual_rays = int(episodes[0]["obs"]["rays"].shape[1])
    if actual_rays != rays_dim:
        raise RuntimeError(
            f"[bc_train] rays dim mismatch: dataset={actual_rays} obs_space={rays_dim}")
    actual_grid_channels = int(episodes[0]["obs"]["grid"].shape[1])
    if actual_grid_channels != grid_channels:
        raise RuntimeError(
            f"[bc_train] grid channels mismatch: dataset={actual_grid_channels} "
            f"obs_space={grid_channels}")
    scalar_dim = (base_scalar_dim + N_ACTIONS) if prev_action_feature else base_scalar_dim
    actual_scalar_dim = int(episodes[0]["obs"]["scalars"].shape[1])
    if actual_scalar_dim != scalar_dim:
        raise RuntimeError(
            f"[bc_train] scalars dim mismatch: dataset={actual_scalar_dim} "
            f"obs_space={scalar_dim}")
    idle_weight = float(args.idle_weight)
    class_weight = None
    if abs(idle_weight - 1.0) > 1e-9:
        class_weight = torch.ones(N_ACTIONS, dtype=torch.float32, device=device)
        class_weight[0] = idle_weight
        print(f"[bc_train] ADR-069 idle CE weight: {idle_weight}")
    all_actions = np.concatenate([ep["actions"] for ep in episodes])
    total_steps = int(all_actions.size)
    print(f"[bc_train] episodes={len(episodes)} steps={total_steps} device={device}")

    obs_space = make_obs_space(scalar_dim, grid_channels=grid_channels, rays_dim=rays_dim)
    loo_folds = leave_one_out(len(episodes))
    fold_results: list[dict[str, Any]] = []
    best_epochs: list[int] = []
    for fold_no, (train_idx, val_idx) in enumerate(loo_folds, 1):
        train_ds = flatten_episodes(episodes, train_idx)
        val_ds = flatten_episodes(episodes, [val_idx])
        model, info = train_model(
            obs_space, train_ds, val_ds,
            device=device, features_dim=args.features_dim, lr=args.lr,
            batch_size=args.batch_size, epochs=args.epochs,
            patience=args.patience, seed=args.seed + fold_no,
            class_weight=class_weight,
        )
        held = episodes[val_idx]
        fold_results.append({
            "fold": fold_no,
            "held_out": f"{held['session']}/{held['file']}",
            "steps": int(held["steps"]),
            "best_epoch": int(info["best_epoch"]),
            "epochs_run": int(info["epochs_run"]),
            "val_loss": info["val_loss"],
            "val": info["val"],
        })
        best_epochs.append(int(info["best_epoch"]))
        print(
            f"[bc_train] fold {fold_no:2d} held_out={held['file']} "
            f"best_epoch={info['best_epoch']:2d} "
            f"acc={info['val']['accuracy']:.4f} macro_f1={info['val']['macro_f1']:.4f} "
            f"non_idle_acc={info['val']['non_idle_accuracy']:.4f}"
        )

    accs = [float(f["val"]["accuracy"]) for f in fold_results]
    f1s = [float(f["val"]["macro_f1"]) for f in fold_results]
    non_idle = [float(f["val"]["non_idle_accuracy"]) for f in fold_results]
    loo_summary = {
        "folds": fold_results,
        "accuracy": {
            "mean": round(float(np.mean(accs)), 4),
            "median": round(float(np.median(accs)), 4),
            "min": round(float(np.min(accs)), 4),
            "max": round(float(np.max(accs)), 4),
        },
        "macro_f1": {
            "mean": round(float(np.mean(f1s)), 4),
            "median": round(float(np.median(f1s)), 4),
        },
        "non_idle_accuracy": {
            "mean": round(float(np.mean(non_idle)), 4),
            "median": round(float(np.median(non_idle)), 4),
        },
        "best_epochs": best_epochs,
    }
    baselines = {
        "majority_acc": majority_baseline(all_actions),
        "copy_prev_acc": copy_prev_baseline(episodes),
        "action_counts": np.bincount(all_actions, minlength=N_ACTIONS).tolist(),
    }

    final_epochs = max(1, int(round(float(np.median(best_epochs)))))
    full_ds = flatten_episodes(episodes)
    final_model, _ = train_model(
        obs_space, full_ds, None,
        device=device, features_dim=args.features_dim, lr=args.lr,
        batch_size=args.batch_size, epochs=final_epochs,
        patience=1, seed=args.seed,
        class_weight=class_weight,
    )
    final_model.eval()
    train_report = evaluate_model(final_model, full_ds, device)

    out_dir = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    model_path = out_dir / "bc_policy.pt"
    torch.save({
        "state_dict": final_model.state_dict(),
        "features_dim": int(args.features_dim),
        "n_actions": int(N_ACTIONS),
        "scalar_dim": int(scalar_dim),
        "history_k": int(history_k),
        "threat_features": bool(obs_version in ("v4", "v4.1")),
        "obs_version": obs_version,
        "grid_channels": int(grid_channels),
        "rays_dim": int(rays_dim),
        "prev_action_feature": bool(prev_action_feature),
        "idle_weight": float(idle_weight),
        "relabel_warmup_idle": bool(args.relabel_warmup_idle),
        "mask_velocity": bool(args.mask_velocity),
        "bot_only": bool(args.bot_only),
        "bot_steps": int(bot_steps),
        "bot_relabel_steps": int(relabel_steps),
        "constants": DEFAULT_HUMAN_CONSTANTS,
        "final_epochs": int(final_epochs),
        "train_steps": total_steps,
        "train_episodes": len(episodes),
        "dagger_episodes": int(dagger_episodes),
        "dagger_steps": int(dagger_steps),
        "seed": int(args.seed),
        "lr": float(args.lr),
        "batch_size": int(args.batch_size),
    }, model_path)

    evidence = {
        "stage": "ADR-067 BC stage 1 (offline)",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "device": str(device),
        "sessions_root": str(args.sessions_root),
        "obs_version": obs_version,
        "history_k": int(history_k),
        "threat_features": bool(obs_version in ("v4", "v4.1")),
        "dataset": {
            "n_episodes": len(episodes),
            "n_steps": total_steps,
            "episodes": [
                {"session": ep["session"], "file": ep["file"], "steps": int(ep["steps"])}
                for ep in episodes
            ],
            "obs_shapes": {
                "grid": list(full_ds["grid"].shape),
                "scalars": list(full_ds["scalars"].shape),
                "rays": list(full_ds["rays"].shape),
            },
            "constants": DEFAULT_HUMAN_CONSTANTS,
        },
        "baselines": baselines,
        "loo": loo_summary,
        "final_model": {
            "path": str(model_path),
            "epochs": int(final_epochs),
            "features_dim": int(args.features_dim),
            "n_params": int(sum(p.numel() for p in final_model.parameters())),
            "train_fit": train_report,
        },
        "hyper": {
            "epochs_max": int(args.epochs),
            "patience": int(args.patience),
            "batch_size": int(args.batch_size),
            "lr": float(args.lr),
            "seed": int(args.seed),
            "loss": "cross_entropy(plain)",
        },
        "data_cleaning": {
            "relabel_warmup_idle": bool(args.relabel_warmup_idle),
            "relabeled_steps": int(relabeled_steps),
            "prev_action_feature": bool(prev_action_feature),
            "history_k": int(history_k),
            "scalar_dim": int(scalar_dim),
            "idle_weight": float(idle_weight),
            "extra_dagger_root": (str(args.extra_dagger_root)
                                  if args.extra_dagger_root is not None else None),
            "dagger_episodes": int(dagger_episodes),
            "dagger_steps": int(dagger_steps),
            "bot_root": (str(args.bot_root) if args.bot_root is not None else None),
            "bot_only": bool(args.bot_only),
            "bot_episodes": int(bot_episodes),
            "bot_steps": int(bot_steps),
            "bot_relabel_roots": ([str(r) for r in args.bot_relabel_root]
                                  if args.bot_relabel_root else []),
            "bot_relabel_episodes": int(relabel_episodes),
            "bot_relabel_steps": int(relabel_steps),
            "mask_velocity": bool(args.mask_velocity),
            "masked_scalar_cols": list(VELOCITY_SCALAR_COLS) if args.mask_velocity else [],
        },
        "tcp_used": False,
        "game_control_used": False,
    }
    evidence_path = out_dir / "bc_train_evidence.json"
    evidence_path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    print(f"[bc_train] LOO acc mean={loo_summary['accuracy']['mean']} "
          f"median={loo_summary['accuracy']['median']} "
          f"macroF1={loo_summary['macro_f1']['mean']} "
          f"baseline(majority)={baselines['majority_acc']} copy_prev={baselines['copy_prev_acc']}")
    print(f"[bc_train] final model epochs={final_epochs} -> {model_path}")
    print(f"[bc_train] evidence -> {evidence_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
