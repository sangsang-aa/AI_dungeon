r"""S2.5-P2 frozen acceptance A + B (offline / headless, no game required).

A. Offline projection
   - near-wall fixture + sample fixture, pack_step -> payload_to_raw ->
     project_cells, 3 frames (one synthetic enemy move), hand-computed cell
     tables compared cell by cell.
   - ConsoleApp(headless=True) must set SDL_VIDEODRIVER=dummy before pygame.
B. Headless receive + reset
   - 50 step(ep=1) -> reset(ep=2) -> 50 step + 5 bad datagrams.
   - received=106 / valid=101 / bad=5; reset clears per-episode metrics and
     trail; Episode shows payload episode=2 (no local +1); first packet must
     not produce a reset log line.

Evidence JSON: artifacts/p2_console_smoke.json (relative to repo root unless
--out overrides). Exit 0 iff pass.

Run:
    .venv\Scripts\python.exe .\scripts\p2_smoke.py
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from console.app import ConsoleApp  # noqa: E402
from console.map_view import project_cells  # noqa: E402
from etg_gym.telemetry import SCHEMA, pack_step  # noqa: E402

ARTIFACTS = ROOT / "artifacts"


# ----------------------------------------------------------------------
# hand-computed cell table (independent of obs.grid_obs)
# ----------------------------------------------------------------------
def hand_cells(payload: dict[str, Any]) -> dict[str, list[list[int]]]:
    """Compute the expected lit cells straight from the frozen 5.3 formulas."""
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
        cx = bx + int(c[0])
        cy = by + int(c[1])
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
    # Normalise to lists so direct equality with mask_cells() (also lists) works.
    return {k: [list(c) for c in sorted(v)] for k, v in out.items()}


def mask_cells(payload: dict[str, Any]) -> dict[str, list[list[int]]]:
    masks = project_cells(payload)
    return {
        k: [[gy, gx] for gy in range(64) for gx in range(64) if bool(mask[gy, gx])]
        for k, mask in masks.items()
    }


def load_fixture(name: str) -> dict[str, Any]:
    path = ARTIFACTS / name
    if not path.exists():
        raise FileNotFoundError(f"fixture missing: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def make_frames() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build 3 payload frames (one synthetic enemy move) + expected cells."""
    near = load_fixture("obs_v2_near_wall.json")
    sample = load_fixture("obs_v2_sample.json")

    f0 = pack_step(near, action=None, reward=0.0, info=None, episode=1, msg_type="step")
    f0["seq"] = 0
    f1_raw = copy.deepcopy(near)
    if f1_raw["room"]["enemies"]:
        e = f1_raw["room"]["enemies"][0]
        e["x"] = float(e["x"]) + 0.5  # synthetic enemy move, 2 cells at 0.25m
    f1 = pack_step(f1_raw, action=None, reward=0.0, info=None, episode=1, msg_type="step")
    f1["seq"] = 1
    f2 = pack_step(sample, action=None, reward=0.0, info=None, episode=1, msg_type="step")
    f2["seq"] = 2
    frames = [f0, f1, f2]
    expected = [hand_cells(f) for f in frames]
    return frames, expected


# ----------------------------------------------------------------------
# fake UDP stream for acceptance B
# ----------------------------------------------------------------------
def fake_stream() -> tuple[list[bytes], list[dict[str, Any]], list[dict[str, Any]]]:
    raw = load_fixture("obs_v2_near_wall.json")
    bad_datagrams = [
        b"\xff\xfe not utf8",
        b"{not json",
        json.dumps({"type": "step", "player": {}, "room": {}}).encode(),  # no schema
        json.dumps({"schema": "wrong.v9", "type": "step", "player": {}, "room": {}}).encode(),
        json.dumps({"schema": SCHEMA, "type": "jump", "player": {}, "room": {}}).encode(),
    ]
    datagrams: list[bytes] = []
    steps: list[dict[str, Any]] = []
    seq = 0
    for _ in range(50):
        r = copy.deepcopy(raw)
        r["seq"] = seq
        p = pack_step(r, reward=0.1, info={"death_count": 0}, episode=1)
        steps.append(p)
        datagrams.append(json.dumps(p, separators=(",", ":")).encode("utf-8"))
        seq += 1
    reset_raw = copy.deepcopy(raw)
    reset_raw["seq"] = seq
    reset_p = pack_step(reset_raw, reward=0.0, info={"death_count": 0},
                        episode=2, msg_type="reset")
    datagrams.append(json.dumps(reset_p, separators=(",", ":")).encode("utf-8"))
    seq += 1
    for _ in range(50):
        r = copy.deepcopy(raw)
        r["seq"] = seq
        r["player"]["hp"] = 2.0  # exercise hp_prev / damage after reset
        p = pack_step(r, reward=0.2, info={"death_count": 1}, episode=2)
        steps.append(p)
        datagrams.append(json.dumps(p, separators=(",", ":")).encode("utf-8"))
        seq += 1
    # interleave the five bad packets deterministically
    for i, bad in enumerate(bad_datagrams):
        datagrams.insert(10 + i * 18, bad)
    return datagrams, steps, [reset_p]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ARTIFACTS / "p2_console_smoke.json")
    args = ap.parse_args()

    evidence: dict[str, Any] = {"pass": False}
    checks: dict[str, bool] = {}

    # --- A: offline projection -----------------------------------------
    frames, expected = make_frames()
    frame_report: list[dict[str, Any]] = []
    channels_seen: dict[str, int] = {k: 0 for k in ("wall", "enemy", "bullet", "player")}
    for f, exp in zip(frames, expected):
        got = mask_cells(f)
        match = all(got[k] == exp[k] for k in ("wall", "enemy", "bullet", "player"))
        diff = {k: len(set(map(tuple, got[k])) ^ set(map(tuple, exp[k]))) for k in got}
        frame_report.append({"seq": f["seq"], "wall": got["wall"], "enemy": got["enemy"],
                             "bullet": got["bullet"], "player": got["player"],
                             "diff": diff, "match": match})
        for k, cells in got.items():
            channels_seen[k] += len(cells)
    evidence["frames"] = frame_report
    evidence["channels"] = channels_seen
    checks["A_frames_match"] = all(f["match"] for f in frame_report)
    checks["A_channels_positive"] = all(channels_seen[k] > 0 for k in
                                        ("wall", "enemy", "bullet", "player"))
    checks["A_enemy_moved"] = frame_report[0]["enemy"] != frame_report[1]["enemy"]

    # A: headless pump tick rate on A frames (dict input is allowed).
    a_app = ConsoleApp(udp_port=18767, headless=True)
    a_stats = a_app.pump([json.dumps(f).encode("utf-8") for f in frames])
    ticks_per_s = float(a_stats["ticks_per_s"])
    checks["A_headless_dummy"] = os.environ.get("SDL_VIDEODRIVER") == "dummy"
    checks["A_ticks_rate"] = ticks_per_s >= 20.0

    # --- B: headless receive + reset ----------------------------------
    datagrams, steps, resets = fake_stream()
    app = ConsoleApp(udp_port=18768, headless=True)
    stats = app.pump(datagrams)
    evidence["received"] = stats["received"]
    evidence["valid"] = stats["valid"]
    evidence["bad"] = stats["bad"]
    evidence["ticks_per_s"] = stats["ticks_per_s"]
    evidence["bad_reasons"] = stats["bad_reasons"]
    evidence["reset"] = stats["last_reset"]
    checks["B_counts"] = (
        stats["received"] == 106 and stats["valid"] == 101 and stats["bad"] == 5
    )
    checks["B_episode"] = stats["episode"] == 2
    checks["B_reset_clears"] = (
        stats["last_reset"] is not None
        and stats["last_reset"]["traj_before"] == 50
        and stats["last_reset"]["traj_after"] == 0
    )
    checks["B_final_steps"] = stats["steps"] == 50
    # First valid packet must not write a reset log line.
    first_app = ConsoleApp(udp_port=18769, headless=True)
    first_app.pump([datagrams[0]])
    checks["B_first_no_reset_log"] = len(first_app.state.logs) == 0

    evidence["checks"] = checks
    evidence["stats"] = stats
    evidence["pass"] = all(checks.values())
    text = json.dumps(evidence, indent=2, ensure_ascii=False)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(json.dumps({k: evidence[k] for k in
                      ("pass", "received", "valid", "bad", "ticks_per_s", "channels", "reset")},
                     indent=2, ensure_ascii=False))
    print(f"[checks] {json.dumps(checks, ensure_ascii=False)}")
    print(f"[out] wrote {args.out}")
    return 0 if evidence["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
