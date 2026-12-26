"""Offline test: maximize native joint probability over the good-direction SET (not C1 only).

Pure offline on cached geometry produced by scripts/calibrate_delta_risk.py. No game connection.
Compares existing C1 vs set-level native joint roll probability maximization:
  L_pos = -log( sum_{m in G} P(move=m) * P(roll=1 | move=m) )
optionally plus non-threat negative marginal-roll penalty:
  L_neg = -log(1 - sum_{m=1..8} P(move=m) * P(roll=1 | move=m)).
"""
import json
import pathlib
import pickle
import sys
import time

import numpy as np
import torch

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

from etg_gym.directed import LandingDistribution  # noqa: E402
from etg_gym import roll_ppo as rp  # noqa: E402

CALIB_DIR = ROOT / "artifacts/delta_risk_calib"
CACHE_DIR = CALIB_DIR / "cache"


def load_packs():
    with open(CACHE_DIR / "geom_cache_adr144_v1.pkl", "rb") as f:
        pack144 = pickle.load(f)
    with open(CACHE_DIR / "geom_cache_adr145_v1.pkl", "rb") as f:
        pack145 = pickle.load(f)
    return pack144, pack145


def dist_probs(z, mix=False):
    d = LandingDistribution(z.double(), torch.zeros(len(z), dtype=torch.long))
    mv = d.move.logits.softmax(-1)
    if mix:
        sharp = mv.pow(6)
        mv = 0.25 * mv + 0.75 * sharp / sharp.sum(-1, keepdim=True)
    return mv, d.roll.logits.softmax(-1)


def kl_pair(ref, cur):
    move, roll = [(a * (a.log() - b.log())).sum(-1) for a, b in zip(ref, cur, strict=True)]
    weighted = (ref[0][:, 1:] * roll[:, 1:]).sum(-1)
    return float((move + weighted).mean())


def pad_sets(sets):
    max_len = max(1, max(len(s) for s in sets))
    out = np.full((len(sets), max_len), -1, dtype=np.int64)
    for i, s in enumerate(sets):
        if s:
            out[i, :len(s)] = [m - 1 for m in s]  # 0..7 index into move[:, 1:] and roll[:, 1:, 1]
    t = torch.from_numpy(out)
    mask = t >= 0
    return torch.where(mask, t, torch.zeros_like(t)), mask


def frame_metric_dict(pol, F, g_list, th_mask):
    with torch.no_grad():
        z = pol.action_net(F)
        d = LandingDistribution(z, torch.zeros(len(z), dtype=torch.long))
        PM, PR = d.move.probs.numpy(), d.roll.probs.numpy()[:, 1:, 1]
    joint8 = PM[:, 1:] * PR
    marg, slot = joint8.sum(axis=1), PR.mean(axis=1)
    rows = [i for i, s in enumerate(g_list) if s]
    return dict(
        p_move_in_gm_set=round(float(np.mean([sum(PM[i, m] for m in g_list[i]) for i in rows])), 5),
        native_joint_roll_in_gm_set=round(float(np.mean([sum(PM[i, m] * PR[i, m - 1] for m in g_list[i]) for i in rows])), 5),
        argmax_joint_dir_in_gm_set_rate=round(float(np.mean([(joint8[i].argmax() + 1) in g_list[i] for i in rows])), 4),
        marginal_roll_threat=round(float(marg[th_mask].mean()), 5),
        marginal_roll_nonthreat=round(float(marg[~th_mask].mean()), 5),
        marginal_gap_threat_minus_non=round(float(marg[th_mask].mean() - marg[~th_mask].mean()), 5),
        slot_roll_threat=round(float(slot[th_mask].mean()), 5),
        slot_roll_nonthreat=round(float(slot[~th_mask].mean()), 5),
    )


def run_start(start_loader, pack144, pack145):
    base_model = start_loader()
    base_pol = base_model.policy
    base_pol.mix, base_pol.roll_lambda = False, 0.0
    base_pol.set_training_mode(False)

    # Reference X_ref for KL and F_ref0 when features frozen
    ref_arr = np.concatenate([pack144[ep]["obs"] for ep in ("train17", "train18")], axis=0).astype(np.float32)
    X_ref = torch.from_numpy(ref_arr)
    with torch.no_grad():
        F_ref_base = base_pol.pi_features_extractor(X_ref).clone()
    ref_base = rp.probabilities(base_pol, X_ref, False, 0.0)
    ref_mix = rp.probabilities(base_pol, X_ref, True, 0.0)

    # Training pool on ADR-144 train01..16 ready lock==0 frames
    tr_obs, gm_sets_tr, cd_sets_tr, neg_flags_tr = [], [], [], []
    for i in range(1, 17):
        P = pack144[f"train{i:02d}"]
        for j, g in enumerate(P["geoms"]):
            if not P["ready"][j]:
                continue
            tr_obs.append(P["obs"][j])
            gm_sets_tr.append(g["gm_set"])
            cd_sets_tr.append([m for m in range(1, 9) if g["c_cross"][m - 1] >= 0.5 and g["wall_ok"][m - 1]])
            neg_flags_tr.append(not g["has_threat"])
    X_tr = torch.from_numpy(np.stack(tr_obs))
    with torch.no_grad():
        F_tr_base = base_pol.pi_features_extractor(X_tr).clone()
    # exact m_gm list directly from pack
    m_gm_list = []
    for i in range(1, 17):
        P = pack144[f"train{i:02d}"]
        for j, g in enumerate(P["geoms"]):
            if P["ready"][j]:
                m_gm_list.append(g["m_gm"])
    m_gm_tr = np.array(m_gm_list, dtype=np.int64)

    neg_flags_tr = np.array(neg_flags_tr, dtype=bool)
    pos_gm_idx = np.flatnonzero(m_gm_tr > 0)
    neg_all_idx = np.flatnonzero(neg_flags_tr)
    rng = np.random.default_rng(12345)
    neg_sub_gm = np.sort(rng.choice(neg_all_idx, size=min(len(neg_all_idx), 4 * len(pos_gm_idx)), replace=False))

    pos_cd_idx = np.flatnonzero([bool(s) for s in cd_sets_tr])
    neg_sub_cd = np.sort(rng.choice(neg_all_idx, size=min(len(neg_all_idx), 4 * max(1, len(pos_cd_idx))), replace=False))

    # Held-out ready lock==0 frames
    def eval_pack(pack, indices):
        obs, gml, th = [], [], []
        for i in indices:
            P = pack[f"train{i:02d}"]
            for j, g in enumerate(P["geoms"]):
                if P["ready"][j]:
                    obs.append(P["obs"][j])
                    gml.append(g["gm_set"])
                    th.append(g["has_threat"])
        Xe = torch.from_numpy(np.stack(obs))
        with torch.no_grad():
            Fe = base_pol.pi_features_extractor(Xe).clone()
        return Fe, gml, np.array(th, dtype=bool)

    Fc, gm_c, th_c = eval_pack(pack144, range(17, 25))
    F145, gm_145, th_145 = eval_pack(pack145, range(1, 17))

    def train_variant(name, pos_idx, S_sets, m_gm_pos, neg_idx, mode, freeze_feat, neg_weight, budgets, lr=1e-3):
        out = {"mode": mode, "freeze_feat": freeze_feat, "neg_weight": neg_weight,
               "pos_frames": int(len(pos_idx)), "neg_frames": int(len(neg_idx) if neg_idx is not None else 0),
               "lr": lr}
        S_idx, S_mask = pad_sets(S_sets) if S_sets is not None else (None, None)
        for btag, b_base, b_mix in budgets:
            m_tmp = start_loader()
            pol = m_tmp.policy
            pol.mix, pol.roll_lambda = False, 0.0
            pol.set_training_mode(False)
            params = [pol.action_net.weight, pol.action_net.bias]
            if not freeze_feat:
                params += list(pol.pi_features_extractor.parameters())
            opt = torch.optim.Adam(params, lr=lr, eps=1e-5)
            xp = F_tr_base[pos_idx] if freeze_feat else X_tr[pos_idx]
            xn = (F_tr_base[neg_idx] if freeze_feat else X_tr[neg_idx]) if (neg_idx is not None and len(neg_idx)) else None
            ml_t = torch.from_numpy(m_gm_pos).long() if m_gm_pos is not None else None
            ar_p = torch.arange(len(pos_idx))

            def actor_feat_z(x_or_f):
                if freeze_feat:
                    return pol.action_net(x_or_f)
                return pol.action_net(pol.pi_features_extractor(x_or_f))

            def kls_now():
                with torch.no_grad():
                    # if unfrozen, compute feats from X_ref directly
                    zr = pol.action_net(F_ref_base if freeze_feat else pol.pi_features_extractor(X_ref))
                    return (kl_pair(ref_base, dist_probs(zr, mix=False)),
                            kl_pair(ref_mix, dist_probs(zr, mix=True)))

            best_sd = {k: v.detach().clone() for k, v in pol.state_dict().items()}
            done = 0
            for epoch in range(150):
                opt.zero_grad()
                z_p = actor_feat_z(xp)
                if mode == "c1_prod":
                    loss = -torch.nn.functional.logsigmoid(z_p[ar_p, ml_t + 8]).mean()
                else:
                    d_p = LandingDistribution(z_p, torch.zeros(len(z_p), dtype=torch.long))
                    PR_p = d_p.roll.probs[:, 1:, 1]
                    PM_p = d_p.move.probs[:, 1:]
                    joint8 = PM_p * PR_p
                    if mode in ("set_joint", "set_joint+neg"):
                        gather_j = joint8.gather(1, S_idx).masked_fill(~S_mask, 0.0).sum(dim=1)
                        loss = -torch.log(gather_j.clamp_min(1e-12)).mean()
                    elif mode == "soft_ce_move+roll":
                        tgt8 = torch.zeros(len(pos_idx), 8, dtype=z_p.dtype)
                        tgt8.scatter_add_(1, S_idx, S_mask.float())
                        tgt8 = tgt8 / tgt8.sum(dim=1, keepdim=True)
                        ce_move = -(tgt8 * torch.log_softmax(d_p.move.logits[:, 1:], dim=1)).sum(dim=1).mean()
                        zr_g = z_p[:, 9:].gather(1, S_idx)
                        ce_roll = -torch.nn.functional.logsigmoid(zr_g).masked_fill(~S_mask, 0.0).sum(dim=1).div(S_mask.float().sum(dim=1)).mean()
                        loss = ce_move + ce_roll
                    else:
                        raise ValueError(mode)
                if xn is not None:
                    z_n = actor_feat_z(xn)
                    d_n = LandingDistribution(z_n, torch.zeros(len(z_n), dtype=torch.long))
                    marg_n = (d_n.move.probs[:, 1:] * d_n.roll.probs[:, 1:, 1]).sum(dim=1)
                    loss = loss + neg_weight * (-torch.log((1.0 - marg_n).clamp_min(1e-6)).mean())
                loss.backward()
                if mode == "c1_prod":
                    with torch.no_grad():
                        pol.action_net.weight.grad[:9].zero_()
                        pol.action_net.bias.grad[:9].zero_()
                opt.step()
                kb, km = kls_now()
                if kb <= b_base and km <= b_mix:
                    best_sd = {k: v.detach().clone() for k, v in pol.state_dict().items()}
                    done += 1
                else:
                    break
            pol.load_state_dict(best_sd)
            if not freeze_feat:
                Xc_use = X_eval_cache["c"]
                X145_use = X_eval_cache["145"]
                Xref_use = X_ref
            else:
                Xc_use = Fc
                X145_use = F145
                Xref_use = F_ref_base
            with torch.no_grad():
                klf = []
                for mix_flag, ref in ((False, ref_base), (True, ref_mix)):
                    zz = pol.action_net(pol.pi_features_extractor(Xref_use)) if not freeze_feat else pol.action_net(Xref_use)
                    klf.append(kl_pair(ref, dist_probs(zz, mix=mix_flag)))
                fc_eval = pol.pi_features_extractor(Xc_use) if not freeze_feat else Xc_use
                f145_eval = pol.pi_features_extractor(X145_use) if not freeze_feat else X145_use
            out[btag] = dict(
                base_kl_from_pi0=round(klf[0], 6), mix_kl_from_pi0=round(klf[1], 6), epochs_done=done,
                heldout_adr144_C=frame_metric_dict(pol, fc_eval, gm_c, th_c),
                heldout_adr145=frame_metric_dict(pol, f145_eval, gm_145, th_145),
            )
        results[name] = out

    # Precompute raw X for eval sets (for unfrozen feature runs)
    X_eval_cache = {}
    for tag_e, pack_e, idx_e in (("c", pack144, range(17, 25)), ("145", pack145, range(1, 17))):
        obs_e = []
        for i in idx_e:
            P = pack_e[f"train{i:02d}"]
            for j, g in enumerate(P["geoms"]):
                if P["ready"][j]:
                    obs_e.append(P["obs"][j])
        X_eval_cache[tag_e] = torch.from_numpy(np.stack(obs_e))

    results = {}
    with torch.no_grad():
        # baseline
        results["V0_start"] = dict(
            kl_0p0015=dict(base_kl_from_pi0=0.0, mix_kl_from_pi0=0.0, epochs_done=0,
                           heldout_adr144_C=frame_metric_dict(base_pol, Fc, gm_c, th_c),
                           heldout_adr145=frame_metric_dict(base_pol, F145, gm_145, th_145)),
        )

    budgets = (("kl_0p0015", 0.0015, 0.0018), ("kl_0p003", 0.003, 0.0036))
    train_variant("C1_prod_exact", pos_gm_idx, None, m_gm_tr[pos_gm_idx], None, "c1_prod", True, 0.0, budgets)
    train_variant("S1_gm_set_joint_frozen", pos_gm_idx, [gm_sets_tr[i] for i in pos_gm_idx], None, None, "set_joint", True, 0.0, budgets)
    train_variant("S2_gm_set_joint_neg_frozen", pos_gm_idx, [gm_sets_tr[i] for i in pos_gm_idx], None, neg_sub_gm, "set_joint", True, 1.0, budgets)
    train_variant("S3_gm_softCE_neg_frozen", pos_gm_idx, [gm_sets_tr[i] for i in pos_gm_idx], None, neg_sub_gm, "soft_ce_move+roll", True, 1.0, budgets)
    train_variant("S4_gm_set_joint_neg_unfrozenFeat", pos_gm_idx, [gm_sets_tr[i] for i in pos_gm_idx], None, neg_sub_gm, "set_joint", False, 1.0, budgets)
    train_variant("S5_ccross_set_joint_neg_frozen", pos_cd_idx, [cd_sets_tr[i] for i in pos_cd_idx], None, neg_sub_cd, "set_joint", True, 1.0, budgets)
    return results


def main():
    torch.set_num_threads(1)
    tag = time.strftime("%Y%m%d_%H%M%S")
    out_json = CALIB_DIR / f"joint_set_aux_{tag}.json"
    pack144, pack145 = load_packs()

    def loader_144_24():
        m, _ = rp.build_initial_model(rp.preset_config("adr145"))
        return m

    def loader_145_16():
        return rp.load_roll_weights(
            ROOT / "artifacts/adr145_native_consolidation/train_20261225_134335/redonly/train16.zip",
            rp.build_roll_model(rp.preset_config("adr145"))[0],
        )

    all_out = {}
    print("=== Starting from ADR-144 train24.zip ===", flush=True)
    all_out["from_adr144_train24"] = run_start(loader_144_24, pack144, pack145)
    print("=== Starting from ADR-145 train16.zip ===", flush=True)
    all_out["from_adr145_train16"] = run_start(loader_145_16, pack144, pack145)

    out_json.write_text(json.dumps({
        "scope": "Pure offline read-only aux-loss simulation on frozen trajectories; no game connection.",
        "budgets_note": "Global aux KL from start pi0 budgets used for comparison only; EPISODE_KL and production PPO untouched.",
        "results": all_out,
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Wrote", out_json)

    for start_tag, res in all_out.items():
        print("\n#####", start_tag)
        for vname, v in res.items():
            for btag in v:
                if not btag.startswith("kl_"):
                    continue
                s = v[btag]
                print(f"{vname:36s} {btag} ep={s['epochs_done']:3d} kl={s['base_kl_from_pi0']:.5f}/{s['mix_kl_from_pi0']:.5f}")
                c, a = s["heldout_adr144_C"], s["heldout_adr145"]
                print(f"   C: P(move in G)={c['p_move_in_gm_set']:.4f} J_in_G={c['native_joint_roll_in_gm_set']:.4f} argmax_in_G={c['argmax_joint_dir_in_gm_set_rate']:.3f} marg(t/non/gap)={c['marginal_roll_threat']:.3f}/{c['marginal_roll_nonthreat']:.3f}/{c['marginal_gap_threat_minus_non']:.3f}")
                print(f"   145: P(move in G)={a['p_move_in_gm_set']:.4f} J_in_G={a['native_joint_roll_in_gm_set']:.4f} argmax_in_G={a['argmax_joint_dir_in_gm_set_rate']:.3f} marg(t/non/gap)={a['marginal_roll_threat']:.3f}/{a['marginal_roll_nonthreat']:.3f}/{a['marginal_gap_threat_minus_non']:.3f}")


if __name__ == "__main__":
    main()
