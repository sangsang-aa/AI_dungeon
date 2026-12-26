"""Offline-only calibration for delta-risk roll settlement and joint move+roll readout.

Pure read-only analysis on previously recorded ADR-144 / ADR-145 jsonl tapes and saved
model checkpoints. Never opens a game connection, never modifies production modules.
Writes timestamped JSON artifacts into artifacts/delta_risk_calib.
"""
import argparse
import json
import math
import pathlib
import pickle
import sys
import time

import numpy as np
import torch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.directed import LandingDistribution  # noqa: E402
from etg_gym.mpc import DIR, RADIUS  # noqa: E402
from etg_gym.roll_guide import (  # noqa: E402
    MAX_WALL_CLIP_LOSS,
    OVERLAP_R,
    T_INV,
    score_rolls,
    threat_bullets,
)
from etg_gym.roll_prediction import DISTANCES, DURATION, HIGH, LOW, TIMES  # noqa: E402
from etg_gym import roll_ppo as rp  # noqa: E402

LANDING_CHECK = 0.2  # python/etg_gym/dodge.py LANDING_CHECK
H_LAND = DURATION + LANDING_CHECK  # 0.922 s: roll duration + post-landing check window
T_GRID = np.linspace(0.0, H_LAND, 37)  # dt = 0.0256 s
W_TIME = np.linspace(1.0, 0.65, len(T_GRID))  # same linear decay as mpc.features
POST_INV_MASK = T_GRID > T_INV + 1e-9
SUB_T = np.linspace(0.0, T_INV, 11)  # fine sub-grid on i-frame window [0, T_INV]

R144_DIR = ROOT / "artifacts/adr144_bullet_native_aux/train_20261225_122029/redonly"
R145_DIR = ROOT / "artifacts/adr145_native_consolidation/train_20261225_134335/redonly"


def locks_for_rows(rows):
    locks = [0]
    for k in range(1, len(rows)):
        lk = rows[k - 1]["info"]["effective_move"] if rows[k - 1]["raw"]["player"]["rolling"] else 0
        assert bool(lk) == bool(rows[k]["info"]["roll_direction_locked"]), f"lock mismatch at {k}"
        locks.append(int(lk))
    return locks


def load_dataset(root, indices):
    out = {}
    for i in indices:
        name = f"train{i:02d}"
        rows = rp.read_rows(root / name / "0" / f"{name}.jsonl")
        summary = json.loads((root / f"{name}.json").read_text(encoding="utf-8"))
        locks = locks_for_rows(rows)
        eff_cnt = sum(bool(r["info"]["effective_dodge"]) for r in rows[1:])
        assert eff_cnt == summary["effective"], (name, eff_cnt, summary["effective"])
        out[name] = dict(rows=rows, locks=locks, summary=summary)
    return out


def swept_min_dist(player_path, bullet_path):
    rel = player_path - bullet_path
    start, delta = rel[..., :-1, :], np.diff(rel, axis=-2)
    dot = np.einsum("...i,...i->...", start, delta)
    speed2 = np.einsum("...i,...i->...", delta, delta)
    u = np.clip(-dot / np.maximum(speed2, 1e-12), 0.0, 1.0)
    closest = start + u[..., None] * delta
    return np.sqrt(np.einsum("...i,...i->...", closest, closest)).min(axis=-1)


def frame_geometry(raw):
    """Compute current score_rolls labels plus unified mpc-style risk settlement for 8 roll dirs.

    Reuses mpc conventions: clearance radius RADIUS + obj radius, bullet danger scale 0.75,
    enemy danger scale 1.1, max(bullet, enemy) danger per time step, linspace(1, .65) time decay,
    and weighted max over horizon. Roll i-frames (t <= T_INV) block bullet damage but keep enemy
    contact danger (OnRolledIntoEnemy breaks effective eligibility).
    """
    sc = score_rolls(raw)
    room, player = raw["room"], raw["player"]
    origin = np.array([room["base_x"], room["base_y"]], dtype=float)
    pos = np.array([player["x"], player["y"]], dtype=float) - origin
    dists = np.interp(T_GRID, TIMES, DISTANCES)
    p_path = np.clip(pos[None, None, :] + DIR[1:, None, :] * dists[None, :, None], LOW, HIGH)
    land = p_path[:, -1, :]
    wall_loss = DISTANCES[-1] - np.linalg.norm(land - pos[None], axis=-1)

    items = raw["projectiles"]["items"]
    enemies = room.get("enemies") or []
    T = len(T_GRID)
    if items:
        bpos = np.array([[b["x"], b["y"]] for b in items], dtype=float) - origin
        bvel = np.array([[b["vx"], b["vy"]] for b in items], dtype=float)
        bthr = np.array([RADIUS + b["radius"] for b in items], dtype=float)
        bfut = bpos[None] + T_GRID[:, None, None] * bvel[None]  # (T, B, 2)
        d_b_roll = np.linalg.norm(p_path[:, :, None, :] - bfut[None, :, :, :], axis=-1) - bthr[None, None, :]
        db = np.clip(1.0 - d_b_roll / 0.75, 0.0, 1.0)
        db[:, ~POST_INV_MASK, :] = 0.0  # i-frame bullet immunity on roll path
        danger_b_roll = db.max(axis=2)  # (8, T)
        d_b_stay = np.linalg.norm(pos[None, None, :] - bfut, axis=-1) - bthr[None, :]  # (T, B)
        d_stay_all = np.clip(1.0 - d_b_stay / 0.75, 0.0, 1.0).max(axis=1)  # (T,)
    else:
        danger_b_roll = np.zeros((8, T), dtype=np.float64)
        d_stay_all = np.zeros(T, dtype=np.float64)

    if enemies:
        epos = np.array([[e["x"], e["y"]] for e in enemies], dtype=float) - origin
        evel = np.array([[e.get("vx", 0.0), e.get("vy", 0.0)] for e in enemies], dtype=float)
        ethr = np.array([RADIUS + (e.get("radius") or 0.38) for e in enemies], dtype=float)
        efut = epos[None] + T_GRID[:, None, None] * evel[None]
        d_e_roll = np.linalg.norm(p_path[:, :, None, :] - efut[None, :, :, :], axis=-1) - ethr[None, None, :]
        danger_e_roll = np.clip(1.0 - d_e_roll / 1.1, 0.0, 1.0).max(axis=2)
        d_e_stay = np.linalg.norm(pos[None, None, :] - efut, axis=-1) - ethr[None, :]  # (T, E)
        d_stay_all = np.maximum(d_stay_all, np.clip(1.0 - d_e_stay / 1.1, 0.0, 1.0).max(axis=1))
    else:
        danger_e_roll = np.zeros((8, T), dtype=np.float64)

    d_roll = np.maximum(danger_b_roll, danger_e_roll)  # (8, T)
    risk_stay = {}
    risk_roll = {}
    for H in (0.4, H_LAND):
        m = T_GRID <= H + 1e-9
        risk_stay[H] = float((d_stay_all[m] * W_TIME[m]).max())
        risk_roll[H] = (d_roll[:, m] * W_TIME[m][None]).max(axis=1)

    tb = threat_bullets(raw)
    c_cross = np.zeros(8, dtype=np.float64)
    if tb:
        tb_items = [items[i] for i in tb]
        tbpos = np.array([[b["x"], b["y"]] for b in tb_items], dtype=float) - origin
        tbvel = np.array([[b["vx"], b["vy"]] for b in tb_items], dtype=float)
        tbthr = np.array([OVERLAP_R + b["radius"] for b in tb_items], dtype=float)
        p_sub = np.clip(pos[None, None, :] + DIR[1:, None, :]
                        * np.interp(SUB_T, TIMES, DISTANCES)[None, :, None], LOW, HIGH)
        b_sub = tbpos[None] + SUB_T[:, None, None] * tbvel[None]  # (P, n_tb, 2)
        md = swept_min_dist(p_sub[:, None, :, :], b_sub.transpose(1, 0, 2)[None])  # (8, n_tb)
        excess = (md - tbthr[None]).min(axis=1)  # <= 0 means geometric overlap in i-frames
        c_cross = np.clip(1.0 - excess / 0.35, 0.0, 1.0)

    wall_ok = wall_loss <= MAX_WALL_CLIP_LOSS
    gm = [m for m in range(1, 9) if sc[m]["good_match"]]
    m_gm = int(min(gm, key=lambda m: (sc[m]["wall_loss"], m))) if (gm and tb) else 0

    def pick_by(score_vec):
        cand = [i + 1 for i in range(8) if wall_ok[i]]
        best = max(cand, key=lambda m: (float(score_vec[m - 1]), -sc[m]["wall_loss"], -m))
        return int(best)

    dr04_vec = (risk_stay[0.4] - risk_roll[0.4]) - 0.05 * (wall_loss / DISTANCES[-1])
    dr92_vec = (risk_stay[H_LAND] - risk_roll[H_LAND]) - 0.05 * (wall_loss / DISTANCES[-1])
    m_dr04 = pick_by(dr04_vec)
    m_dr92 = pick_by(dr92_vec)
    m_cd = pick_by(c_cross - 0.5 * risk_roll[H_LAND] - 0.05 * (wall_loss / DISTANCES[-1]))

    return {
        "n_threat": len(tb),
        "has_threat": bool(tb),
        "m_gm": m_gm,
        "m_dr04": m_dr04,
        "m_dr92": m_dr92,
        "m_cd": m_cd,
        "risk_stay_04": risk_stay[0.4],
        "risk_stay_92": risk_stay[H_LAND],
        "risk_roll_04": risk_roll[0.4].tolist(),
        "risk_roll_92": risk_roll[H_LAND].tolist(),
        "c_cross": c_cross.tolist(),
        "wall_loss": wall_loss.tolist(),
        "wall_ok": wall_ok.tolist(),
        "gm_set": gm,
        "gm_score": {str(m): sc[m]["score"] for m in range(1, 9)},
        "gm_bool": {str(m): bool(sc[m]["good_match"]) for m in range(1, 9)},
    }


def build_episode_cache(data_dict, dataset_tag, cache_dir):
    cache_path = cache_dir / f"geom_cache_{dataset_tag}_v1.pkl"
    if cache_path.exists():
        with open(cache_path, "rb") as f:
            return pickle.load(f)
    t0 = time.perf_counter()
    packed = {}
    for name, d in data_dict.items():
        rows, locks = d["rows"], d["locks"]
        feats = [g for g in range(1, len(rows)) if locks[g] == 0]
        feat_pos_of_idx = {g: idx for idx, g in enumerate(feats)}
        geoms = [frame_geometry(rows[g - 1]["raw"]) for g in feats]
        times = np.array([r["raw"]["time"] for r in rows])
        dmg = np.array([float(r["info"].get("damage_taken", 0.0)) for r in rows])
        fut_dmg_04 = np.zeros(len(rows), dtype=np.float64)
        fut_dmg_92 = np.zeros(len(rows), dtype=np.float64)
        for k in range(1, len(rows)):
            t = rows[k - 1]["raw"]["time"]
            idx_end04 = np.searchsorted(times, t + 0.4 + 1e-9)
            idx_end92 = np.searchsorted(times, t + H_LAND + 1e-9)
            fut_dmg_04[k] = dmg[k + 1:idx_end04 + 1].sum()
            fut_dmg_92[k] = dmg[k + 1:idx_end92 + 1].sum()

        rolls = {}
        for k in range(1, len(rows)):
            info, ev = rows[k]["info"], rows[k]["raw"]["events"]["roll"]
            if info["roll_started"]:
                rid = ev["id"]
                rolls[rid] = dict(
                    start_idx=k, m=int(rows[k]["action"][0]),
                    plugin_threats=int(ev["threats"]),
                    crossed=False, matched=False, contact=False, hurt_roll=False,
                    eff=False, post_land_hurt=False, land_time=None,
                )
            if not ev["id"] or ev["id"] not in rolls:
                continue
            R = rolls[rid]
            rolling = bool(rows[k]["raw"]["player"]["rolling"])
            R["crossed"] |= bool(ev["crossed"])
            R["matched"] |= bool(ev["matched"])
            R["contact"] |= bool(ev["contact"])
            if rolling or info["roll_started"] or info["roll_direction_locked"]:
                R["hurt_roll"] |= float(info["damage_taken"]) > 0
            if not rolling and R["land_time"] is None:
                R["land_time"] = rows[k]["raw"]["time"]
            if R["land_time"] is not None and rows[k]["raw"]["time"] - R["land_time"] <= LANDING_CHECK + 1e-9:
                R["post_land_hurt"] |= float(info["damage_taken"]) > 0
            R["eff"] |= bool(info["effective_dodge"])
        roll_list = []
        for rid, R in sorted(rolls.items()):
            k = R["start_idx"]
            G = geoms[feat_pos_of_idx[k]] if locks[k] == 0 else None
            roll_list.append(dict(
                rid=rid, start_idx=k, m=R["m"], lock_before=locks[k], geom=G,
                plugin_threats=R["plugin_threats"], crossed=R["crossed"], matched=R["matched"],
                contact=R["contact"], hurt_roll=R["hurt_roll"], eff=R["eff"],
                hurt_any=(R["hurt_roll"] or R["post_land_hurt"] or R["contact"]),
            ))
        assert sum(r["eff"] for r in roll_list) == d["summary"]["effective"], name

        obs_ready = np.stack([np.asarray(rows[g - 1]["obs"], dtype=np.float32) for g in feats])
        ready_mask = np.array([
            (not rows[g - 1]["raw"]["player"]["rolling"]
             and rows[g - 1]["raw"]["player"]["dodge_cd"] <= 0
             and not rows[g - 1]["raw"]["player"]["invuln"])
            for g in feats
        ], dtype=bool)
        packed[name] = dict(
            feats_idx=np.array(feats, dtype=np.int64), geoms=geoms, obs=obs_ready,
            ready=ready_mask, rolls=roll_list,
            fut_dmg_04=np.array([fut_dmg_04[g] for g in feats]),
            fut_dmg_92=np.array([fut_dmg_92[g] for g in feats]),
            started=np.array([bool(rows[g]["info"]["roll_started"]) for g in feats]),
        )
    with open(cache_path, "wb") as f:
        pickle.dump(packed, f, protocol=pickle.HIGHEST_PROTOCOL)
    print(f"Built geometry cache {dataset_tag} in {time.perf_counter() - t0:.1f}s ({len(packed)} episodes)", flush=True)
    return packed


def auc_score(scores, labels):
    scores = np.asarray(scores, dtype=np.float64)
    labels = np.asarray(labels, dtype=np.int32)
    n_pos = int(labels.sum())
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        return None
    order = np.argsort(scores, kind="mergesort")
    ranks = np.empty(len(scores), dtype=np.float64)
    sorted_s = scores[order]
    i = 0
    while i < len(scores):
        j = i + 1
        while j < len(scores) and sorted_s[j] == sorted_s[i]:
            j += 1
        ranks[order[i:j]] = 0.5 * (i + 1 + j)
        i = j
    return float((ranks[labels == 1].sum() - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def wilson_ci(k, n, z=1.96):
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return [round(max(0.0, center - half), 4), round(min(1.0, center + half), 4)]


def native_probs_from_z(z, mix=False):
    d = LandingDistribution(z.double(), torch.zeros(len(z), dtype=torch.long))
    mv = d.move.logits.softmax(-1)
    if mix:
        sharp = mv.pow(6)
        mv = 0.25 * mv + 0.75 * sharp / sharp.sum(-1, keepdim=True)
    rl = d.roll.logits.softmax(-1)
    return mv, rl


@torch.no_grad()
def get_native_probs(policy, X, mix=False):
    prev_mix, prev_rl = policy.mix, policy.roll_lambda
    policy.mix, policy.roll_lambda = False, 0.0
    try:
        out = []
        for i in range(0, len(X), 1024):
            z = policy.action_net(policy.pi_features_extractor(X[i:i + 1024]))
            out.append(native_probs_from_z(z, mix=mix))
        return (torch.cat([o[0] for o in out]), torch.cat([o[1] for o in out]))
    finally:
        policy.mix, policy.roll_lambda = prev_mix, prev_rl


def aux_kl_pair(ref, cur):
    """Exact formula from production roll_ppo._aux_kl_pair."""
    move, roll = [(a * (a.log() - b.log())).sum(-1) for a, b in zip(ref, cur, strict=True)]
    weighted = (ref[0][:, 1:] * roll[:, 1:]).sum(-1)
    return float((move + weighted).mean())


def run_exp1_bottleneck(models, packs, ref_names):
    out = {}
    for mname, model in models.items():
        m_out = {}
        for ds_tag, ep_names in ref_names.items():
            pack = packs[ds_tag]
            xs, gm_m, has_th, gm_sets = [], [], [], []
            for ep in ep_names:
                P = pack[ep]
                for j, g in enumerate(P["geoms"]):
                    if not P["ready"][j]:
                        continue
                    xs.append(P["obs"][j])
                    gm_m.append(g["m_gm"])
                    has_th.append(g["has_threat"])
                    gm_sets.append(g["gm_set"])
            X = torch.from_numpy(np.stack(xs))
            PM, PR_full = get_native_probs(model.policy, X, mix=False)
            PM = PM.numpy()
            PR = PR_full.numpy()[:, 1:, 1]  # conditional P(roll=1 | move=m) for m=1..8
            marginal_roll = (PM[:, 1:] * PR).sum(axis=1)
            slot_mean = PR.mean(axis=1)  # production roll_mean formula
            gm_arr = np.array(gm_m)
            mask = gm_arr > 0
            idx_m = np.flatnonzero(mask)
            ar = np.arange(len(idx_m))
            p_move_lbl = PM[idx_m, gm_arr[idx_m]]
            p_roll_lbl = PR[idx_m, gm_arr[idx_m] - 1]
            joint_lbl = p_move_lbl * p_roll_lbl
            best_gm_joint = np.array([
                max(PM[fi, m] * PR[fi, m - 1] for m in gm_sets[fi]) for fi in idx_m
            ])
            best_gm_p_move = np.array([max(PM[fi, m] for m in gm_sets[fi]) for fi in idx_m])
            ranks = (-PM[idx_m]).argsort(axis=1).argsort(axis=1)[ar, gm_arr[idx_m]] + 1
            t_mask = np.array(has_th, dtype=bool)
            m_out[ds_tag] = dict(
                n_ready_lock0=int(len(X)), n_gm_label=int(mask.sum()),
                gm_label_share_of_ready=round(float(mask.mean()), 5),
                threat_ready_share=round(float(t_mask.mean()), 5),
                p_move_label_mean=round(float(p_move_lbl.mean()), 5),
                p_roll_given_label_mean=round(float(p_roll_lbl.mean()), 5),
                joint_label_prob_mean=round(float(joint_lbl.mean()), 5),
                best_joint_among_gm_set_mean=round(float(best_gm_joint.mean()), 5),
                max_p_move_among_gm_set_mean=round(float(best_gm_p_move.mean()), 5),
                label_move_rank_median=float(np.median(ranks)),
                marginal_roll_threat=round(float(marginal_roll[t_mask].mean()), 5),
                marginal_roll_nonthreat=round(float(marginal_roll[~t_mask].mean()), 5),
                marginal_gap_threat_minus_non=round(float(marginal_roll[t_mask].mean() - marginal_roll[~t_mask].mean()), 5),
                slot_mean_roll_threat=round(float(slot_mean[t_mask].mean()), 5),
                slot_mean_roll_nonthreat=round(float(slot_mean[~t_mask].mean()), 5),
            )
        out[mname] = m_out
    return out


def run_exp2_labels_and_triggers(pack144, pack145):
    train_names = [f"train{i:02d}" for i in range(1, 17)]
    cal_s, cal_y = [], []
    for name in train_names:
        P = pack144[name]
        for j, g in enumerate(P["geoms"]):
            if P["ready"][j] and not P["started"][j]:
                cal_s.append(g["risk_stay_04"])
                cal_y.append(1 if P["fut_dmg_04"][j] > 0 else 0)
    cal_s = np.array(cal_s)
    cal_y = np.array(cal_y)
    qs = np.quantile(cal_s, np.linspace(0.3, 0.999, 200))
    best_tau, best_j = 0.0, -1.0
    for t in qs:
        pred = cal_s >= t
        tpr = pred[cal_y == 1].mean() if (cal_y == 1).any() else 0.0
        fpr = pred[cal_y == 0].mean() if (cal_y == 0).any() else 0.0
        if tpr - fpr > best_j:
            best_j, best_tau = float(tpr - fpr), float(t)

    def eval_trigger(pack, names):
        s_risk, s_thb, s_nth, y04, y92 = [], [], [], [], []
        for name in names:
            P = pack[name]
            for j, g in enumerate(P["geoms"]):
                if P["ready"][j] and not P["started"][j]:
                    s_risk.append(g["risk_stay_04"])
                    s_thb.append(1.0 if g["has_threat"] else 0.0)
                    s_nth.append(float(g["n_threat"]))
                    y04.append(1 if P["fut_dmg_04"][j] > 0 else 0)
                    y92.append(1 if P["fut_dmg_92"][j] > 0 else 0)
        sr, st, y4 = np.asarray(s_risk), np.asarray(s_thb), np.asarray(y04)
        return dict(
            n=len(sr), pos_dmg04=int(y4.sum()), rate_dmg04=round(float(y4.mean()), 5),
            auc_risk_stay_04_vs_dmg04=round(auc_score(sr, y4), 4),
            auc_has_threat_bullets_vs_dmg04=round(auc_score(st, y4), 4),
            auc_n_threat_bullets_vs_dmg04=round(auc_score(np.asarray(s_nth), y4), 4),
            auc_risk_stay_04_vs_dmg0922=round(auc_score(sr, np.asarray(y92)), 4),
            tau_youden_trigger_precision=round(float(y4[sr >= best_tau].mean()), 4) if (sr >= best_tau).any() else None,
            tau_youden_trigger_recall=round(float((sr[y4 == 1] >= best_tau).mean()), 4) if (y4 == 1).any() else None,
            has_threat_precision=round(float(y4[st == 1].mean()), 4) if (st == 1).any() else None,
            has_threat_recall=round(float((st[y4 == 1] == 1).mean()), 4) if (y4 == 1).any() else None,
        )

    trig = dict(
        calibrated_tau_youden_on_adr144_train01_16=round(best_tau, 5),
        tau_youden_j_value=round(best_j, 4),
        adr144_train01_16_insample=eval_trigger(pack144, train_names),
        adr144_C_train17_24=eval_trigger(pack144, [f"train{i:02d}" for i in range(17, 25)]),
        adr145_all_16=eval_trigger(pack145, [f"train{i:02d}" for i in range(1, 17)]),
    )

    def density(pack, names):
        n_ep = len(names)
        tot_ready = 0
        cnt = {"gm": 0, "drisk04": 0, "drisk92": 0, "cross_drisk": 0}
        for name in names:
            P = pack[name]
            for j, g in enumerate(P["geoms"]):
                if not P["ready"][j]:
                    continue
                tot_ready += 1
                cnt["gm"] += 1 if g["m_gm"] > 0 else 0
                cnt["drisk04"] += 1 if (g["risk_stay_04"] >= best_tau and g["wall_ok"][g["m_dr04"] - 1]) else 0
                cnt["drisk92"] += 1 if (g["risk_stay_04"] >= best_tau and g["wall_ok"][g["m_dr92"] - 1]) else 0
                cnt["cross_drisk"] += 1 if (g["risk_stay_04"] >= best_tau and g["c_cross"][g["m_cd"] - 1] > 0.5
                                            and g["wall_ok"][g["m_cd"] - 1]) else 0
        return dict(per_episode_mean={k: round(v / n_ep, 1) for k, v in cnt.items()},
                    ready_frames_per_episode=round(tot_ready / n_ep, 1),
                    share_of_ready={k: round(v / max(1, tot_ready), 4) for k, v in cnt.items()})

    dens = dict(
        adr144_A_train01_08=density(pack144, [f"train{i:02d}" for i in range(1, 9)]),
        adr144_C_train17_24=density(pack144, [f"train{i:02d}" for i in range(17, 25)]),
        adr145_all_16=density(pack145, [f"train{i:02d}" for i in range(1, 17)]),
    )
    return dict(triggers=trig, label_density=dens)


def realized_stratified(recs):
    labels_map = {
        "gm_top": lambda g, m: m == g["m_gm"],
        "gm_member": lambda g, m: m in g["gm_set"],
        "dr04_top": lambda g, m: m == g["m_dr04"],
        "dr92_top": lambda g, m: m == g["m_dr92"],
        "cd_top": lambda g, m: m == g["m_cd"],
        "c_cross_ge_half": lambda g, m: g["c_cross"][m - 1] >= 0.5,
    }
    out = {}
    for bname, fn in labels_map.items():
        sub = [r for r in recs if fn(r[0], r[1])]
        oth = [r for r in recs if not fn(r[0], r[1])]
        def rates(rs):
            n = len(rs)
            if not n:
                return dict(n=0)
            cr = sum(r[2]["crossed"] for r in rs)
            ma = sum(r[2]["matched"] for r in rs)
            ef = sum(r[2]["eff"] for r in rs)
            nh = sum(not r[2]["hurt_any"] for r in rs)
            return dict(n=n, crossed_rate=round(cr / n, 4), matched_rate=round(ma / n, 4),
                        eff_rate=round(ef / n, 4), eff_wilson=wilson_ci(ef, n),
                        no_hurt_rate=round(nh / n, 4))
        out[bname] = dict(subset=rates(sub), complement=rates(oth))
    return out


def realized_full_eval(pack, ep_names):
    recs = []
    for name in ep_names:
        P = pack[name]
        fpos_map = {int(g): j for j, g in enumerate(P["feats_idx"])}
        for R in P["rolls"]:
            if R["lock_before"] != 0 or R["geom"] is None:
                continue
            obs = P["obs"][fpos_map[R["start_idx"]]]
            recs.append((R["geom"], R["m"], R, obs))
    cols = {k: [] for k in ("inv_frac", "neg_post_frac", "C_cross", "neg_risk_roll_92", "dr92", "dr04", "gm_score", "is_gm", "C_minus_rr92")}
    ys = {"crossed": [], "matched": [], "eff": [], "no_hurt": []}
    for g, m, R, obs in recs:
        i = m - 1
        cc = float(g["c_cross"][i])
        rr = float(g["risk_roll_92"][i])
        cols["inv_frac"].append(float(obs[m, 68]))
        cols["neg_post_frac"].append(-float(obs[m, 69]))
        cols["C_cross"].append(cc)
        cols["neg_risk_roll_92"].append(-rr)
        cols["dr92"].append(float(g["risk_stay_92"] - rr))
        cols["dr04"].append(float(g["risk_stay_04"] - g["risk_roll_04"][i]))
        cols["gm_score"].append(float(g["gm_score"][str(m)]))
        cols["is_gm"].append(1.0 if g["gm_bool"][str(m)] else 0.0)
        cols["C_minus_rr92"].append(cc - rr)
        ys["crossed"].append(int(R["crossed"]))
        ys["matched"].append(int(R["matched"]))
        ys["eff"].append(int(R["eff"]))
        ys["no_hurt"].append(int(not R["hurt_any"]))
    auc_t = {}
    for k, vals in cols.items():
        row = {}
        for yk, yv in ys.items():
            a = auc_score(vals, yv)
            row[yk] = round(a, 4) if a is not None else None
        auc_t[k] = row
    n = len(recs)
    overall = dict(
        n=n,
        crossed_rate=round(sum(ys["crossed"]) / max(1, n), 4),
        matched_rate=round(sum(ys["matched"]) / max(1, n), 4),
        eff_rate=round(sum(ys["eff"]) / max(1, n), 4),
        no_hurt_rate=round(sum(ys["no_hurt"]) / max(1, n), 4),
        plugin_threat_gt0_share=round(sum(r[2]["plugin_threats"] > 0 for r in recs) / max(1, n), 4),
    )
    return dict(overall=overall, auc=auc_t,
                direction_label_stratification=realized_stratified(recs))


def run_exp5_readout(pack144, pack145, init_model):
    torch.set_num_threads(1)
    policy = init_model.policy
    policy.mix, policy.roll_lambda = False, 0.0
    policy.set_training_mode(False)
    w0 = policy.action_net.weight.detach().clone()
    b0 = policy.action_net.bias.detach().clone()

    # Verify linear action_net(pi_features_extractor(x)) matches production rp.probabilities bit-for-bit
    sample_x = torch.from_numpy(np.stack([
        pack144["train17"]["obs"][j] for j in range(128)
    ]))
    mp_check, rp_check = rp.probabilities(policy, sample_x, False, 0.0)
    with torch.no_grad():
        z_check = policy.action_net(policy.pi_features_extractor(sample_x))
        mvl, rll = native_probs_from_z(z_check, mix=False)
    torch.testing.assert_close(mvl, mp_check, atol=1e-6, rtol=1e-5)
    torch.testing.assert_close(rll, rp_check, atol=1e-6, rtol=1e-5)
    # mix=True check
    mp_mix_c, rp_mix_c = rp.probabilities(policy, sample_x, True, 0.0)
    mvm, rlm = native_probs_from_z(z_check, mix=True)
    torch.testing.assert_close(mvm, mp_mix_c, atol=1e-6, rtol=1e-5)
    torch.testing.assert_close(rlm, rp_mix_c, atol=1e-6, rtol=1e-5)

    # Training pool: ADR-144 train01..16 ready & lock==0 frames
    tr_obs, tr_gm_m, tr_cd_m, tr_cd_ok, tr_neg_mask, th_ready_flags = [], [], [], [], [], []
    for i in range(1, 17):
        P = pack144[f"train{i:02d}"]
        for j, g in enumerate(P["geoms"]):
            if not P["ready"][j]:
                continue
            tr_obs.append(P["obs"][j])
            tr_gm_m.append(g["m_gm"])
            m_cd = g["m_cd"]
            cd_ok = bool(g["c_cross"][m_cd - 1] > 0.5 and g["wall_ok"][m_cd - 1]) and (g["risk_stay_04"] > 0.02)
            tr_cd_ok.append(cd_ok)
            tr_cd_m.append(m_cd if cd_ok else 0)
            tr_neg_mask.append(not g["has_threat"])
            th_ready_flags.append(g["has_threat"])
    X_tr = torch.from_numpy(np.stack(tr_obs))
    with torch.no_grad():
        F_tr = policy.pi_features_extractor(X_tr).clone()

    tr_gm_m = np.array(tr_gm_m)
    tr_cd_m = np.array(tr_cd_m)
    tr_cd_ok = np.array(tr_cd_ok)
    tr_neg_mask = np.array(tr_neg_mask)

    rng = np.random.default_rng(20261225)
    pos_gm_idx = np.flatnonzero(tr_gm_m > 0)
    neg_all_idx = np.flatnonzero(tr_neg_mask)
    n_neg_target = min(len(neg_all_idx), 4 * len(pos_gm_idx))
    neg_sub_idx = np.sort(rng.choice(neg_all_idx, size=n_neg_target, replace=False))

    pos_cd_idx = np.flatnonzero(tr_cd_ok)
    neg_for_cd_idx = np.sort(rng.choice(neg_all_idx, size=min(len(neg_all_idx), 4 * max(1, len(pos_cd_idx))), replace=False))

    # Fixed reference features for KL from pi0 on lock==0 frames of train17 & train18
    ref_arr = np.concatenate([pack144[ep]["obs"] for ep in ("train17", "train18")], axis=0).astype(np.float32)
    X_ref = torch.from_numpy(ref_arr)
    with torch.no_grad():
        F_ref = policy.pi_features_extractor(X_ref).clone()
    ref_base = rp.probabilities(policy, X_ref, False, 0.0)
    ref_mix = rp.probabilities(policy, X_ref, True, 0.0)

    def eval_bundle(pack, ep_names):
        eo, em_gm, eth = [], [], []
        for ep in ep_names:
            P = pack[ep]
            for j, g in enumerate(P["geoms"]):
                if not P["ready"][j]:
                    continue
                eo.append(P["obs"][j])
                em_gm.append(g["m_gm"])
                eth.append(g["has_threat"])
        with torch.no_grad():
            Fe = policy.pi_features_extractor(torch.from_numpy(np.stack(eo))).clone()
        return Fe, np.array(em_gm), np.array(eth, dtype=bool)

    Fe_c, gm_c, th_c = eval_bundle(pack144, [f"train{i:02d}" for i in range(17, 25)])
    Fe_145, gm_145, th_145 = eval_bundle(pack145, [f"train{i:02d}" for i in range(1, 17)])

    def summarize_run(w, b, epochs_done=0):
        if isinstance(w, np.ndarray):
            w = torch.from_numpy(w)
        if isinstance(b, np.ndarray):
            b = torch.from_numpy(b)
        with torch.no_grad():
            def metrics(F, gm_m, th_mask):
                z = F @ w.T + b
                mp_t, rp_t = native_probs_from_z(z, mix=False)
                PM, PR = mp_t.numpy(), rp_t.numpy()[:, 1:, 1]
                marginal = (PM[:, 1:] * PR).sum(axis=1)
                slot_mean = PR.mean(axis=1)  # exact production roll_mean
                m = gm_m > 0
                idx = np.flatnonzero(m)
                pm_lbl = PM[idx, gm_m[idx]]
                pr_lbl = PR[idx, gm_m[idx] - 1]
                joint = pm_lbl * pr_lbl
                best_joint = (PM[:, 1:] * PR).max(axis=1)
                # fraction of gm frames where argmax joint direction == m_gm
                best_dir = (PM[:, 1:] * PR).argmax(axis=1) + 1
                hit_argmax = float((best_dir[idx] == gm_m[idx]).mean())
                return dict(
                    p_move_label=round(float(pm_lbl.mean()), 5),
                    q_roll_given_label=round(float(pr_lbl.mean()), 5),
                    joint_label_p=round(float(joint.mean()), 5),
                    best_joint_among_all8_mean=round(float(best_joint.mean()), 5),
                    argmax_joint_equals_gm_label=round(hit_argmax, 4),
                    marginal_roll_threat=round(float(marginal[th_mask].mean()), 5),
                    marginal_roll_nonthreat=round(float(marginal[~th_mask].mean()), 5),
                    marginal_gap_threat_minus_non=round(float(marginal[th_mask].mean() - marginal[~th_mask].mean()), 5),
                    slot_roll_threat=round(float(slot_mean[th_mask].mean()), 5),
                    slot_roll_nonthreat=round(float(slot_mean[~th_mask].mean()), 5),
                ), marginal, slot_mean

            mc, _, _ = metrics(Fe_c, gm_c, th_c)
            m145, _, _ = metrics(Fe_145, gm_145, th_145)
            # exact KL from pi0 via native_probs_from_z (already verified close to rp.probabilities)
            kb = aux_kl_pair(ref_base, native_probs_from_z(F_ref @ w.T + b, mix=False))
            km = aux_kl_pair(ref_mix, native_probs_from_z(F_ref @ w.T + b, mix=True))
            return dict(
                base_kl_from_pi0=round(kb, 6), mix_kl_from_pi0=round(km, 6),
                heldout_adr144_C=mc, heldout_adr145=m145, epochs_done=int(epochs_done),
            )

    results = {}
    results["V0_start_no_aux"] = dict(
        at_kl_0p0015=summarize_run(w0.numpy(), b0.numpy(), 0),
        at_kl_0p0005=summarize_run(w0.numpy(), b0.numpy(), 0),
        label_pos_count=int(len(pos_gm_idx)), neg_count=0,
    )

    def train_variant(name, pos_idx, pos_m, pos_loss_mode, neg_idx, budgets, neg_weight=1.0):
        out = {"label_pos_count": int(len(pos_idx)), "neg_count": int(len(neg_idx) if neg_idx is not None else 0),
               "neg_loss_weight": neg_weight if neg_idx is not None else 0.0}
        for tag_b, b_base, b_mix in budgets:
            w = w0.clone().requires_grad_(True)
            bb = b0.clone().requires_grad_(True)
            w_best, b_best = w.detach().clone(), bb.detach().clone()
            opt = torch.optim.Adam([w, bb], lr=1e-3, eps=1e-5)
            xp = F_tr[pos_idx]
            mp_t = torch.from_numpy(pos_m[pos_idx]).long()
            xn = F_tr[neg_idx] if neg_idx is not None and len(neg_idx) else None
            ar = torch.arange(len(xp))
            done = 0
            for epoch in range(120):
                opt.zero_grad()
                zp = xp @ w.T + bb  # (Np, 17)
                if pos_loss_mode == "c1_roll":
                    loss = -torch.nn.functional.logsigmoid(zp[ar, mp_t + 8]).mean()
                else:
                    d_p = LandingDistribution(zp, torch.zeros(len(xp), dtype=torch.long))
                    logp_joint = d_p.move.log_prob(mp_t) + d_p.buttons(mp_t).log_prob(torch.ones_like(mp_t))
                    loss = -logp_joint.mean()
                if xn is not None:
                    zn = xn @ w.T + bb
                    loss = loss + neg_weight * torch.nn.functional.softplus(zn[:, 9:]).mean()
                loss.backward()
                if pos_loss_mode == "c1_roll":
                    with torch.no_grad():
                        w.grad[:9].zero_()
                        bb.grad[:9].zero_()
                opt.step()
                with torch.no_grad():
                    kb = aux_kl_pair(ref_base, native_probs_from_z(F_ref @ w.T + bb, mix=False))
                    km = aux_kl_pair(ref_mix, native_probs_from_z(F_ref @ w.T + bb, mix=True))
                if kb <= b_base and km <= b_mix:
                    w_best.copy_(w.detach())
                    b_best.copy_(bb.detach())
                    done += 1
                else:
                    break
            out[tag_b] = summarize_run(w_best.numpy(), b_best.numpy(), done)
        results[name] = out

    budgets = (("at_kl_0p0015", 0.0015, 0.0018), ("at_kl_0p0005", 0.0005, 0.0006))
    train_variant("V1_C1_prod_loss_pos_only", pos_gm_idx, tr_gm_m, "c1_roll", None, budgets)
    train_variant("V2_rollonly_pos_plus_negBCE", pos_gm_idx, tr_gm_m, "c1_roll", neg_sub_idx, budgets)
    train_variant("V3_joint_pos_gm_plus_negBCE", pos_gm_idx, tr_gm_m, "joint", neg_sub_idx, budgets)
    train_variant("V4_joint_pos_cross_drisk_plus_negBCE", pos_cd_idx, tr_cd_m, "joint", neg_for_cd_idx, budgets)
    train_variant("V5_joint_pos_gm_only", pos_gm_idx, tr_gm_m, "joint", None, budgets)
    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default=time.strftime("%Y%m%d_%H%M%S"))
    args = ap.parse_args()
    out_dir = ROOT / "artifacts/delta_risk_calib"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_json = out_dir / f"offline_calib_{args.tag}.json"
    if out_json.exists():
        raise SystemExit(f"Refuse overwrite existing report: {out_json}")
    cache_dir = out_dir / "cache"
    cache_dir.mkdir(exist_ok=True)

    torch.set_num_threads(1)
    print("Loading trajectories (read-only)...", flush=True)
    ds144 = load_dataset(R144_DIR, range(1, 25))
    ds145 = load_dataset(R145_DIR, range(1, 17))
    pack144 = build_episode_cache(ds144, "adr144", cache_dir)
    pack145 = build_episode_cache(ds145, "adr145", cache_dir)
    del ds144, ds145

    print("Loading checkpoints...", flush=True)
    m144_24, _ = rp.build_initial_model(rp.preset_config("adr145"))  # verified ADR-144 train24.zip
    m144_08 = rp.load_roll_weights(R144_DIR / "train08.zip", rp.build_roll_model(rp.preset_config("adr144"))[0])
    m144_16 = rp.load_roll_weights(R144_DIR / "train16.zip", rp.build_roll_model(rp.preset_config("adr144"))[0])
    m145_16 = rp.load_roll_weights(R145_DIR / "train16.zip", rp.build_roll_model(rp.preset_config("adr145"))[0])
    models = {
        "adr144_train08": m144_08,
        "adr144_train16": m144_16,
        "adr144_train24": m144_24,
        "adr145_train16": m145_16,
    }
    ref_names = {
        "adr144_C_17_24": [f"train{i:02d}" for i in range(17, 25)],
        "adr145_all_1_16": [f"train{i:02d}" for i in range(1, 17)],
    }
    print("Exp 1: policy structure bottleneck...", flush=True)
    exp1 = run_exp1_bottleneck(models, {"adr144_C_17_24": pack144, "adr145_all_1_16": pack145}, ref_names)
    print("Exp 2: label density & trigger quality...", flush=True)
    exp2 = run_exp2_labels_and_triggers(pack144, pack145)
    print("Exp 3: realized roll outcome prediction...", flush=True)
    exp3 = {
        "adr144_C_train17_24": realized_full_eval(pack144, [f"train{i:02d}" for i in range(17, 25)]),
        "adr145_all_1_16": realized_full_eval(pack145, [f"train{i:02d}" for i in range(1, 17)]),
    }
    print("Exp 5: joint move+roll readout simulation (frozen features, offline)...", flush=True)
    exp5 = run_exp5_readout(pack144, pack145, m144_24)

    report = {
        "tag": args.tag,
        "scope": "Pure offline read-only calibration. No live connection, no production code edits.",
        "datasets": {"adr144": str(R144_DIR), "adr145": str(R145_DIR)},
        "conventions": {
            "i_frame_T_INV_s": T_INV,
            "roll_duration_s": DURATION,
            "landing_check_s": LANDING_CHECK,
            "H_land_s": H_LAND,
            "risk_danger": "mpc formula: max(clip(1 - gap_b/0.75, 0, 1) [0 during t<=T_INV on roll], clip(1 - gap_e/1.1, 0, 1)), weights linspace(1,.65), max over t in [0,H]; gap uses mpc.RADIUS=0.35 + obj radius",
            "C_cross": "clip(1 - (-min_swept_excess_over_OVERLAP_R_plus_radius) / 0.35, 0, 1) on threat_bullets over [0, T_INV] via segment-segment closest approach",
            "drisk_wall_tiebreak": "delta_risk - 0.05*(wall_loss/DISTANCES[-1]) among wall_loss<=0.8 directions",
            "cross_drisk_score": "C_cross - 0.5*risk_roll_92 - 0.05*(wall_loss/DISTANCES[-1]); positive in readout when C_cross>0.5, wall_ok and risk_stay_04>0.02",
            "exp5_loss_details": "frozen pi_features_extractor (linear readout on 57-dim latent_pi only); Adam lr=1e-3 eps=1e-5, up to 120 full-batch epochs, rollback to last snapshot within global KL budgets from start pi0 (base 0.0015 / mix 0.0018, or 0.0005 / 0.0006); neg BCE weight=1.0 on non-threat ready frames (neg subsample = 4x positives); C1 mode zeroes grads of action_net rows 0..8 identically to production apply_roll_aux",
            "rollout_metrics_definitions": "marginal_roll = sum_{m=1..8} P(move=m)*sigmoid(z_roll[m]); slot_roll = mean_{m=1..8} sigmoid(z_roll[m]) (= production optimize roll_mean)",
        },
        "exp1_policy_structure_bottleneck": exp1,
        "exp2_triggers_and_label_density": exp2,
        "exp3_realized_roll_predictive_power": exp3,
        "exp5_joint_readout_simulation": exp5,
    }
    out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Wrote report: {out_json}", flush=True)
    print_summary(report)


def print_summary(rep):
    print("\n=== EXP 1: Policy bottleneck ===")
    for mname, d in rep["exp1_policy_structure_bottleneck"].items():
        for ds, m in d.items():
            print(mname, ds, m)
    print("\n=== EXP 2: triggers & density ===")
    print(json.dumps(rep["exp2_triggers_and_label_density"], ensure_ascii=False, indent=2))
    print("\n=== EXP 3: realized roll AUC ===")
    for k, v in rep["exp3_realized_roll_predictive_power"].items():
        print(k, "overall:", v["overall"])
        for fk, fv in v["auc"].items():
            print("  ", fk, fv)
    print("\n=== EXP 5: joint readout ===")
    for vname, v in rep["exp5_joint_readout_simulation"].items():
        print(vname, "pos=", v.get("label_pos_count"), "neg=", v.get("neg_count"))
        for btag in ("at_kl_0p0015", "at_kl_0p0005"):
            s = v[btag]
            print(" ", btag, "kl=", (s["base_kl_from_pi0"], s["mix_kl_from_pi0"]), "done=", s["epochs_done"])
            print("    C gm-label:", s["heldout_adr144_C"])
            print("    145 gm-label:", s["heldout_adr145"])


if __name__ == "__main__":
    main()
