r"""ADR-065 human teleop recorder (C#-observed input, no pygame window).

The user plays Enter the Gungeon in the game window itself (normal WASD).
The plugin (with TCP action ``human=1``) does NOT inject forced input; it
samples the real game input and publishes it as additive obs fields at 15 Hz.
This script only reads observations, records raw-obs JSONL via the P1
SessionRecorder, and advances episodes automatically on death / 60s timeout.

No BC / PPO / training / reward / obs-space changes are made here.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.human_demo import (  # noqa: E402
    HumanTeleopInfoWrapper,
    classify_episode,
    compute_gate_v2,
)
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import TelemetryWrapper  # noqa: E402


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--episodes", type=int, default=5,
                    help="ADR-065 gate requires exactly 5")
    ap.add_argument("--hz", type=int, default=15,
                    help="informational: plugin publishes obs at 15 Hz")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--udp", action="store_true",
                    help="optional: also emit P2 telemetry on 8767")
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--out-root", type=Path,
                    default=ROOT / "artifacts" / "adr065_human_teleop" / "sessions")
    ap.add_argument("--summary", type=Path,
                    default=ROOT / "artifacts" / "adr065_human_teleop" / "human_teleop_summary.json")
    ap.add_argument("--start-delay", type=float, default=0.0,
                    help="ADR-069: seconds to wait after probe before episode 1 "
                         "(lets the operator focus the game window)")
    ap.add_argument("--wait-for-input", action="store_true",
                    help="ADR-069: idle-wait (reset on death) until the operator "
                         "presses a movement key, then start episode 1 with recording")
    return ap


def probe_game(args: argparse.Namespace) -> bool:
    """Fail fast unless the game is in the canonical fixed arena."""
    client = EtgClient(args.host, args.port, timeout=min(args.timeout, 2.0))
    try:
        client.connect(retries=2, delay=0.25)
        req = client.send_action()  # zero control, not a reset
        deadline = time.monotonic() + min(args.timeout, 2.0)
        obs: dict[str, Any] | None = None
        while time.monotonic() < deadline:
            obs = client.recv_obs()
            if int(obs.get("last_action_seq", -1)) >= int(req["seq"]):
                break
        room = (obs or {}).get("room") or {}
        fixed = bool(room.get("fixed", False))
        escape = int(room.get("escape_count", -1))
        if not fixed or escape != 0:
            print(
                f"[record_human_teleop] not in canonical fixed arena: "
                f"fixed={fixed} escape_count={escape}. "
                "Select Pilot, enter 1-1 and press F4 first.",
                file=sys.stderr,
            )
            return False
        print(f"[record_human_teleop] probe ok: fixed=True escape_count=0 seq={obs.get('seq')}")
        return True
    except (ConnectionError, OSError, RuntimeError, ValueError) as exc:
        print(f"[record_human_teleop] game TCP unavailable: {exc}", file=sys.stderr)
        return False
    finally:
        client.close()


def unique_path(path: Path) -> Path:
    """Never overwrite an existing human-demo summary."""
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return path.with_name(f"{path.stem}_{stamp}{path.suffix}")


def write_summary(path: Path, payload: dict[str, Any]) -> Path:
    actual = unique_path(path)
    actual.parent.mkdir(parents=True, exist_ok=True)
    actual.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return actual


# ADR-065: F9 aborts the current episode as an ADR-064-style "aborted_failure".
# GetAsyncKeyState polls the global keyboard state; it never steals focus and
# never intercepts the key from the game window.
ABORT_VK = 0x78  # VK_F9


def abort_key_down() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.user32.GetAsyncKeyState(ABORT_VK) & 0x8000)
    except Exception:
        return False


def main() -> int:
    parser = make_parser()
    args = parser.parse_args()
    if args.episodes <= 0:
        raise SystemExit("[record_human_teleop] --episodes must be positive")

    if not probe_game(args):
        return 2

    out_root = args.out_root.expanduser()
    out_root.mkdir(parents=True, exist_ok=True)
    summary_path = args.summary.expanduser()

    recorder = SessionRecorder(
        enabled=True,
        root=out_root,
        run_kind="human_teleop",
        flush_every=25,
        meta={
            "stage": "ADR-065-human-teleop",
            "source": "human",
            "input_origin": "game_input",
            "action_space": "move_only",
            "roll_forced": 0,
            "tick_hz": int(args.hz),
            "fixed_episodes": int(args.episodes),
            "success_rule": ">=3 episodes reach 60s with fixed=true, escape_count=0, death_delta=0",
            "failure_rule": ">=2 episodes end by death",
            "human_roll_rule": "all recorded human_roll values must be 0",
            "nonzero_action_rule": "total nonzero_action_steps must be > 0",
        },
    )
    telemetry = Telemetry(
        enabled=bool(args.udp), port=args.udp_port, run_kind="human_teleop"
    )
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout)
    base.set_human_teleop(True)
    human_info = HumanTeleopInfoWrapper(base)
    env = TelemetryWrapper(human_info, telemetry=telemetry, recorder=recorder)

    if args.start_delay > 0:
        print(
            f"[record_human_teleop] starting in {args.start_delay:.0f}s - "
            "focus the game window and get ready (WASD to move)",
            flush=True,
        )
        time.sleep(float(args.start_delay))

    if args.wait_for_input:
        # ADR-069: wait until the operator is actually playing. Uses the base
        # env (no recorder yet) so idle-wait frames never pollute episode 1.
        print(
            "[record_human_teleop] waiting for first WASD input: focus the game "
            "window and press a direction to start episode 1",
            flush=True,
        )
        base.reset()
        while True:
            _, _, terminated, truncated, info = base.step([0, 0, 0, 0, 0, 0])
            if int(info.get("human_move", 0)) != 0:
                print(
                    f"[record_human_teleop] input detected (move="
                    f"{int(info.get('human_move', 0))}) - starting episode 1",
                    flush=True,
                )
                break
            if bool(terminated) or bool(truncated):
                base.reset()

    episodes: list[dict[str, Any]] = []
    aborted = False
    last_error: str | None = None
    try:
        for ep_index in range(1, int(args.episodes) + 1):
            human_info.set_episode(ep_index)
            obs, info = env.reset()
            start_game_time = float(info.get("game_time", 0.0))
            steps = 0
            zero_move_steps = 0
            nonzero_steps = 0
            roll_steps = 0
            move_dist: dict[str, int] = {}
            reason = "interrupted"
            death_delta = 0
            escape_count = int(info.get("escape_count", -1))
            fixed = bool(info.get("fixed", False))
            interrupted = False
            prev_abort = abort_key_down()
            try:
                while True:
                    obs, reward, terminated, truncated, info = env.step([0, 0, 0, 0, 0, 0])
                    if "human_move" not in info:
                        raise RuntimeError(
                            "C# obs has no human_move field: ADR-065 DLL not deployed "
                            "or human teleop negotiation was not accepted"
                        )
                    now_abort = abort_key_down()
                    if now_abort and not prev_abort:
                        reason = "aborted_failure"
                        break  # current episode = failure; continue to next episode
                    prev_abort = now_abort
                    hm = int(info.get("human_move", 0))
                    if hm:
                        nonzero_steps += 1
                        move_dist[str(hm)] = move_dist.get(str(hm), 0) + 1
                    else:
                        zero_move_steps += 1
                    if int(info.get("human_roll", 0)) != 0:
                        roll_steps += 1
                    steps += 1
                    death_delta = int(info.get("death_delta", 0))
                    escape_count = int(info.get("escape_count", -1))
                    fixed = bool(info.get("fixed", False))
                    reason = str(info.get("episode_reason", "running"))
                    if bool(terminated) or bool(truncated):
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
                print(f"[record_human_teleop] episode {ep_index} tcp error: {exc}", file=sys.stderr)

            survival_s = round(
                max(0.0, float(info.get("game_time", 0.0)) - start_game_time), 3
            )
            is_interrupted = interrupted or reason in {"user_abort", "tcp_error", "interrupted"}
            stats: dict[str, Any] = {
                "index": ep_index,
                "steps": steps,
                "survival_s": survival_s,
                "death_delta": death_delta,
                "escape_count": escape_count,
                "fixed": fixed,
                "reason": reason,
                "interrupted": is_interrupted,
                "zero_move_steps": zero_move_steps,
                "nonzero_action_steps": nonzero_steps,
                "roll_steps": roll_steps,
                "move_distribution": dict(sorted(move_dist.items(), key=lambda kv: int(kv[0]))),
                "outcome": classify_episode({
                    "reason": reason,
                    "death_delta": death_delta,
                    "escape_count": escape_count,
                    "fixed": fixed,
                    "survival_s": survival_s,
                    "interrupted": is_interrupted,
                }),
            }
            episodes.append(stats)
            print(
                f"[record_human_teleop] episode {ep_index}: {stats['outcome']} "
                f"({stats['reason']}, {stats['survival_s']}s, steps={steps}, "
                f"nonzero={nonzero_steps}, roll={roll_steps})"
            )
            if aborted:
                break
    except Exception as exc:
        last_error = str(exc)
        print(f"[record_human_teleop] error: {exc}", file=sys.stderr)
    finally:
        try:
            env.close()
        except Exception:
            pass

    gate = compute_gate_v2(episodes)
    gate["stage"] = "ADR-065 human teleop baseline"
    payload = {
        "stage": "ADR-065 human teleop baseline",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "action_space": "move_only",
        "roll_forced": 0,
        "input_origin": "game_input",
        "tick_hz": int(args.hz),
        "episode_target": int(args.episodes),
        "episodes": episodes,
        "gate": gate,
        "record_root": str(out_root),
        "note": "Human demo only; no BC/PPO/training. Gate pass allows BC proposal, not automatic training.",
    }
    if last_error:
        payload["error"] = last_error
    written = write_summary(summary_path, payload)
    print(f"[record_human_teleop] summary: {written}")
    print(
        f"[record_human_teleop] gate pass={gate['pass']} "
        f"successes={gate['successes']} failures={gate['failures']} "
        f"roll_steps={gate['roll_steps']} nonzero={gate['nonzero_action_steps']}"
    )
    return 0 if gate["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
