r"""Launch the S2.5-P2 read-only console.

Reads telemetry on 127.0.0.1:8767 (UDP) and renders a 1280x720 dot map plus
per-episode metrics. Never connects to the game and never controls training.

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
    args = ap.parse_args()

    if args.window_pos:
        os.environ.setdefault("SDL_VIDEO_WINDOW_POS", args.window_pos)

    from console.app import ConsoleApp
    from console.ui import set_dpi_awareness
    from etg_gym.policy_probe import HEARTBEAT_PORT, HeartbeatSender

    set_dpi_awareness()
    try:
        app = ConsoleApp(udp_port=args.port, host=args.host, headless=False)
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
