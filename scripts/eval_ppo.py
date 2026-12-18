r"""S3-B 20-episode PPO evaluation (ADR-035 / S3-ppo.md section 4).

Default is the frozen S3 contract: 20 episodes = 10 deterministic + 10 sampled.
Evaluation uses the **same** env as the loaded model; it never opens a second
TCP client (SB3's EvalCallback would be kicked off by the game's single-client
server). The P2 console may still read UDP 8767 in parallel.

Preflight: if the game TCP server is not reachable, exit with a clear error
instead of creating an empty evidence file.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from stable_baselines3 import PPO
from stable_baselines3.common.monitor import Monitor

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "scripts"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.policy_probe import HEARTBEAT_PORT, PolicyProbe  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import (  # noqa: E402
    DemoAActionWrapper,
    TelemetryWrapper,
    WallEscapeActionWrapper,
)
from train_ppo import ReconnectWrapper, evaluate_same_env, resolve_device  # noqa: E402


def default_out_path(ckpt: Path, stamp: str) -> Path:
    """ADR-041 follow-up: unique output path, never a fixed evidence filename."""
    return ROOT / "artifacts" / "ppo" / f"s3_eval_{ckpt.stem}_{stamp}.json"


def probe_game(args: argparse.Namespace) -> bool:
    """Fail fast when the prepared arena / TCP server is unavailable."""
    client = EtgClient(args.host, args.port, timeout=min(args.timeout, 2.0))
    try:
        client.connect(retries=2, delay=0.25)
    except (ConnectionError, OSError) as exc:
        print(
            f"[eval_ppo] game TCP unavailable at {args.host}:{args.port}: {exc}\n"
            "[eval_ppo] start the game, select Pilot, enter 1-1 and press F4 first.",
            file=sys.stderr,
        )
        return False
    finally:
        client.close()
    return True


def build_env(args: argparse.Namespace) -> tuple[ReconnectWrapper, PolicyProbe]:
    base = EtgGymEnv(host=args.host, port=args.port, timeout=args.timeout)
    telemetry = Telemetry(enabled=not args.no_udp, port=args.udp_port,
                          run_kind="eval")
    # ADR-040: --record writes the same P1 JSONL sessions as training, so the
    # deterministic/sampled failure modes can be replayed frame by frame.
    # ADR-053: roll-ablation replays go under the ablation root, never the
    # historical artifacts/ppo/sessions tree.
    record_root = (
        Path(args.record_root).expanduser()
        if getattr(args, "record_root", None) is not None
        else ROOT / "artifacts" / "ppo" / "sessions"
    )
    recorder = SessionRecorder(
        enabled=bool(args.record),
        run_kind="eval",
        root=record_root,
        flush_every=100,
        meta={
            "stage": "S3-C-eval",
            "wrapper_semantics": "v2",
            "roll_disabled": bool(getattr(args, "no_roll", False)),
            "move_only": bool(getattr(args, "move_only", False)),  # ADR-055
            # ADR-060/061: stage 1 action-semantics A/B only.
            "wall_escape": bool(getattr(args, "wall_escape", False)),
            "threat_aware": bool(getattr(args, "threat_aware", False)),
        },
    )
    # ADR-045: same additive P3 probe as training. Inert unless telemetry is
    # on, a model is attached, and the console heartbeat is seen on 8768.
    probe = PolicyProbe(
        every=max(1, int(args.probe_every)),
        port=args.probe_port,
        enabled=not args.no_udp and int(args.probe_every) > 0,
    )
    env = TelemetryWrapper(
        WallEscapeActionWrapper(
            DemoAActionWrapper(
                base,
                roll_enabled=not args.no_roll,
                move_only=bool(getattr(args, "move_only", False)),  # ADR-055
            ),
            wall_escape=bool(getattr(args, "wall_escape", False)),  # ADR-060
            threat_aware=bool(getattr(args, "threat_aware", False)),  # ADR-061
        ),
        telemetry=telemetry, recorder=recorder,
        policy_probe=probe,
    )
    return ReconnectWrapper(Monitor(env), max_attempts=3), probe


def make_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ckpt", required=True, type=Path,
                    help="PPO checkpoint .zip to evaluate")
    ap.add_argument("--episodes", type=int, default=20,
                    help="20 by default; 10 deterministic + 10 sampled")
    ap.add_argument("--deterministic", action="store_true",
                    help="diagnostic: force every episode deterministic")
    # ADR-041 follow-up: never default to a fixed evidence filename. An earlier
    # 1-episode demo silently overwrote the v1 s3_eval_500k.json evidence.
    ap.add_argument("--out", type=Path, default=None,
                    help="output JSON; default is a unique s3_eval_<ckpt>_<timestamp>.json")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--probe-every", type=int, default=10,
                    help="ADR-045: policy probe interval in decision steps (0 disables)")
    ap.add_argument("--probe-port", type=int, default=HEARTBEAT_PORT,
                    help="ADR-045: UDP port for console-presence heartbeat")
    ap.add_argument("--no-udp", action="store_true",
                    help="disable P2 telemetry sends during evaluation")
    ap.add_argument("--record", action="store_true",
                    help="ADR-040: write per-episode JSONL under artifacts/ppo/sessions")
    ap.add_argument("--no-roll", action="store_true",
                    help="ADR-053: diagnostic A/B; force delivered roll=0 while "
                         "keeping the [9,2] policy action space loadable")
    ap.add_argument("--wall-escape", action="store_true",
                    help="ADR-060: stage 1 action-semantics A/B; geometry-only "
                         "wall-push remap, default off, reward/action space unchanged")
    ap.add_argument("--threat-aware", action="store_true",
                    help="ADR-061: rank escape directions by bullet/enemy risk; "
                         "requires --wall-escape, default off")
    ap.add_argument("--move-only", action="store_true",
                    help="ADR-055: load a structural [9,1] policy "
                         "(no roll dimension at all)")
    ap.add_argument("--record-root", type=Path, default=None,
                    help="ADR-053: override replay root (roll ablation uses "
                         "artifacts/ppo_retrain/roll_ablation/sessions)")
    ap.add_argument("--device", default="cuda",
                    help="torch device (default cuda; explicit cpu also accepted)")
    return ap


def main() -> int:
    args = make_parser().parse_args()
    if args.episodes <= 0:
        raise SystemExit("[eval_ppo] --episodes must be positive")
    if getattr(args, "threat_aware", False) and not getattr(args, "wall_escape", False):
        raise SystemExit("[eval_ppo] ADR-061: --threat-aware requires --wall-escape")
    ckpt = Path(args.ckpt).expanduser()
    if not ckpt.is_file():
        raise SystemExit(f"[eval_ppo] checkpoint not found: {ckpt}")
    if not probe_game(args):
        return 2

    # ADR-053: no-roll A/B is a diagnostic, always written to a new tree.
    # It must never overwrite the frozen 100352 baseline evidence.
    if args.no_roll and args.out is None:
        args.out = (
            ROOT / "artifacts" / "ppo_retrain" / "roll_ablation"
            / f"s3_eval_no_roll_{ckpt.stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
    if args.no_roll and args.record_root is None:
        args.record_root = (Path(args.out).expanduser().resolve().parent / "sessions")
    # ADR-055/057: a move_only [9,1] checkpoint must write into its own
    # isolated tree, never the historical [9,2] evidence paths. Derive the
    # root from the checkpoint's own directory so a new training root (e.g.
    # ppo_no_roll_1000ep_anticamp) is picked up without editing this file.
    if args.move_only and args.out is None:
        args.out = (
            ckpt.expanduser().resolve().parent
            / f"s3_eval_move_only_{ckpt.stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
    if args.move_only and args.record_root is None:
        args.record_root = (Path(args.out).expanduser().resolve().parent / "sessions")

    device = resolve_device(args.device)
    env, probe = build_env(args)
    try:
        model = PPO.load(str(ckpt), env=env, device=device, verbose=0)
        probe.attach(model)  # ADR-045: probe created before model, attach here
        result = evaluate_same_env(
            model,
            args.episodes,
            mix_deterministic=not args.deterministic,
        )
    finally:
        flow = env.stats()
        probe_stats = probe.stats()  # capture before close() drops the socket
        env.close()

    payload: dict[str, Any] = {
        "ckpt": str(ckpt),
        "wrapper_semantics": result["wrapper_semantics"],  # ADR-040: always v2
        "episode_count": result["episode_count"],
        "deterministic_count": result["deterministic_count"],
        "sampled_count": result["sampled_count"],
        "episodes": result["episodes"],
        "mean_survival_s": result["mean_survival_s"],
        "mean_reward": result["mean_reward"],
        "mean_steps": result["mean_steps"],
        "mean_damage": result["mean_damage"],
        "death_rate": result["death_rate"],
        # ADR-039: det/smp split with mean/median/min/max + entropy.
        # `mean_survival_s` above stays for the historical S3-B 30s contract.
        "det_mean_survival": result["det_mean_survival"],
        "det_median_survival": result["det_median_survival"],
        "det_min_survival": result["det_min_survival"],
        "det_max_survival": result["det_max_survival"],
        "det_move_entropy": result["det_move_entropy"],
        "smp_mean_survival": result["smp_mean_survival"],
        "smp_median_survival": result["smp_median_survival"],
        "smp_min_survival": result["smp_min_survival"],
        "smp_max_survival": result["smp_max_survival"],
        "smp_move_entropy": result["smp_move_entropy"],
        "det_smp_ratio": result["det_smp_ratio"],
        # ADR-053: additive roll A/B evidence. Diagnostic only; never a gate.
        "roll_disabled": result["roll_disabled"],
        "requested_roll_count": result["requested_roll_count"],
        "effective_roll_count": result["effective_roll_count"],
        "move_only": bool(getattr(args, "move_only", False)),  # ADR-055
        "wall_escape": bool(getattr(args, "wall_escape", False)),  # ADR-060
        "threat_aware": bool(getattr(args, "threat_aware", False)),  # ADR-061
        "diagnostic_only": bool(
            args.no_roll or getattr(args, "wall_escape", False)
        ),
        # ADR-051: arena-membership evidence + door-camping N/A basis.
        "room_escape_count": result["room_escape_count"],
        "escape_source": result["escape_source"],
        "all_episodes_fixed": result["all_episodes_fixed"],
        "door_camping_ratio": result["door_camping_ratio"],
        "door_camping_basis": result["door_camping_basis"],
        "flow": flow,
        "policy_probe": probe_stats,  # ADR-045: additive, not part of pass gate
        "nonfinite_obs_fields": flow.get("nonfinite_obs_fields", 0),
        "frozen_split": bool(
            result["episode_count"] == 20
            and result["deterministic_count"] == 10
            and result["sampled_count"] == 10
        ),
    }
    payload["pass"] = bool(
        payload["frozen_split"]
        and result["mean_survival_s"] > 30.0
        and flow["reconnects"] == 0
        and payload["nonfinite_obs_fields"] == 0
    )
    # ADR-039: S3-C performance gate (45s sampled / 30s det / ratio >= 0.75).
    # Separate field: never overwrite the historical S3-B `pass`.
    payload["s3c_pass"] = bool(
        payload["frozen_split"]
        and result["smp_mean_survival"] >= 45.0
        and result["det_mean_survival"] >= 30.0
        and result["det_smp_ratio"] >= 0.75
        # ADR-051: escape evidence must come from the additive C# field and be
        # zero across all episodes; an old DLL (unavailable) can never pass.
        and result["escape_source"] == "additive"
        and result["room_escape_count"] == 0
        and result["all_episodes_fixed"]
        and flow["reconnects"] == 0
        and payload["nonfinite_obs_fields"] == 0
    )

    if args.out is None:
        args.out = default_out_path(ckpt, datetime.now().strftime("%Y%m%d_%H%M%S"))
    out = Path(args.out).expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    print(text)
    out.write_text(text, encoding="utf-8")
    print(f"[out] wrote {out}")
    return 0 if payload["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
