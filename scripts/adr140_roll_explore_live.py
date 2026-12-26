"""ADR-140 stage 1 live probe: threat-gated roll attempt credit + roll explore mixture on TCP.

One frozen 9x68 weight (no optimizer, weights unchanged) episode on roster 3
(2 Red only) at 180s, collected with A-stage parameters (attempt_bonus=0.02,
roll_lambda=0.2, movement mix on). Verifies clean reset, strict roster GUIDs,
clock, real-TCP attempt credit arithmetic, full replay (`joint.replay` through
`Wire`) and a second offline `--verify` pass without touching game or weights.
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
    from . import adr135_coverage as coverage
    from . import adr135_ppo as joint
    from . import adr137_long_live as live137
    from . import adr140_roll_explore_short as short
else:
    import adr135_coverage as coverage
    import adr135_ppo as joint
    import adr137_long_live as live137
    import adr140_roll_explore_short as short

from etg_gym.dodge import BONUS, MAX_PAID  # noqa: E402
from etg_gym.env import TWO_RED_ROSTER  # noqa: E402
from etg_gym.outcome import LONG_HORIZON  # noqa: E402

p = joint.p
t = joint.t
OUT_ROOT = ROOT / "artifacts/adr140_roll_explore"
HORIZON = LONG_HORIZON
ROSTER = 3
EPISODE = ("probe_redonly", ROSTER, p.SEED + 14000)
RATE = 0.02
LAM = 0.2
ROSTER_LOG_MARK = "[S1-D] roster mode=3"
# C# is untouched by ADR-140: must equal ADR-139's deployed plugin.
EXPECTED_DLL_SHA256 = "d54538208afad7f31c9178e26d26bddbae587039c09de1b3a77d8b0f69d7d5b2"
live137.ROSTERS[ROSTER] = TWO_RED_ROSTER  # register shared helper lookup


def write_json(path: Path, data) -> None:
    live137.write_json(path, data)


def check_dll():
    dll = live137.check_dll()
    if dll["deployed_dll_sha256"] != EXPECTED_DLL_SHA256:
        raise RuntimeError(f"Deployed DLL changed since ADR-139: {dll}")
    return dll


def validate_probe(name, roster, seed, rows, stats, analysis):
    if len(rows) < 2 or not rows[-1]["terminated"] or rows[-1]["truncated"]:
        raise RuntimeError(f"{name}: episode did not terminate cleanly")
    reset = live137.reset_summary(rows[0]["raw"])
    if (reset["hp"] != 3 or reset["max_hp"] != 3 or reset["invuln"] or reset["rolling"]
            or reset["projectile_count"] != 0 or not reset["fixed"] or reset["escape_count"]):
        raise RuntimeError(f"{name}: dirty reset {reset}")
    if reset["enemy_guids"] != sorted(TWO_RED_ROSTER):
        raise RuntimeError(f"{name}: reset roster mismatch")
    if not analysis["roster_guids_always_ok"] or analysis["enemy_count_values"] != [2]:
        raise RuntimeError(f"{name}: roster changed during episode")
    if not analysis["clock_monotone_ok"] or stats["max_dt_ms"] > 200:
        raise RuntimeError(f"{name}: clock or dt invalid")
    if not (stats["deterministic"] is False and stats["training"] is True
            and stats["bonus_enabled"] is True):
        raise RuntimeError(f"{name}: metadata mismatch")
    if stats["reason"] == "timeout":
        if abs(stats["seconds"] - HORIZON) > 1e-6 or analysis["clock_last"] != 0.0:
            raise RuntimeError(f"{name}: timeout clock mismatch")
    elif stats["reason"] != "death":
        raise RuntimeError(f"{name}: unexpected reason {stats['reason']}")
    return dict(
        episode=name, roster=roster, seed=seed, deterministic=False, training=True,
        bonus_enabled=True, attempt_bonus_rate=RATE, roll_lambda=LAM,
        steps=stats["steps"], reason=stats["reason"], seconds=stats["seconds"],
        damage=stats["damage"], starts=stats["starts"], crossed=stats["crossed"],
        matched=stats["matched"], effective=stats["effective"],
        roll_hits=stats["roll_hits"], contacts=stats["contacts"],
        candidate=stats["candidate"], survival=stats["survival"],
        score=stats["score"], max_dt_ms=stats["max_dt_ms"], flags=stats["flags"],
        reset=reset, analysis=analysis, replay_verified=True, wire_verified=True)


def run_episode(root: Path, name: str, roster: int, seed: int, model):
    rejected = []
    for attempt in range(4):
        folder = root / name / str(attempt)
        if not folder.exists():
            if attempt and not t.wait_ready(t.PERF_LOG, 90):
                raise TimeoutError("Need stable foreground game before retry")
            folder.mkdir(parents=True)
            print("Collecting", name, "roster", roster, attempt, flush=True)
            try:
                joint.capture(folder, name, model, seed, False, True, True,
                              roster=roster, horizon=HORIZON, roll_lambda=LAM, attempt_bonus=RATE)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = coverage.check_rejection(folder, name, model, seed, det=False, mix=True,
                                              bonus=True, roster=roster, horizon=HORIZON,
                                              roll_lambda=LAM, attempt_bonus=RATE)
            rejected.append(dict(attempt=attempt, reason=reason))
            print("Rejected", name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        stats, _ = joint.replay(folder, name, model, seed, False, True, True,
                                roster=roster, horizon=HORIZON, roll_lambda=LAM, attempt_bonus=RATE)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = live137.analyze_rows(rows, roster)
        summary = validate_probe(name, roster, seed, rows, stats, analysis)
        att = short.attempt_summary(rows, RATE)
        summary.update(attempt_paid=att["paid"], attempt_eligible=att["eligible"],
                       attempt_credit=att["credit"])
        summary["attempt"] = attempt
        summary["rejected"] = rejected
        return folder, stats, summary
    raise RuntimeError("Retry limit reached")


def live(out_root=None):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    model, weight_sha, record, original = live137.prior.frozen_model()
    dll = check_dll()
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
            adr=140, stage=1, horizon=HORIZON, roster=roster, roster_guids=list(TWO_RED_ROSTER),
            weight=str(live137.prior.WEIGHT.relative_to(ROOT)).replace("\\", "/"),
            weight_sha256=weight_sha, weight_num_timesteps=int(model.num_timesteps),
            bonus_enabled=True, attempt_bonus=RATE, roll_lambda=LAM, train=True, det=False,
            dll=dll, episode=[name, roster, seed],
        )
        write_json(root / "setup.json", setup)
        try:
            print("Episode", name, "roster", roster, seed, flush=True)
            folder, stats, summary = run_episode(root, name, roster, seed, model)
            write_json(root / (name + ".json"), summary)
            a = summary["analysis"]
            print(name, summary["reason"], summary["seconds"], "dmg", summary["damage"],
                  "starts", summary["starts"], "attempt_paid", summary["attempt_paid"],
                  "effective", summary["effective"], "rejected", len(summary["rejected"]),
                  flush=True)
            untouched = all(torch.equal(original[k], v)
                            for k, v in model.policy.state_dict().items())
            if not untouched:
                raise RuntimeError("Frozen policy weights changed during probe")
            log_after = live137.prior.plugin_log_text()
            mark_after = live137.prior.count_plugin_marks(log_after, ROSTER_LOG_MARK)
            integrity = bool(summary["replay_verified"] and summary["wire_verified"]
                             and a["roster_guids_always_ok"] and a["enemy_count_values"] == [2])
            expected_candidate = round(min(MAX_PAID, summary["effective"]) * BONUS, 6) \
                + summary["attempt_credit"]
            arithmetic_ok = abs(summary["candidate"] - expected_candidate) < 1e-6 \
                and summary["attempt_paid"] <= MAX_PAID
            fired = a["shotgun_volley_clusters"] > 0
            credit_seen = summary["attempt_paid"] > 0
            report = dict(
                stage=1, horizon=HORIZON, roster=roster, roster_guids=list(TWO_RED_ROSTER),
                episode=summary, weights_unchanged=True,
                rejected_total=len(summary["rejected"]),
                plugin_roster3_log_delta=mark_after - mark_before,
                red_enemy_fired=fired, replay_and_wire_verified=integrity,
                bonus_arithmetic_ok=bool(arithmetic_ok),
                attempt_credit_observed_live=bool(credit_seen),
                passed=bool(integrity and arithmetic_ok and fired and credit_seen
                            and mark_after > mark_before),
                dll=dll,
            )
            write_json(root / "report.json", report)
            print("passed", report["passed"], "attempt_credit_observed_live", credit_seen,
                  "arithmetic_ok", arithmetic_ok, "rejected_total", report["rejected_total"],
                  flush=True)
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
    assert setup["attempt_bonus"] == RATE and setup["roll_lambda"] == LAM
    name, roster, seed = EPISODE
    saved = p.load(root / (name + ".json"))
    folder = root / name / str(saved.get("attempt", 0))
    stats, _ = joint.replay(folder, name, model, seed, False, True, True,
                            roster=roster, horizon=HORIZON, roll_lambda=LAM, attempt_bonus=RATE)
    rows = p.read_rows(folder / (name + ".jsonl"))
    analysis = live137.analyze_rows(rows, roster)
    summary = validate_probe(name, roster, seed, rows, stats, analysis)
    att = short.attempt_summary(rows, RATE)
    summary.update(attempt_paid=att["paid"], attempt_eligible=att["eligible"],
                   attempt_credit=att["credit"])
    summary["attempt"] = saved.get("attempt", 0)
    summary["rejected"] = saved.get("rejected", [])
    for key in ("episode", "roster", "seed", "deterministic", "training", "bonus_enabled",
                "attempt_bonus_rate", "roll_lambda", "steps", "reason", "seconds", "damage",
                "starts", "crossed", "matched", "effective", "roll_hits", "contacts",
                "candidate", "survival", "score", "max_dt_ms", "flags", "reset", "analysis",
                "attempt_paid", "attempt_eligible", "attempt_credit", "attempt", "rejected"):
        assert summary[key] == saved[key], (name, key, summary[key], saved[key])
    assert all(torch.equal(original[k], v) for k, v in model.policy.state_dict().items())
    assert saved_report["passed"] is True
    assert saved_report["bonus_arithmetic_ok"] is True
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
