"""ADR-174 offline-only credit separation and clean-roll SIL verification.

Pure offline: never opens sockets, never instantiates EtgClient, never writes to
historical artifact directories or python/etg_gym/. Implements DECISIONS.md ADR-174
including errata E1-E4. Run only after unit tests pass and with assertions enabled.
"""
import argparse
import copy
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np
import torch
from torch import nn

from etg_gym.roll_credit_audit import audit_windows
from etg_gym.roll_gate import kl_parts
from etg_gym.roll_loop import Learner, SOURCE, WEIGHTS, check_file, require, state_equal
from etg_gym.roll_split import SplitActions
from etg_gym.roll_trial import DirectionSample
from scripts.adr170_weight import inputs, metrics
from scripts.adr173_direction import ARMS, DirectionHead, Pilot, require, rp
from scripts.adr173_report import explain

ROOT = Path(__file__).resolve().parents[1]
MAIN_RUN = ROOT / "artifacts/adr173_direction/check_20261226/run"
SPLIT_RUN = ROOT / "artifacts/adr171_split/check_20261226/run"
TRAIN_EPS = tuple(f"train{i:02d}" for i in range(1, 9))
MAIN_CLEAN_EPS = ("train03", "train05", "train06", "train07", "train08")
LAM_MAIN = 0.1
LAM_EXTRA = (0.03, 0.3)
SOURCE_SHA_EXPECTED = "efb7c48d8b5b1339ca3a18cd8e0df50e423cf06ebef8dc70c0338c280ebb94db"
ARM_SOURCES = (
    ("joint", SPLIT_RUN, "joint"),
    ("split", SPLIT_RUN, "split"),
    ("inherit", MAIN_RUN, "inherit"),
    ("independent", MAIN_RUN, "independent"),
)
# Secondary appendix pool: 6 clean-bearing episodes across 3 heterogeneous source arms.
SEC_SOURCES = (
    ("joint", SPLIT_RUN, ("train01", "train02", "train08")),
    ("split", SPLIT_RUN, ("train03", "train06")),
    ("inherit", MAIN_RUN, ("train03",)),
)
PROTECTED_FILES = (
    "roll_loop.py", "roll_gate.py", "roll_split.py", "roll_trial.py",
    "roll_env.py", "roll_ppo.py", "roll_credit_audit.py",
)
ACTION_CATEGORIES = (
    "keep_walk", "turn_walk", "short_stop", "long_stop", "roll",
    "prev_walk_unknown", "tail_stop_unknown", "resume_walk_from_stop",
)


def sha256_file(path):
    return rp.sha256(Path(path))


def save_new_json(path, data):
    text = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    with Path(path).open("x", encoding="utf-8") as f:
        f.write(text + "\n")


def protected_hashes():
    base = ROOT / "python/etg_gym"
    out = {}
    for p in sorted(base.glob("*.py")):
        out[p.relative_to(ROOT).as_posix()] = sha256_file(p)
    for name in PROTECTED_FILES:
        rel = (base / name).relative_to(ROOT).as_posix()
        require(rel in out, f"Missing protected file: {rel}")
    return out


def mask_gradients_inplace(head, actions, obs, base_branch, split=True):
    """Exact per-minibatch None switch of TimingLearner.mask_gradients.

    grad=None tells Adam to skip this parameter entirely (no momentum decay or step
    counter advance). Never replace None by a zero tensor.
    """
    free = base_branch[:, 1].isfinite()
    active = free & (obs[:, 1:, 68].amax(1) > 0)
    if not bool(active.any()):
        head.gate.grad = None
    if not bool(actions[:, 1].any()) and (split or not bool(active.any())):
        head.weight.grad = None
    return bool(active.any())


def prepare_episode_buffers(ep, pilot):
    """Precompute x, bases and behavior-policy logp terms once per episode (read-only)."""
    if "bases" not in ep:
        x = ep["buf_x"]
        locks = ep["locks"]
        bases = [pilot.base(x, locks, t) for t in (False, True)]
        ep["bases"] = bases
        if ep.get("rollout_head_sd") is not None:
            ep["behav_rollout"] = fixed_behavior_terms(
                pilot.trial, head_from_state_dict(ep["rollout_head_sd"]), x, ep["a"], bases[1])
    return ep["bases"]


def fixed_behavior_terms(trial, head_rollout, x, a, base_train):
    with torch.no_grad():
        d = trial.distribution(head_rollout, x, base_train, training=True)
        b = a[:, 1]
        old_lp_branch = d.branch.gather(1, b.view(-1, 1)).squeeze(1).detach()
        old_lp_roll_cond = d.roll.gather(1, (a[:, 0] - 1).clamp(min=0).view(-1, 1)).squeeze(1).detach()
        old_lp_walk_cond = d.walk.gather(1, a[:, 0].view(-1, 1)).squeeze(1).detach()
        old_lp_cond = torch.where(b.bool(), old_lp_roll_cond, old_lp_walk_cond)
        lp_joint = d.log_prob(a).detach()
        err_decomp = float((old_lp_branch + old_lp_cond - lp_joint).abs().max())
        require(err_decomp < 1e-12, f"Behavior logp decomposition error {err_decomp}")
        # Also verify factorized relation for non-roll branch denominator in walk cases.
    return dict(old_lp_branch=old_lp_branch, old_lp_roll_cond=old_lp_roll_cond,
                old_lp_walk_cond=old_lp_walk_cond, dist_logp=lp_joint, dist_rollout=d)


def head_from_state_dict(state_dict):
    h = DirectionHead()
    h.load_state_dict({k: v.detach().clone() for k, v in state_dict.items()})
    return h


def fresh_zero_head():
    return DirectionHead()


def policy_kl_gate(old, new):
    parts = kl_parts(old, new)
    return parts["gate"] + parts["direction"]


def offline_episode_update(head, trial, x, a, adv_raw, bases, old_lp_joint, behav, S_clean,
                           method, seed, *, lam_sil=LAM_MAIN, opt_w=None, opt_g=None,
                           enforce_initial=False, collect_gate_grad_trace=False):
    """One single-episode offline actor-only PPO update; value is never touched.

    Mutates head in place (caller passes a fresh copy per method/branch) and updates
    opt_w / opt_g (caller may pass persistent optimizers across sequential episodes
    in a sequence, or None to create fresh Adam instances).
    """
    require(method in ("U0", "U1", "U2"), f"Unknown method {method}")
    params = rp.PARAMS
    require(params["ent_coef"] == 0 and params["normalize_advantage"]
            and params["clip_range_vf"] is None, "Unexpected PPO PARAMS")
    lr = params["learning_rate"]
    if opt_w is None:
        opt_w = torch.optim.Adam([head.weight], lr=lr, eps=1e-5)
    if opt_g is None:
        opt_g = torch.optim.Adam([head.gate], lr=lr, eps=1e-5)
    require(all(torch.isfinite(p).all() for p in (head.weight, head.gate)), "Nonfinite initial head")

    adv_raw = adv_raw.float()
    n = len(x)
    size = min(n, params["batch_size"])
    while n % size == 1:
        size -= 1
    rng = torch.Generator().manual_seed(seed + 1000)
    clip = params["clip_range"]
    b = bases[1]

    L = a[:, 1].bool()
    n_roll_total = int(L.sum())
    degenerate_dir = n_roll_total < 2
    if not degenerate_dir:
        mu_L = adv_raw[L].mean()
        sigma_L = adv_raw[L].std()
        z_dir_full = (adv_raw - mu_L) / (sigma_L + 1e-8)

    with torch.no_grad():
        before = [trial.distribution(head, x, bases[m], training=bool(m)) for m in (0, 1)]
        lp_before_train = before[1].log_prob(a)
        initial_offline_logp_diff = float((lp_before_train - old_lp_joint).abs().max())
        r0 = (lp_before_train - old_lp_joint).exp()
        initial_offline_ratio_err = float((r0 - 1.0).abs().max())
        initial_fraction_clipped = float(((r0 < 1 - clip) | (r0 > 1 + clip)).float().mean())
    if enforce_initial:
        require(initial_offline_logp_diff <= 1e-5,
                f"Initial policy differs from rollout logp: {initial_offline_logp_diff}")

    gate_trace = []
    frac_clip_list, frac_clip_branch, frac_clip_roll = [], [], []
    max_approx_kl = -float("inf")
    batches = 0
    for _ in range(params["n_epochs"]):
        for index in torch.randperm(n, generator=rng).split(size):
            mb_len = int(len(index))
            x_mb, a_mb = x[index], a[index]
            sub = SplitActions(b.branch[index], b.walk[index], b.roll[index])
            z = adv_raw[index]
            z = (z - z.mean()) / (z.std() + 1e-8)

            opt_w.zero_grad(set_to_none=True)
            opt_g.zero_grad(set_to_none=True)

            if method == "U0":
                sample = DirectionSample(trial.prior, a_mb, old_lp_joint[index], x_mb, sub)
                actor_loss, ratio_joint = trial.loss(head, sample, z, clip=clip)
                loss = actor_loss
            else:
                dist = trial.distribution(head, x_mb, sub, training=True)
                lp_branch = dist.branch.gather(1, a_mb[:, 1:]).squeeze(1)
                r_branch = (lp_branch - behav["old_lp_branch"][index]).exp()
                L_g = -torch.minimum(z * r_branch, z * r_branch.clamp(1 - clip, 1 + clip)).mean()

                lp_roll = dist.roll.gather(1, (a_mb[:, :1] - 1).clamp(min=0)).squeeze(1)
                r_roll = (lp_roll - behav["old_lp_roll_cond"][index]).exp()
                pos_roll = (a_mb[:, 1] == 1).nonzero(as_tuple=True)[0]
                if len(pos_roll) > 0:
                    rw = r_roll[pos_roll]
                    zd = (z if degenerate_dir else z_dir_full[index])[pos_roll]
                    L_w = -torch.minimum(zd * rw, zd * rw.clamp(1 - clip, 1 + clip)).sum() / float(mb_len)
                else:
                    L_w = torch.zeros((), dtype=lp_roll.dtype) + 0.0 * head.weight.sum()

                if method == "U2":
                    pos_sil = S_clean[index].nonzero(as_tuple=True)[0]
                    if len(pos_sil) > 0:
                        L_sil = -dist.roll[pos_sil, a_mb[pos_sil, 0] - 1].mean()
                    else:
                        L_sil = torch.zeros((), dtype=lp_roll.dtype) + 0.0 * head.weight.sum()
                    loss = L_g + L_w + float(lam_sil) * L_sil
                else:
                    loss = L_g + L_w

                # Monitoring ratio on the joint policy (same yardstick for U0/U1/U2).
                ratio_joint = (dist.log_prob(a_mb) - old_lp_joint[index]).exp()
                frac_clip_branch.append(float(((r_branch.detach() < 1 - clip)
                                               | (r_branch.detach() > 1 + clip)).float().mean()))
                frac_clip_roll.append(float(((r_roll.detach()[pos_roll] < 1 - clip)
                                             | (r_roll.detach()[pos_roll] > 1 + clip)).float().mean())
                                      if len(pos_roll) else None)

            ratio_mon = (trial.distribution(head, x_mb, sub, training=True).log_prob(a_mb)
                         - old_lp_joint[index]).exp().detach()
            approx = float((ratio_mon - 1.0 - ratio_mon.log()).mean())
            require(math.isfinite(approx) and approx <= 1.5 * params["target_kl"],
                    f"Minibatch KL exceeded: {approx}")
            max_approx_kl = max(max_approx_kl, approx)
            frac_clip_list.append(float(((ratio_mon < 1 - clip) | (ratio_mon > 1 + clip)).float().mean()))

            loss.backward()
            mask_gradients_inplace(head, a_mb, x_mb, sub.branch, split=True)
            if head.weight.grad is not None:
                nn.utils.clip_grad_norm_([head.weight], params["max_grad_norm"], error_if_nonfinite=True)
            if head.gate.grad is not None:
                nn.utils.clip_grad_norm_([head.gate], params["max_grad_norm"], error_if_nonfinite=True)

            if collect_gate_grad_trace:
                gate_trace.append(None if head.gate.grad is None else head.gate.grad.detach().clone())

            opt_w.step()
            opt_g.step()
            batches += 1

    require(torch.isfinite(head.weight).all() and torch.isfinite(head.gate).all(), "Nonfinite head after update")
    for opt in (opt_w, opt_g):
        for st in opt.state.values():
            for v in st.values():
                if isinstance(v, torch.Tensor):
                    require(torch.isfinite(v).all(), "Nonfinite Adam state")

    with torch.no_grad():
        after = [trial.distribution(head, x, bases[m], training=bool(m)) for m in (0, 1)]
        raw_kl = policy_kl_gate(before[0], after[0])
        train_kl = policy_kl_gate(before[1], after[1])
        require(math.isfinite(raw_kl) and math.isfinite(train_kl), "Nonfinite episode KL")
        require(-1e-12 <= raw_kl <= rp.EPISODE_KL and -1e-12 <= train_kl <= rp.EPISODE_KL,
                f"Whole-episode KL exceeded: raw={raw_kl}, train={train_kl}")

    stats = dict(
        method=method, lam_sil=(float(lam_sil) if method == "U2" else None),
        initial_offline_logp_diff=initial_offline_logp_diff,
        initial_offline_ratio_err=initial_offline_ratio_err,
        initial_fraction_clipped=initial_fraction_clipped,
        initial_logp_within_1e_5=bool(initial_offline_logp_diff <= 1e-5),
        enforce_initial=bool(enforce_initial),
        raw_kl=float(raw_kl), train_kl=float(train_kl),
        max_minibatch_approx_kl=float(max_approx_kl),
        fraction_clipped_mean=float(np.mean(frac_clip_list)),
        fraction_clipped_max=float(np.max(frac_clip_list)),
        fraction_clipped_branch_mean=(float(np.mean([v for v in frac_clip_branch if v is not None]))
                                      if frac_clip_branch else None),
        fraction_clipped_roll_mean=(float(np.mean([v for v in frac_clip_roll if v is not None]))
                                    if any(v is not None for v in frac_clip_roll) else None),
        batches=int(batches), batch_size=int(size),
        gate_param=float(head.gate.detach()[0]),
        max_abs_weight=float(head.weight.detach().abs().max()),
        degenerate_z_dir=bool(degenerate_dir), n_roll_episode=n_roll_total,
        S_clean_count=int(S_clean.sum()),
        all_finite=True,
    )
    if collect_gate_grad_trace:
        stats["_gate_grad_trace"] = gate_trace
        stats["_opt_g_state"] = copy.deepcopy(opt_g.state_dict())
    return stats, opt_w, opt_g


def make_s_clean(ep):
    mask = torch.zeros(len(ep["adv_r1"]), dtype=torch.bool)
    for w in ep["wins"]:
        if w["clean"]:
            j = w["step"] - 1
            row = ep["rows"][j + 1]
            require(row["action"][1] == 1 and row["action"][0] == w["action_dir"],
                    "Clean index action mismatch")
            if float(ep["adv_r1"][j]) > 0.0:
                mask[j] = True
    return mask


def build_rewards(rows, cfg):
    r0, transfers = rp.training_rewards(rows, cfg, train=True, bonus=True,
                                        trace=["native"] * (len(rows) - 1))
    n = len(rows)
    s = [0.0] + [float(r["info"]["survival_reward"]) for r in rows[1:]]
    idle = [0.0] + [float(r["info"].get("idle_roll_penalty", 0.0)) for r in rows[1:]]
    wall = [0.0] + [float(r["info"].get("wall_pin_penalty", 0.0)) for r in rows[1:]]
    cp = [0.0] + [float(r["info"].get("cross_potential_bonus", 0.0)) for r in rows[1:]]
    bl = [0.0] * n
    for t in transfers:
        bl[t["launch"]] += float(t["amount"])
    r0_l = list(r0)
    r1 = [r0_l[i] - cp[i] for i in range(n)]
    r2 = [r1[i] + idle[i] + wall[i] for i in range(n)]
    r3 = [r1[i] - bl[i] for i in range(n)]
    rs = list(s)
    require(all(v == 0.0 for v in (r0_l[0], r1[0], r2[0], r3[0], rs[0])), "Index 0 must be zero")
    ident = {
        "R0_vs_closed_form": max(abs(r0_l[i] - (s[i] - idle[i] - wall[i] + cp[i] + bl[i])) for i in range(n)),
        "R1_vs_closed_form": max(abs(r1[i] - (s[i] - idle[i] - wall[i] + bl[i])) for i in range(n)),
        "R2_vs_closed_form": max(abs(r2[i] - (s[i] + bl[i])) for i in range(n)),
        "R3_vs_survival_minus_idle_wall": max(abs(r3[i] - (s[i] - idle[i] - wall[i])) for i in range(n)),
        "Rs_vs_R3_plus_I_W": max(abs(rs[i] - (r3[i] + idle[i] + wall[i])) for i in range(n)),
        "R0_vs_R1_total_cp_diff": abs(sum(r0_l) - sum(r1) - sum(cp)),
        "R1_vs_R2_total_fee_diff": abs(sum(r2) - sum(r1) - sum(idle) - sum(wall)),
        "R0_total_vs_live_reward": abs(math.fsum(r0_l) - math.fsum(float(r["reward"]) for r in rows)),
        "R3_total_vs_closed_form": abs(math.fsum(r3) - math.fsum(s[i] - idle[i] - wall[i] for i in range(n))),
        "Rs_total_vs_survival": abs(math.fsum(rs) - math.fsum(s)),
    }
    require(max(ident.values()) < 1e-8, f"Reward identity error: {max(ident.values())}")
    require(len(transfers) == len({t["roll_id"] for t in transfers}), "Duplicate transfer roll_id")
    series = {"R0": r0_l, "R1": r1, "R2": r2, "R3": r3, "Rs": rs}
    sums = {k: float(math.fsum(v)) for k, v in series.items()}
    sums.update(idle=float(math.fsum(idle)), wall=float(math.fsum(wall)), cp=float(math.fsum(cp)),
                backfill=float(math.fsum(bl)), pure_survival=float(math.fsum(s)))
    return series, transfers, ident, sums


def load_episode(run_root, arm, name, pilot, fin, model, input_hashes, want_rollout_head=True):
    key = f"{arm}/{name}"
    rec = fin[key]
    folder = run_root / arm / name / str(rec["attempt"])
    require(not (folder / "failure.json").exists() and (folder / "accepted.json").exists(),
            f"Expected accepted folder: {folder}")
    check_file(folder / "accepted.json", rec["digest"])
    acc = rp.load_json(folder / "accepted.json")
    input_hashes[(folder / "accepted.json").relative_to(ROOT).as_posix()] = rec["digest"]
    require(acc["mode"] == "train" and acc["checkpoint"] == rec["checkpoint"], "Accepted record mismatch")
    for fname, expected in acc["files"].items():
        fp = folder / fname
        check_file(fp, expected)
        input_hashes[fp.relative_to(ROOT).as_posix()] = expected
    check_file(folder / "checkpoint.pt", acc["checkpoint"])
    ckpt_rel = (folder / "checkpoint.pt").relative_to(ROOT).as_posix()
    input_hashes[ckpt_rel] = acc["checkpoint"]
    setup_meta = rp.load_json(folder / "setup.json")
    require(setup_meta["seed"] == acc["seed"] and setup_meta["parent"] == acc["parent"],
            "setup.json metadata mismatch")

    rows = rp.read_rows(folder / "episode.jsonl")
    rp._require_complete_episode(rows)
    wins = audit_windows(rows)
    for w in wins:
        w["action_dir"] = rows[w["step"]]["action"][0]
    clean = [w for w in wins if w["clean"]]
    require(len(clean) == rec["stats"]["effective"], f"Effective count mismatch {key}")
    series, transfers, ident, sums = build_rewards(rows, pilot.cfg)
    require(len(transfers) == len(clean) and len(transfers) == int(acc["stats"]["effective"]),
            f"Transfers vs effective mismatch {key}")
    locks = [r["lock"] for r in rows[1:]]
    bufs, advs, errors = {}, {}, {}
    for tag, rw in series.items():
        buf, err = rp.build_buffer(model, rows, locks, rewards=rw)
        bufs[tag] = buf
        advs[tag] = torch.from_numpy(buf.advantages[:, 0]).float()
        errors[tag] = float(err)
    old_lp = torch.tensor([r["logp"] for r in rows[1:]], dtype=torch.double)
    a = torch.from_numpy(bufs["R0"].actions[:, 0]).long()
    n_launch_rows = int(a[:, 1].sum())
    require(n_launch_rows == int(acc["stats"]["starts"]), "Launch count mismatch")

    head_sd = None
    rollout_lp_diff = None
    if want_rollout_head:
        k = int(name[-2:])
        require(name == f"train{k:02d}", f"Unexpected train name {name}")
        if k == 1:
            h_roll = DirectionHead()
            ep_of_ckpt = 0
            parent_ok = (acc["parent"] == WEIGHTS)
        else:
            prev_name = f"train{k-1:02d}"
            prev_rec = fin[f"{arm}/{prev_name}"]
            prev_folder = run_root / arm / prev_name / str(prev_rec["attempt"])
            prev_ckpt = prev_folder / "checkpoint.pt"
            check_file(prev_ckpt, prev_rec["checkpoint"])
            require(acc["parent"] == prev_rec["checkpoint"], f"Lineage parent mismatch at {name}")
            payload = torch.load(prev_ckpt, map_location="cpu", weights_only=True)
            require(payload["learner"]["episodes"] == k - 1, f"Predecessor episodes != {k-1}")
            h_roll = head_from_state_dict(payload["learner"]["head"])
            ep_of_ckpt = int(payload["learner"]["episodes"])
            parent_ok = True
        require(parent_ok and ep_of_ckpt == k - 1, "Predecessor episode index mismatch")
        head_sd = {kk: vv.detach().clone() for kk, vv in h_roll.state_dict().items()}
        x = torch.from_numpy(bufs["R0"].observations[:, 0])
        bases1 = pilot.base(x, locks, True)
        require(isinstance(h_roll, DirectionHead), "Expected DirectionHead for rollout replay")
        with torch.no_grad():
            lp_roll = pilot.trial.distribution(h_roll, x, bases1, training=True).log_prob(a)
        rollout_lp_diff = float((lp_roll - old_lp).abs().max())
        require(rollout_lp_diff <= 1e-5, f"Rollout logp mismatch on {key}: {rollout_lp_diff}")

    x_buf = torch.from_numpy(bufs["R0"].observations[:, 0])
    return dict(
        buf_x=x_buf,
        arm=arm, name=name, key=key, folder=str(folder), seed=int(acc["seed"]),
        ckpt_sha=acc["checkpoint"], parent_sha=acc["parent"],
        rows=rows, locks=locks, wins=wins, clean=clean, clean_count=len(clean),
        matched_count=len(wins), stats=acc["stats"], series=series, transfers=transfers,
        identities=ident, sums=sums, gae_errors=errors, adv=advs, adv_r1=advs["R1"],
        old_lp=old_lp, a=a, actions_np=bufs["R0"].actions[:, 0], rollout_head_sd=head_sd,
        rollout_lp_diff=rollout_lp_diff,
    )


def load_arm_dataset(arm, run_root, pilot, model, input_hashes):
    fin_path = run_root / "final.json"
    fin_sha = sha256_file(fin_path)
    input_hashes[fin_path.relative_to(ROOT).as_posix()] = fin_sha
    fin = rp.load_json(fin_path)
    want_head = (arm in ARMS and run_root == MAIN_RUN and pilot.independent == (arm == "independent"))
    eps = {}
    for name in TRAIN_EPS:
        eps[name] = load_episode(run_root, arm, name, pilot, fin, model, input_hashes,
                                 want_rollout_head=want_head)
    return fin, eps


def summarize_values(vals):
    vals = [float(v) for v in vals]
    if not vals:
        return dict(n=0, mean=None, median=None, pos_frac=None)
    return dict(n=len(vals), mean=float(np.mean(vals)), median=float(statistics.median(vals)),
                pos_frac=float(sum(v > 0.0 for v in vals) / len(vals)))


def classify_hint_row(rows, row_i):
    """Classify one unlocked hint frame (row index row_i >= 1 in rows) into one bucket."""
    act = rows[row_i]["action"]
    if act[1] == 1:
        return "roll"
    if row_i == 1:
        return "prev_walk_unknown"
    prev_m = rows[row_i - 1]["action"][0]
    if prev_m > 0 and act[0] == prev_m:
        return "keep_walk"
    if prev_m > 0 and 1 <= act[0] <= 8 and act[0] != prev_m:
        return "turn_walk"
    if act == [0, 0]:
        nxt = []
        for j2 in range(row_i + 1, len(rows)):
            if rows[j2]["lock"] == 0:
                nxt.append(rows[j2]["action"])
                if len(nxt) == 6:
                    break
        if any(a != [0, 0] for a in nxt):
            return "short_stop"
        if len(nxt) == 6:
            return "long_stop"
        return "tail_stop_unknown"
    if prev_m == 0 and 1 <= act[0] <= 8:
        return "resume_walk_from_stop"
    raise ValueError(f"Unclassified walk action at row {row_i}: {act} prev={prev_m}")


def q1_diagnostics(arm_eps, input_hashes=None):
    out = {}
    clean_groups = ("clean", "matched_not_clean", "other_unmatched_roll")
    for arm, eps in arm_eps.items():
        group_vals = {g: {k: [] for k in ("R0", "R1", "R2", "R3", "Rs")} for g in clean_groups}
        cats = {c: {"adv_r1": [], "damage_1s": [], "contact_1s": [], "censored": [],
                    "per_ep": defaultdict(lambda: {"adv": [], "dmg": [], "pos_dmg": 0})}
                for c in ACTION_CATEGORIES}
        total_launches = total_clean = total_matched = 0
        per_ep_cat_raw = {name: defaultdict(list) for name in TRAIN_EPS}

        for name, ep in eps.items():
            rows = ep["rows"]
            win_by_j = {w["step"] - 1: w for w in ep["wins"]}
            launches = [j for j in range(len(rows) - 1) if rows[j + 1]["action"][1] == 1]
            require(len(launches) == int(ep["stats"]["starts"]), "Q1 launch count mismatch")
            total_launches += len(launches)
            for j in launches:
                w = win_by_j.get(j)
                g = "other_unmatched_roll" if w is None else ("clean" if w["clean"] else "matched_not_clean")
                for k in ("R0", "R1", "R2", "R3", "Rs"):
                    group_vals[g][k].append(float(ep["adv"][k][j]))
            total_clean += ep["clean_count"]
            total_matched += ep["matched_count"]

            for row_i in range(1, len(rows)):
                r = rows[row_i]
                if r["lock"] != 0 or max(rows[row_i - 1]["obs"][k][68] for k in range(1, 9)) <= 0:
                    continue
                cat = classify_hint_row(rows, row_i)
                t0 = rows[row_i - 1]["raw"]["time"]
                dmg = 0.0
                con = False
                last_j = row_i
                for j2 in range(row_i, len(rows)):
                    if rows[j2]["raw"]["time"] - t0 <= 1.0 + 1e-9:
                        dmg += float(rows[j2]["info"]["damage_taken"])
                        if rows[j2]["raw"]["events"]["roll"]["contact"]:
                            con = True
                        last_j = j2
                    else:
                        break
                cens = bool(rows[last_j]["raw"]["time"] - t0 < 1.0 - 1e-3
                            and last_j == len(rows) - 1)
                c = cats[cat]
                adv_v = float(ep["adv_r1"][row_i - 1])
                c["adv_r1"].append(adv_v)
                c["damage_1s"].append(dmg)
                c["contact_1s"].append(1.0 if con else 0.0)
                c["censored"].append(1.0 if cens else 0.0)
                pe = c["per_ep"][name]
                pe["adv"].append(adv_v)
                pe["dmg"].append(dmg)
                pe["pos_dmg"] += int(dmg > 0)
                per_ep_cat_raw[name][cat].append(adv_v)

        grouped = {g: {k: summarize_values(v) for k, v in group_vals[g].items()} for g in clean_groups}
        cat_out = {}
        for cat in ACTION_CATEGORIES:
            c = cats[cat]
            if not c["adv_r1"]:
                cat_out[cat] = dict(n=0, episodes_involved=0)
                continue
            per_ep = {
                ep_name: dict(n=len(v["adv"]), adv_r1_mean=float(np.mean(v["adv"])),
                              adv_r1_pos_frac=float(sum(x > 0 for x in v["adv"]) / len(v["adv"])),
                              damage_1s_mean=float(np.mean(v["dmg"])),
                              damage_1s_pos_frac=float(v["pos_dmg"] / len(v["adv"])))
                for ep_name, v in sorted(c["per_ep"].items())
            }
            # Cross-episode consistency flags (only among episodes with >= 2 samples).
            sub = [v for v in per_ep.values() if v["n"] >= 2]
            cat_out[cat] = dict(
                n=len(c["adv_r1"]), episodes_involved=len(per_ep),
                adv_r1_mean=float(np.mean(c["adv_r1"])), adv_r1_median=float(statistics.median(c["adv_r1"])),
                adv_r1_pos_frac=float(sum(v > 0.0 for v in c["adv_r1"]) / len(c["adv_r1"])),
                damage_1s_mean=float(np.mean(c["damage_1s"])),
                damage_1s_pos_frac=float(sum(v > 0.0 for v in c["damage_1s"]) / len(c["damage_1s"])),
                contact_1s_frac=float(np.mean(c["contact_1s"])),
                window_censored_frac=float(np.mean(c["censored"])),
                cross_ep_sign_agree=(bool(all(v["adv_r1_mean"] > 0 for v in sub) or all(v["adv_r1_mean"] < 0 for v in sub))
                                     if sub else None),
                per_episode=per_ep,
            )
        per_ep_cat = {
            name: {cat: dict(n=len(vals), adv_r1_mean=float(np.mean(vals))) for cat, vals in d.items()}
            for name, d in per_ep_cat_raw.items()
        }

        clean_table = []
        for name in TRAIN_EPS:
            ep = eps[name]
            for w in ep["wins"]:
                if w["clean"]:
                    j = w["step"] - 1
                    vals = {k: float(ep["adv"][k][j]) for k in ("R0", "R1", "R2", "R3", "Rs")}
                    clean_table.append(dict(
                        episode=name, step=w["step"], buf_index=j, direction=ep["rows"][w["step"]]["action"][0],
                        advantages=vals, positive={k: bool(v > 0) for k, v in vals.items()},
                        sign_flip_R0_to_R1=bool((vals["R0"] > 0) != (vals["R1"] > 0)),
                        sign_flip_R1_to_R3=bool((vals["R1"] > 0) != (vals["R3"] > 0)),
                        sign_flip_R1_to_Rs=bool((vals["R1"] > 0) != (vals["Rs"] > 0)),
                    ))
        out[arm] = dict(
            episodes=len(eps), clean=total_clean, matched=total_matched, starts=total_launches,
            clean_by_episode={name: eps[name]["clean_count"] for name in TRAIN_EPS if eps[name]["clean_count"]},
            reward_totals={name: eps[name]["sums"] for name in TRAIN_EPS},
            max_reward_identity_error=max(max(eps[n]["identities"].values()) for n in TRAIN_EPS),
            max_gae_error=max(max(eps[n]["gae_errors"].values()) for n in TRAIN_EPS),
            launch_advantage_groups=grouped, clean_advantage_flip_table=clean_table,
            hint_action_summary=cat_out, hint_action_per_episode=per_ep_cat,
            hint_timing_checks={name: dict(hint=int(eps[name]["stats"]["hint"]),
                                           hint_roll=int(eps[name]["stats"]["hint_roll"]),
                                           stop_hits=int(eps[name]["stats"]["stop_hits"]))
                                for name in TRAIN_EPS},
        )
    return out


def clean_eval_metrics(head, pilot, ep):
    """Evaluation branch (training=False) on clean actions of one episode."""
    if not ep["clean"]:
        return []
    indices = [w["step"] - 1 for w in ep["clean"]]
    rows = ep["rows"]
    for w in ep["clean"]:
        require(rows[w["step"]]["lock"] == 0 and rows[w["step"]]["action"][1] == 1,
                "Clean row is locked or not a roll")
    x = ep["buf_x"][indices].clone()
    a = torch.from_numpy(np.array([rows[w["step"]]["action"] for w in ep["clean"]])).long()
    with torch.no_grad():
        base = pilot.base(x, [0] * len(x), False)
        d = pilot.trial.distribution(head, x, base, training=False)
        d_head = head.distribution(x, base)
        require(torch.equal(d.roll, d_head.roll), "training=False branch mismatch")
        q = d.roll.exp()
        pj = d.joint()
        branch_p = d.branch.exp()
    out = []
    for i, w in enumerate(ep["clean"]):
        m = int(a[i, 0])
        out.append(dict(
            episode=ep["name"], step=int(w["step"]), buf_index=int(w["step"] - 1), direction=m,
            q=float(q[i, m - 1]),
            rank_dir=int(1 + (d.roll[i] > d.roll[i, m - 1]).sum().item()),
            p_joint=float(pj[i, m, 1]), gate=float(branch_p[i, 1]),
        ))
    return out


def aggregate_clean_eval(per_sample_u0, per_sample_m):
    require(len(per_sample_u0) == len(per_sample_m) and len(per_sample_u0) > 0,
            "Clean eval lists not aligned")
    q0 = [r["q"] for r in per_sample_u0]
    qm = [r["q"] for r in per_sample_m]
    m0 = float(np.mean(q0))
    mm = float(np.mean(qm))
    n_imp = sum(a > b for a, b in zip(qm, q0))
    mean_q0, mean_qm = m0, mm
    return dict(
        n=len(q0),
        mean_q_U0=mean_q0, mean_q_m=mean_qm, mean_q_diff=mean_qm - mean_q0,
        rel_q_gain=((mean_qm - mean_q0) / mean_q0) if mean_q0 > 0 else None,
        median_q_U0=float(statistics.median(q0)), median_q_m=float(statistics.median(qm)),
        n_improved=int(n_imp), n_tied=int(sum(a == b for a, b in zip(qm, q0))),
        mean_rank_U0=float(np.mean([r["rank_dir"] for r in per_sample_u0])),
        mean_rank_m=float(np.mean([r["rank_dir"] for r in per_sample_m])),
        mean_p_joint_U0=float(np.mean([r["p_joint"] for r in per_sample_u0])),
        mean_p_joint_m=float(np.mean([r["p_joint"] for r in per_sample_m])),
        mean_gate_U0=float(np.mean([r["gate"] for r in per_sample_u0])),
        mean_gate_m=float(np.mean([r["gate"] for r in per_sample_m])),
    )


def q3_metrics_for_head(head, base_fixed, x_fixed):
    with torch.no_grad():
        dist = head.distribution(x_fixed, base_fixed)
    return dist


def fixed_frame_summary(dist, cases, labels, threat, quiet):
    mode = dist.mode()
    roll_p = dist.branch[:, 1].exp()
    j = dist.joint()
    events = {}
    for key, (i, direction) in cases.items():
        b_target = int(direction != 0)
        p_t = j[i, direction, b_target]
        top_tie = int((j[i] == j[i].max()).sum()) == 1
        events[key] = dict(
            kind=labels[key], mode=mode[i].tolist(),
            selected=bool(mode[i, 0].item() == direction and mode[i, 1].item() == b_target),
            selected_unique_tie_free=bool(mode[i, 0].item() == direction and mode[i, 1].item() == b_target and top_tie),
            probability_target_joint=float(p_t),
            probability_roll_cond=float(dist.roll[i, direction - 1].exp()) if direction else None,
            gate_prob=float(roll_p[i]),
            joint_argmax_top_tie=top_tie,
        )
    kinds = sorted(set(labels.values()))
    counts = {k: sum(e["selected"] for e in events.values() if e["kind"] == k) for k in kinds}
    prob_mean = {k: float(np.mean([e["probability_target_joint"] for e in events.values()
                                   if e["kind"] == k])) for k in kinds}
    return dict(
        rolls_first1727=int(mode[:1727, 1].sum()),
        threat_rolls=int(mode[threat, 1].sum()),
        quiet_rolls=int(mode[quiet, 1].sum()),
        threat_mean_gate_prob=float(roll_p[threat].mean()),
        quiet_mean_gate_prob=float(roll_p[quiet].mean()),
        top_direction_mean=float(dist.roll[:1727].exp().amax(1).mean()),
        cases_counts_by_kind=counts, cases_target_prob_mean_by_kind=prob_mean,
        cases=events,
    )


def d1_action(dist):
    """Hierarchical argmax: branch argmax first (0 on lock/forced), then walk/roll argmax."""
    b_star = torch.argmax(dist.branch.exp(), dim=1)
    b_star = torch.where(dist.branch[:, 1].isfinite(), b_star, torch.zeros_like(b_star)).long()
    m_walk = torch.argmax(dist.walk, dim=1).long()
    m_roll = (torch.argmax(dist.roll, dim=1) + 1).long()
    m = torch.where(b_star == 1, m_roll, m_walk)
    return torch.stack((m, b_star), dim=1)


def d1_summary(dist, cases, labels, threat, quiet):
    mode = d1_action(dist)
    d0 = dist.mode()
    roll_p = dist.branch[:, 1].exp()
    j = dist.joint()
    events = {}
    for key, (i, direction) in cases.items():
        b_target = int(direction != 0)
        p_t = j[i, direction, b_target]
        events[key] = dict(
            kind=labels[key], mode_d0=d0[i].tolist(), mode_d1=mode[i].tolist(),
            d0_selected=bool(d0[i].tolist() == [direction, b_target]),
            d1_selected=bool(mode[i].tolist() == [direction, b_target]),
            probability_target_joint=float(p_t), gate_prob=float(roll_p[i]),
        )
    kinds = sorted(set(labels.values()))
    changed = int((mode != d0).any(1).sum())
    return dict(
        rolls_first1727=int(mode[:1727, 1].sum()),
        threat_rolls=int(mode[threat, 1].sum()),
        quiet_rolls=int(mode[quiet, 1].sum()),
        top_direction_mean=float(dist.roll[:1727].exp().amax(1).mean()),
        changed_vs_d0_frames=changed,
        changed_vs_d0_first1727=int((mode[:1727] != d0[:1727]).any(1).sum()),
        cases_d0_selected_by_kind={k: sum(e["d0_selected"] for e in events.values() if e["kind"] == k) for k in kinds},
        cases_d1_selected_by_kind={k: sum(e["d1_selected"] for e in events.values() if e["kind"] == k) for k in kinds},
        cases_target_prob_mean_by_kind={k: float(np.mean([e["probability_target_joint"] for e in events.values() if e["kind"] == k])) for k in kinds},
        cases=events,
    )


def sd_to_lists(sd):
    return {k: v.detach().cpu().tolist() for k, v in sd.items()}


def run_louo_or_loeo_sequence(pool_names, datasets, pilot, method, lam_sil=LAM_MAIN,
                              start_heads=None, enforce_first=True):
    """Run a sequential list of single-episode offline updates from a given start head."""
    head = DirectionHead()
    if start_heads is not None:
        head.load_state_dict({k: v.detach().clone() for k, v in start_heads.items()})
    opt_w = opt_g = None
    updates = []
    for idx, name in enumerate(pool_names):
        ep = datasets[name]
        x = ep["buf_x"]
        a = ep["a"]
        bases = prepare_episode_buffers(ep, pilot)
        behav = ep.get("behav_rollout")
        require(behav is not None, "Missing rollout behavior terms for LOEO sequence")
        s_clean = make_s_clean(ep)
        enforce_initial = bool(enforce_first and idx == 0)
        stats, opt_w, opt_g = offline_episode_update(
            head, pilot.trial, x, a, ep["adv_r1"], bases, ep["old_lp"], behav, s_clean,
            method, ep["seed"], lam_sil=lam_sil, opt_w=opt_w, opt_g=opt_g,
            enforce_initial=enforce_initial,
        )
        stats["episode"] = name
        updates.append(stats)
    sd = {k: v.detach().clone() for k, v in head.state_dict().items()}
    return head, sd, updates


def criterion1_parts(per_u0, per_m):
    s = aggregate_clean_eval(per_u0, per_m)
    s.update(
        sub_abs_002=(s["mean_q_diff"] >= 0.02),
        sub_rel_25=(s["rel_q_gain"] is not None and s["rel_q_gain"] >= 0.25),
        sub_median_nondec=(s["median_q_m"] >= s["median_q_U0"]),
        sub_n_imp_6=(s["n_improved"] >= 6),
        sub_rank_better=(s["mean_rank_m"] < s["mean_rank_U0"]),
    )
    s["pass_criterion1_full"] = bool(s["sub_abs_002"] and s["sub_rel_25"]
                                     and s["sub_median_nondec"] and s["sub_n_imp_6"]
                                     and s["sub_rank_better"])
    s["pass_criterion1_improve_and_rank_only"] = bool(s["sub_abs_002"] and s["sub_rel_25"]
                                                     and s["sub_rank_better"])
    return s


def criterion3_parts(fixed_u0, fixed_m):
    keys = ("quiet_rolls", "threat_rolls", "top_direction_mean", "rolls_first1727")
    mean_u0 = {k: float(np.mean([f[k] for f in fixed_u0])) for k in keys}
    mean_m = {k: float(np.mean([f[k] for f in fixed_m])) for k in keys}
    return dict(
        mean_U0=mean_u0, mean_m=mean_m,
        sub_quiet_diff_le_10=(mean_m["quiet_rolls"] <= mean_u0["quiet_rolls"] + 10),
        sub_quiet_le_45=(mean_m["quiet_rolls"] <= 45),
        sub_threat_ge=(mean_m["threat_rolls"] >= mean_u0["threat_rolls"]),
        sub_top_dir_le_060=(mean_m["top_direction_mean"] <= 0.60),
        pass_criterion3=bool(mean_m["quiet_rolls"] <= mean_u0["quiet_rolls"] + 10
                             and mean_m["quiet_rolls"] <= 45
                             and mean_m["threat_rolls"] >= mean_u0["threat_rolls"]
                             and mean_m["top_direction_mean"] <= 0.60),
    )


def criterion4_parts(updates, gate_equal_list):
    all_kl_ok = all(-1e-12 <= u["raw_kl"] <= rp.EPISODE_KL and -1e-12 <= u["train_kl"] <= rp.EPISODE_KL
                    for u in updates)
    all_approx_ok = all(u["max_minibatch_approx_kl"] <= 1.5 * rp.PARAMS["target_kl"] for u in updates)
    all_finite = all(u["all_finite"] for u in updates)
    max_w = max(u["max_abs_weight"] for u in updates)
    gate_eq = all(gate_equal_list) if gate_equal_list is not None else None
    out = dict(n_updates=len(updates), all_episode_kl_in_bounds=all_kl_ok,
               max_raw_kl=max(u["raw_kl"] for u in updates),
               max_train_kl=max(u["train_kl"] for u in updates),
               all_minibatch_approx_ok=all_approx_ok,
               max_minibatch_approx_kl=max(u["max_minibatch_approx_kl"] for u in updates),
               all_finite=all_finite, max_abs_weight_overall=max_w,
               max_abs_weight_le_20=(max_w <= 20.0))
    if gate_eq is not None:
        out["gate_equal_all_folds"] = gate_eq
        out["pass_criterion4"] = bool(all_kl_ok and all_approx_ok and all_finite and max_w <= 20.0 and gate_eq)
    else:
        out["pass_criterion4"] = bool(all_kl_ok and all_approx_ok and all_finite and max_w <= 20.0)
    return out


def markdown_report(report):
    verdict = report["verdict"]["label"]
    main_c = report["main_criteria"]
    lines = []
    lines.append("# ADR-174 纯离线验证报告（方向信用分离 + 干净穿弹 SIL）\n")
    lines.append(f"- **结论：{verdict}**")
    lines.append(f"- 生成时间：`{report['created_at']}`；运行目录：`{report['out_dir']}`")
    lines.append("- 边界：纯离线验证（零 socket / 零 `EtgClient`），未修改 `python/etg_gym/` 生产代码，未写入任何历史目录，未提交 git。")
    if report["verdict"].get("secondary_opposite_warning"):
        lines.append("- **⚠️ 显著警示（预注册强制披露）：次验证床 7 个留出 clean 的平均份额变化方向与主验证床相反！详见下文次验证床附表。**")
    lines.append("\n## 一、预注册主判据实测结果（5 折 LOEO 主验证床，ADR-173 independent 10 个 clean）\n")
    lines.append("| 判据 | 实测值 | 是否通过 |")
    lines.append("|---|---|---|")
    c1, c3, c4 = main_c["criterion1_U2_vs_U0"], main_c["criterion3_U2"], main_c["criterion4_U2"]
    lines.append(f"| 1. 留出方向份额 q 提升 | mean Δq={c1['mean_q_diff']:.6f}（绝对阈值 ≥0.02，相对 {(c1['rel_q_gain']*100 if c1['rel_q_gain'] is not None else float('nan')):.2f}% vs 阈值 25%）；median {c1['median_q_U0']:.5f}→{c1['median_q_m']:.5f}；改善数 {c1['n_improved']}/10（阈值 ≥6）；mean rank {c1['mean_rank_U0']:.2f}→{c1['mean_rank_m']:.2f} | {'✅' if c1['pass_criterion1_full'] else '❌'} |")
    lines.append(f"| 2. 门控未被动 | 5 折 gate_U2 与 gate_U1 严格 torch.equal：{main_c['criterion2_gate_equal']}（U0/U1/U2 训后门控初值对比见 JSON） | {'✅' if main_c['criterion2_gate_equal'] else '❌'} |")
    lines.append(f"| 3. 固定帧误滚与方向分散 | 5 折均值 quiet_rolls：U0 {c3['mean_U0']['quiet_rolls']:.2f} → U2 {c3['mean_m']['quiet_rolls']:.2f}（需 ≤ U0+10 且 ≤45）；threat_rolls：{c3['mean_U0']['threat_rolls']:.2f} → {c3['mean_m']['threat_rolls']:.2f}（需 ≥U0）；top_direction_mean：{c3['mean_U0']['top_direction_mean']:.4f} → {c3['mean_m']['top_direction_mean']:.4f}（需 ≤0.60） | {'✅' if c3['pass_criterion3'] else '❌'} |")
    lines.append(f"| 4. KL 与数值稳定 | U2 共 {c4['n_updates']} 次更新：max raw_kl={c4['max_raw_kl']:.6g}、max train_kl={c4['max_train_kl']:.6g}（上限 0.003）；max minibatch approx KL={c4['max_minibatch_approx_kl']:.6g}（上限 0.0045）；参数/动量有限 {c4['all_finite']}；max\\|weight\\|={c4['max_abs_weight_overall']:.4f}（需 ≤20） | {'✅' if c4['pass_criterion4'] else '❌'} |")
    lines.append(f"\n负向/否决线触发情况：`{report['verdict']['negative_triggered']}`（明细 `{report['verdict']['negative_reasons']}`）。")
    lines.append(f"部分结论检查（U1 单独是否满足第 1 条完整门槛与第 3、4 条）：`{report['verdict']['u1_alone_satisfies']}`。\n")

    lines.append("## 二、LOEO 各方法汇总（U0 / U1 / U2 及 λ 敏感性附表）\n")
    lines.append("| 方法 | mean(q) | median(q) | 相对 U0 改善个数 | mean(rank) | mean(gate) | quiet_rolls 均值 | threat_rolls 均值 | top_dir 均值 |")
    lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for key, m in report["loeo_summary_table"].items():
        lines.append(f"| {key} | {m['mean_q']:.5f} | {m['median_q']:.5f} | {m['n_better_than_U0']} | {m['mean_rank']:.3f} | {m['mean_gate']:.4f} | {m['quiet_rolls']:.2f} | {m['threat_rolls']:.2f} | {m['top_direction_mean']:.4f} |")

    sec = report["secondary_bed"]
    lines.append("\n## 三、次验证床 6 折 LOEO 附表（旁证，不进主门槛）\n")
    lines.append(f"- 口径说明：{sec['caveat']}")
    lines.append(f"- 合并 7 个留出 clean 样本：mean(q_U0)={sec['summary']['mean_q_U0']:.5f}，mean(q_U1)={sec['u1']['mean_q_m']:.5f}，mean(q_U2)={sec['summary']['mean_q_m']:.5f}；U2 相对 U0 平均变化 Δq={sec['summary']['mean_q_diff']:+.6f}（U2 优于 U0 个数 {sec['summary']['n_improved']}/7）；U1 相对 U0 Δq={sec['u1']['mean_q_diff']:+.6f}。")
    lines.append(f"- 次验证床方向与主验证床是否相反：`{sec['opposite_to_main']}`。\n")

    lines.append("## 四、Q1 关键只读发现（奖励成分剥离与提示帧分类）\n")
    def f4(v):
        return "n/a" if v is None else f"{v:.4f}"
    for arm, d in report["q1_summary"].items():
        cl = d["launch_advantage_groups"]["clean"]
        oc = d["launch_advantage_groups"]["other_unmatched_roll"]
        pf = "n/a" if oc["R1"]["pos_frac"] is None else f"{oc['R1']['pos_frac']:.2f}"
        lines.append(f"- **{arm}**（clean {d['clean']} / matched {d['matched']} / 起滚 {d['starts']}）：clean 平均优势 A^R0={f4(cl['R0']['mean'])}、A^R1={f4(cl['R1']['mean'])}、A^R2={f4(cl['R2']['mean'])}、A^R3(去事件留罚)={f4(cl['R3']['mean'])}、A^Rs(纯生存)={f4(cl['Rs']['mean'])}；其它未匹配起滚平均 A^R1={f4(oc['R1']['mean'])}（正比例 {pf}）。")
    lines.append("\n提示帧动作分类（四臂各自前 5 大类，详见 `q1_diagnostics.json`）：")
    for arm, d in report["q1_summary"].items():
        parts = []
        for cat in ("keep_walk", "turn_walk", "short_stop", "long_stop", "roll"):
            c = d["hint_action_summary"][cat]
            if c["n"]:
                parts.append(f"{cat} n={c['n']}（A^R1均={c['adv_r1_mean']:.3f}，1s掉血均={c['damage_1s_mean']:.3f}，受伤占比={c['damage_1s_pos_frac']:.2f}）")
        lines.append(f"- {arm}：" + "；".join(parts))

    lines.append("\n## 五、实验 A 单局同起点消融与 Q3 固定帧 D0/D1 对照（摘要）\n")
    for row in report["experiment_a_summary"]:
        lines.append(f"- {row['episode']}：起点 mean(q)={row['start_mean_q']:.5f} → U0 {row['U0_mean_q']:.5f} / U1 {row['U1_mean_q']:.5f} / U2 {row['U2_mean_q']:.5f}；threat_rolls 变化 U0 {row['U0_threat_delta']:+d} / U2 {row['U2_threat_delta']:+d}，quiet_rolls 变化 U0 {row['U0_quiet_delta']:+d} / U2 {row['U2_quiet_delta']:+d}。")
    for name, q in report["q3_d0_d1_highlights"].items():
        lines.append(f"- 模型 {name}：D0 前 1727 帧选滚 {q['d0']['rolls_first1727']}（threat {q['d0']['threat_rolls']}、quiet {q['d0']['quiet_rolls']}）vs D1 选滚 {q['d1']['rolls_first1727']}（threat {q['d1']['threat_rolls']}、quiet {q['d1']['quiet_rolls']}），D1 相对 D0 改动 {q['d1']['changed_vs_d0_first1727']}/1727 帧；cases 选中数 D0 {q['d1']['cases_d0_selected_by_kind']} vs D1 {q['d1']['cases_d1_selected_by_kind']}。")

    lines.append("\n## 六、离线回放局限声明\n")
    lines.append(report["limitations_note"])
    lines.append("\n> 本报告只给出离线判读，不自动起草实机 ADR、不进入实机、不修改任何正式权重或预设。")
    return "\n".join(lines) + "\n"


def run_all(out_dir):
    if not __debug__:
        raise RuntimeError("Assertions must be enabled")
    t_start = time.time()
    out_dir = Path(out_dir)
    require(out_dir.resolve().is_relative_to((ROOT / "artifacts/adr174_offline_credit").resolve()),
            "Output must be inside artifacts/adr174_offline_credit")
    if out_dir.exists():
        require(out_dir.is_dir() and all(p.name == "run.log" for p in out_dir.iterdir()),
                f"Output directory must be fresh (only optional run.log allowed): {out_dir}")
    else:
        out_dir.mkdir(parents=True, exist_ok=False)

    torch.manual_seed(20261226)
    np.random.seed(20261226)
    torch.set_num_threads(1)

    src_sha = sha256_file(SOURCE)
    require(src_sha == WEIGHTS == SOURCE_SHA_EXPECTED, "Frozen SOURCE sha mismatch")
    prod_before = protected_hashes()
    require(ARMS == ("inherit", "independent"), "Unexpected ADR-173 ARMS")
    code_before = {rel: sha256_file(ROOT / rel) for rel in (
        "scripts/adr174_offline_credit.py", "tests/test_adr174_offline_credit.py",
        "scripts/adr170_weight.py", "scripts/adr173_direction.py", "scripts/adr173_report.py",
    )}
    input_hashes = {}

    print("[ADR-174] Building read-only Pilots...", flush=True)
    pilot_ind = Pilot("independent", MAIN_RUN.resolve().as_posix())
    pilot_inherit = Pilot("inherit", MAIN_RUN.resolve().as_posix())
    require(pilot_ind.cfg == pilot_inherit.cfg, "Arm training cfg mismatch (adr148_mix horizon=30)")
    require(pilot_ind.model is not None and sha256_file(SOURCE) == WEIGHTS, "SOURCE changed")
    model = pilot_ind.model

    print("[ADR-174] Loading and hashing four-arm datasets...", flush=True)
    arm_eps = {}
    fins = {}
    for label, run_root, arm in ARM_SOURCES:
        fin_path = run_root / "final.json"
        rel = fin_path.relative_to(ROOT).as_posix()
        input_hashes[rel] = sha256_file(fin_path)
        fin = rp.load_json(fin_path)
        eps = {}
        for name in TRAIN_EPS:
            eps[name] = load_episode(run_root, arm, name, pilot_ind, fin, model, input_hashes,
                                     want_rollout_head=(run_root == MAIN_RUN and arm == "independent"))
        arm_eps[label] = eps
        fins[label] = fin

    expected_clean = {"independent": 10, "inherit": 1, "joint": 4, "split": 2}
    for label, exp_n in expected_clean.items():
        got = sum(e["clean_count"] for e in arm_eps[label].values())
        require(got == exp_n, f"Clean count for {label} is {got}, expected {exp_n}")
    main_clean_eps = tuple(n for n in TRAIN_EPS if arm_eps["independent"][n]["clean_count"] > 0)
    require(main_clean_eps == MAIN_CLEAN_EPS, f"Unexpected clean episodes {main_clean_eps}")

    print("[ADR-174] Running Q1 reward/timing diagnostics...", flush=True)
    q1 = q1_diagnostics(arm_eps, input_hashes)
    save_new_json(out_dir / "q1_diagnostics.json", dict(
        reward_identity_formulas={
            "R0": "s - I - W + C + B_launch", "R1": "s - I - W + B_launch",
            "R2": "s + B_launch", "R3": "s - I - W (retains idle/wall penalties)",
            "Rs": "s = info.survival_reward (pure survival, appendix read-only)",
        },
        adv_raw_used_by_Q2="R1 (cross_potential_bonus stripped)", arms=q1,
    ))

    # Fixed frame inputs loaded once (pure offline, sha-checked inside inputs()).
    print("[ADR-174] Loading fixed frame set via adr170_weight.inputs()...", flush=True)
    x_fixed, cases, threat, quiet, records, prior = inputs()
    require(x_fixed.shape == (1743, 9, 71) and len(cases) == 19 and len(threat) == 45 and len(quiet) == 1635,
            "Fixed frame shape mismatch")
    require(all(0 <= i < 1727 for i in threat) and all(0 <= i < 1727 for i in quiet),
            "Threat/quiet indices must be inside first 1727 frames")
    labels = dict(prior["events"], clean="evaluation", contact="contact", stop="stop")
    base_fixed = pilot_ind.base(x_fixed, [0] * len(x_fixed), False)

    main_eps = arm_eps["independent"]

    print("[ADR-174] Running Experiment A (single-episode ablation)...", flush=True)
    exp_a = {}
    exp_a_summary = []
    fixed_init = fixed_frame_summary(q3_metrics_for_head(DirectionHead(), base_fixed, x_fixed),
                                     cases, labels, threat, quiet)
    for name in main_clean_eps:
        ep = main_eps[name]
        head_start = head_from_state_dict(ep["rollout_head_sd"])
        x, a, locks = ep["buf_x"], ep["a"], ep["locks"]
        bases = [pilot_ind.base(x, locks, t) for t in (False, True)]
        behav = fixed_behavior_terms(pilot_ind.trial, head_start, x, a, bases[1])
        s_clean = make_s_clean(ep)
        start_clean = clean_eval_metrics(head_start, pilot_ind, ep)
        start_fixed = fixed_frame_summary(q3_metrics_for_head(head_start, base_fixed, x_fixed),
                                          cases, labels, threat, quiet)
        exp_a[name] = dict(start_clean_eval=start_clean, start_fixed=start_fixed, methods={})
        exp_a[name]["start_mean_q"] = float(np.mean([r["q"] for r in start_clean]))
        srow = dict(episode=name, start_mean_q=exp_a[name]["start_mean_q"])
        for method in ("U0", "U1", "U2"):
            h = head_from_state_dict({k: v for k, v in head_start.state_dict().items()})
            st, _, _ = offline_episode_update(
                h, pilot_ind.trial, x, a, ep["adv_r1"], bases, ep["old_lp"], behav, s_clean,
                method, ep["seed"], lam_sil=LAM_MAIN, enforce_initial=True,
            )
            ce = clean_eval_metrics(h, pilot_ind, ep)
            fx = fixed_frame_summary(q3_metrics_for_head(h, base_fixed, x_fixed), cases, labels, threat, quiet)
            agg = aggregate_clean_eval(start_clean, ce)
            exp_a[name]["methods"][method] = dict(update=st, clean_eval_after=ce,
                                                  clean_vs_start=agg, fixed_after=fx)
            srow[f"{method}_mean_q"] = agg["mean_q_m"]
            srow[f"{method}_threat_delta"] = fx["threat_rolls"] - start_fixed["threat_rolls"]
            srow[f"{method}_quiet_delta"] = fx["quiet_rolls"] - start_fixed["quiet_rolls"]
        exp_a_summary.append(srow)
    save_new_json(out_dir / "experiment_a_single.json", exp_a)

    print("[ADR-174] Running Experiment B main 5-fold LOEO (U0/U1/U2 + lambda sensitivity)...", flush=True)
    G = list(MAIN_CLEAN_EPS)
    folds = {}
    for g in G:
        pool = [n for n in TRAIN_EPS if n != g]
        require(g not in pool and len(pool) == 7, "LOEO pool error")
        fold_out = dict(held_out=g, pool=pool, methods={}, sensitivity={})
        for method in ("U0", "U1", "U2"):
            head, sd, updates = run_louo_or_loeo_sequence(pool, main_eps, pilot_ind, method, LAM_MAIN)
            # Gate equality check will be done after all methods run.
            fold_out["methods"][method] = dict(head_sd=sd, updates=updates, fold_gate_list=[u["gate_param"] for u in updates])
        # Verify strict gate equality between U1 and U2 and compare optimizers via replay check:
        require(abs(fold_out["methods"]["U2"]["head_sd"]["gate"] - fold_out["methods"]["U1"]["head_sd"]["gate"]).item() == 0.0
                and torch.equal(fold_out["methods"]["U2"]["head_sd"]["gate"], fold_out["methods"]["U1"]["head_sd"]["gate"]),
                f"gate param mismatch U1 vs U2 on fold {g}")
        # Also verify per-update gate_param sequence matches exactly for U1 and U2:
        require([u["gate_param"] for u in fold_out["methods"]["U2"]["updates"]] ==
                [u["gate_param"] for u in fold_out["methods"]["U1"]["updates"]],
                f"Per-episode gate_param sequence differs U1 vs U2 on fold {g}")
        fold_out["gate_u1_u2_torch_equal"] = True
        fold_out["gate_abs_diff_max"] = 0.0

        for lam in LAM_EXTRA:
            _, sd_l, upd_l = run_louo_or_loeo_sequence(pool, main_eps, pilot_ind, "U2", lam)
            require(torch.equal(sd_l["gate"], fold_out["methods"]["U1"]["head_sd"]["gate"]),
                    f"Sensitivity lambda {lam} changed gate on fold {g}")
            fold_out["sensitivity"][str(lam)] = dict(head_sd=sd_l, updates=upd_l,
                                                     gate_equal_to_u1=True)

        ep_g = main_eps[g]
        for method in ("U0", "U1", "U2"):
            h = head_from_state_dict(fold_out["methods"][method]["head_sd"])
            fold_out["methods"][method]["held_out_clean_eval"] = clean_eval_metrics(h, pilot_ind, ep_g)
            fx = fixed_frame_summary(q3_metrics_for_head(h, base_fixed, x_fixed), cases, labels, threat, quiet)
            fold_out["methods"][method]["fixed_frame_metrics"] = fx
        for lam in LAM_EXTRA:
            h = head_from_state_dict(fold_out["sensitivity"][str(lam)]["head_sd"])
            fold_out["sensitivity"][str(lam)]["held_out_clean_eval"] = clean_eval_metrics(h, pilot_ind, ep_g)
            fold_out["sensitivity"][str(lam)]["fixed_frame_metrics"] = fixed_frame_summary(
                q3_metrics_for_head(h, base_fixed, x_fixed), cases, labels, threat, quiet)
        folds[g] = fold_out
        print(f"  fold {g}: q_U0={np.mean([r['q'] for r in fold_out['methods']['U0']['held_out_clean_eval']]):.5f} "
              f"q_U1={np.mean([r['q'] for r in fold_out['methods']['U1']['held_out_clean_eval']]):.5f} "
              f"q_U2={np.mean([r['q'] for r in fold_out['methods']['U2']['held_out_clean_eval']]):.5f}", flush=True)

    # Assemble pooled 10 clean samples in deterministic fold order G.
    pooled = {m: [r for g in G for r in folds[g]["methods"][m]["held_out_clean_eval"]] for m in ("U0", "U1", "U2")}
    require(len(pooled["U0"]) == 10, "Expected 10 pooled held-out clean samples")
    fixed_by_m = {m: [folds[g]["methods"][m]["fixed_frame_metrics"] for g in G] for m in ("U0", "U1", "U2")}
    gate_equal_flags = [folds[g]["gate_u1_u2_torch_equal"] and folds[g]["gate_abs_diff_max"] == 0.0 for g in G]
    # Ensure float subtraction check |gate_U2 - gate_U1| == 0.0 recorded:
    gate_max_abs_diff = max(abs(folds[g]["methods"]["U2"]["head_sd"]["gate"].item()
                                - folds[g]["methods"]["U1"]["head_sd"]["gate"].item()) for g in G)

    c1_u2 = criterion1_parts(pooled["U0"], pooled["U2"])
    c1_u1 = criterion1_parts(pooled["U0"], pooled["U1"])
    c3_u2 = criterion3_parts(fixed_by_m["U0"], fixed_by_m["U2"])
    c3_u1 = criterion3_parts(fixed_by_m["U0"], fixed_by_m["U1"])
    c4_u2 = criterion4_parts([u for g in G for u in folds[g]["methods"]["U2"]["updates"]], gate_equal_flags)
    c4_u1 = criterion4_parts([u for g in G for u in folds[g]["methods"]["U1"]["updates"]], None)

    c2 = bool(all(gate_equal_flags) and gate_max_abs_diff == 0.0)
    neg_reasons = []
    if c1_u2["mean_q_diff"] <= 0.0:
        neg_reasons.append("mean(q_U2) <= mean(q_U0)")
    if c1_u2["n_improved"] < 4:
        neg_reasons.append("n_improved_U2_vs_U0 < 4")
    if c3_u2["mean_m"]["quiet_rolls"] > c3_u2["mean_U0"]["quiet_rolls"] + 30:
        neg_reasons.append("mean(quiet_rolls_U2) > mean(quiet_rolls_U0) + 30")
    neg_triggered = bool(neg_reasons or not c4_u2["pass_criterion4"] or not c2)

    u1_alone = bool(c1_u1["pass_criterion1_full"] and c3_u1["pass_criterion3"] and c4_u1["pass_criterion4"])
    if c1_u2["pass_criterion1_full"] and c2 and c3_u2["pass_criterion3"] and c4_u2["pass_criterion4"]:
        verdict_label = "离线通过：值得起草下一阶段实机对照 ADR（本次仅离线结论，仍需另行批准实机 ADR）"
        verdict_code = "pass"
    elif u1_alone:
        verdict_label = "部分结论：方向子集优势分离有效、SIL 额外模仿未增益（仅离线旁证，不自动进入实机）"
        verdict_code = "partial_u1"
    else:
        verdict_label = "离线未通过：保留诊断报告，不进入实机"
        verdict_code = "fail"

    # Lambda sensitivity pooled summary (appendix only).
    sens_summary = {}
    for lam in LAM_EXTRA:
        ps = [r for g in G for r in folds[g]["sensitivity"][str(lam)]["held_out_clean_eval"]]
        fs = [folds[g]["sensitivity"][str(lam)]["fixed_frame_metrics"] for g in G]
        sens_summary[f"U2_lambda_{lam}"] = dict(
            criterion1_vs_U0=criterion1_parts(pooled["U0"], ps),
            criterion3_vs_U0=criterion3_parts(fixed_by_m["U0"], fs),
        )

    # Q3 D0 vs D1: initial zero head, ADR-173 independent final checkpoint, and LOEO fold models.
    print("[ADR-174] Computing Q3 D0/D1 comparisons and LOEO fixed metrics...", flush=True)
    h_init = DirectionHead()
    fin173 = fins["independent"]
    rec8 = fin173["independent/train08"]
    folder8 = MAIN_RUN / "independent/train08" / str(rec8["attempt"])
    # Load final online head directly from checkpoint payload (already sha-hashed above).
    payload8 = torch.load(folder8 / "checkpoint.pt", map_location="cpu", weights_only=True)
    h_final173 = head_from_state_dict(payload8["learner"]["head"])
    d0_models = {
        "init_zero_head": q3_metrics_for_head(h_init, base_fixed, x_fixed),
        "adr173_independent_final_train08": q3_metrics_for_head(h_final173, base_fixed, x_fixed),
    }
    # Verify D0 summary matches known fixed metrics() helper behavior via cross-check.
    for arm_name, head_m in (("independent", h_init), ("independent_final", h_final173)):
        d = q3_metrics_for_head(head_m, base_fixed, x_fixed)
        m_lib = metrics(d, d0_models["init_zero_head"], cases, labels, threat, quiet)
        m_ours = fixed_frame_summary(d, cases, labels, threat, quiet)
        require(m_lib["threat"]["rolls"] == m_ours["threat_rolls"]
                and m_lib["quiet"]["rolls"] == m_ours["quiet_rolls"], "metrics() cross-check failed")

    d0_d1_out = {}
    q3_highlights = {}
    for name, dist in d0_models.items():
        s0 = fixed_frame_summary(dist, cases, labels, threat, quiet)
        s1 = d1_summary(dist, cases, labels, threat, quiet)
        d0_d1_out[name] = dict(D0=s0, D1=s1)
        q3_highlights[name] = dict(d0=s0, d1=s1)
    loeo_fixed_d0_d1 = {}
    for g in G:
        loeo_fixed_d0_d1[g] = {}
        for m in ("U0", "U1", "U2"):
            h = head_from_state_dict(folds[g]["methods"][m]["head_sd"])
            dist = q3_metrics_for_head(h, base_fixed, x_fixed)
            s0 = fixed_frame_summary(dist, cases, labels, threat, quiet)
            s1 = d1_summary(dist, cases, labels, threat, quiet)
            loeo_fixed_d0_d1[g][m] = dict(D0=s0, D1=s1)
            # Use D0 eval metrics (already computed identically) for criterion 3.
            assert s0["quiet_rolls"] == folds[g]["methods"][m]["fixed_frame_metrics"]["quiet_rolls"]
    explain_out = {
        name: explain(dist) for name, dist in d0_models.items()
    }
    explain_out["loeo_fold_means"] = {}
    for m in ("U0", "U1", "U2"):
        vals = [explain(q3_metrics_for_head(head_from_state_dict(folds[g]["methods"][m]["head_sd"]),
                                           base_fixed, x_fixed)) for g in G]
        explain_out["loeo_fold_means"][m] = {
            k: float(np.mean([v[k] for v in vals]))
            for k in ("gate", "spread", "selected", "mass_sum", "top_sum")
        }
    save_new_json(out_dir / "q3_fixed_frames.json", dict(
        shape=tuple(x_fixed.shape), counts=dict(cases=len(cases), threat=len(threat), quiet=len(quiet)),
        labels_counts=dict(sorted(Counter(labels[k] for k in cases).items())),
        initial_fixed_metrics=fixed_init, d0_d1_models=d0_d1_out, loeo_fold_d0_d1=loeo_fixed_d0_d1,
        explain_diagnostics=explain_out,
    ))

    # Secondary validation bed appendix (6-fold LOEO across 6 heterogeneous-source episodes).
    print("[ADR-174] Running secondary validation bed 6-fold LOEO appendix...", flush=True)
    sec_episodes = {}
    sec_pilot_for_bases = pilot_inherit  # non-independent base (same DirectionLoop.base as joint/split)
    sec_fins = {root: rp.load_json(root / "final.json") for root in {s[1] for s in SEC_SOURCES}}
    for arm, run_root, names in SEC_SOURCES:
        for n in names:
            ep = load_episode(run_root, arm, n, sec_pilot_for_bases, sec_fins[run_root],
                              model, input_hashes, want_rollout_head=False)
            bases = [sec_pilot_for_bases.base(ep["buf_x"], ep["locks"], t) for t in (False, True)]
            h0 = DirectionHead()
            ep["sec_bases"] = bases
            ep["sec_behav_pi0"] = fixed_behavior_terms(pilot_ind.trial, h0, ep["buf_x"], ep["a"], bases[1])
            sec_episodes[f"{arm}/{n}"] = ep
    sec_keys = sorted(sec_episodes.keys())
    require(len(sec_keys) == 6 and sum(e["clean_count"] for e in sec_episodes.values()) == 7,
            "Secondary pool must be 6 episodes and 7 clean")
    sec_caveat = (
        "6 个含 clean 的源局分别来自 joint（TimingHead 5 维 weight、非 split 门控）、split（SplitHead 5 维 weight）"
        "与 inherit（DirectionHead 6 维 weight）三种异构架构，无法共享同一组线上 head 参数做逐帧原策略同参回放。"
        "本附表统一用 7 参 DirectionHead 在各源局训练分支 bases（均等价于非 independent 的 DirectionLoop.base）与落盘 obs 上更新，"
        "以固定的初始零 head 分布 π_0 作为统一行为重要性比率分母（各局起点比率=1，离线回放时仅随当前 head 相对 π_0 变化），"
        "优势仍取各局真实落盘 R1 与落盘 value 经 build_buffer 计算的 A^{R1}；不套主验证床线上同参 initial<=1e-5 断言，"
        "但每局 KL/minibatch approx/有限性门禁照常硬性执行。6 折各留出一个含 clean 局，训练池为其余 5 个含 clean 局（共 6 局），合并 7 个留出 clean。"
        "留出 clean 的 q 统一用 independent 均匀方向锚点下的评估分支（training=False）前向计算，保证 7 个样本在同一方向尺度上可比。"
    )

    def sec_update(head, method, ep, opt_w=None, opt_g=None, lam=LAM_MAIN):
        s_clean = make_s_clean(ep)
        stats, opt_w, opt_g = offline_episode_update(
            head, pilot_ind.trial, ep["buf_x"], ep["a"], ep["adv_r1"], ep["sec_bases"],
            ep["sec_behav_pi0"]["dist_logp"], ep["sec_behav_pi0"], s_clean,
            method, ep["seed"], lam_sil=lam, opt_w=opt_w, opt_g=opt_g, enforce_initial=False,
        )
        return stats, opt_w, opt_g

    sec_folds = {}
    for k in sec_keys:
        pool = [s for s in sec_keys if s != k]
        fold_res = dict(held_out=k, pool=pool, methods={})
        gates, opt_g_states = {}, {}
        for m in ("U0", "U1", "U2"):
            h = DirectionHead()
            opt_w = opt_g = None
            upds = []
            for p in pool:
                st, opt_w, opt_g = sec_update(h, m, sec_episodes[p], opt_w, opt_g)
                upds.append(st)
            gates[m] = h.gate.detach().clone()
            opt_g_states[m] = copy.deepcopy(opt_g.state_dict())
            fold_res["methods"][m] = dict(
                updates=upds, gate_param=float(h.gate.item()),
                weight_max_abs=float(h.weight.abs().max()),
                held_out_eval=clean_eval_metrics(h, pilot_ind, sec_episodes[k]),
            )
        g_eq = bool(torch.equal(gates["U1"], gates["U2"]) and state_equal(opt_g_states["U1"], opt_g_states["U2"]))
        require(g_eq, f"Secondary gate strict equality failed on fold {k}")
        fold_res["gate_equal_u1_u2"] = g_eq
        fold_res["gate_abs_diff_u1_u2"] = float(abs(gates["U2"] - gates["U1"]).item())
        sec_folds[k] = fold_res

    sec_pooled = {m: [r for k in sec_keys for r in sec_folds[k]["methods"][m]["held_out_eval"]]
                  for m in ("U0", "U1", "U2")}
    require(len(sec_pooled["U0"]) == 7, "Expected 7 secondary held-out clean samples")
    sec_u1 = criterion1_parts(sec_pooled["U0"], sec_pooled["U1"])
    sec_u2 = criterion1_parts(sec_pooled["U0"], sec_pooled["U2"])
    main_delta = c1_u2["mean_q_diff"]
    sec_delta = sec_u2["mean_q_diff"]
    sec_opposite = bool(main_delta * sec_delta < 0.0)

    folds_json = {}
    for g in G:
        item = {k: v for k, v in folds[g].items() if k not in ("methods", "sensitivity")}
        item["gate_abs_diff_max"] = float(max(
            (folds[g]["methods"]["U2"]["head_sd"]["gate"] - folds[g]["methods"]["U1"]["head_sd"]["gate"]).abs().item(), 0.0))
        item["methods"] = {
            m: {k: (sd_to_lists(v) if k == "head_sd" else v) for k, v in folds[g]["methods"][m].items()}
            for m in folds[g]["methods"]
        }
        item["sensitivity"] = {
            lam: {k: (sd_to_lists(v) if k == "head_sd" else v) for k, v in folds[g]["sensitivity"][lam].items()}
            for lam in folds[g]["sensitivity"]
        }
        folds_json[g] = item

    save_new_json(out_dir / "q2_loeo.json", dict(
        primary_bed=dict(
            folds=folds_json,
            pooled_clean_count=len(pooled["U0"]), pooled_samples=pooled,
            methods_comparison=dict(U1_vs_U0=c1_u1, U2_vs_U0=c1_u2),
            sensitivity_lambdas=sens_summary,
            fixed_means_by_method={m: {k: float(np.mean([f[k] for f in fixed_by_m[m]])) for k in ("quiet_rolls", "threat_rolls", "rolls_first1727", "top_direction_mean")} for m in ("U0", "U1", "U2")},
        ),
        secondary_bed=dict(caveat=sec_caveat, folds=sec_folds, pooled_clean_count=len(sec_pooled["U0"]),
                           pooled_samples=sec_pooled, U1_vs_U0=sec_u1, U2_vs_U0=sec_u2,
                           opposite_to_main=sec_opposite),
    ))

    # Build loeo_summary_table for report.md (include sensitivity).
    loeo_table = {}
    for label, ps, fs in (
        ("U0（联合 PPO 基线，吃 R1）", pooled["U0"], fixed_by_m["U0"]),
        ("U1（起滚子集基线 z_dir）", pooled["U1"], fixed_by_m["U1"]),
        ("U2（U1 + SIL λ=0.1）", pooled["U2"], fixed_by_m["U2"]),
    ):
        agg = aggregate_clean_eval(pooled["U0"], ps)
        loeo_table[label] = dict(mean_q=agg["mean_q_m"], median_q=agg["median_q_m"],
                                 n_better_than_U0=agg["n_improved"], mean_rank=agg["mean_rank_m"],
                                 mean_gate=agg["mean_gate_m"],
                                 quiet_rolls=float(np.mean([f["quiet_rolls"] for f in fs])),
                                 threat_rolls=float(np.mean([f["threat_rolls"] for f in fs])),
                                 top_direction_mean=float(np.mean([f["top_direction_mean"] for f in fs])))
    for lam in LAM_EXTRA:
        ps = [r for g in G for r in folds[g]["sensitivity"][str(lam)]["held_out_clean_eval"]]
        fs = [folds[g]["sensitivity"][str(lam)]["fixed_frame_metrics"] for g in G]
        agg = aggregate_clean_eval(pooled["U0"], ps)
        loeo_table[f"U2（λ_SIL={lam}，敏感性附表）"] = dict(
            mean_q=agg["mean_q_m"], median_q=agg["median_q_m"], n_better_than_U0=agg["n_improved"],
            mean_rank=agg["mean_rank_m"], mean_gate=agg["mean_gate_m"],
            quiet_rolls=float(np.mean([f["quiet_rolls"] for f in fs])),
            threat_rolls=float(np.mean([f["threat_rolls"] for f in fs])),
            top_direction_mean=float(np.mean([f["top_direction_mean"] for f in fs])))

    # Verify input and production hashes unchanged after all offline computation.
    prod_after = protected_hashes()
    require(prod_before == prod_after, "Production python/etg_gym source hashes changed!")
    changed_inputs = [rel for rel, h in input_hashes.items() if sha256_file(ROOT / rel) != h]
    require(not changed_inputs, f"Input files changed: {changed_inputs[:3]}")
    code_after = {rel: sha256_file(ROOT / rel) for rel in code_before}
    require(code_before == code_after, "Verification scripts changed during run")

    elapsed = time.time() - t_start
    report_obj = dict(
        created_at=datetime.now().isoformat(timespec="seconds"), out_dir=str(out_dir),
        elapsed_seconds=round(elapsed, 2),
        verdict=dict(code=verdict_code, label=verdict_label, negative_triggered=neg_triggered,
                     negative_reasons=neg_reasons, u1_alone_satisfies=u1_alone,
                     secondary_opposite_warning=sec_opposite),
        main_criteria=dict(criterion1_U2_vs_U0=c1_u2, criterion2_gate_equal=c2,
                           criterion2_gate_max_abs_diff=gate_max_abs_diff,
                           criterion3_U2=c3_u2, criterion4_U2=c4_u2,
                           criterion1_U1_vs_U0=c1_u1, criterion3_U1=c3_u1, criterion4_U1=c4_u1),
        loeo_summary_table=loeo_table,
        secondary_bed=dict(caveat=sec_caveat, summary=sec_u2, u1=sec_u1,
                           opposite_to_main=sec_opposite, per_sample=sec_pooled),
        q1_summary=q1, experiment_a_summary=exp_a_summary,
        q3_d0_d1_highlights=q3_highlights,
        limitations_note=(
            "1) 实验 B 从第 2 局起是以落盘 old_lp / dist_rollout 为分母的离线 PPO 回放（非实机在线重采）；"
            "LOEO 提升是固定轨迹上的跨局泛化证据，不等同于在线训练 7 局后的实机因果提升。"
            "2) clean 正样本仅 10 个且集中在 5 局，统计功效有限；次验证床仅 7 个且跨 3 种异构源头，只作旁证。"
            "3) U0 与 U1/U2 的门控梯度比率不同（r_joint vs r_branch），因此只要求 U2 与 U1 的 gate 严格相等；"
            "U2 vs U0 的方向对比用纯条件份额 q = P(m|roll)，不受门控差异影响。"
            "4) 本结果不授权任何实机采集或线上部署，后续实机必须另写 ADR 并单独获批。"
        ),
    )
    with (out_dir / "report.md").open("x", encoding="utf-8") as f:
        f.write(markdown_report(report_obj))
    manifest = dict(
        created_at=datetime.now().isoformat(timespec="seconds"),
        adr="ADR-174 (with merged errata E1-E4)",
        python=sys_version(), torch=str(torch.__version__), assertions_enabled=bool(__debug__),
        source_checkpoint_sha256=src_sha, model_weights=WEIGHTS,
        protected_python_etg_gym_sha256_before=prod_before,
        protected_python_etg_gym_sha256_after=prod_after,
        production_code_sha256_unchanged=(prod_before == prod_after),
        code_files_sha256=code_before,
        input_files_sha256=input_hashes, input_files_count=len(input_hashes),
        inputs_unchanged_after_run=(not changed_inputs),
        preregistered_thresholds=dict(
            c1_abs_gain=0.02, c1_rel_gain=0.25, c1_median_nondec=True, c1_min_improved=6, c1_rank_strictly_better=True,
            c2_gate_exact_equal=True, c3_quiet_max_increase=10, c3_quiet_max_abs=45, c3_threat_nondec=True,
            c3_top_dir_max=0.60, c4_episode_kl_max=rp.EPISODE_KL, c4_minibatch_approx_max=1.5 * rp.PARAMS["target_kl"],
            c4_max_abs_weight=20.0, lam_sil_main=LAM_MAIN, lam_sil_sensitivity=list(LAM_EXTRA),
            ppo_params={k: rp.PARAMS[k] for k in ("learning_rate", "batch_size", "n_epochs", "clip_range", "max_grad_norm", "target_kl", "ent_coef")},
            optimizer_note="Two independent Adam instances opt_w (weight) and opt_g (gate), persistent across each sequence's episodes and fresh per branch start; separate per-parameter clip_grad_norm_(0.5); exact mask_gradients None switches.",
            q_eval_branch="training=False (pilot.base(x, locks, False) + head.distribution), matching adr173_check.inspect and Q3 draft",
        ),
        elapsed_seconds=round(elapsed, 2), exit_code=0,
        artifacts=["manifest.json", "q1_diagnostics.json", "experiment_a_single.json", "q2_loeo.json", "q3_fixed_frames.json", "report.md", "run.log"],
    )
    save_new_json(out_dir / "manifest.json", manifest)
    print(f"[ADR-174] DONE in {elapsed:.1f}s -> verdict: {verdict_code} | {verdict_label}", flush=True)
    return manifest


def sys_version():
    import platform
    return platform.python_version()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True,
                        help="Fresh output directory under artifacts/adr174_offline_credit")
    args = parser.parse_args()
    run_all(args.out)


if __name__ == "__main__":
    main()
