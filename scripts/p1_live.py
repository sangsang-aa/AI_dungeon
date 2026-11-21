r"""S2.5-P1 live validation: drive the real game with random actions and verify
telemetry + recorder against the actual observations.

Flow:
- connect to the game TCP (single client; make sure no other trainer is attached)
- bind a local UDP receiver on 127.0.0.1:8767 in a background thread
- run a pure-dodge random loop for --duration seconds:
    * each received obs -> telemetry.send_step(raw, action, reward=0)
    * also -> recorder.write_step(...) into a temp session
- compare 3 sampled UDP packets' player position against the obs that produced
  them (rounding to 3 decimals, so must match exactly)
- verify UDP packet count, JSONL round-trip count, and no TCP reconnect

Run:
    .\.venv\Scripts\python.exe .\scripts\p1_live.py --duration 30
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

from etg_gym.ipc import EtgClient  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402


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
    ap.add_argument("--out", type=Path, default=None,
                    help="Write result JSON here (e.g. artifacts/p1_live.json)")
    args = ap.parse_args()

    random.seed(args.seed)
    client = EtgClient(args.host, args.port)
    client.connect()

    udp_packets: list[dict] = []
    stop = threading.Event()
    thr = threading.Thread(target=udp_collect, args=(args.udp_port, stop, udp_packets), daemon=True)
    thr.start()
    time.sleep(0.15)

    tel = Telemetry(enabled=True, port=args.udp_port)
    with tempfile.TemporaryDirectory() as tmp:
        rec = SessionRecorder(
            enabled=True, root=Path(tmp),
            meta={"test": "p1_live", "host": args.host, "port": args.port},
        )
        session = rec.start_session()
        ep = rec.on_episode_start()
        assert session is not None and ep is not None

        # (seq -> player x/y) of obs that we sent, for 3-frame cross-check
        sent_obs: dict[int, tuple[float, float]] = {}
        start = time.perf_counter()
        count = 0
        reconnects = 0
        try:
            while time.perf_counter() - start < args.duration:
                try:
                    raw = client.recv_obs()
                except (ConnectionError, OSError):
                    reconnects += 1
                    client.connect()
                    continue
                count += 1
                action = [random.randint(0, 8), random.randint(0, 15), 0,
                          1 if random.random() < 0.08 else 0, 0, 0]
                client.send_action(
                    move=action[0], aim=action[1], shoot=action[2],
                    roll=action[3], reload_=action[4], interact=action[5],
                )
                tel.send_step(raw, action=action, reward=0.0, episode=1)
                rec.write_step(raw, action=action, reward=0.0, episode=1)
                seq = int(raw.get("seq", -1))
                p = raw.get("player") or {}
                sent_obs[seq] = (round(float(p.get("x", 0)), 3),
                                 round(float(p.get("y", 0)), 3))
        finally:
            rec.close()
            tel.close()
            stop.set()
            thr.join(timeout=2)
            client.close()

        read_back = SessionRecorder.read_episode(ep)
        # cross-check: for up to 3 UDP packets, find matching seq in sent obs
        checks: list[dict] = []
        for pkt in udp_packets[:200]:
            seq = int(pkt.get("seq", -1))
            if seq not in sent_obs:
                continue
            px, py = sent_obs[seq]
            up = pkt.get("player") or {}
            ux, uy = float(up.get("x", -1)), float(up.get("y", -1))
            checks.append({"seq": seq, "obs": (px, py), "udp": (ux, uy),
                           "match": abs(px - ux) < 1e-6 and abs(py - uy) < 1e-6})
            if len(checks) >= 3:
                break

        result = {
            "duration_s": round(time.perf_counter() - start, 2),
            "obs_count": count,
            "reconnects": reconnects,
            "udp_sent": tel.sent,
            "udp_received": len(udp_packets),
            "udp_loss_rate": round(1 - len(udp_packets) / max(tel.sent, 1), 3),
            "jsonl_lines": len(read_back),
            "jsonl_match": len(read_back) == count,
            "position_checks": checks,
            "positions_match": len(checks) >= 3 and all(c["match"] for c in checks),
        }
        result["pass"] = (
            count > 0 and reconnects == 0
            and tel.sent == count and len(udp_packets) >= count * 0.9
            and result["jsonl_match"] and result["positions_match"]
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
