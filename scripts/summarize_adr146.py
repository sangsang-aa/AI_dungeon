"""Self-contained offline summary & preregistered verdict for ADR-146 (or ADR-145 precheck).

Usage:
  PYTHONPATH=python python scripts/summarize_adr146.py --root <train_dir> --preset adr146 --out <new.json>

Only imports stdlib, numpy, torch and etg_gym (never scripts.* or scripts/adr*).
Does not connect to the live game and never overwrites --out.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import statistics

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_guide import threat_bullets

probabilities = rp.probabilities


def load_ep(redonly: Path, name: str) -> dict:
    meta = json.loads((redonly / f"{name}.json").read_text(encoding="utf-8"))
    candidates = [
        p for p in (redonly / name).iterdir()
        if p.is_dir() and (p / f"{name}.jsonl").exists() and not (p / "failure.json").exists()
    ]
    folder = sorted(candidates, key=lambda p: int(p.name))[-1]
    rows = rp.read_rows(folder / f"{name}.jsonl")
    steps = [r for r in rows[1:] if r["info"].get("episode_reason") != "death"]
    nw = 0
    th_starts = 0
    idle_starts = 0
    starts2 = 0
    th_frames = 0
    cp_sum_info = 0.0
    for r in steps:
        rp_ = r["raw"]["player"]
        bx, by = r["raw"]["room"]["base_x"], r["raw"]["room"]["base_y"]
        x, y = rp_["x"] - bx, rp_["y"] - by
        if min(x, y, 20 - x, 20 - y) < 2.2:
            nw += 1
        ev = (r["raw"].get("events") or {}).get("roll") or {}
        t = ev.get("threats", 0) or 0
        if t > 0:
            th_frames += 1
        cp_sum_info += float(r["info"].get("cross_potential_bonus", 0.0))
        if r["info"].get("roll_started"):
            starts2 += 1
            if t > 0:
                th_starts += 1
            if ev.get("vulnerable") is True and t == 0:
                idle_starts += 1
    u = meta.get("update") or {}
    cp_stats = float(meta.get("cross_potential_paid", cp_sum_info))
    if "cross_potential_bonus" in steps[0]["info"]:
        assert abs(cp_stats - round(cp_sum_info, 6)) < 1e-4, (name, cp_stats, cp_sum_info)
    return {
        "name": name,
        "reason": meta["reason"],
        "seconds": meta["seconds"],
        "damage": meta["damage"],
        "starts": meta["starts"],
        "crossed": meta["crossed"],
        "matched": meta["matched"],
        "effective": meta["effective"],
        "native_effective": meta.get("native_effective", 0),
        "injected_effective": meta.get("injected_effective", 0),
        "paid_credit": round(meta.get("native_effective", 0) * meta.get("effective_bonus", 0.5)
                             if meta.get("bonus_enabled") else 0.0, 4),
        "score": meta["score"],
        "survival": meta["survival"],
        "pinned": meta.get("pinned"),
        "near_wall_frac": round(nw / max(1, len(steps)), 4),
        "plugin_threat_starts": th_starts,
        "plugin_idle_starts": idle_starts,
        "plugin_threat_start_share": round(th_starts / max(1, starts2), 4),
        "threat_frame_share": round(th_frames / max(1, len(steps)), 4),
        "wall_pen_total": round(sum(float(r["info"].get("wall_pin_penalty", 0.0)) for r in steps), 4),
        "idle_pen_total": round(sum(float(r["info"].get("idle_roll_penalty", 0.0)) for r in steps), 4),
        "cp_paid_total": round(cp_sum_info, 6),
        "cp_paid_count": int(sum(1 for r in steps if float(r["info"].get("cross_potential_bonus", 0.0)) > 0)),
        "flags": meta.get("flags"),
        "behavior_flags": meta.get("behavior_flags"),
        "roll_mean": u.get("roll_mean"),
        "kl": u.get("kl"),
        "rejected": meta.get("rejected"),
        "sha256": meta.get("sha256"),
    }


def summarize(eps: list[dict]) -> dict:
    starts_all = sum(e["starts"] for e in eps)
    return {
        "n": len(eps),
        "timeout_count": sum(e["reason"] == "timeout" for e in eps),
        "death_count": sum(e["reason"] == "death" for e in eps),
        "mean_seconds": round(statistics.mean(e["seconds"] for e in eps), 3),
        "mean_damage": round(statistics.mean(e["damage"] for e in eps), 3),
        "total_damage": round(sum(e["damage"] for e in eps), 3),
        "starts": starts_all,
        "crossed": sum(e["crossed"] for e in eps),
        "matched": sum(e["matched"] for e in eps),
        "effective": sum(e["effective"] for e in eps),
        "native_effective": sum(e["native_effective"] for e in eps),
        "episodes_with_native_effective": sum(e["native_effective"] > 0 for e in eps),
        "injected_effective": sum(e["injected_effective"] for e in eps),
        "cp_paid_total": round(sum(e["cp_paid_total"] for e in eps), 4),
        "cp_paid_count_total": sum(e["cp_paid_count"] for e in eps),
        "episodes_with_cp_paid": sum(e["cp_paid_total"] > 0 for e in eps),
        "native_eff_credit_total": round(sum(e["native_effective"] for e in eps) * 0.5, 4),
        "plugin_threat_starts": sum(e["plugin_threat_starts"] for e in eps),
        "plugin_idle_starts": sum(e["plugin_idle_starts"] for e in eps),
        "plugin_threat_start_share": round(sum(e["plugin_threat_starts"] for e in eps) / max(1, starts_all), 4),
        "plugin_threat_start_share_exact": sum(e["plugin_threat_starts"] for e in eps) / max(1, starts_all),
        "mean_pinned": round(statistics.mean(e["pinned"] for e in eps if e["pinned"] is not None), 4),
        "stuck_count": sum("stuck" in (e["flags"] or []) for e in eps),
        "behavior_stuck_count": sum("stuck" in (e["behavior_flags"] or []) for e in eps),
        "mean_near_wall_frac": round(statistics.mean(e["near_wall_frac"] for e in eps), 4),
        "wall_pen_total": round(sum(e["wall_pen_total"] for e in eps), 4),
        "idle_pen_total": round(sum(e["idle_pen_total"] for e in eps), 4),
        "roll_mean_mean": (round(statistics.mean(e["roll_mean"] for e in eps if e["roll_mean"] is not None), 4)
                           if any(e["roll_mean"] is not None for e in eps) else None),
        "max_kl": max((e["kl"] for e in eps if e["kl"] is not None), default=None),
        "total_rejected": sum(len(e["rejected"] or []) for e in eps),
    }


def offline_threat_q(run_root: Path, ckpt_name: str = "train16", episode_range=range(1, 17)) -> dict:
    # Reproduces historical cond_stats convention: skip post-step player.rolling frames,
    # non-rolling `threat_bullets(raw)` bucket by pre-step/post-step frame's own raw (rows[i]),
    # conditional roll mean `roll[:, 1:, 1].mean()` averaged over 512-sample chunks.
    prev_threads = torch.get_num_threads()
    torch.set_num_threads(1)
    try:
        cfg = rp.preset_config("adr145")
        model = rp.build_roll_model(cfg)[0]
        model = rp.load_roll_weights(run_root / "redonly" / f"{ckpt_name}.zip", model)
        xs_t, xs_nt = [], []
        for i in episode_range:
            name = f"train{i:02d}"
            rows = rp.read_rows(run_root / "redonly" / name / "0" / f"{name}.jsonl")
            for r in rows[1:]:
                if r["raw"]["player"]["rolling"]:
                    continue
                x = torch.from_numpy(np.asarray(r["obs"], dtype=np.float32)).unsqueeze(0)
                (xs_t if threat_bullets(r["raw"]) else xs_nt).append(x)

        def q_of(xs):
            if not xs:
                return None, 0
            X = torch.cat(xs)
            vals = []
            with torch.no_grad():
                for j in range(0, len(X), 512):
                    _, roll = rp.probabilities(model.policy, X[j:j + 512], False, 0.0)
                    vals.append(roll[:, 1:, 1].mean().item())
            return round(float(np.mean(vals)), 4), len(X)

        qt, nt = q_of(xs_t)
        qnt, nnt = q_of(xs_nt)
        return {"threat_q": qt, "nonthreat_q": qnt, "n_threat": nt, "n_nonthreat": nnt}
    finally:
        torch.set_num_threads(prev_threads)


def build_comparison(run_root: Path, preset: str, live_minutes: float | None = None) -> dict:
    red = run_root / "redonly"
    names = [f"train{i:02d}" for i in range(1, 17)] + ["det1", "sample1"]
    eps = {n: load_ep(red, n) for n in names}
    first8 = [eps[f"train{i:02d}"] for i in range(1, 9)]
    last8 = [eps[f"train{i:02d}"] for i in range(9, 17)]
    all16 = [eps[f"train{i:02d}"] for i in range(1, 17)]
    s_first, s_last, s_all = summarize(first8), summarize(last8), summarize(all16)

    r144 = Path("artifacts/adr144_bullet_native_aux/train_20261225_122029/redonly")
    r145 = Path("artifacts/adr145_native_consolidation/train_20261225_134335/redonly")
    e144c = [load_ep(r144, f"train{i:02d}") for i in range(17, 25)]
    e145_16 = [load_ep(r145, f"train{i:02d}") for i in range(1, 17)]
    e145_eval = {n: load_ep(r145, n) for n in ("det1", "sample1")}

    mean_sec_exact = statistics.mean(e["seconds"] for e in all16)
    mean_dmg_exact = statistics.mean(e["damage"] for e in all16)
    mean_pin_exact = statistics.mean(e["pinned"] for e in all16)
    threat_share_exact = s_all["plugin_threat_start_share_exact"]
    native_eff = s_all["native_effective"]
    ep_with_ne = s_all["episodes_with_native_effective"]
    ne_first = sum(e["native_effective"] for e in first8)
    ne_last = sum(e["native_effective"] for e in last8)
    t16_rm = eps["train16"]["roll_mean"]
    cp_total = s_all["cp_paid_total"]
    stuck_n = s_all["stuck_count"]
    det1_full = (eps["det1"]["reason"] == "timeout" and abs(eps["det1"]["seconds"] - 180.0) < 1e-6)
    kl_breach = bool((s_all["max_kl"] or 0.0) >= rp.EPISODE_KL)
    rej_or_gate = bool(s_all["total_rejected"] > 0 or kl_breach or not (run_root / "redonly" / "train16.zip").exists())
    # Also treat abort before finishing all 18 episodes as gate/stop signal
    run_complete = all((red / f"{n}.json").exists() for n in names)
    gate_triggered = rej_or_gate or not run_complete

    verdict = {
        "criterion_1_native_effective_amplification": {
            "1a_native_effective_ge_15": native_eff >= 15,
            "1b_episodes_with_ne_ge_6": ep_with_ne >= 6,
            "1c_second_half_ge_first_half": ne_last >= ne_first,
            "native_effective_total": native_eff,
            "episodes_with_native_effective": ep_with_ne,
            "first_half_native_effective": ne_first,
            "second_half_native_effective": ne_last,
            "pass": (native_eff >= 15 and ep_with_ne >= 6 and ne_last >= ne_first),
        },
        "criterion_2_threat_timing_and_roll_rate": {
            "2a_threat_start_share_ge_0_18": threat_share_exact >= 0.18,
            "2b_train16_roll_mean_ge_0_05": t16_rm is not None and t16_rm >= 0.05,
            "plugin_threat_start_share": round(threat_share_exact, 6),
            "plugin_threat_starts": s_all["plugin_threat_starts"],
            "starts_total": s_all["starts"],
            "train16_roll_mean": t16_rm,
            "pass": (threat_share_exact >= 0.18 and t16_rm is not None and t16_rm >= 0.05),
        },
        "criterion_3_wall_control": {
            "3a_mean_pinned_lt_0_10": mean_pin_exact < 0.10,
            "3b_stuck_le_4_of_16": stuck_n <= 4,
            "mean_pinned": round(mean_pin_exact, 6),
            "stuck_count": stuck_n,
            "pass": (mean_pin_exact < 0.10 and stuck_n <= 4),
        },
        "criterion_4_survival": {
            "4a_det1_full_180s": det1_full,
            "4b_mean_seconds_ge_155": mean_sec_exact >= 155.0,
            "det1_reason": eps["det1"]["reason"],
            "det1_seconds": eps["det1"]["seconds"],
            "mean_seconds_16": round(mean_sec_exact, 4),
            "pass": (det1_full and mean_sec_exact >= 155.0),
        },
        "negative_1_reward_hacking_or_survival_collapse": {
            "cp_paid_ge_15_and_ne_le_5": (cp_total >= 15.0 and native_eff <= 5),
            "cp_paid_total_16": cp_total,
            "survival_lt_135_and_damage_ge_3": (mean_sec_exact < 135.0 and mean_dmg_exact >= 3.0),
            "mean_seconds_16": round(mean_sec_exact, 4),
            "mean_damage_16": round(mean_dmg_exact, 4),
            "triggered": (cp_total >= 15.0 and native_eff <= 5) or (mean_sec_exact < 135.0 and mean_dmg_exact >= 3.0),
        },
        "negative_2_wall_or_gates": {
            "mean_pinned_ge_0_12": mean_pin_exact >= 0.12,
            "stuck_gt_8_of_16": stuck_n > 8,
            "gate_stop_or_kl_or_reject_breach": gate_triggered,
            "mean_pinned": round(mean_pin_exact, 6),
            "stuck_count": stuck_n,
            "max_kl": s_all["max_kl"],
            "total_rejected": s_all["total_rejected"],
            "triggered": (mean_pin_exact >= 0.12 or stuck_n > 8 or gate_triggered),
        },
    }
    v = verdict
    all4 = all(v[k]["pass"] for k in (
        "criterion_1_native_effective_amplification",
        "criterion_2_threat_timing_and_roll_rate",
        "criterion_3_wall_control",
        "criterion_4_survival",
    ))
    neg = v["negative_1_reward_hacking_or_survival_collapse"]["triggered"] or v["negative_2_wall_or_gates"]["triggered"]
    verdict["all_4_consolidation_pass"] = all4
    verdict["any_negative_triggered"] = neg
    if all4:
        label = "穿弹机制巩固成功（预注册 4 条全部通过）"
    elif neg:
        label = "负向（触发预注册负向判据，未巩固）"
    else:
        label = "部分有效/未巩固（未全过 4 条巩固标准，亦未触发预注册负向判据）"
    verdict["overall_label"] = label

    tq = None
    if (red / "train16.zip").exists():
        tq = {
            f"{ckpt_name}_on_own_16_train": offline_threat_q(run_root, "train16", range(1, 17))
            for ckpt_name in ("train16",)
        }
        tq["train16_weights_on_own_last8_09_16"] = offline_threat_q(run_root, "train16", range(9, 17))

    return {
        "run_dir": str(run_root).replace("\\", "/"),
        "preset": preset,
        "live_seconds_minutes": live_minutes,
        "stages": {
            "train01_08": s_first,
            "train09_16": s_last,
            "all_16_train": s_all,
            "adr145_16_train_baseline": summarize(e145_16),
            "adr144_c_train17_24_reference": summarize(e144c),
        },
        "eval": {n: eps[n] for n in ("det1", "sample1")},
        "eval_adr145_baseline": e145_eval,
        "episodes": [eps[n] for n in names],
        "threat_q_offline_mix_false": tq,
        "preregistered_verdict": verdict,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--preset", default="adr146")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--live-minutes", type=float, default=None)
    args = ap.parse_args()
    comp = build_comparison(args.root, args.preset, args.live_minutes)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as f:  # exclusive: never overwrite
        json.dump(comp, f, ensure_ascii=False, indent=2)
    print("wrote", args.out)
    print("overall:", comp["preregistered_verdict"]["overall_label"])
    print("stages.all_16_train:", json.dumps(comp["stages"]["all_16_train"], ensure_ascii=False))
    print("eval:", json.dumps(comp["eval"], ensure_ascii=False))


if __name__ == "__main__":
    main()
