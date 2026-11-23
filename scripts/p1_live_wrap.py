r"""S2.5-P1.5 live integration + P2 live harness: TelemetryWrapper driving the real game.

Flow:
- connect EtgGymEnv to the game TCP (single client; no other trainer attached)
- wrap: TelemetryWrapper(env, telemetry, recorder)
- run a pure-dodge random loop for --duration seconds via wrapper.reset/step
- P1.5 default: bind UDP 8767 in-process and verify reset/step events + rate
- P2 harness (``--no-udp``): do NOT bind 8767 (the console is the only binder);
  telemetry still sends to 8767; paused/ts evidence is read from BepInEx log.

``--no-udp`` pass condition (frozen 5.6-C): count>0 and obs_per_s>10 and
reconnects==0 and paused_ok. It deliberately does not depend on this process
receiving UDP.

Run (game must be in the fixed 1-1 arena, F4 already pressed):
    .venv\Scripts\python.exe .\scripts\p1_live_wrap.py --duration 30
    .venv\Scripts\python.exe .\scripts\p1_live_wrap.py --no-udp --session-root artifacts/sessions \
        --resets 2 --duration 45 --out artifacts/p1_live_wrap.json
"""

from __future__ import annotations

import argparse
import json
import random
import re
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

DEFAULT_LOG = Path(
    r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log"
)
RE_PAUSED = re.compile(r"paused=(True|False)")
RE_TS = re.compile(r"\bts=([\d.]+)")

# Only steady-state training lines count toward paused_ok / ts_ok.
# Everything else is a transition snapshot recorded *before* the fix takes
# effect (entry-before: paused=True/ts=0) or *before* the watchdog clears a
# damage/death 0-multiplier (watchdog-before: ts=0). Counting those as failures
# was the 2026-11-23 false-negative (see 5.6 CHANGELOG-2).
STEADY_MARKERS = ("[pix:tick]", "[pix:watchdog-after]", "[diag] ts=")
TRANSIENT_MARKERS = (
    "[pix:mode-before", "[pix:mode-after",
    "[pix:entry-before", "[pix:entry-after",
    "[pix:watchdog-before", "[pix:focus-",
)


def classify_log_line(line: str) -> str:
    """Return 'steady', 'transient', or 'other' for a BepInEx log line."""
    if any(m in line for m in TRANSIENT_MARKERS):
        return "transient"
    if any(m in line for m in STEADY_MARKERS):
        return "steady"
    return "other"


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


def tail_log(path: Path, offset: int) -> tuple[list[str], int]:
    """Return appended non-empty lines and the new byte offset."""
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            data = fh.read()
            new_offset = fh.tell()
    except (FileNotFoundError, OSError):
        return [], offset
    return [ln for ln in data.decode("utf-8", errors="replace").splitlines() if ln.strip()], new_offset


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--udp-port", type=int, default=8767)
    ap.add_argument("--duration", type=float, default=30.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--no-udp", action="store_true",
                    help="P2 harness: do not bind 8767 locally; console owns the port")
    ap.add_argument("--session-root", type=Path, default=None,
                    help="fixed recording root (default: temp dir)")
    ap.add_argument("--resets", type=int, default=1,
                    help="number of wrapper.reset() calls during the run")
    ap.add_argument("--log", type=Path, default=DEFAULT_LOG,
                    help="BepInEx log used for paused/ts evidence in --no-udp mode")
    args = ap.parse_args()

    random.seed(args.seed)
    packets: list[dict] = []
    stop = threading.Event()
    thr = None
    if not args.no_udp:
        thr = threading.Thread(target=udp_collect, args=(args.udp_port, stop, packets), daemon=True)
        thr.start()
        time.sleep(0.15)

    log_offset = args.log.stat().st_size if args.log.exists() else 0
    paused_samples = 0
    paused_true = 0
    ts_samples = 0
    ts_bad = 0
    transient_paused_true = 0  # entry-before / mode-before / focus transitions
    transient_ts_bad = 0       # entry-before / watchdog-before snapshot values

    base = EtgGymEnv(host=args.host, port=args.port)
    tel = Telemetry(enabled=True, port=args.udp_port)
    tmp_ctx = tempfile.TemporaryDirectory() if args.session_root is None else None
    rec_root = Path(tmp_ctx.name) if tmp_ctx is not None else Path(args.session_root)
    rec = SessionRecorder(enabled=True, root=rec_root, flush_every=50,
                          meta={"test": "p1_live_wrap", "no_udp": args.no_udp})
    env = TelemetryWrapper(base, telemetry=tel, recorder=rec)
    count = 0
    reconnects = 0
    reset_count = 0
    t0 = 0.0
    try:
        env.reset()  # emits reset event, episode=1
        reset_count += 1
        t0 = time.perf_counter()
        next_reset = t0 + (args.duration / max(args.resets, 1)) if args.resets > 1 else None
        while time.perf_counter() - t0 < args.duration:
            if next_reset is not None and time.perf_counter() >= next_reset:
                env.reset()
                reset_count += 1
                next_reset += args.duration / max(args.resets, 1)
                continue
            action = [random.randint(0, 8), 0, 0,
                      1 if random.random() < 0.08 else 0, 0, 0]
            try:
                env.step(action)
            except RuntimeError:
                reconnects += 1
                try:
                    env.reset()
                    reset_count += 1
                except RuntimeError:
                    break
                continue
            count += 1
    finally:
        env.close()
        stop.set()
        if thr is not None:
            thr.join(timeout=2)

    elapsed = time.perf_counter() - t0
    # Paused/ts evidence from the game log (works in --no-udp mode too).
    lines, _ = tail_log(args.log, log_offset)
    for line in lines:
        kind = classify_log_line(line)
        if kind == "other":
            continue
        m = RE_PAUSED.search(line)
        ts_m = RE_TS.search(line)
        is_paused_true = bool(m and m.group(1) == "True")
        is_ts_bad = False
        if ts_m:
            try:
                is_ts_bad = abs(float(ts_m.group(1)) - 1.0) > 0.01
            except ValueError:
                is_ts_bad = True
        if kind == "transient":
            # Snapshots taken before the restore / watchdog acts: expected to
            # be paused or ts=0; audit them but never fail the run.
            if is_paused_true:
                transient_paused_true += 1
            if is_ts_bad:
                transient_ts_bad += 1
            continue
        # steady-state training lines are the only pass/fail evidence
        if m:
            paused_samples += 1
            if is_paused_true:
                paused_true += 1
        if ts_m:
            ts_samples += 1
            if is_ts_bad:
                ts_bad += 1

    resets = [p for p in packets if p.get("type") == "reset"]
    steps = [p for p in packets if p.get("type") == "step"]
    reset_eps = [p.get("episode") for p in resets]
    sessions = SessionRecorder.list_sessions(rec_root)
    episodes = SessionRecorder.list_episodes(sessions[0]) if sessions else []
    jsonl_lines = sum(len(SessionRecorder.read_episode(e)) for e in episodes)

    paused_ok = paused_samples == 0 or paused_true == 0
    ts_ok = ts_samples == 0 or ts_bad == 0
    result: dict[str, object] = {
        "duration_s": round(elapsed, 2),
        "obs_count": count,
        "obs_per_s": round(count / max(elapsed, 0.01), 2),
        "reconnects": reconnects,
        "resets": reset_count,
        "no_udp": bool(args.no_udp),
        "udp_sent": tel.sent,
        "udp_received": len(packets),
        "udp_reset": len(resets),
        "udp_step": len(steps),
        "reset_episodes": reset_eps,
        "jsonl_lines": jsonl_lines,
        "schema_ok": all(p.get("schema") == "etggym.step.v1" for p in packets),
        "paused_samples": paused_samples,
        "paused_true": paused_true,
        "paused_ok": paused_ok,
        "ts_samples": ts_samples,
        "ts_bad": ts_bad,
        "ts_ok": ts_ok,
        "transient_paused_true": transient_paused_true,
        "transient_ts_bad": transient_ts_bad,
    }
    if args.no_udp:
        # Frozen 5.6-C: no dependency on this process receiving UDP.
        result["pass"] = (
            count > 0
            and result["obs_per_s"] > 10.0
            and reconnects == 0
            and paused_ok
        )
    else:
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
    if tmp_ctx is not None:
        tmp_ctx.cleanup()
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
