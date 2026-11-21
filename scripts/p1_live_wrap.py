r"""S2.5-P1.5 live integration: TelemetryWrapper driving the real game.

P1.5 scope (user decision 2026-11-21): only verify the integration glue here —
a reset event reaches UDP with the right episode, step events flow, and the
training rate is not degraded. 2D action semantics are left to S3.

Flow:
- connect EtgGymEnv to the game TCP (single client; no other trainer attached)
- bind a UDP receiver on 127.0.0.1:8767 in a background thread
- wrap: TelemetryWrapper(env, telemetry, recorder)
- run a pure-dodge random loop for --duration seconds via wrapper.reset/step
- verify: 1 reset event (episode=1) + N step events, obs count/rate, no reconnect

Run (game must be in the fixed 1-1 arena, F4 already pressed):
    .venv\Scripts\python.exe .\scripts\p1_live_wrap.py --duration 30
"""

from __future__ import annotations

import argparse
import json
import random
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.env import EtgGymEnv  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import TelemetryWrapper  # noqa: E402


def udp_collect(port: int, stop: threading.Event, out: list[dict]) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", port))
    sock.settimeout(0.5)
    try:
        while not stop.is_set():
            try:
                data, _ = sock.recvfrom(65535)
                out.append(json.loads(data.decode("utf-8")))
            except socket.timeout:
                continue
            except (ValueError, UnicodeDecodeError):
                continue
    finally:
        sock.close()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--duration", type=float, default=30.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    random.seed(args.seed)
    packets: list[dict] = []
    stop = threading.Event()
    thr = threading.Thread(target=udp_collect, args=(args.udp_port, stop, packets), daemon=True)
    thr.start()
    time.sleep(0.15)

    base = EtgGymEnv(host=args.host, port=args.port)
    tel = Telemetry(enabled=True, port=args.udp_port)
    with tempfile.TemporaryDirectory() as tmp:
        rec = SessionRecorder(enabled=True, root=Path(tmp), flush_every=50,
                              meta={"test": "p1_live_wrap"})
        env = TelemetryWrapper(base, telemetry=tel, recorder=rec)
        count = 0
        reconnects = 0
        t0 = 0.0
        try:
            env.reset()  # emits reset event, episode=1
            t0 = time.perf_counter()
            while time.perf_counter() - t0 < args.duration:
                action = [random.randint(0, 8), 0, 0,
                          1 if random.random() < 0.08 else 0, 0, 0]
                try:
                    env.step(action)
                except RuntimeError:
                    reconnects += 1
                    # re-establish via reset (soft reset on C# side)
                    try:
                        env.reset()
                    except RuntimeError:
                        break
                    continue
                count += 1
        finally:
            env.close()
            stop.set()
            thr.join(timeout=2)

        elapsed = time.perf_counter() - t0
        resets = [p for p in packets if p.get("type") == "reset"]
        steps = [p for p in packets if p.get("type") == "step"]
        reset_eps = [p.get("episode") for p in resets]
        episodes = SessionRecorder.list_episodes(
            SessionRecorder.list_sessions(Path(tmp))[0]
        ) if SessionRecorder.list_sessions(Path(tmp)) else []
        jsonl_lines = sum(len(SessionRecorder.read_episode(e)) for e in episodes)

        result = {
            "duration_s": round(elapsed, 2),
            "obs_count": count,
            "obs_per_s": round(count / max(elapsed, 0.01), 2),
            "reconnects": reconnects,
            "udp_sent": tel.sent,
            "udp_received": len(packets),
            "udp_reset": len(resets),
            "udp_step": len(steps),
            "reset_episodes": reset_eps,
            "jsonl_lines": jsonl_lines,
            "schema_ok": all(p.get("schema") == "etggym.step.v1" for p in packets),
        }
        # P1.5 scope: reset event correct (episode 1 present), steps flow,
        # rate reasonable (>10 obs/s), no reconnect.
        result["pass"] = (
            count > 0
            and 1 in reset_eps
            and len(steps) >= count * 0.8
            and result["obs_per_s"] > 10.0
            and reconnects == 0
            and result["schema_ok"]
        )
        text = json.dumps(result, indent=2, ensure_ascii=False)
        print(text)
        if args.out is not None:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
            print(f"[out] wrote {args.out}")
        return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
