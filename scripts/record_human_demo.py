r"""ADR-064 stage 0: move-only human teleop recorder.

Opens a small Pygame window, samples WASD/arrow keys at 15Hz, sends the
``[move, 0]`` policy action through the same wrapper chain used by training, and
records raw-obs-equivalent JSONL via the P1 SessionRecorder. No BC / PPO /
reward / obs / C# changes are made here.

Keys:
  Enter       start / next episode
  WASD/arrows move (including diagonals); no roll key exists
  Space       mark current episode as an aborted failure
  Esc / close  mark interrupted and stop

The game must already be in the canonical fixed arena with 8765 free.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.human_demo import (  # noqa: E402
    HumanInfoWrapper,
    build_demo_info,
    classify_episode,
    compute_gate,
    keys_to_move,
    normalize_keys,
)
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import DemoAActionWrapper, TelemetryWrapper  # noqa: E402


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--episodes", type=int, default=5,
                    help="ADR-064 gate requires exactly 5")
    ap.add_argument("--hz", type=int, default=15)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--udp", action="store_true",
                    help="optional: also emit P2 telemetry on 8767")
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--out-root", type=Path,
                    default=ROOT / "artifacts" / "adr064_human_demo" / "sessions")
    ap.add_argument("--summary", type=Path,
                    default=ROOT / "artifacts" / "adr064_human_demo" / "human_demo_summary.json")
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
                f"[record_human_demo] not in canonical fixed arena: "
                f"fixed={fixed} escape_count={escape}. "
                "Select Pilot, enter 1-1 and press F4 first.",
                file=sys.stderr,
            )
            return False
        print(f"[record_human_demo] probe ok: fixed=True escape_count=0 seq={obs.get('seq')}")
        return True
    except (ConnectionError, OSError, RuntimeError, ValueError) as exc:
        print(f"[record_human_demo] game TCP unavailable: {exc}", file=sys.stderr)
        return False
    finally:
        client.close()


def unique_path(path: Path) -> Path:
    """Never overwrite an existing human-demo summary."""
    if not path.exists():
        return path
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    return path.with_name(f"{path.stem}_{stamp}{path.suffix}")


def key_name(key: int, pygame: Any) -> str | None:
    """Normalize a pygame key id to ADR-064 pure-logic key names."""
    pairs = (
        ("up", (pygame.K_UP, getattr(pygame, "K_w", -1))),
        ("down", (pygame.K_DOWN, getattr(pygame, "K_s", -1))),
        ("left", (pygame.K_LEFT, getattr(pygame, "K_a", -1))),
        ("right", (pygame.K_RIGHT, getattr(pygame, "K_d", -1))),
    )
    for name, ids in pairs:
        if key in ids:
            return name
    return None


def make_episode_stats(
    index: int,
    info: dict[str, Any],
    start_game_time: float,
    steps: int,
    zero_move_steps: int,
    *,
    interrupted: bool = False,
    force_reason: str | None = None,
) -> dict[str, Any]:
    """Build one episode row from the last env info."""
    reason = force_reason or str(info.get("episode_reason", "running"))
    stats: dict[str, Any] = {
        "index": int(index),
        "steps": int(steps),
        "survival_s": round(max(0.0, float(info.get("game_time", 0.0)) - start_game_time), 3),
        "death_delta": int(info.get("death_delta", 0)),
        "escape_count": int(info.get("escape_count", -1)),
        "fixed": bool(info.get("fixed", False)),
        "reason": reason,
        "interrupted": bool(interrupted) or reason in {"user_abort", "tcp_error"},
        "zero_move_steps": int(zero_move_steps),
    }
    stats["outcome"] = classify_episode(stats)
    return stats


def write_summary(path: Path, payload: dict[str, Any]) -> Path:
    actual = unique_path(path)
    actual.parent.mkdir(parents=True, exist_ok=True)
    actual.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return actual


def main() -> int:
    import json

    parser = make_parser()
    args = parser.parse_args()
    if args.hz <= 0:
        raise SystemExit("[record_human_demo] --hz must be positive")
    if args.episodes <= 0:
        raise SystemExit("[record_human_demo] --episodes must be positive")

    try:
        import pygame
    except ImportError as exc:  # pragma: no cover - depends on local env
        raise SystemExit(f"[record_human_demo] pygame is required: {exc}")

    if not probe_game(args):
        return 2

    out_root = args.out_root.expanduser()
    out_root.mkdir(parents=True, exist_ok=True)
    summary_path = args.summary.expanduser()

    recorder = SessionRecorder(
        enabled=True,
        root=out_root,
        run_kind="human_demo",
        flush_every=25,
        meta={
            "stage": "ADR-064-stage0",
            "source": "human",
            "action_space": "move_only",
            "roll_forced": 0,
            "tick_hz": int(args.hz),
            "fixed_episodes": int(args.episodes),
            "success_rule": ">=3 episodes reach 60s with fixed=true, escape_count=0, death_delta=0",
            "failure_rule": ">=2 episodes end by death or aborted_failure",
        },
    )
    telemetry = Telemetry(
        enabled=bool(args.udp), port=args.udp_port, run_kind="human_demo"
    )
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout)
    human_info = HumanInfoWrapper(
        DemoAActionWrapper(base, roll_enabled=False, move_only=True)
    )
    env = TelemetryWrapper(human_info, telemetry=telemetry, recorder=recorder)

    pygame.init()
    try:
        screen = pygame.display.set_mode((760, 420))
        pygame.display.set_caption("ADR-064 human demo (move-only)")
        font = pygame.font.SysFont(None, 21)
        clock = pygame.time.Clock()
    except Exception as exc:  # pragma: no cover - headless smoke never reaches here
        env.close()
        raise SystemExit(f"[record_human_demo] pygame display failed: {exc}")

    pressed: set[str] = set()
    episodes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    phase = "ready"
    message = "Press Enter to start episode 1"
    done = False

    def draw() -> None:
        screen.fill((18, 20, 26))
        move = keys_to_move(pressed)
        lines = [
            "ADR-064 human demo - move only (roll forced 0)",
            f"Episode: {len(episodes) + 1 if current is None else current['index']} / {args.episodes}",
            f"Phase: {phase}    Message: {message}",
            f"Held: {','.join(sorted(normalize_keys(pressed))) or '-'}    Move Dir8: {move}",
        ]
        if current is not None:
            info = current.get("last_info") or {}
            lines.append(
                f"Game time: {float(info.get('game_time', 0.0)):.2f}s  "
                f"HP: {float((info.get('player') or {}).get('hp', 0.0)):.2f}  "
                f"Steps: {current['steps']}"
            )
            lines.append(
                f"fixed={info.get('fixed')} escape={info.get('escape_count')} "
                f"death_delta={info.get('death_delta')} outcome_hint={info.get('demo_outcome_hint')}"
            )
        lines.extend([
            "",
            "Enter: start / next episode",
            "WASD or arrows: move (diagonals allowed)",
            "Space: abort this episode as failure",
            "Esc or window close: mark interrupted and stop",
            "",
            "Gate: 5 episodes, >=2 failures, >=3 clean 60s successes",
        ])
        for i, line in enumerate(lines):
            screen.blit(font.render(line, True, (226, 230, 238)), (16, 14 + i * 24))
        pygame.display.flip()

    def finalize(force_reason: str | None = None) -> None:
        nonlocal current, phase, message, done
        assert current is not None
        info = current.get("last_info") or {}
        row = make_episode_stats(
            current["index"], info, current["start_game_time"], current["steps"],
            current["zero_move_steps"],
            interrupted=bool(current.get("abort_reason") in {"user_abort", "tcp_error"}),
            force_reason=force_reason,
        )
        episodes.append(row)
        message = f"Episode {row['index']}: {row['outcome']} ({row['reason']}, {row['survival_s']}s)"
        current = None
        if len(episodes) >= args.episodes:
            phase = "done"
            done = True
        else:
            phase = "episode_done"

    def start_episode() -> None:
        nonlocal current, phase, message
        obs, info = env.reset()
        current = {
            "index": len(episodes) + 1,
            "start_game_time": float(info.get("game_time", 0.0)),
            "steps": 0,
            "zero_move_steps": 0,
            "last_info": dict(info),
            "abort_reason": None,
        }
        human_info.set_extra(**build_demo_info(0, current["index"]))
        phase = "playing"
        message = "Playing..."

    try:
        while not done:
            clock.tick(args.hz)
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    if current is not None:
                        current["abort_reason"] = "user_abort"
                    done = True
                    continue
                if event.type == pygame.KEYUP:
                    name = key_name(event.key, pygame)
                    if name:
                        pressed.discard(name)
                    continue
                if event.type != pygame.KEYDOWN:
                    continue
                if event.key in (pygame.K_RETURN, getattr(pygame, "K_KP_ENTER", -1)):
                    if phase in {"ready", "episode_done"}:
                        start_episode()
                    continue
                if event.key == pygame.K_ESCAPE:
                    if current is not None and current.get("abort_reason") is None:
                        current["abort_reason"] = "user_abort"
                    done = True
                    continue
                if event.key == pygame.K_SPACE and current is not None:
                    if current.get("abort_reason") is None:
                        current["abort_reason"] = "aborted_failure"
                    continue
                name = key_name(event.key, pygame)
                if name:
                    pressed.add(name)

            if phase == "playing" and current is not None:
                move = keys_to_move(pressed)
                abort_reason = current.get("abort_reason")
                outcome_hint = "running"
                if abort_reason == "aborted_failure":
                    outcome_hint = "failure_aborted"
                elif abort_reason == "user_abort":
                    outcome_hint = "interrupted_user"
                human_info.set_extra(**build_demo_info(
                    move, current["index"], outcome_hint=outcome_hint
                ))
                try:
                    obs, reward, terminated, truncated, info = env.step([move, 0])
                except Exception as exc:
                    current["last_info"] = dict(current.get("last_info") or {})
                    current["abort_reason"] = "tcp_error"
                    message = f"TCP error: {exc}"
                    finalize(force_reason="tcp_error")
                    done = True
                    continue
                current["steps"] += 1
                current["last_info"] = dict(info)
                if move == 0:
                    current["zero_move_steps"] += 1
                if bool(terminated) or bool(truncated):
                    finalize()
                elif abort_reason is not None:
                    finalize(force_reason=abort_reason)

            draw()
    finally:
        try:
            env.close()
        finally:
            pygame.quit()

    gate = compute_gate(episodes)
    payload = {
        "stage": "ADR-064 stage 0 human teleop baseline",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "action_space": "move_only",
        "roll_forced": 0,
        "tick_hz": int(args.hz),
        "episode_target": int(args.episodes),
        "episodes": episodes,
        "gate": gate,
        "record_root": str(out_root),
        "note": "Human demo only; no BC/PPO/training. Gate pass allows BC proposal, not automatic training.",
    }
    written = write_summary(summary_path, payload)
    print(f"[record_human_demo] summary: {written}")
    print(f"[record_human_demo] gate pass={gate['pass']} successes={gate['successes']} failures={gate['failures']}")
    return 0 if gate["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
