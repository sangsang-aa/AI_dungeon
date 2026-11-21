r"""S1-C echo test: receive obs, send random movement/roll actions, measure latency.

Run:
    .\.venv\Scripts\python.exe .\scripts\echo_test.py --duration 10

For the 10-minute acceptance:
    .\.venv\Scripts\python.exe .\scripts\echo_test.py --duration 600
"""

from __future__ import annotations

import argparse
import random
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.ipc import EtgClient  # noqa: E402


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return ordered[index]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--duration", type=float, default=10.0, help="seconds")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--no-shoot", action="store_true", help="keep shoot=0 (pure dodge)")
    args = parser.parse_args()

    random.seed(args.seed)
    client = EtgClient(args.host, args.port)
    client.connect()

    start = time.perf_counter()
    next_report = start + 5.0
    obs_count = 0
    reconnects = 0
    server_latency: list[float] = []
    server_parse: list[float] = []
    roundtrip: list[float] = []
    last_send_at: float | None = None
    last_obs = None

    print(f"connected to {args.host}:{args.port}; duration={args.duration}s")
    try:
        while time.perf_counter() - start < args.duration:
            try:
                obs = client.recv_obs()
            except (ConnectionError, OSError):
                reconnects += 1
                print(f"[reconnect] {reconnects}")
                client.connect()
                last_send_at = None
                continue

            obs_count += 1
            last_obs = obs
            now = time.perf_counter()
            if last_send_at is not None:
                roundtrip.append((now - last_send_at) * 1000.0)
            latency = obs.get("last_action_latency_ms", -1)
            if isinstance(latency, (int, float)) and latency >= 0:
                server_latency.append(float(latency))
            parse_ms = obs.get("last_action_parse_ms", -1)
            if isinstance(parse_ms, (int, float)) and parse_ms >= 0:
                server_parse.append(float(parse_ms))

            # Keep the demo pure-dodge unless --no-shoot is not set.
            shoot = 0
            if not args.no_shoot and random.random() < 0.05:
                shoot = 1

            action = client.send_action(
                move=random.randint(0, 8),
                aim=random.randint(0, 15),
                shoot=shoot,
                roll=1 if random.random() < 0.08 else 0,
            )
            last_send_at = time.perf_counter()

            if obs_count == 1:
                print("first_obs:", obs)
            if now >= next_report:
                next_report += 5.0
                print(
                    f"obs={obs_count} action_seq={action['seq']} "
                    f"player=({obs.get('player', {}).get('x')},{obs.get('player', {}).get('y')}) "
                    f"hp={obs.get('player', {}).get('hp')} "
                    f"enemies={obs.get('room', {}).get('all')} "
                    f"bullets={obs.get('projectiles', {}).get('count')}"
                )
    except KeyboardInterrupt:
        print("interrupted")
    finally:
        client.close()

    print("--- summary ---")
    print("obs_count:", obs_count)
    print("reconnects:", reconnects)
    print("server_latency_ms p50=%.3f p95=%.3f max=%.3f" % (
        pct(server_latency, 50), pct(server_latency, 95), max(server_latency) if server_latency else float("nan")))
    print("server_parse_ms p50=%.3f p95=%.3f max=%.3f" % (
        pct(server_parse, 50), pct(server_parse, 95), max(server_parse) if server_parse else float("nan")))
    print("roundtrip_ms p50=%.3f p95=%.3f max=%.3f" % (
        pct(roundtrip, 50), pct(roundtrip, 95), max(roundtrip) if roundtrip else float("nan")))
    if last_obs is not None:
        print("last_obs_seq:", last_obs.get("seq"), "last_action_seq:", last_obs.get("last_action_seq"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
