"""ADR-140 diagnostic live action-replay of the 3 episodes that had an effective roll.

Not training and never fed to an optimizer: `decide` returns the exact recorded
`[move, roll]` commands from the source `.jsonl` (value/logp filled with 0.0).
Uses the real `arena`/`collect` pipeline (strict seq, 2xRed GUID and clean reset
checks) and re-scores `DodgeTracker` on the replayed raw frames to report whether
each recorded effective roll reproduced on live TCP.
"""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "python"), str(ROOT / "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import numpy as np

from etg_gym.dodge import DodgeTracker
from etg_gym.outcome import Outcome
from scripts import adr135_ppo as joint
from scripts import adr135_roll_env as roll_env

p = joint.p
HORIZON = 180.0
ROSTER = 3

CASES = [
    ("probe_redonly",
     ROOT / "artifacts/adr140_roll_explore/stage1_20261224_222426/probe_redonly/0/probe_redonly.jsonl"),
    ("train04",
     ROOT / "artifacts/adr140_roll_explore/train_20261224_223013/redonly/train04/0/train04.jsonl"),
    ("train08",
     ROOT / "artifacts/adr140_roll_explore/train_20261224_223013/redonly/train08/0/train08.jsonl"),
]


def score_effective(rows):
    tracker = DodgeTracker(rows[0]["raw"], attempt_bonus=0.0)
    t0 = rows[0]["raw"]["time"]
    last_start = None
    effective_events, matched_frames = [], []
    paid_effective = 0
    for i in range(1, len(rows)):
        r, rp = rows[i], rows[i - 1]
        raw = r["raw"]
        dt_s = max(1e-6, min(0.2, raw["time"] - rp["raw"]["time"]))
        loss = max(0.0, rp["raw"]["player"]["hp"] - raw["player"]["hp"])
        term = bool(r["terminated"]) or i == len(rows) - 1
        res = tracker.step(raw, Outcome(0.0, loss, dt_s, term))
        t_rel = raw["time"] - t0
        if r["info"].get("roll_started"):
            ev = raw["events"]["roll"]
            last_start = dict(t=round(t_rel, 3), action=r["action"], threats=ev["threats"],
                              x=round(raw["player"]["x"], 2), y=round(raw["player"]["y"], 2))
        if res.candidate_bonus > 0 and res.attempt_bonus == 0:
            matched_frames.append(round(t_rel, 3))
        if res.effective:
            paid_effective += 1
            effective_events.append(dict(settled_t=round(t_rel, 3), bonus=round(res.candidate_bonus, 4),
                                         start=last_start))
        if r["terminated"]:
            break
    last = rows[-1]
    hp0 = rows[0]["raw"]["player"]["hp"]
    return dict(
        seconds=round(last["raw"]["time"] - t0, 3),
        reason="death" if last["terminated"] and not (last["raw"]["time"] - t0 >= HORIZON - 0.2) else "timeout",
        hp_start=hp0, hp_end=last["raw"]["player"]["hp"],
        starts=sum(1 for r in rows[1:] if r["info"].get("roll_started")),
        effective=paid_effective, effective_events=effective_events,
        credit_frames=matched_frames,
    )


def run_live(out_root: Path):
    out_root.mkdir(parents=True, exist_ok=False)
    torch_model = joint.initialize(directed=True, landing=True)[0]
    results = []
    try:
        ready = joint.t.wait_ready(joint.t.PERF_LOG, 90)
        if not ready:
            raise TimeoutError("Game not in foreground idle pause before replay")
        for name, src in CASES:
            src_rows = p.read_rows(src)
            actions = [list(r["action"]) for r in src_rows[1:]]
            index = {"i": 0, "divergence": None}

            def decide(_m, _x, _det, lock, _actions=actions, _idx=index):
                k = _idx["i"]
                _idx["i"] += 1
                if k >= len(_actions):
                    a = [0, 0]
                else:
                    a = _actions[k]
                if lock and (a[0] != lock or a[1]):
                    _idx["divergence"] = dict(step=k + 1, recorded=a, live_lock=lock)
                    a = [lock, 0]
                return a, 0.0, 0.0

            folder = out_root / name
            folder.mkdir(parents=True)
            env = roll_env.arena(bonus=True, directed=True, landing=True, roster=ROSTER, horizon=HORIZON)
            try:
                t_wall = time.perf_counter()
                rows = p.collect(folder, name, env, torch_model, 20260000, det=False, decide=decide,
                                 buffer_lock=True, expected_enemy_guids=roll_env.ROSTERS[ROSTER],
                                 max_steps=4000)
                wall_s = round(time.perf_counter() - t_wall, 1)
            finally:
                env.close()
            summary = score_effective(rows)
            summary.update(episode=name, source=str(src.relative_to(ROOT)).replace("\\", "/"),
                           wall_s=wall_s, divergence=index["divergence"], rows=len(rows))
            results.append(summary)
            (out_root / (name + "_summary.json")).write_text(
                json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
            print(name, json.dumps(summary, ensure_ascii=False), flush=True)
        # Trigger clean idle pause on disconnect for user viewing/next steps.
        (out_root / "report.json").write_text(
            json.dumps(dict(replays=results), indent=2, ensure_ascii=False), encoding="utf-8")
        return out_root, results
    finally:
        if torch_model.env is not None:
            torch_model.env.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path,
                        default=ROOT / "artifacts/adr140_roll_explore" / f"replay_success_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    args = parser.parse_args()
    run_live(args.out)
