r"""S2.5-P1 smoke test: telemetry + recorder without a PPO training loop.

Verifies the P1 acceptance criteria in isolation (see NEXT.md task 2):
  1. UDP datagrams arrive at 127.0.0.1:8767 with the compact step schema.
  2. Disabled telemetry is a true no-op; per-step send+serialize < 1ms.
  3. Recorder writes one JSONL per episode + meta.json; reader round-trips.
  4. No listener -> sendto never raises (fire-and-forget).

Usage:
    .venv\Scripts\python.exe .\scripts\p1_smoke.py
    .venv\Scripts\python.exe .\scripts\p1_smoke.py --steps 1000 --port 8767
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry, pack_step  # noqa: E402

SAMPLE_OBS = ROOT / "artifacts" / "obs_v2_sample.json"


def load_raw(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def udp_listen(port: int, count: int, timeout: float = 5.0) -> list[dict]:
    """Bind a UDP socket and collect up to `count` datagrams."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", port))
    sock.settimeout(timeout)
    packets: list[dict] = []
    deadline = time.monotonic() + timeout
    try:
        while len(packets) < count and time.monotonic() < deadline:
            try:
                data, _ = sock.recvfrom(65535)
            except socket.timeout:
                break
            try:
                packets.append(json.loads(data.decode("utf-8")))
            except (ValueError, UnicodeDecodeError):
                continue
    finally:
        sock.close()
    return packets


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8767)
    ap.add_argument("--steps", type=int, default=200)
    ap.add_argument("--timeout", type=float, default=5.0)
    ap.add_argument("--out", type=Path, default=None,
                    help="Write result JSON here (e.g. artifacts/p1_smoke.json)")
    args = ap.parse_args()

    raw = load_raw(SAMPLE_OBS)
    ok = True
    results: dict[str, object] = {}

    # --- 1. payload schema ------------------------------------------------
    payload = pack_step(raw, action=[3, 7, 0, 1, 0, 0], reward=0.06,
                        info={"episode_reason": "running", "death_count": 0})
    required = {"schema", "type", "episode", "seq", "t", "player", "room",
                "enemies", "projectiles", "action", "reward", "info"}
    schema_ok = (required.issubset(payload.keys())
                 and payload["type"] == "step"
                 and payload["schema"] == "etggym.step.v1"
                 and payload["episode"] == 0)
    size = len(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    results["payload"] = {"schema_ok": schema_ok, "bytes": size,
                          "enemies": len(payload["enemies"]),
                          "projectiles": len(payload["projectiles"])}
    ok &= schema_ok and size < 4096

    # --- 2. disabled no-op + timing --------------------------------------
    off = Telemetry(enabled=False, port=args.port)
    t0 = time.perf_counter()
    for _ in range(1000):
        off.send_step(raw, action=[0] * 6, reward=0.0)
    off_us = (time.perf_counter() - t0) / 1000 * 1e6
    results["disabled_us_per_step"] = round(off_us, 3)
    ok &= (off.sent == 0 and off.failed == 0 and off_us < 50)

    # --- 3. no listener -> no raise --------------------------------------
    # Port args.port+1 is assumed unused; sendto on UDP never raises anyway.
    no_listener = Telemetry(enabled=True, port=args.port + 1)
    nl_ok = no_listener.send_step(raw, action=[0] * 6) is True
    results["no_listener_no_raise"] = nl_ok
    no_listener.close()
    ok &= nl_ok

    # --- 4. UDP receive + enabled timing ----------------------------------
    steps = min(args.steps, 200)
    tel = Telemetry(enabled=True, port=args.port)
    import threading
    listen_box: list[list[dict]] = []
    thr = threading.Thread(
        target=lambda: listen_box.append(udp_listen(args.port, steps, args.timeout)),
        daemon=True,
    )
    thr.start()
    time.sleep(0.15)  # let the receiver bind first
    t0 = time.perf_counter()
    for i in range(steps):
        r = dict(raw)
        r["seq"] = 1000 + i
        r["time"] = float(raw.get("time", 0.0)) + i * 0.067
        tel.send_step(r, action=[i % 9, 0, 0, 0, 0, 0], reward=0.067)
    send_ms = (time.perf_counter() - t0) / steps * 1000
    thr.join(timeout=args.timeout + 1)
    received = listen_box[0] if listen_box else []
    results["udp"] = {
        "sent": tel.sent, "failed": tel.failed,
        "received": len(received),
        "loss_rate": round(1 - len(received) / max(tel.sent, 1), 3),
        "send_ms_per_step": round(send_ms, 4),
        "first_seq": received[0]["seq"] if received else None,
        "last_seq": received[-1]["seq"] if received else None,
    }
    seqs = [p["seq"] for p in received]
    udp_ok = (tel.sent == steps and tel.failed == 0 and len(received) >= steps * 0.8
              and send_ms < 1.0 and seqs == sorted(seqs))
    ok &= udp_ok
    tel.close()

    # --- 5. recorder round-trip (temp dir, not committed) -----------------
    with tempfile.TemporaryDirectory() as tmp:
        rec = SessionRecorder(enabled=True, root=Path(tmp),
                              meta={"test": "p1_smoke", "steps": steps})
        session = rec.start_session()
        ep = rec.on_episode_start()
        assert session is not None and ep is not None
        for i in range(steps):
            r = dict(raw)
            r["seq"] = 2000 + i
            rec.write_step(r, action=[i % 9, 0, 0, 0, 0, 0], reward=0.067)
        rec.flush()
        rec.on_episode_start()  # second episode, empty
        rec.close()
        meta = json.loads((session / "meta.json").read_text(encoding="utf-8"))
        episodes = SessionRecorder.list_episodes(session)
        read_back = SessionRecorder.read_episode(ep)
        streamed = list(SessionRecorder.iter_episode(ep))
        rec_ok = (
            len(episodes) == 2
            and len(read_back) == steps
            and len(streamed) == steps
            and read_back[0]["seq"] == 2000
            and read_back[-1]["seq"] == 2000 + steps - 1
            and meta["schema"] == "etggym.step.v1"
            and "git" in meta
        )
        results["recorder"] = {
            "sessions": len(SessionRecorder.list_sessions(Path(tmp))),
            "episodes": len(episodes),
            "steps_written": rec.steps_written,
            "read_back": len(read_back),
            "file_bytes": ep.stat().st_size,
            "meta_schema": meta.get("schema"),
        }
        ok &= rec_ok

    # --- 6. disabled recorder is a no-op ---------------------------------
    rec_off = SessionRecorder(enabled=False, root=Path(tempfile.gettempdir()))
    rec_off.start_session()
    rec_off.on_episode_start()
    off_write = rec_off.write_step(raw)
    results["recorder_disabled_noop"] = (off_write is False)
    ok &= results["recorder_disabled_noop"]

    final = {"pass": bool(ok), "results": results}
    text = json.dumps(final, indent=2, ensure_ascii=False)
    print(text)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"[out] wrote {args.out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
