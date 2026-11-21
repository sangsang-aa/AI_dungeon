r"""S2.5-P0 background-training acceptance test.

Runs a TCP echo loop with random pure-dodge actions for --duration seconds while
tailing the BepInEx log to collect background-training evidence:

  - obs throughput (obs/sec) and reconnects
  - [diag] timeScale / IsPaused / focus distribution during the test
  - watchdog unpause count (should stay near zero, no per-second spam)
  - foreground title variety (proves focus was actually moved off the game)

During the run, manually click VS Code (or any other window) so the game loses
focus. That is the condition this test is designed to validate.

Usage:
    .venv\Scripts\python.exe .\scripts\p0_acceptance.py --duration 1800

Short smoke run:
    .venv\Scripts\python.exe .\scripts\p0_acceptance.py --duration 60
"""

from __future__ import annotations

import argparse
import json
import random
import re
import socket
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.ipc import EtgClient  # noqa: E402

DEFAULT_LOG = Path(
    r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\LogOutput.log"
)

RE_TS = re.compile(r"ts=([\d.]+)")
RE_PAUSED = re.compile(r"paused=(True|False)")
RE_FOCUS = re.compile(r"focus=(True|False)")
RE_FG = re.compile(r"fg=(.*?)\s+iconic=")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--duration", type=float, default=1800.0, help="seconds")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--log", type=Path, default=DEFAULT_LOG)
    parser.add_argument("--out", type=Path, default=ROOT / "artifacts" / "p0_acceptance.json")
    parser.add_argument("--tail-interval", type=float, default=10.0, help="log tail poll seconds")
    return parser.parse_args()


def read_new_lines(path: Path, offset: int) -> tuple[list[str], int]:
    """Return lines appended after byte offset and the new offset."""
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            data = fh.read()
            new_offset = fh.tell()
    except (FileNotFoundError, OSError):
        return [], offset
    text = data.decode("utf-8", errors="replace")
    return [line for line in text.splitlines() if line.strip()], new_offset


def main() -> int:
    args = parse_args()
    random.seed(args.seed)

    log_offset = 0
    if args.log.exists():
        log_offset = args.log.stat().st_size

    stats = {
        "watchdog_unpause": 0,
        "diag_ts_lines": 0,
        "ts_not_1": 0,
        "paused_true": 0,
        "focus_false": 0,
        "foreground_titles": Counter(),
    }

    def tail_log() -> None:
        nonlocal log_offset
        lines, log_offset = read_new_lines(args.log, log_offset)
        for line in lines:
            if "[BOOT] watchdog unpause" in line:
                stats["watchdog_unpause"] += 1
            if "[diag]" not in line or "ts=" not in line:
                continue
            stats["diag_ts_lines"] += 1
            m_ts = RE_TS.search(line)
            m_paused = RE_PAUSED.search(line)
            m_focus = RE_FOCUS.search(line)
            m_fg = RE_FG.search(line)
            if m_ts and abs(float(m_ts.group(1)) - 1.0) > 0.01:
                stats["ts_not_1"] += 1
            if m_paused and m_paused.group(1) == "True":
                stats["paused_true"] += 1
            if m_focus and m_focus.group(1) == "False":
                stats["focus_false"] += 1
            if m_fg:
                stats["foreground_titles"][m_fg.group(1).strip()] += 1

    client = EtgClient(args.host, args.port)
    client.connect()

    start = time.perf_counter()
    next_report = start + 5.0
    next_tail = start + args.tail_interval
    obs_count = 0
    reconnects = 0
    stalls = 0
    last_obs_seq = None

    print(f"connected {args.host}:{args.port}; duration={args.duration}s")
    print("ACTION: click VS Code / another window now so the game loses focus.")
    try:
        while time.perf_counter() - start < args.duration:
            try:
                obs = client.recv_obs()
            except TimeoutError:
                stalls += 1
                tail_log()
                continue
            except (ConnectionError, OSError):
                reconnects += 1
                print(f"[reconnect] {reconnects}")
                client.connect()
                continue

            obs_count += 1
            last_obs_seq = obs.get("seq")
            client.send_action(
                move=random.randint(0, 8),
                aim=random.randint(0, 15),
                shoot=0,
                roll=1 if random.random() < 0.08 else 0,
            )

            now = time.perf_counter()
            if now >= next_tail:
                next_tail = now + args.tail_interval
                tail_log()
            if now >= next_report:
                next_report += 5.0
                print(
                    f"t={now - start:6.1f}s obs={obs_count} "
                    f"rate={obs_count / (now - start):5.1f}/s "
                    f"reconn={reconnects} stalls={stalls} "
                    f"watchdog={stats['watchdog_unpause']}"
                )
    except KeyboardInterrupt:
        print("interrupted")
    finally:
        client.close()
        tail_log()

    elapsed = time.perf_counter() - start
    result = {
        "elapsed_s": round(elapsed, 2),
        "obs_count": obs_count,
        "obs_rate": round(obs_count / elapsed, 3) if elapsed > 0 else 0,
        "reconnects": reconnects,
        "recv_stalls": stalls,
        "last_obs_seq": last_obs_seq,
        "watchdog_unpause": stats["watchdog_unpause"],
        "diag_ts_lines": stats["diag_ts_lines"],
        "ts_not_1": stats["ts_not_1"],
        "paused_true": stats["paused_true"],
        "focus_false": stats["focus_false"],
        "foreground_titles": dict(stats["foreground_titles"].most_common(8)),
        "verdict": {
            "obs_flowing": obs_count > 0 and reconnects == 0,
            "timescale_stable": stats["ts_not_1"] == 0,
            "not_paused": stats["paused_true"] == 0,
            "watchdog_quiet": stats["watchdog_unpause"] < 10,
            "focus_moved_off_game": len(stats["foreground_titles"]) > 0
            and any(
                "Gungeon" not in title for title in stats["foreground_titles"]
            ),
        },
    }
    result["pass"] = all(result["verdict"].values())

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    print("--- summary ---")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print(f"written: {args.out}")
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
