r"""Launch the S2.5 console (P2/P3 monitor + ADR-049 P4 controls).

Reads telemetry on 127.0.0.1:8767 (UDP) and renders a 1600x900 dot map,
metrics and policy panels. P4 can start/stop its OWN training child via a
run-scoped stop flag; it never connects to TCP 8765 and never controls a
process it did not start.

Run:
    .venv\Scripts\python.exe .\scripts\console.py
    .venv\Scripts\python.exe .\scripts\console.py --port 8767 --fps 30

A second instance that cannot bind the port prints a readable error and exits
with code 2 (frozen in 5.1; no instance guard / autoselect).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8767)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--probe-port", type=int, default=None,
                    help="ADR-045 heartbeat port for the P3 policy probe")
    ap.add_argument("--window-pos", default=None,
                    help="SDL_VIDEO_WINDOW_POS value, e.g. '1920,0' for a second monitor")
    ap.add_argument("--ckpt-root", default=None,
                    help="ADR-049: checkpoint root for the P4 model list")
    ap.add_argument("--run-root", default=None,
                    help="ADR-049: root for per-run stop.flag / train.log")
    ap.add_argument("--stop-timeout", type=float, default=30.0,
                    help="ADR-049: seconds before force-killing our own child")
    args = ap.parse_args()

    if args.window_pos:
        os.environ.setdefault("SDL_VIDEO_WINDOW_POS", args.window_pos)

    from console.app import ConsoleApp
    from console.process import TrainingProcess
    from console.replay import ReplayController
    from console.ui import set_dpi_awareness
    from etg_gym.policy_probe import HEARTBEAT_PORT, HeartbeatSender

    set_dpi_awareness()
    process = TrainingProcess(runs_root=args.run_root, timeout_s=args.stop_timeout)
    try:
        app = ConsoleApp(udp_port=args.port, host=args.host, headless=False,
                         process=process, ckpt_root=args.ckpt_root,
                         replay=ReplayController(), fps=args.fps)
    except OSError as exc:
        print(f"[console] cannot bind UDP {args.host}:{args.port}: {exc}", file=sys.stderr)
        print("[console] is another console already running? only one binder allowed.",
              file=sys.stderr)
        return 2
    print(f"[console] listening on udp {args.host}:{args.port} (read-only)")
    heartbeat = HeartbeatSender(port=args.probe_port or HEARTBEAT_PORT)
    heartbeat.start()
    try:
        app.run(fps=args.fps)
    finally:
        heartbeat.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
