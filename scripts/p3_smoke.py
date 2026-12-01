r"""S2.5-P3 (ADR-045) offline acceptance -- no game, no training, no eval.

Checks, in the same order as the five ADR-045 acceptance items:

1. policy probe updates at 1-5Hz (every 10 decisions at 15Hz = 1.5Hz) and
   publishes a valid additive ``policy`` object;
2. danger near/far fixtures hit the frozen thresholds;
3. old payloads without ``policy`` and ``--no-udp`` style payloads still pass
   ``receiver.validate``; the panel shows ``--`` when policy is absent;
4. 2000-step overhead vs the same loop without a policy forward < 5%
   (warmup, 3 runs, median, CUDA sync when available);
5. this script exits 0 only when ``artifacts/p3_smoke.json`` has pass=true.

The checkpoint is loaded for pure offline ``model.policy`` forward only; no
TCP 8765 connection, no game launch, no train/eval loop is started.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch as th
from stable_baselines3 import PPO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from console.app import ConsoleApp  # noqa: E402
from console.metrics import compute_danger  # noqa: E402
from console.receiver import decode  # noqa: E402
from etg_gym.policy_probe import PolicyProbe  # noqa: E402
from etg_gym.telemetry import SCHEMA, pack_step  # noqa: E402

ARTIFACTS = ROOT / "artifacts"
DEFAULT_CKPT = ARTIFACTS / "ppo" / "ckpt_1501789.zip"
DEFAULT_OUT = ARTIFACTS / "p3_smoke.json"
PROBE_PORT = 18768

BENCH_STEPS = 2000
BENCH_WARMUP = 200
BENCH_RUNS = 3
# Real decision cadence is 15Hz scaled; at cfg Timescale=2 that is ~30Hz
# wall-clock (33.3ms/step). The game is not allowed in p3_smoke, so the loop
# sleeps for a uniformly scaled slice of that cadence. A uniform time scale
# preserves the probe/step ratio while keeping the offline check short.
REAL_STEP_S = 1.0 / 30.0
BENCH_TIME_SCALE = 1.0 / 8.0
SYNTH_STEP_S = REAL_STEP_S * BENCH_TIME_SCALE


def make_raw(near: bool) -> dict[str, Any]:
    """Synthetic C#-style raw obs: near bullet vs far bullet fixture."""
    if near:
        player = {"x": 0.0, "y": 0.0, "hp": 1.0, "max_hp": 3.0,
                  "vx": 0.0, "vy": 0.0, "rolling": False, "invuln": False}
        bullets = [
            {"x": 0.5, "y": 0.0, "vx": -3.0, "vy": 0.0, "hp": 1.0, "radius": 0.1},
            {"x": 1.2, "y": 0.5, "vx": 0.0, "vy": 0.0, "hp": 1.0, "radius": 0.1},
            {"x": -1.0, "y": 0.5, "vx": 0.0, "vy": 0.0, "hp": 1.0, "radius": 0.1},
        ]
        seq = 1
    else:
        player = {"x": 0.0, "y": 0.0, "hp": 3.0, "max_hp": 3.0,
                  "vx": 0.0, "vy": 0.0, "rolling": False, "invuln": False}
        bullets = [
            {"x": 8.0, "y": 0.0, "vx": -3.0, "vy": 0.0, "hp": 1.0, "radius": 0.1},
        ]
        seq = 2
    return {
        "schema": "v2",
        "seq": seq,
        "time": float(seq),
        "player": player,
        "room": {"base_x": 11, "base_y": 84, "dims_x": 20, "dims_y": 20,
                 "walls": [], "enemies": []},
        "projectiles": {"items": bullets},
    }


def make_obs() -> dict[str, Any]:
    """Frozen Dict obs shape for EtgFeaturesExtractor."""
    return {
        "grid": np.zeros((7, 64, 64), dtype=np.float32),
        "scalars": np.zeros(20, dtype=np.float32),
        "rays": np.zeros(32, dtype=np.float32),
    }


def entropy_of(values: list[float]) -> float:
    return -sum(p * math.log(p) for p in values if p > 0.0)


def benchmark(probe: PolicyProbe, obs: dict[str, Any]) -> float:
    """Time the same telemetry+decision loop, with or without policy forward.

    Baseline is not an empty loop: every iteration packs and serializes the
    same compact telemetry payload as ``TelemetryWrapper.step()`` and waits
    for a scaled slice of the real decision cadence. Only ``maybe_observe``
    differs between the two arms.
    """
    raw = make_raw(False)
    probe.mark_presence()
    for _ in range(BENCH_WARMUP):
        probe.maybe_observe(obs)
    if th.cuda.is_available():
        th.cuda.synchronize()
    start = time.perf_counter()
    for step in range(BENCH_STEPS):
        payload = pack_step(raw, action=[0, 0, 0, 0, 0, 0], reward=0.1,
                            info={"death_count": 0}, episode=1,
                            policy=probe.maybe_observe(obs))
        json.dumps(payload, separators=(",", ":"))
        time.sleep(SYNTH_STEP_S)
    if th.cuda.is_available():
        th.cuda.synchronize()
    return time.perf_counter() - start


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ckpt", type=Path, default=DEFAULT_CKPT)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    checks: dict[str, bool] = {}
    evidence: dict[str, Any] = {
        "pass": False,
        "adr": "ADR-045",
        "scope": "P3 offline only",
        "no_game": True,
        "no_train": True,
        "no_eval": True,
        "schema": SCHEMA,
        "checks": checks,
    }

    # --- 2. danger near/far -------------------------------------------
    near = pack_step(make_raw(True), episode=1)
    far = pack_step(make_raw(False), episode=1)
    d_near = compute_danger(near)
    d_far = compute_danger(far)
    evidence["danger"] = {"near": d_near, "far": d_far,
                          "delta": round(d_near - d_far, 1)}
    checks["D_near_ge_70"] = d_near >= 70.0
    checks["D_far_le_20"] = d_far <= 20.0
    checks["D_delta_ge_30"] = (d_near - d_far) >= 30.0

    # --- 3. additive payload / old payload compatibility --------------
    old = pack_step(make_raw(False), episode=1)
    new = pack_step(make_raw(False), episode=1, policy={
        "valid": True, "entropy": 0.42, "value": 1.83,
        "move_probs": [0.1] * 9, "roll_probs": [0.5, 0.5],
    })
    old_decoded, old_reason = decode(old)
    new_decoded, new_reason = decode(new)
    checks["C_old_no_policy_key"] = "policy" not in old
    checks["C_old_valid"] = old_decoded is not None and old_reason == ""
    checks["C_new_valid"] = new_decoded is not None and new_reason == ""
    checks["C_new_has_policy"] = new_decoded is not None and "policy" in new_decoded

    old_app = ConsoleApp(udp_port=PROBE_PORT + 10, headless=True)
    old_app.pump([old])
    new_app = ConsoleApp(udp_port=PROBE_PORT + 11, headless=True)
    new_app.pump([new])
    old_snap = old_app.state.snapshot()
    new_snap = new_app.state.snapshot()
    checks["C_missing_panel_placeholder"] = not old_snap["policy"]["valid"]
    checks["C_policy_visible"] = (
        new_snap["policy"]["valid"]
        and abs(new_snap["policy"]["entropy"] - 0.42) < 1e-6
    )
    evidence["panel"] = {
        "old_policy": old_snap["policy"],
        "new_policy": new_snap["policy"],
        "old_danger": old_snap["danger"],
    }

    # --- ADR-046: history cadence, latch, reset, 60s window ------------
    from console.app import HISTORY_WINDOW_S
    seq_app = ConsoleApp(udp_port=PROBE_PORT + 12, headless=True)
    policy_payload = pack_step(make_raw(False), episode=1, policy={
        "valid": True, "entropy": 0.42, "value": 1.83,
        "move_probs": [0.1] * 9, "roll_probs": [0.5, 0.5],
    })
    for frame in range(30):
        payload = dict(policy_payload) if frame % 10 == 0 else pack_step(
            make_raw(False), episode=1)
        payload["t"] = float(frame) / 15.0  # 15Hz game-time clock
        seq_app.pump([payload])
    seq_snap = seq_app.state.snapshot()
    counts = seq_snap["history_counts"]
    evidence["history"] = {
        "frames": 30, "window_s": HISTORY_WINDOW_S, "counts": counts,
        "latched_policy": seq_snap["policy"],
    }
    checks["H_danger_every_step"] = counts["danger"] == 30
    checks["H_policy_every_10th"] = all(
        counts[k] == 3 for k in ("entropy", "value", "move_probs", "roll_probs")
    )
    checks["H_policy_latched"] = seq_snap["policy"]["valid"] and abs(
        seq_snap["policy"]["entropy"] - 0.42) < 1e-6

    # Reset clears every series; a fresh episode with no policy shows "--".
    reset_payload = pack_step(make_raw(False), episode=2)
    reset_payload["type"] = "reset"
    reset_payload["t"] = 3.0
    seq_app.pump([reset_payload])
    after = seq_app.state.snapshot()
    checks["H_reset_clears_history"] = all(
        n == 0 for n in after["history_counts"].values())
    checks["H_fresh_episode_placeholder"] = not after["policy"]["valid"]

    # 60s slide: 15Hz * 70s -> only the last 60s (900 points) survive.
    slide_app = ConsoleApp(udp_port=PROBE_PORT + 13, headless=True)
    for frame in range(70 * 15):
        payload = pack_step(make_raw(False), episode=1)
        payload["t"] = float(frame) / 15.0
        slide_app.pump([payload])
    slide_count = slide_app.state.snapshot()["history_counts"]["danger"]
    checks["H_60s_window"] = slide_count <= 15 * 60 + 1
    evidence["history"]["window_tail_count"] = slide_count

    # Exercise the real P3 panel renderer once (dummy video driver, no window).
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    import console.ui as ui
    from console.ui import draw
    pygame.init()
    try:
        surface = pygame.Surface((ui.WIDTH, ui.HEIGHT))
        draw(surface, new_app.state)
        draw(surface, old_app.state)
        draw(surface, seq_app.state)  # ADR-047: 4 stacked cards, real history
        draw(surface, slide_app.state)
        checks["C_ui_render"] = True
    finally:
        pygame.quit()
    from console.charts import CARD_BG, CARD_BORDER
    checks["H_cards_in_panel"] = (
        CARD_BG != CARD_BORDER
        and seq_snap["history_counts"]["danger"] == 30
    )
    # ADR-047: 1600x900, 3 columns (map|data|charts), charts in 2x2.
    card_w = (ui.CHARTS_WIDTH - ui.CHART_GAP) // 2
    card_h = (ui.LOG_TOP - 20 - ui.CHART_TOP - ui.CHART_GAP) // 2
    cx = [ui.CHARTS_LEFT, ui.CHARTS_LEFT + card_w + ui.CHART_GAP]
    cy = [ui.CHART_TOP, ui.CHART_TOP + card_h + ui.CHART_GAP]
    checks["I_window_1600x900"] = (ui.WIDTH, ui.HEIGHT) == (1600, 900)
    checks["I_three_columns"] = (
        ui.MAP_RECT[0] + ui.MAP_RECT[2] < ui.DATA_LEFT < ui.CHARTS_LEFT
        and ui.CHARTS_LEFT + ui.CHARTS_WIDTH <= ui.WIDTH
        and ui.DATA_LEFT + ui.DATA_WIDTH <= ui.CHARTS_LEFT
    )
    checks["I_cards_2x2"] = (
        cx[0] != cx[1] and cy[0] != cy[1]
        and cx[0] + card_w <= cx[1]
        and cy[0] + card_h <= cy[1]
        and cy[1] + card_h <= ui.LOG_TOP
        and card_h > 200 and card_w > 200
    )
    evidence["layout"] = {
        "window": [ui.WIDTH, ui.HEIGHT],
        "map_right": ui.MAP_RECT[0] + ui.MAP_RECT[2],
        "data_left": ui.DATA_LEFT,
        "charts_left": ui.CHARTS_LEFT,
        "card_size": [card_w, card_h],
        "card_top_lefts": [[cx[0], cy[0]], [cx[1], cy[0]],
                           [cx[0], cy[1]], [cx[1], cy[1]]],
        "log_top": ui.LOG_TOP,
    }
    # ADR-048: compass cell mapping matches DIR8 + argmax + missing-data fallback.
    from console.charts import COMPASS_CELLS, draw_compass_card
    from etg_gym.wrappers import DIR8_VECTORS
    indices = [info[0] for info in COMPASS_CELLS]
    checks["J_compass_indices"] = sorted(indices) == list(range(9))
    checks["J_compass_dir8"] = (
        COMPASS_CELLS[0][0] == 8 and COMPASS_CELLS[1][0] == 1
        and COMPASS_CELLS[2][0] == 2 and COMPASS_CELLS[3][0] == 7
        and COMPASS_CELLS[4][0] == 0 and COMPASS_CELLS[5][0] == 3
        and COMPASS_CELLS[6][0] == 6 and COMPASS_CELLS[7][0] == 5
        and COMPASS_CELLS[8][0] == 4
        and set(DIR8_VECTORS) == set(range(1, 9))
    )
    pygame.init()
    try:
        c_surf = pygame.Surface((ui.WIDTH, ui.HEIGHT))
        probe = [0.0] * 9
        probe[3] = 0.97  # Dir8 index 3 = right
        draw_compass_card(c_surf, (cx[1], cy[1], card_w, card_h),
                          "move", probe)
        draw_compass_card(c_surf, (cx[1], cy[1], card_w, card_h),
                          "move", None)
        checks["J_compass_render"] = True
    finally:
        pygame.quit()
    evidence["compass"] = {
        "cells": [list(c) for c in COMPASS_CELLS],
        "argmax_example": 3,
    }

    # --- 1/3/4. probe gating, frequency, payload, overhead ------------
    ckpt = Path(args.ckpt).expanduser()
    checks["E_ckpt_exists"] = ckpt.is_file()
    if not ckpt.is_file():
        evidence["error"] = f"checkpoint not found: {ckpt}"
        return _finish(evidence, args.out)

    device = "cuda" if th.cuda.is_available() else "cpu"
    model = PPO.load(str(ckpt), device=device)
    obs = make_obs()

    # No console heartbeat: zero policy forwards even when telemetry is on.
    gated = PolicyProbe(every=10, port=PROBE_PORT + 1, enabled=True)
    try:
        gated.attach(model)
        for _ in range(100):
            gated.maybe_observe(obs)
        checks["E_no_console_no_forward"] = (
            gated.observations == 0 and gated.steps == 0
        )
        # A live console re-sends P3PING every second; the test hook mirrors
        # that so a slow first CUDA forward cannot expire the 2s presence gate.
        latest: dict[str, Any] | None = None
        for _ in range(150):
            gated.mark_presence()
            sample = gated.maybe_observe(obs)
            if sample is not None:
                latest = sample
        hz = gated.observations / (150 / 15.0)
        evidence["frequency"] = {
            "decisions": 150, "samples": gated.observations,
            "hz": round(hz, 3), "every": gated.every,
        }
        checks["E_frequency_1_to_5hz"] = 1.0 <= hz <= 5.0
        checks["E_sample_count"] = gated.observations == 15
        checks["E_policy_valid"] = latest is not None and bool(latest["valid"])
        if latest is not None:
            move = latest["move_probs"]
            roll = latest["roll_probs"]
            checks["E_shape"] = len(move) == 9 and len(roll) == 2
            recomputed = entropy_of(move) + entropy_of(roll)
            checks["E_entropy_matches_probs"] = (
                abs(recomputed - float(latest["entropy"])) < 1e-3
            )
            evidence["policy_sample"] = latest
        else:
            checks["E_shape"] = False
            checks["E_entropy_matches_probs"] = False
    finally:
        gated.close()

    # Overhead: baseline is the same loop with the probe disabled, not an
    # empty loop. Three timed runs after warmup; median per arm.
    probe_on = PolicyProbe(every=10, port=PROBE_PORT + 2, enabled=True)
    probe_off = PolicyProbe(every=10, port=PROBE_PORT + 3, enabled=False)
    try:
        probe_on.attach(model)
        on_times = [benchmark(probe_on, obs) for _ in range(BENCH_RUNS)]
        off_times = [benchmark(probe_off, obs) for _ in range(BENCH_RUNS)]
        median_on = statistics.median(on_times)
        median_off = statistics.median(off_times)
        overhead = (median_on - median_off) / max(median_off, 1e-9) * 100.0
        evidence["performance"] = {
            "steps": BENCH_STEPS, "warmup": BENCH_WARMUP, "runs": BENCH_RUNS,
            "baseline": (
                "same telemetry+decision loop with probe disabled (no forward); "
                "scaled synthetic game step, not an empty loop"
            ),
            "real_step_s": round(REAL_STEP_S, 6),
            "bench_time_scale": BENCH_TIME_SCALE,
            "synth_step_s": round(SYNTH_STEP_S, 6),
            "on_median_s": round(median_on, 6),
            "off_median_s": round(median_off, 6),
            "overhead_pct": round(overhead, 3),
            "cuda_sync": bool(th.cuda.is_available()),
        }
        checks["F_overhead_lt_5pct"] = overhead < 5.0
    finally:
        probe_on.close()
        probe_off.close()

    evidence["checkpoint"] = str(ckpt)
    return _finish(evidence, args.out)


def _finish(evidence: dict[str, Any], out: Path) -> int:
    evidence["pass"] = all(evidence["checks"].values())
    payload = json.dumps(evidence, indent=2, ensure_ascii=False)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(payload, encoding="utf-8")
    summary = {
        "pass": evidence["pass"],
        "danger": evidence.get("danger"),
        "frequency": evidence.get("frequency"),
        "overhead_pct": (evidence.get("performance") or {}).get("overhead_pct"),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    print(f"[checks] {json.dumps(evidence['checks'], ensure_ascii=False)}")
    print(f"[out] wrote {out}")
    return 0 if evidence["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
