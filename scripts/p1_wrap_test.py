r"""S2.5-P1.5 integration test: TelemetryWrapper + fake env (no game needed).

Verifies the P1.5 acceptance criteria (NEXT.md task 1) in isolation:
  1. ``env.last_raw_obs`` is a readable public property.
  2. 3 episodes x 50 steps -> UDP receives 3 reset + 150 step events;
     recorder writes 3 JSONL files with episode numbers 1/2/3.
  3. Periodic flush: after a simulated hard kill (no close()), JSONL retains
     data within ``flush_every`` steps of the tail.
  4. Telemetry disabled -> true no-op (no datagrams, no files).
  5. UDP packets carry schema/type/episode; action is passed through as-is.

Usage:
    .venv\Scripts\python.exe .\scripts\p1_wrap_test.py
    .venv\Scripts\python.exe .\scripts\p1_wrap_test.py --out artifacts/p1_wrap.json
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np
from gymnasium import spaces

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.recorder import SessionRecorder  # noqa: E402
from etg_gym.telemetry import Telemetry  # noqa: E402
from etg_gym.wrappers import TelemetryWrapper  # noqa: E402

SAMPLE_OBS = ROOT / "artifacts" / "obs_v2_sample.json"


class FakeEnv(gym.Env):
    """Minimal env exposing last_raw_obs; deterministic seq/time per step."""

    def __init__(self, raw: dict) -> None:
        super().__init__()
        self._raw = dict(raw)
        self._last: dict[str, Any] | None = None
        self.observation_space = spaces.Box(low=-1.0, high=1.0, shape=(4,), dtype=np.float32)
        self.action_space = spaces.MultiDiscrete([9, 16, 2, 2, 2, 2])
        self._seq = 0

    @property
    def last_raw_obs(self) -> dict[str, Any] | None:
        return self._last

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        self._seq += 1
        r = dict(self._raw)
        r["seq"] = self._seq
        r["time"] = 0.0
        self._last = r
        return np.zeros(4, dtype=np.float32), {"episode_reason": "reset", "death_count": 0}

    def step(self, action):
        self._seq += 1
        r = dict(self._raw)
        r["seq"] = self._seq
        r["time"] = self._seq * 0.067
        self._last = r
        return (np.zeros(4, dtype=np.float32), 0.067, False, False,
                {"episode_reason": "running", "death_count": 0})


def udp_collect(port: int, stop: threading.Event, out: list[dict]) -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("127.0.0.1", port))
    sock.settimeout(0.25)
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
    ap.add_argument("--port", type=int, default=8768)
    ap.add_argument("--episodes", type=int, default=3)
    ap.add_argument("--steps", type=int, default=50)
    ap.add_argument("--flush-every", type=int, default=10)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    with SAMPLE_OBS.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)

    ok = True
    results: dict[str, object] = {}

    with tempfile.TemporaryDirectory() as tmp:
        # -- 1. property readable ---------------------------------------
        base = FakeEnv(raw)
        base.reset()
        prop_ok = isinstance(base.last_raw_obs, dict)
        results["last_raw_obs_readable"] = prop_ok
        ok &= prop_ok

        # -- 2. 3 episodes x N steps via wrapper ------------------------
        packets: list[dict] = []
        stop = threading.Event()
        thr = threading.Thread(target=udp_collect, args=(args.port, stop, packets), daemon=True)
        thr.start()
        time.sleep(0.15)

        tel = Telemetry(enabled=True, port=args.port)
        rec = SessionRecorder(enabled=True, root=Path(tmp), flush_every=args.flush_every,
                              meta={"test": "p1_wrap"})
        env = TelemetryWrapper(base, telemetry=tel, recorder=rec)
        action = [4, 0, 0, 1, 0, 0]
        for _ in range(args.episodes):
            env.reset()
            for _ in range(args.steps):
                env.step(action)
        # NOTE: no close() here -> simulates a hard kill for the flush test.
        stop.set()
        thr.join(timeout=2)
        tel.close()

        resets = [p for p in packets if p.get("type") == "reset"]
        steps = [p for p in packets if p.get("type") == "step"]
        episode_seq = [p["episode"] for p in resets]
        results["udp"] = {
            "sent": tel.sent, "received": len(packets),
            "reset": len(resets), "step": len(steps),
            "reset_episodes": episode_seq,
        }
        count_ok = (len(resets) == args.episodes
                    and len(steps) == args.episodes * args.steps)
        schema_ok = all(
            p.get("schema") == "etggym.step.v1" for p in packets
        ) and episode_seq == list(range(1, args.episodes + 1))
        action_ok = all(p.get("action") == action for p in steps)
        ok &= count_ok and schema_ok and action_ok
        results["counts_ok"] = count_ok
        results["schema_ok"] = schema_ok
        results["action_passthrough_ok"] = action_ok

        # episode numbers in step packets must match their reset's episode
        step_eps = sorted(set(p["episode"] for p in steps))
        results["step_episodes"] = step_eps
        ok &= (step_eps == list(range(1, args.episodes + 1)))

        # -- 3. JSONL files + flush-on-hard-kill ------------------------
        sessions = SessionRecorder.list_sessions(Path(tmp))
        episodes = SessionRecorder.list_episodes(sessions[0]) if sessions else []
        lines_per_ep = [
            len(SessionRecorder.read_episode(e)) for e in episodes
        ]
        # Hard kill: handle was never closed/flushed at episode end, but
        # flush_every periodic flushes must have persisted most lines.
        # With flush_every=10 and 50 steps, at least 50-9=41 lines survive.
        min_survive = args.steps - (args.flush_every - 1)
        flush_ok = (len(episodes) == args.episodes
                    and all(n >= min_survive for n in lines_per_ep))
        results["recorder"] = {
            "sessions": len(sessions),
            "episodes": len(episodes),
            "lines_per_episode": lines_per_ep,
            "min_expected_after_hard_kill": min_survive,
            "flush_ok": flush_ok,
        }
        ok &= flush_ok

        # episode field inside JSONL step lines
        if episodes:
            first_lines = SessionRecorder.read_episode(episodes[0])
            jsonl_ep = sorted(set(p.get("episode") for p in first_lines))
            results["jsonl_episode_field"] = jsonl_ep
            ok &= (jsonl_ep == [1])

        # properly close to clean temp files
        env.close()

    # -- 4. disabled sinks are no-ops ----------------------------------
    off_tel = Telemetry(enabled=False, port=args.port)
    off_rec = SessionRecorder(enabled=False, root=Path(tempfile.gettempdir()))
    off_env = TelemetryWrapper(FakeEnv(raw), telemetry=off_tel, recorder=off_rec)
    off_env.reset()
    off_env.step(action)
    disabled_ok = (off_tel.sent == 0 and off_tel.failed == 0
                   and off_rec.steps_written == 0)
    results["disabled_noop"] = disabled_ok
    ok &= disabled_ok
    off_env.close()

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
