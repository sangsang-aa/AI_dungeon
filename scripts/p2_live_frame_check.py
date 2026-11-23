r"""S2.5-P2 acceptance C: live JSONL frames vs hand-computed coordinate table.

The recorded JSONL lines are exactly the telemetry payloads (``pack_step``
output), so they can be fed straight to ``console.map_view.project_cells``.
For each of 3 frames (spread across the session by ``seq``) we recompute the
expected lit cells from the frozen 5.3 formulas and require a cell-by-cell
match on wall / enemy / bullet / player. Any mismatch prints its ``seq`` and
fails (frozen 5.6-C).

Run (after p1_live_wrap --session-root ...):
    .venv\Scripts\python.exe .\scripts\p2_live_frame_check.py \
        --session artifacts/sessions/20261123_161914_106463 \
        --out artifacts/p2_live_frame_check.json

With no --session, the newest session under artifacts/sessions is used.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from console.map_view import project_cells  # noqa: E402
from etg_gym.recorder import SessionRecorder  # noqa: E402

DEFAULT_SESSIONS = ROOT / "artifacts" / "sessions"


def hand_cells(payload: dict[str, Any]) -> dict[str, list[list[int]]]:
    """Independent 5.3 implementation; no call into obs.grid_obs."""
    px = float(payload["player"]["x"])
    py = float(payload["player"]["y"])
    room = payload.get("room") or {}
    bx = int(room.get("base_x", 0))
    by = int(room.get("base_y", 0))

    def cell(wx: float, wy: float) -> tuple[int, int]:
        return int(math.floor((wx - px) / 0.25 + 32)), int(math.floor((wy - py) / 0.25 + 32))

    out: dict[str, set[tuple[int, int]]] = {
        "wall": set(), "enemy": set(), "bullet": set(), "player": set(),
    }
    for c in room.get("walls") or []:
        if not isinstance(c, (list, tuple)) or len(c) < 2:
            continue
        cx, cy = bx + int(c[0]), by + int(c[1])
        for ix in range(4):
            for iy in range(4):
                gx, gy = cell(cx + (ix + 0.5) / 4.0, cy + (iy + 0.5) / 4.0)
                if 0 <= gx < 64 and 0 <= gy < 64:
                    out["wall"].add((gy, gx))
    for e in payload.get("enemies") or []:
        gx, gy = cell(float(e.get("x", 0.0)), float(e.get("y", 0.0)))
        if 0 <= gx < 64 and 0 <= gy < 64:
            out["enemy"].add((gy, gx))
    for b in payload.get("projectiles") or []:
        gx, gy = cell(float(b.get("x", 0.0)), float(b.get("y", 0.0)))
        if 0 <= gx < 64 and 0 <= gy < 64:
            out["bullet"].add((gy, gx))
    out["player"].add((32, 32))
    return {k: [list(c) for c in sorted(v)] for k, v in out.items()}


def mask_cells(payload: dict[str, Any]) -> dict[str, list[list[int]]]:
    masks = project_cells(payload)
    return {
        k: [[gy, gx] for gy in range(64) for gx in range(64) if bool(mask[gy, gx])]
        for k, mask in masks.items()
    }


def latest_session() -> Path | None:
    sessions = SessionRecorder.list_sessions(DEFAULT_SESSIONS)
    return sessions[-1] if sessions else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=ROOT / "artifacts" / "p2_live_frame_check.json")
    args = ap.parse_args()

    session = args.session or latest_session()
    if session is None or not Path(session).exists():
        print("[frame-check] no session found", file=sys.stderr)
        return 1

    frames_all: list[dict[str, Any]] = []
    for ep in SessionRecorder.list_episodes(session):
        frames_all.extend(SessionRecorder.read_episode(ep))
    if not frames_all:
        print("[frame-check] session has no frames", file=sys.stderr)
        return 1
    frames_all.sort(key=lambda p: int(p.get("seq", -1)))

    # 3 frames spread across the session: first, middle, last.
    idxs = sorted({0, len(frames_all) // 2, len(frames_all) - 1})
    report: list[dict[str, Any]] = []
    all_match = True
    for idx in idxs:
        p = frames_all[idx]
        got = mask_cells(p)
        exp = hand_cells(p)
        diff = {k: len(set(map(tuple, got[k])) ^ set(map(tuple, exp[k]))) for k in got}
        match = all(v == 0 for v in diff.values()) and all(got[k] == exp[k] for k in got)
        all_match = all_match and match
        entry = {
            "seq": int(p.get("seq", -1)),
            "episode": int(p.get("episode", 0)),
            "type": p.get("type"),
            "diff": diff,
            "match": match,
            "counts": {k: len(got[k]) for k in got},
            "wall": got["wall"], "enemy": got["enemy"],
            "bullet": got["bullet"], "player": got["player"],
        }
        report.append(entry)
        if not match:
            print(f"[frame-check] MISMATCH seq={entry['seq']} diff={diff}", file=sys.stderr)

    evidence = {
        "pass": all_match,
        "session": str(session),
        "total_frames": len(frames_all),
        "sampled_seqs": [f["seq"] for f in report],
        "channels_nonempty": {
            k: any(f["counts"][k] > 0 for f in report)
            for k in ("wall", "enemy", "bullet", "player")
        },
        "frames": report,
    }
    text = json.dumps(evidence, indent=2, ensure_ascii=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in
                      ("pass", "session", "total_frames", "sampled_seqs", "channels_nonempty")},
                     indent=2, ensure_ascii=False))
    print(f"[out] wrote {args.out}")
    return 0 if all_match else 1


if __name__ == "__main__":
    raise SystemExit(main())
