"""ADR-141 stage 1 live probe: 2 frozen-weight guided episodes on 2 Red, 180s, R1.

Weights are `joint.initialize(directed=True, landing=True)` (ADR-111 BC init,
identical to the ADR-140/141 stage-2 starting point) and are never optimized.
Guide: p_guide=0.8, guide_mode="match", fallback_avoid_prob=0.0, roll_lambda=0,
attempt_bonus=0.0 (R1). Predeclared hard go/no-go gate for stage 2:
2-episode totals matched >= 10 AND crossed >= 20 AND effective >= 3.
`--verify` re-checks a finished directory offline without touching the game.
"""
from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys
import traceback

import torch

ROOT = Path(__file__).resolve().parents[1]
for entry in (str(ROOT), str(ROOT / "scripts"), str(ROOT / "python")):
    if entry not in sys.path:
        sys.path.insert(0, entry)

if __package__:
    from . import adr135_ppo as joint
    from . import adr137_long_live as live137
    from . import adr140_roll_explore_short as short140
    from . import adr141_guided_roll as g
else:
    import adr135_ppo as joint
    import adr137_long_live as live137
    import adr140_roll_explore_short as short140
    import adr141_guided_roll as g

from etg_gym.dodge import BONUS, MAX_PAID  # noqa: E402
from etg_gym.env import TWO_RED_ROSTER  # noqa: E402

p, t = g.p, g.t
OUT_ROOT = g.OUT_ROOT
HORIZON = g.HORIZON_180
ROSTER = g.ROSTER
RATE = 0.0  # R1: attempt bonus off.
LAM = 0.0
ROSTER_LOG_MARK = "[S1-D] roster mode=3"
live137.ROSTERS[ROSTER] = TWO_RED_ROSTER

# Stage 2 gate (predeclared, never adjusted after seeing results).
GATE_MIN_MATCHED = 10
GATE_MIN_CROSSED = 20
GATE_MIN_EFFECTIVE = 3

def write_json(path: Path, data) -> None:
    live137.write_json(path, data)


def check_dll():
    dll = live137.check_dll()
    if dll["deployed_dll_sha256"] != g.EXPECTED_DLL_SHA256:
        raise RuntimeError(f"Deployed DLL changed since ADR-139: {dll}")
    return dll


def validate_episode(name, roster, seed, rows, stats, analysis):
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
        bonus_enabled=True, attempt_bonus=RATE, roll_lambda=LAM,
        p_guide=stats["p_guide"], guide_mode=stats["guide_mode"],
        fallback_avoid_prob=stats["fallback_avoid_prob"], guide_trace=stats["guide_trace"],
        steps=stats["steps"], reason=stats["reason"], seconds=stats["seconds"],
        damage=stats["damage"], starts=stats["starts"], crossed=stats["crossed"],
        matched=stats["matched"], effective=stats["effective"],
        roll_hits=stats["roll_hits"], contacts=stats["contacts"],
        threatened_starts=stats["roll_groups"]["directed"]["threatened"],
        candidate=stats["candidate"], survival=stats["survival"],
        score=stats["score"], max_dt_ms=stats["max_dt_ms"], flags=stats["flags"],
        joint_error=stats["joint_error"], reset=reset, analysis=analysis,
        replay_verified=True, wire_verified=True)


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
                g.guided_capture(folder, name, model, seed, False, True, True,
                                 roster=roster, horizon=HORIZON, p_guide=g.STAGE1_P_GUIDE,
                                 guide_mode=g.GUIDE_MODE,
                                 fallback_avoid_prob=g.FALLBACK_AVOID_PROB)
            except RuntimeError:
                if not (folder / "failure.json").exists():
                    raise
        if (folder / "failure.json").exists():
            reason = g.guided_check_rejection(folder, name, model, seed, det=False, mix=True,
                                              bonus=True, roster=roster, horizon=HORIZON,
                                              p_guide=g.STAGE1_P_GUIDE, guide_mode=g.GUIDE_MODE,
                                              fallback_avoid_prob=g.FALLBACK_AVOID_PROB)
            rejected.append(dict(attempt=attempt, reason=reason))
            print("Rejected", name, attempt, reason, flush=True)
            if attempt == 3:
                raise RuntimeError(reason)
            continue
        stats, _ = g.guided_replay(folder, name, model, seed, False, True, True,
                                   roster=roster, horizon=HORIZON, p_guide=g.STAGE1_P_GUIDE,
                                   guide_mode=g.GUIDE_MODE,
                                   fallback_avoid_prob=g.FALLBACK_AVOID_PROB)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = live137.analyze_rows(rows, roster)
        summary = validate_episode(name, roster, seed, rows, stats, analysis)
        summary["attempt"] = attempt
        summary["rejected"] = rejected
        return folder, summary
    raise RuntimeError("Retry limit reached")


def episode_ok(summary):
    expected_candidate = round(min(MAX_PAID, summary["effective"]) * BONUS, 6)
    arithmetic_ok = abs(summary["candidate"] - expected_candidate) < 1e-6
    a = summary["analysis"]
    integrity = bool(summary["replay_verified"] and summary["wire_verified"]
                     and a["roster_guids_always_ok"] and a["enemy_count_values"] == [2])
    fired = a["shotgun_volley_clusters"] > 0
    return integrity, arithmetic_ok, fired


def live(out_root=None):
    if not __debug__:
        raise RuntimeError("Assertions required")
    torch.set_num_threads(1)
    model, bc, init_setup = joint.initialize(directed=True, landing=True)
    dll = check_dll()
    root = out_root or OUT_ROOT / ("stage1_" + datetime.now().strftime("%Y%m%d_%H%M%S"))
    root.mkdir(parents=True, exist_ok=False)
    init_zip = root / "init_model.zip"
    model.save(init_zip)
    init_sha = p.sha(init_zip)
    with live137.prior.exclusive(root):
        print("Waiting for foreground fixed-room pause", flush=True)
        if not t.wait_ready(t.PERF_LOG, 120):
            raise TimeoutError("Foreground plugin pause required")
        log_before = live137.prior.plugin_log_text()
        mark_before = live137.prior.count_plugin_marks(log_before, ROSTER_LOG_MARK)
        setup = dict(
            adr=141, stage=1, horizon=HORIZON, roster=ROSTER, roster_guids=list(TWO_RED_ROSTER),
            init_model="init_model.zip", init_model_sha256=init_sha, init_setup=init_setup,
            bonus_enabled=True, attempt_bonus=RATE, roll_lambda=LAM, train=True, det=False,
            p_guide=g.STAGE1_P_GUIDE, guide_mode=g.GUIDE_MODE,
            fallback_avoid_prob=g.FALLBACK_AVOID_PROB, reward_scheme="R1",
            episodes=[list(e) for e in g.STAGE1_EPISODES],
            gate=dict(matched=GATE_MIN_MATCHED, crossed=GATE_MIN_CROSSED, effective=GATE_MIN_EFFECTIVE),
            dll=dll,
        )
        write_json(root / "setup.json", setup)
        summaries = []
        try:
            for name, roster, seed in g.STAGE1_EPISODES:
                print("Episode", name, "roster", roster, seed, flush=True)
                _, summary = run_episode(root, name, roster, seed, model)
                write_json(root / (name + ".json"), summary)
                summaries.append(summary)
                print(name, summary["reason"], summary["seconds"], "dmg", summary["damage"],
                      "starts", summary["starts"], "crossed", summary["crossed"],
                      "matched", summary["matched"], "effective", summary["effective"],
                      "trace", summary["guide_trace"], "rejected", len(summary["rejected"]),
                      flush=True)
            # Compare against init_model.zip weights loaded fresh from disk.
            fresh = p.PPO.load(init_zip, device="cpu")
            untouched = all(torch.equal(fresh.policy.state_dict()[k], v)
                            for k, v in model.policy.state_dict().items())
            fresh.policy.set_training_mode(False)
            if fresh.env is not None:
                fresh.env.close()
            untouched = untouched and int(model.num_timesteps) == 0
            if model.env is not None:
                model.env.close()
            log_after = live137.prior.plugin_log_text()
            mark_after = live137.prior.count_plugin_marks(log_after, ROSTER_LOG_MARK)
            marks = [episode_ok(s) for s in summaries]
            integrity_ok = all(m[0] for m in marks) and untouched and mark_after > mark_before
            arithmetic_ok = all(m[1] for m in marks)
            fired = all(m[2] for m in marks)
            matched = sum(s["matched"] for s in summaries)
            crossed = sum(s["crossed"] for s in summaries)
            effective = sum(s["effective"] for s in summaries)
            gate_ok = matched >= GATE_MIN_MATCHED and crossed >= GATE_MIN_CROSSED and effective >= GATE_MIN_EFFECTIVE
            report = dict(
                stage=1, horizon=HORIZON, roster=ROSTER, roster_guids=list(TWO_RED_ROSTER),
                reward_scheme="R1", p_guide=g.STAGE1_P_GUIDE, episodes=summaries,
                totals=dict(matched=matched, crossed=crossed, effective=effective,
                            starts=sum(s["starts"] for s in summaries),
                            damage=round(sum(s["damage"] for s in summaries), 6),
                            seconds=[s["seconds"] for s in summaries],
                            full=sum(s["reason"] == "timeout" for s in summaries)),
                weights_unchanged=bool(untouched), init_model_sha256_unchanged=p.sha(init_zip) == init_sha,
                plugin_roster3_log_delta=mark_after - mark_before,
                rejected_total=sum(len(s["rejected"]) for s in summaries),
                red_enemy_fired=bool(fired), replay_and_wire_verified=bool(integrity_ok),
                bonus_arithmetic_ok=bool(arithmetic_ok),
                passed=bool(integrity_ok and arithmetic_ok and fired and p.sha(init_zip) == init_sha),
                gate=dict(matched_min=GATE_MIN_MATCHED, crossed_min=GATE_MIN_CROSSED,
                          effective_min=GATE_MIN_EFFECTIVE, matched=matched, crossed=crossed,
                          effective=effective, reached=bool(gate_ok)),
                go_stage2=False,  # even when gate reached, user approval is required.
                gate_reached=bool(gate_ok),
                dll=dll,
            )
            write_json(root / "report.json", report)
            print("passed(infra)", report["passed"], "gate_reached", gate_ok,
                  "totals matched/crossed/effective", matched, crossed, effective, flush=True)
            return root, report
        except Exception:
            write_json(root / "interruption.json", dict(error=traceback.format_exc()))
            raise


def verify(root: Path):
    """Offline re-verification of a live stage 1 directory (no game/TCP)."""
    torch.set_num_threads(1)
    setup = p.load(root / "setup.json")
    saved_report = p.load(root / "report.json")
    init_zip = root / setup["init_model"]
    assert p.sha(init_zip) == setup["init_model_sha256"]
    assert setup["attempt_bonus"] == RATE and setup["roll_lambda"] == LAM
    assert setup["horizon"] == HORIZON and setup["roster"] == ROSTER
    model = p.PPO.load(init_zip, device="cpu")
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    untouched_ref = {k: v.clone() for k, v in model.policy.state_dict().items()}
    for name, roster, seed in setup["episodes"]:
        saved = p.load(root / (name + ".json"))
        folder = root / name / str(saved.get("attempt", 0))
        stats, _ = g.guided_replay(folder, name, model, seed, False, True, True,
                                   roster=roster, horizon=HORIZON, p_guide=g.STAGE1_P_GUIDE,
                                   guide_mode=g.GUIDE_MODE,
                                   fallback_avoid_prob=g.FALLBACK_AVOID_PROB)
        rows = p.read_rows(folder / (name + ".jsonl"))
        analysis = live137.analyze_rows(rows, roster)
        summary = validate_episode(name, roster, seed, rows, stats, analysis)
        summary["attempt"] = saved.get("attempt", 0)
        summary["rejected"] = saved.get("rejected", [])
        assert summary == saved, (name, "summary mismatch")
    assert all(torch.equal(untouched_ref[k], v) for k, v in model.policy.state_dict().items())
    assert saved_report["passed"] is True
    assert saved_report["bonus_arithmetic_ok"] is True
    assert saved_report["gate"]["reached"] == saved_report["gate_reached"]
    if model.env is not None:
        model.env.close()
    print("verify OK:", root, "gate_reached:", saved_report["gate_reached"])
    return saved_report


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
