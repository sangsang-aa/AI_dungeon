r"""ADR-070 DAgger runner: BC drives, human WASD overrides, corrections recorded.

The C# plugin (``human=1 & takeover=1``) applies the BC TCP action whenever the
human is not pressing a move key; any frame where the human presses WASD
releases forced input immediately and the real game input drives the player.
Release restores the last BC action.

This script:
- loads a BC checkpoint (default ADR-068 ``bc_policy.pt``, scalar_dim=20);
- steps the BC policy deterministically at 15 Hz (``[move, 0]`` move-only);
- records raw-obs JSONL via the P1 SessionRecorder (TelemetryWrapper labels
  human-takeover rows with the observed human move and keeps the policy action
  on policy-controlled rows; ``info.human_takeover`` marks the source);
- auto-advances episodes on death / 60 s timeout; writes a summary JSON.

No training / reward / obs-space / action-space changes are made here.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper, TelemetryWrapper  # noqa: E402

from bc_train import resolve_device  # noqa: E402
from eval_bc import act, load_policy  # noqa: E402
from eval_ppo import probe_game  # noqa: E402
from train_ppo import MAX_EVAL_STEPS  # noqa: E402


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ckpt", type=Path,
                    default=ROOT / "artifacts" / "adr068_bc_relabel" / "bc_policy.pt",
                    help="BC checkpoint used to drive the character")
    ap.add_argument("--episodes", type=int, default=6)
    ap.add_argument("--hz", type=int, default=15)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--out-root", type=Path,
                    default=ROOT / "artifacts" / "adr070_dagger" / "sessions")
    ap.add_argument("--run-name", default="round1",
                    help="sub-directory under --out-root for this session")
    ap.add_argument("--summary", type=Path,
                    default=ROOT / "artifacts" / "adr070_dagger" / "summary_round1.json")
    ap.add_argument("--start-delay", type=float, default=3.0,
                    help="seconds after probe before episode 1 (focus the game window)")
    ap.add_argument("--device", default="auto", help="auto | cuda | cpu")
    return ap


def unique_path(path: Path) -> Path:
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return path.with_name(f"{path.stem}_{stamp}{path.suffix}")


def write_summary(path: Path, payload: dict[str, Any]) -> Path:
    actual = unique_path(path)
    actual.parent.mkdir(parents=True, exist_ok=True)
    actual.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    return actual


def main() -> int:
    args = make_parser().parse_args()
    if args.episodes <= 0:
        raise SystemExit("[run_dagger] --episodes must be positive")
    ckpt = args.ckpt.expanduser()
    if not ckpt.is_file():
        raise SystemExit(f"[run_dagger] checkpoint not found: {ckpt}")
    if not probe_game(args):
        return 2

    device = resolve_device(args.device)
    model, model_meta = load_policy(ckpt, device)
    if bool(model_meta.get("prev_action_feature", False)):
        raise SystemExit("[run_dagger] ADR-069 prev-action checkpoints are not "
                         "supported here; use an ADR-067/068/070 ckpt (scalar_dim=20)")

    out_root = args.out_root.expanduser() / args.run_name
    out_root.mkdir(parents=True, exist_ok=True)
    recorder = SessionRecorder(
        enabled=True,
        root=out_root,
        run_kind="dagger",
        flush_every=25,
        meta={
            "stage": "ADR-070-dagger",
            "source": "dagger_hybrid",
            "action_space": "move_only",
            "roll_forced": 0,
            "driver": "bc_deterministic",
            "ckpt": str(ckpt),
            "fixed_episodes": int(args.episodes),
            "tick_hz": int(args.hz),
            "takeover_rule": "human move input overrides BC per frame; release resumes BC",
        },
    )
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout)
    base.set_human_teleop(True, takeover=True)
    env = TelemetryWrapper(
        DemoAActionWrapper(base, roll_enabled=False, move_only=True),
        telemetry=Telemetry(enabled=False),
        recorder=recorder,
    )

    if args.start_delay > 0:
        print(
            f"[run_dagger] BC drives; press WASD in the game window to take over "
            f"(release to resume). Starting in {args.start_delay:.0f}s...",
            flush=True,
        )
        time.sleep(float(args.start_delay))

    episodes: list[dict[str, Any]] = []
    aborted = False
    last_error: str | None = None
    try:
        for ep_index in range(1, int(args.episodes) + 1):
            obs, info = env.reset()
            if ep_index == 1 and "human_takeover" not in info:
                raise RuntimeError(
                    "C# obs has no human.takeover field: ADR-070 DLL not deployed "
                    "or hybrid takeover negotiation was not accepted"
                )
            start_game_time = float(info.get("game_time", 0.0))
            steps = 0
            takeover_steps = 0
            bc_steps = 0
            roll_steps = 0
            move_dist: dict[str, int] = {}
            takeover_move_dist: dict[str, int] = {}
            reason = "step_cap"
            death_delta = 0
            escape_count = int(info.get("escape_count", -1))
            arena_fixed = bool(info.get("fixed", False))
            interrupted = False
            try:
                for _ in range(MAX_EVAL_STEPS):
                    move = act(model, obs, True, device)
                    obs, reward, terminated, truncated, info = env.step(
                        np.array([move, 0], dtype=np.int64)
                    )
                    steps += 1
                    take = bool(info.get("human_takeover", False))
                    hm = int(info.get("human_move", 0)) if take else move
                    if take:
                        takeover_steps += 1
                        takeover_move_dist[str(hm)] = takeover_move_dist.get(str(hm), 0) + 1
                    else:
                        bc_steps += 1
                    move_dist[str(hm)] = move_dist.get(str(hm), 0) + 1
                    if int(info.get("human_roll", 0)) != 0:
                        roll_steps += 1
                    death_delta = int(info.get("death_delta", 0))
                    if "escape_count" in info:
                        escape_count = int(info.get("escape_count", -1))
                        arena_fixed = bool(info.get("fixed", False))
                    if bool(terminated) or bool(truncated):
                        reason = str(info.get("episode_reason", "done"))
                        break
            except KeyboardInterrupt:
                interrupted = True
                reason = "interrupted"
                aborted = True
            except Exception as exc:
                interrupted = True
                reason = "tcp_error"
                aborted = True
                last_error = str(exc)
                print(f"[run_dagger] episode {ep_index} error: {exc}", file=sys.stderr)

            survival_s = round(
                max(0.0, float(info.get("game_time", 0.0)) - start_game_time), 3
            )
            stats: dict[str, Any] = {
                "index": ep_index,
                "steps": steps,
                "survival_s": survival_s,
                "reason": reason,
                "interrupted": interrupted or reason in {"user_abort", "tcp_error", "interrupted"},
                "death_delta": death_delta,
                "escape_count": escape_count,
                "fixed": arena_fixed,
                "takeover_steps": takeover_steps,
                "bc_steps": bc_steps,
                "takeover_fraction": round(
                    takeover_steps / max(steps, 1), 4
                ),
                "roll_steps": roll_steps,
                "move_distribution": dict(sorted(move_dist.items(), key=lambda kv: int(kv[0]))),
                "takeover_move_distribution": dict(
                    sorted(takeover_move_dist.items(), key=lambda kv: int(kv[0]))
                ),
            }
            episodes.append(stats)
            print(
                f"[run_dagger] episode {ep_index}: {reason} {survival_s}s "
                f"steps={steps} takeover={takeover_steps} bc={bc_steps} roll={roll_steps}",
                flush=True,
            )
            if aborted:
                break
    except Exception as exc:
        last_error = str(exc)
        print(f"[run_dagger] error: {exc}", file=sys.stderr)
    finally:
        try:
            env.close()
        except Exception:
            pass

    total_steps = sum(int(e["steps"]) for e in episodes)
    total_takeover = sum(int(e["takeover_steps"]) for e in episodes)
    payload: dict[str, Any] = {
        "stage": "ADR-070 DAgger hybrid takeover round",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "ckpt": str(ckpt),
        "model_meta": {k: model_meta.get(k) for k in (
            "final_epochs", "train_steps", "train_episodes", "features_dim",
            "scalar_dim", "prev_action_feature", "idle_weight", "relabel_warmup_idle",
        )},
        "action_space": "move_only",
        "roll_forced": 0,
        "episode_target": int(args.episodes),
        "episodes": episodes,
        "total_steps": total_steps,
        "total_takeover_steps": total_takeover,
        "total_bc_steps": total_steps - total_takeover,
        "takeover_fraction": round(total_takeover / max(total_steps, 1), 4),
        "total_roll_steps": sum(int(e["roll_steps"]) for e in episodes),
        "record_root": str(out_root),
        "note": "DAgger corrections only; no training here. Training consumes "
                "human_takeover rows via bc_train.py --extra-dagger-root.",
    }
    if last_error:
        payload["error"] = last_error
    written = write_summary(args.summary.expanduser(), payload)
    print(f"[run_dagger] summary: {written}")
    print(
        f"[run_dagger] episodes={len(episodes)} steps={total_steps} "
        f"takeover={total_takeover} ({payload['takeover_fraction']:.1%}) "
        f"roll={payload['total_roll_steps']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
