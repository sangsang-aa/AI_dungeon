"""ADR-067 BC data: rebuild policy observations from P1 replay rows.

The human teleop replays (``record_human_teleop.py``) are written by
``SessionRecorder`` using the compact ``telemetry.pack_step`` payload, which
does not carry every scalar field the frozen ``obs.pack_obs`` needs. This
module deterministically reconstructs the raw-obs dict from each replay row
and packs it with ``obs.pack_obs`` so BC training/validation sees the exact
same Dict observation the live policy receives.

Missing fields and the constants used to fill them were measured from one
live raw-obs probe on 2026-12-18 (see ADR-067):
  player.gun_id=89, blanks=2, keys=1, coins=0, armor=0, curse=0,
  ammo=0, max_ammo=1 (ammo/max_ammo ratio ~= 0 live), reloading=False,
  dodge_cd=0, is_firing=False, speed=hypot(vx, vy);
  room.all = room.clear = len(enemies), floor=1, sealed=len(enemies)>0.

Known approximations: replay numbers are rounded to 3 decimals (grid cells
may differ by 1 at 0.25m boundaries); ``is_firing`` cannot be recovered and
is set to False; ``room.all/clear`` use the surviving-enemy count (3 during
combat in round 1).
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .obs import pack_obs

N_ACTIONS = 9  # move-only Dir8 0..8 (ADR-055)
# ADR-072: scalar indices holding the player's own velocity (vx/10, vy/10,
# speed/10). BC masks these at train + inference time to remove the ADR-070
# "copy current velocity" shortcut; bullet velocities stay in `rays`.
VELOCITY_SCALAR_COLS: tuple[int, ...] = (11, 12, 13)
N_EPISODES_GATE = 5
MIN_SUCCESSES = 3
MAX_FAILURES = 2
BC_DET_MEDIAN_GATE_S = 30.0

# Live-observed constants (raw obs probe, 2026-12-18, ADR-067).
DEFAULT_HUMAN_CONSTANTS: dict[str, Any] = {
    "armor": 0.0,
    "blanks": 2,
    "coins": 0,
    "keys": 1,
    "curse": 0.0,
    "ammo": 0,
    "max_ammo": 1,
    "gun_id": 89,
    "reloading": False,
    "dodge_cd": 0.0,
    "is_firing": False,
    "room_floor": 1,
}


def reconstruct_raw(
    row: dict[str, Any],
    constants: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an ``obs.pack_obs``-compatible raw dict from one replay row."""
    c = dict(DEFAULT_HUMAN_CONSTANTS)
    if constants:
        c.update(constants)

    player_in = row.get("player") or {}
    vx = float(player_in.get("vx", 0.0))
    vy = float(player_in.get("vy", 0.0))
    player = {
        "x": float(player_in.get("x", 0.0)),
        "y": float(player_in.get("y", 0.0)),
        "vx": vx,
        "vy": vy,
        "hp": float(player_in.get("hp", 0.0)),
        "max_hp": float(player_in.get("max_hp", 3.0)),
        "rolling": bool(player_in.get("rolling", False)),
        "invuln": bool(player_in.get("invuln", False)),
        "speed": math.hypot(vx, vy),
        "armor": float(c["armor"]),
        "blanks": int(c["blanks"]),
        "coins": int(c["coins"]),
        "keys": int(c["keys"]),
        "curse": float(c["curse"]),
        "ammo": int(c["ammo"]),
        "max_ammo": int(c["max_ammo"]),
        "gun_id": int(c["gun_id"]),
        "reloading": bool(c["reloading"]),
        "dodge_cd": float(c["dodge_cd"]),
        "is_firing": bool(c["is_firing"]),
    }

    enemies = list(row.get("enemies") or [])
    room_in = row.get("room") or {}
    room = {
        "base_x": int(room_in.get("base_x", 0)),
        "base_y": int(room_in.get("base_y", 0)),
        "dims_x": int(room_in.get("dims_x", 0)),
        "dims_y": int(room_in.get("dims_y", 0)),
        "walls": room_in.get("walls") or [],
        "all": len(enemies),
        "clear": len(enemies),
        "floor": int(c["room_floor"]),
        "sealed": bool(enemies),
        "cleared": len(enemies) == 0,
        "room_type": "NORMAL",
        "fixed": True,
        "escape_count": 0,
        "enemies": enemies,
    }
    return {
        "time": float(row.get("t", 0.0)),
        "player": player,
        "room": room,
        "projectiles": {"items": list(row.get("projectiles") or [])},
        "events": {"death_count": 0},
    }


def reconstruct_obs(
    row: dict[str, Any],
    constants: dict[str, Any] | None = None,
    obs_version: str = "v2",
) -> dict[str, np.ndarray]:
    """Reconstructed Dict obs for one replay row (ADR-075: v2 or v3)."""
    return pack_obs(reconstruct_raw(row, constants), version=obs_version)


def episode_files(sessions_root: Path | str) -> list[Path]:
    """All episode JSONL files under ``sessions_root/*/episode_*.jsonl``."""
    root = Path(sessions_root)
    files: list[Path] = []
    for session in sorted(p for p in root.iterdir() if p.is_dir()):
        files.extend(sorted(session.glob("episode_*.jsonl")))
    return files


def load_dataset(
    sessions_root: Path | str,
    constants: dict[str, Any] | None = None,
    obs_version: str = "v2",
) -> list[dict[str, Any]]:
    """Load every human episode as obs arrays + move actions.

    Each returned episode: ``session``, ``file``, ``obs`` (dict of stacked
    ``grid/scalars/rays`` arrays), ``actions`` (int64), ``steps``.
    """
    episodes: list[dict[str, Any]] = []
    for path in episode_files(sessions_root):
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not rows:
            continue
        grids: list[np.ndarray] = []
        scalars: list[np.ndarray] = []
        rays: list[np.ndarray] = []
        actions: list[int] = []
        for row in rows:
            info = row.get("info") or {}
            if "human_move" not in info:
                raise ValueError(f"{path}: row missing info.human_move (not human teleop?)")
            obs = reconstruct_obs(row, constants, obs_version=obs_version)
            grids.append(obs["grid"])
            scalars.append(obs["scalars"])
            rays.append(obs["rays"])
            actions.append(int(info["human_move"]))
        episodes.append({
            "session": path.parent.name,
            "file": path.name,
            "steps": len(rows),
            "obs": {
                "grid": np.stack(grids).astype(np.float32),
                "scalars": np.stack(scalars).astype(np.float32),
                "rays": np.stack(rays).astype(np.float32),
            },
            "actions": np.asarray(actions, dtype=np.int64),
        })
    return episodes


def load_dagger_corrections(
    dagger_root: Path | str,
    constants: dict[str, Any] | None = None,
    obs_version: str = "v2",
) -> list[dict[str, Any]]:
    """ADR-070: human-correction rows from hybrid DAgger episodes.

    Only rows whose ``info.human_takeover`` is true are kept (label =
    ``info.human_move``); policy-controlled rows are discarded so BC is not
    reinforced on its own idle actions. One output episode per source file
    that contains at least one correction row.
    """
    episodes: list[dict[str, Any]] = []
    for path in episode_files(dagger_root):
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not rows:
            continue
        grids: list[np.ndarray] = []
        scalars: list[np.ndarray] = []
        rays: list[np.ndarray] = []
        actions: list[int] = []
        for row in rows:
            info = row.get("info") or {}
            if not info.get("human_takeover"):
                continue
            if "human_move" not in info:
                raise ValueError(f"{path}: takeover row missing info.human_move")
            obs = reconstruct_obs(row, constants, obs_version=obs_version)
            grids.append(obs["grid"])
            scalars.append(obs["scalars"])
            rays.append(obs["rays"])
            actions.append(int(info["human_move"]))
        if not actions:
            continue
        episodes.append({
            "session": path.parent.name,
            "file": path.name,
            "kind": "dagger",
            "source_steps": len(rows),
            "steps": len(actions),
            "obs": {
                "grid": np.stack(grids).astype(np.float32),
                "scalars": np.stack(scalars).astype(np.float32),
                "rays": np.stack(rays).astype(np.float32),
            },
            "actions": np.asarray(actions, dtype=np.int64),
        })
    return episodes


def mask_velocity(episodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """ADR-072: zero player-velocity scalars (vx, vy, speed) in BC inputs.

    Returns copied episode dicts; the input episodes are not mutated. Shapes
    stay unchanged (scalar_dim=20); bullet velocities remain observable via
    the packed ``rays`` (dx, dy, vx, vy of the 8 nearest projectiles).
    """
    out: list[dict[str, Any]] = []
    for ep in episodes:
        scalars = np.asarray(ep["obs"]["scalars"], dtype=np.float32).copy()
        for col in VELOCITY_SCALAR_COLS:
            if 0 <= col < scalars.shape[1]:
                scalars[:, col] = 0.0
        obs = dict(ep["obs"])
        obs["scalars"] = scalars
        new_ep = dict(ep)
        new_ep["obs"] = obs
        out.append(new_ep)
    return out


def load_bot_dataset(
    bot_root: Path | str,
    constants: dict[str, Any] | None = None,
    obs_version: str = "v2",
) -> list[dict[str, Any]]:
    """ADR-072: load rule-bot demonstration episodes as obs arrays + move labels.

    Telemetry records the post-step state alongside the action just taken.
    Pair that state with the NEXT step's action in the same episode. Never
    shift human samples or labels computed directly by the relabel teacher.
    """
    episodes: list[dict[str, Any]] = []
    for path in episode_files(bot_root):
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not rows:
            continue
        grids: list[np.ndarray] = []
        scalars: list[np.ndarray] = []
        rays: list[np.ndarray] = []
        actions: list[int] = []
        for row, following in zip(rows, rows[1:]):
            if (row.get("type", "step") != "step"
                    or following.get("type", "step") != "step"
                    or row.get("episode") != following.get("episode")
                    or (row.get("info") or {}).get("episode_reason", "running") != "running"):
                continue
            action = following.get("action")
            if (not isinstance(action, list) or len(action) != 2
                    or action[1] != 0 or type(action[0]) is not int
                    or not 0 <= action[0] < N_ACTIONS):
                raise ValueError(f"Invalid move-only rule demonstration in {path}: {action!r}")
            move = action[0]
            obs = reconstruct_obs(row, constants, obs_version=obs_version)
            grids.append(obs["grid"])
            scalars.append(obs["scalars"])
            rays.append(obs["rays"])
            actions.append(move)
        if not actions:
            continue
        episodes.append({
            "session": path.parent.name,
            "file": path.name,
            "kind": "bot",
            "steps": len(actions),
            "obs": {
                "grid": np.stack(grids).astype(np.float32),
                "scalars": np.stack(scalars).astype(np.float32),
                "rays": np.stack(rays).astype(np.float32),
            },
            "actions": np.asarray(actions, dtype=np.int64),
        })
    return episodes


def load_bot_relabel_dataset(
    replay_root: Path | str,
    constants: dict[str, Any] | None = None,
    obs_version: str = "v2",
) -> list[dict[str, Any]]:
    """ADR-073: offline DAgger relabel of on-policy replay episodes by RuleBot.

    For every replay row, reconstruct the raw-obs dict and let a fresh
    per-episode ``RuleBot`` choose the label (Dir8 move). The original
    recorded actions are ignored; the replay files are not modified.
    """
    from .rule_bot import RuleBot

    episodes: list[dict[str, Any]] = []
    for path in episode_files(replay_root):
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if not rows:
            continue
        bot = RuleBot()
        grids: list[np.ndarray] = []
        scalars: list[np.ndarray] = []
        rays: list[np.ndarray] = []
        actions: list[int] = []
        for row in rows:
            raw = reconstruct_raw(row, constants)
            move = bot.select(raw)
            obs = pack_obs(raw, version=obs_version)
            grids.append(obs["grid"])
            scalars.append(obs["scalars"])
            rays.append(obs["rays"])
            actions.append(int(move))
        if not actions:
            continue
        episodes.append({
            "session": path.parent.name,
            "file": path.name,
            "kind": "bot_relabel",
            "steps": len(actions),
            "obs": {
                "grid": np.stack(grids).astype(np.float32),
                "scalars": np.stack(scalars).astype(np.float32),
                "rays": np.stack(rays).astype(np.float32),
            },
            "actions": np.asarray(actions, dtype=np.int64),
        })
    return episodes


def relabel_warmup_idle(
    episodes: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """ADR-068: relabel leading all-zero (warmup) steps -> first nonzero move.

    Human episodes 1 and 6 open with long stretches of no input before the
    player starts operating; those frames dominate the near-spawn labels and
    teach BC "idle at spawn" (see diagnosis_warmup_idle.json). This function
    copies each episode, replaces its leading run of action 0 with the first
    nonzero action, and returns (new_episodes, changed_step_count). The raw
    JSONL files are not modified.
    """
    out: list[dict[str, Any]] = []
    changed = 0
    for ep in episodes:
        actions = np.asarray(ep["actions"], dtype=np.int64).copy()
        nz = np.flatnonzero(actions != 0)
        if len(nz) and int(nz[0]) > 0:
            first = int(actions[int(nz[0])])
            actions[: int(nz[0])] = first
            changed += int(nz[0])
        new_ep = dict(ep)
        new_ep["actions"] = actions
        out.append(new_ep)
    return out, changed


def add_prev_action_feature(
    episodes: list[dict[str, Any]],
    n_actions: int = N_ACTIONS,
) -> list[dict[str, Any]]:
    """ADR-069: append previous-action one-hot to BC scalars (20 -> 29).

    Works per episode so concatenation in ``flatten_episodes`` keeps the right
    history: step 0 gets zeros(n_actions) (no previous action), step t>0 gets
    one-hot(actions[t-1]). Input episodes/obs arrays are not mutated.
    """
    out: list[dict[str, Any]] = []
    for ep in episodes:
        actions = np.asarray(ep["actions"], dtype=np.int64)
        scalars = ep["obs"]["scalars"]
        t = int(len(actions))
        prev = np.zeros((t, n_actions), dtype=np.float32)
        if t > 1:
            prev[1:, :] = np.eye(n_actions, dtype=np.float32)[actions[:-1]]
        new_obs = dict(ep["obs"])
        new_obs["scalars"] = np.concatenate([scalars, prev], axis=1).astype(np.float32)
        new_ep = dict(ep)
        new_ep["obs"] = new_obs
        out.append(new_ep)
    return out


def leave_one_out(n_episodes: int) -> list[tuple[list[int], int]]:
    """LOO folds: (train episode indices, held-out episode index)."""
    if n_episodes < 2:
        raise ValueError("need at least 2 episodes for leave-one-out")
    return [
        ([j for j in range(n_episodes) if j != i], i)
        for i in range(n_episodes)
    ]


def flatten_episodes(
    episodes: list[dict[str, Any]],
    indices: Iterable[int] | None = None,
) -> dict[str, np.ndarray]:
    """Concatenate selected episodes into flat arrays (no episode ids kept)."""
    chosen = list(range(len(episodes))) if indices is None else list(indices)
    return {
        "grid": np.concatenate([episodes[i]["obs"]["grid"] for i in chosen], axis=0),
        "scalars": np.concatenate([episodes[i]["obs"]["scalars"] for i in chosen], axis=0),
        "rays": np.concatenate([episodes[i]["obs"]["rays"] for i in chosen], axis=0),
        "actions": np.concatenate([episodes[i]["actions"] for i in chosen], axis=0),
    }


def classification_report(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    n_classes: int = N_ACTIONS,
) -> dict[str, Any]:
    """Accuracy, macro-F1, non-idle accuracy, per-class recall, confusion."""
    y_true = np.asarray(y_true, dtype=np.int64).reshape(-1)
    y_pred = np.asarray(y_pred, dtype=np.int64).reshape(-1)
    total = int(y_true.size)
    cm = np.zeros((n_classes, n_classes), dtype=np.int64)
    for t, p in zip(y_true, y_pred):
        if 0 <= t < n_classes and 0 <= p < n_classes:
            cm[int(t), int(p)] += 1
    acc = float(np.trace(cm) / total) if total else 0.0
    recalls: dict[str, float] = {}
    f1s: list[float] = []
    supports: dict[str, int] = {}
    for c in range(n_classes):
        tp = int(cm[c, c])
        support = int(cm[c].sum())
        pred_total = int(cm[:, c].sum())
        prec = tp / pred_total if pred_total else 0.0
        rec = tp / support if support else 0.0
        f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        recalls[str(c)] = round(rec, 4)
        supports[str(c)] = support
        f1s.append(f1)
    non_idle_mask = y_true != 0
    non_idle_acc = (
        float(np.mean(y_true[non_idle_mask] == y_pred[non_idle_mask]))
        if bool(non_idle_mask.any()) else 0.0
    )
    return {
        "n": total,
        "accuracy": round(acc, 4),
        "macro_f1": round(float(np.mean(f1s)), 4),
        "non_idle_accuracy": round(non_idle_acc, 4),
        "per_class_recall": recalls,
        "per_class_support": supports,
        "confusion": cm.tolist(),
    }


def majority_baseline(actions: np.ndarray) -> float:
    """Accuracy of always predicting the most frequent action (class 0 here)."""
    acts = np.asarray(actions, dtype=np.int64).reshape(-1)
    if acts.size == 0:
        return 0.0
    counts = np.bincount(acts, minlength=N_ACTIONS)
    return round(float(counts.max() / acts.size), 4)


def copy_prev_baseline(episodes: list[dict[str, Any]]) -> float:
    """Accuracy of predicting the previous step's action in each episode."""
    correct = 0
    total = 0
    for ep in episodes:
        acts = ep["actions"]
        if len(acts) < 2:
            continue
        correct += int(np.sum(acts[1:] == acts[:-1]))
        total += int(len(acts) - 1)
    return round(float(correct / total), 4) if total else 0.0


def compute_bc_verdict(payload: dict[str, Any]) -> dict[str, Any]:
    """ADR-067 pre-registered BC gate: 20 frozen det/smp, det_median >= 30s."""
    checks = {
        "frozen_split": bool(payload.get("frozen_split", False)),
        "det_median_ge_30s": float(payload.get("det_median_survival", 0.0))
        >= BC_DET_MEDIAN_GATE_S,
        "escape_additive_zero": (
            payload.get("escape_source") == "additive"
            and int(payload.get("room_escape_count", -1)) == 0
        ),
        "all_episodes_fixed": bool(payload.get("all_episodes_fixed", False)),
        "zero_reconnects": int((payload.get("flow") or {}).get("reconnects", 1)) == 0,
        "zero_nonfinite_obs": int(payload.get("nonfinite_obs_fields", 1)) == 0,
    }
    return {"checks": checks, "pass": all(checks.values())}
