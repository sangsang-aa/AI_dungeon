"""ADR-139 stage 1 live probe: 2 Red only roster at the 180s horizon.

Same frozen 9x68 weight, deterministic sampling, no training bonus. One
episode (roster 3 = two red BulletShotgunMan, no Bullet Kin) verifies strict
GUID roster per frame, red volleys, clean reset, 180s clock/truncation and
offline wire replay. Reuses the ADR-137 live helpers unchanged.
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys
import traceback

import torch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

if __package__:
    from . import adr135_ppo as joint
    from . import adr137_long_live as live137
else:
    import adr135_ppo as joint
    import adr137_long_live as live137

from etg_gym.env import TWO_RED_ROSTER  # noqa: E402
from etg_gym.outcome import LONG_HORIZON  # noqa: E402

p = joint.p
t = joint.t
OUT_ROOT = ROOT / "artifacts/adr139_two_red"
HORIZON = LONG_HORIZON
ROSTER = 3
EPISODE = ("redonly", ROSTER, p.SEED + 13900)
ROSTER_LOG_MARK = "[S1-D] roster mode=3"
live137.ROSTERS[ROSTER] = TWO_RED_ROSTER  # register shared helper lookup


def write_json(path: Path, data) -> None:
    live137.write_json(path, data)


def live(out_root=None):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    model, weight_sha, record, original = live137.prior.frozen_model()
    dll = live137.check_dll()
    root = out_root or OUT_ROOT / ("stage1_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    root.mkdir(parents=True, exist_ok=False)
    with live137.prior.exclusive(root):
        print("Waiting for foreground fixed-room pause", flush=True)
        if not t.wait_ready(t.PERF_LOG, 120):
            raise TimeoutError("Foreground plugin pause required")
        log_before = live137.prior.plugin_log_text()
        mark_before = live137.prior.count_plugin_marks(log_before, ROSTER_LOG_MARK)
        name, roster, seed = EPISODE
        setup = dict(
            adr=139, stage=1, horizon=HORIZON, roster=roster, roster_guids=list(TWO_RED_ROSTER),
            weight=str(live137.prior.WEIGHT.relative_to(ROOT)).replace("\\", "/"),
            weight_sha256=weight_sha, weight_num_timesteps=int(model.num_timesteps),
            bonus_enabled=False, dll=dll, episode=[name, roster, seed],
        )
        write_json(root / "setup.json", setup)
        try:
            print("Episode", name, "roster", roster, seed, flush=True)
            folder, stats, summary = live137.run_episode(root, name, roster, seed, model)
            assert summary["attempt"] == 0 or summary["rejected"]
            write_json(root / (name + ".json"), summary)
            a = summary["analysis"]
            print(name, summary["reason"], summary["seconds"], "dmg", summary["damage"],
                  "volleys", a["shotgun_volley_clusters"], "rejected", len(summary["rejected"]),
                  flush=True)
            untouched = all(torch.equal(original[k], v)
                            for k, v in model.policy.state_dict().items())
            if not untouched:
                raise RuntimeError("Frozen policy weights changed during probe")
            log_after = live137.prior.plugin_log_text()
            mark_after = live137.prior.count_plugin_marks(log_after, ROSTER_LOG_MARK)
            integrity = bool(summary["replay_verified"] and summary["wire_verified"]
                             and a["roster_guids_always_ok"]
                             and a["enemy_count_values"] == [2])
            fired = a["shotgun_volley_clusters"] > 0
            horizon_ok = (summary["reason"] == "timeout" and summary["seconds"] == HORIZON) \
                or summary["reason"] == "death"
            report = dict(
                stage=1, horizon=HORIZON, roster=roster, roster_guids=list(TWO_RED_ROSTER),
                episode=summary, weights_unchanged=True,
                rejected_total=len(summary["rejected"]),
                plugin_roster3_log_delta=mark_after - mark_before,
                red_enemy_fired=fired, replay_and_wire_verified=integrity,
                horizon_180_timeout_seen=summary["reason"] == "timeout",
                passed=bool(integrity and fired and mark_after > mark_before and horizon_ok),
                dll=dll,
            )
            write_json(root / "report.json", report)
            print("passed", report["passed"], "fired", fired,
                  "roster3_log_delta", report["plugin_roster3_log_delta"],
                  "timeout", report["horizon_180_timeout_seen"], flush=True)
            return root, report
        except Exception:
            write_json(root / "interruption.json", dict(error=traceback.format_exc()))
            raise


def verify(root: Path):
    """Offline re-verification of a live stage 1 directory (no game/TCP)."""
    torch.set_num_threads(1)
    setup = p.load(root / "setup.json")
    saved_report = p.load(root / "report.json")
    model, weight_sha, _, original = live137.prior.frozen_model()
    assert weight_sha == setup["weight_sha256"]
    assert setup["horizon"] == HORIZON and setup["roster"] == ROSTER
    name, roster, seed = EPISODE
    saved = p.load(root / (name + ".json"))
    folder = root / name / str(saved.get("attempt", 0))
    stats, _ = joint.replay(folder, name, model, seed, True, False, False,
                            roster=roster, horizon=HORIZON)
    rows = p.read_rows(folder / (name + ".jsonl"))
    analysis = live137.analyze_rows(rows, roster)
    summary = live137.validate_episode(name, roster, seed, rows, stats, analysis)
    summary["attempt"] = saved.get("attempt", 0)
    summary["rejected"] = saved.get("rejected", [])
    for key in ("episode", "roster", "seed", "deterministic", "steps", "reason", "seconds",
                "damage", "starts", "effective", "roll_hits", "contacts", "max_dt_ms",
                "reset", "analysis", "attempt", "rejected"):
        assert summary[key] == saved[key], (name, key, summary[key], saved[key])
    assert all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
    assert saved_report["passed"] is True
    assert saved_report["replay_and_wire_verified"] is True
    assert saved_report["red_enemy_fired"] is True
    print("verify OK:", root)
    return summary


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        if args.root is None:
            parser.error("--verify requires a directory")
        verify(args.root)
    else:
        live(args.out)
