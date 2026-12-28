"""ADR-198 first offline item: replay non-blue recordings, clean receipts, classify 27 hits.

Read-only and offline only. Uses in-memory Wire replay via scripts.adr190_red.verify.
Never writes into historical directories; every output file is created with open("x").
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
import statistics
import time

import numpy as np
import torch

from etg_gym.attack_obs import FIELDS, SLOTS, SCALE
from etg_gym.course_policy import decode
from etg_gym.course_survival import project
from etg_gym.mpc import DIR, RADIUS
from scripts.adr176_action_audit import predict
from scripts.adr190_audit import audit
from scripts.adr190_red import verify
from scripts.adr194_obs import signals
from scripts.adr196_ppo import initial

ROOT = Path("artifacts/adr196_ppo/run01")
FROZEN_COPY = Path("artifacts/frozen/adr196-update32/update32.pt")
MODEL_SHA = "323c30111f2155ae2cc7a1d61591fb7622fca9109206316cc7ebea1f4dc9280e"
GROUPS = (("sides", "三红加四向", 10), ("ordinary", "普通三红", 10), ("attack", "三红探针", 3))
EXPECTED = {"sides": (18, 9.0), "ordinary": (8, 4.0), "attack": (1, 0.5)}
EXPECTED_TOTAL = (27, 13.5)

BULLET_HIT_DIST = 0.54          # player radius 0.35 + bullet radius ~0.188
CONTINUING_ENEMY_DIST = 0.50    # stricter for bullets still present at cur (avoid fly-by mislabel)
BODY_NEAR_DIST = 2.0
PREFIRE_NEAR_DIST = 2.0
BORDERLINE = 0.05
STOP_WINDOW_S = 0.4
MIN_LOSS_GAP_S = 0.25
MAX_DT = 0.200001

CATEGORIES = ("has_alternative", "no_alternative", "locked", "evidence_insufficient")
SOURCES = ("trap_bullet", "enemy_bullet", "enemy_body_contact", "unknown")

PROTECTED_CODE = [p for p in Path("python/etg_gym").glob("*.py")] + [
    Path("game/EtgGym/Plugin.cs"), Path("game/EtgGym/RollEvidence.cs"),
    Path("game/EtgGym/ProjectileCourse.cs"),
]


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_new_json(path, obj):
    with Path(path).open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)


def action_label(a):
    """0=stop, 1..8 walk, 9..16 roll; labels derived from mpc.DIR to avoid drift."""
    a = int(a)
    if a == 0:
        return "停步"
    d = DIR[decode(a)[0]]
    ang = math.degrees(math.atan2(float(d[1]), float(d[0]))) % 360
    names = {0: "右", 45: "右上", 90: "上", 135: "左上", 180: "左", 225: "左下", 270: "下", 315: "右下"}
    key = min(names, key=lambda k: min(abs(ang - k), 360 - abs(ang - k)))
    kind = "滚" if a >= 9 else "走"
    return f"{kind}·{names[key]}"


def reconstruct_lock_button(first_seq, frames, trace):
    """Recompute roll_env lock/button before each interval and cross-check recorded trace."""
    check(len(frames) == len(trace) + 1, "frame/trace length mismatch")
    out = []
    button, lock = 0, 0
    for j, tr in enumerate(trace):
        seq_ack, a, reward, choice = tr
        cur = frames[j + 1]
        check(seq_ack == cur["seq"] and cur["seq"] == first_seq + j + 1, f"trace seq mismatch at {j}")
        expected_lock = lock
        # trace[j][3] is (value, logp) in live.json or None when locked.
        check((choice is None) == (expected_lock != 0), f"choice/lock mismatch at j={j}")
        out.append(dict(lock=int(lock), button=int(button), locked=bool(lock)))
        m, r = decode(a)
        lock = m if cur["player"]["rolling"] else 0
        button = r
    return out


def moving_point_min_dist(p0, p1, b0, b1):
    """Exact min distance of two linearly moving points on t in [0, 1]."""
    r0x, r0y = p0[0] - b0[0], p0[1] - b0[1]
    dx = (p1[0] - b1[0]) - r0x
    dy = (p1[1] - b1[1]) - r0y
    l2 = dx * dx + dy * dy
    t = max(0.0, min(1.0, (-(r0x * dx + r0y * dy) / l2))) if l2 > 1e-12 else 0.0
    return math.hypot(r0x + t * dx, r0y + t * dy)


def nearest_bullet_gap(raw):
    p = raw["player"]
    items = raw["projectiles"]["items"]
    if not items:
        return None
    return min(math.hypot(b["x"] - p["x"], b["y"] - p["y"]) for b in items)


def attribute_source(prev, cur, prior_trap_hits):
    """Evidence-graded damage source using only snapshot/trajectory evidence.

    prior_trap_hits: set of course.hits instance IDs seen before this interval.
    Returns dict with source, source_confidence, evidence, candidates, new_trap_hits.
    """
    p0 = (prev["player"]["x"], prev["player"]["y"])
    p1 = (cur["player"]["x"], cur["player"]["y"])
    dt = cur["time"] - prev["time"]
    cur_course = cur.get("course") or {}
    prev_course = prev.get("course") or {}
    new_trap_hits = sorted(set(cur_course.get("hits") or []) - set(prior_trap_hits))

    cur_map, prev_map = {}, {}
    for b in prev["projectiles"]["items"]:
        bid = b["course_id"] if "course_id" in b else b["shot_id"]
        prev_map[bid] = b
    for b in cur["projectiles"]["items"]:
        bid = b["course_id"] if "course_id" in b else b["shot_id"]
        cur_map[bid] = b

    trap_cands, enemy_gone, enemy_new, enemy_cont = [], [], [], []
    for bid, b0 in prev_map.items():
        is_trap = "course_id" in b0
        if bid in cur_map:
            b1 = cur_map[bid]
            bend = (b1["x"], b1["y"])
        else:
            bend = (b0["x"] + b0["vx"] * dt, b0["y"] + b0["vy"] * dt)
        d = moving_point_min_dist(p0, p1, (b0["x"], b0["y"]), bend)
        kind = "trap" if is_trap else "enemy"
        state = "continuing" if bid in cur_map else "removed_in_interval"
        rec = dict(id=int(bid), kind=kind, state=state, min_dist=round(d, 4))
        if is_trap and d <= BULLET_HIT_DIST:
            trap_cands.append(rec)
        if not is_trap:
            if bid not in cur_map and d <= BULLET_HIT_DIST:
                enemy_gone.append(rec)
            elif bid in cur_map and d <= CONTINUING_ENEMY_DIST:
                enemy_cont.append(rec)
    for bid, b1 in cur_map.items():
        if bid not in prev_map and "course_id" not in b1:
            d = math.hypot(b1["x"] - p1[0], b1["y"] - p1[1])
            if d <= BULLET_HIT_DIST:
                enemy_new.append(dict(id=int(bid), kind="enemy", state="new_in_interval",
                                     min_dist=round(d, 4)))

    # Body contact evidence (OnRolledIntoEnemy latch transition or enemy HP loss).
    r0c, r1c = bool(prev["events"]["roll"]["contact"]), bool(cur["events"]["roll"]["contact"])
    contact_flip = (not r0c) and r1c
    em0 = {e["actor_id"]: e for e in prev["room"]["enemies"]}
    hurt_enemies = []
    for e1 in cur["room"]["enemies"]:
        e0 = em0.get(e1["actor_id"])
        if e0 and e0["hp"] - e1["hp"] > 1e-6:
            hurt_enemies.append(dict(actor_id=int(e1["actor_id"]),
                                     hp_loss=round(e0["hp"] - e1["hp"], 3),
                                     speed=round(math.hypot(e1["vx"], e1["vy"]), 3)))
    body_evidence = []
    if contact_flip:
        body_evidence.append("roll_contact_false_to_true(OnRolledIntoEnemy)")
    if hurt_enemies:
        body_evidence.append("enemy_hp_loss_same_interval")

    for lst in (trap_cands, enemy_gone, enemy_new, enemy_cont):
        lst.sort(key=lambda x: x["min_dist"])

    candidates = dict(trap_bullet=trap_cands, enemy_bullet_removed=enemy_gone,
                      enemy_bullet_new=enemy_new, enemy_bullet_continuing=enemy_cont)
    trap_cb = bool(new_trap_hits)
    candidates["trap_hit_callback_new"] = new_trap_hits

    # Priority: trap hit callback or trap trajectory > body contact > enemy bullet > unknown.
    co = []
    if trap_cb or trap_cands:
        source, conf = "trap_bullet", "high"
        if trap_cb:
            evidence = [f"course.hits new callback ids {new_trap_hits}"]
        else:
            evidence = ["trap bullet swept trajectory within collision distance"]
        if trap_cands:
            evidence.append(f"nearest trap trajectory min_dist={trap_cands[0]['min_dist']} id={trap_cands[0]['id']}")
        if contact_flip:
            co.append("roll_contact_also_flipped_in_interval")
    elif contact_flip or hurt_enemies:
        source, conf = "enemy_body_contact", "high"
        evidence = body_evidence
        if hurt_enemies:
            evidence.append(f"enemy hp_loss={hurt_enemies[0]['hp_loss']} knockback_speed={hurt_enemies[0]['speed']}")
        if enemy_gone or enemy_new or enemy_cont:
            co.append("nearby_enemy_bullet_trajectory_candidate_also_present")
    elif enemy_gone or enemy_new or enemy_cont:
        source, conf = "enemy_bullet", "high"
        pick = (enemy_gone or enemy_new or enemy_cont)[0]
        evidence = [f"enemy projectile id={pick['id']} state={pick['state']} min_dist={pick['min_dist']}"]
    else:
        source, conf = "unknown", "unknown"
        evidence = ["no new course.hits callback, no body-contact latch/hp evidence, no matching bullet trajectory"]

    p_pre, p_cur = prev["player"], cur["player"]
    center0 = min(math.hypot(e["x"] - p0[0], e["y"] - p0[1]) for e in prev["room"]["enemies"])
    suspected = []
    if source == "unknown":
        gun_d = min(math.hypot(e["gun"]["x"] - p1[0], e["gun"]["y"] - p1[1])
                    for e in prev["room"]["enemies"] if e["gun"]) if prev["room"]["enemies"] else 999
        if gun_d < 1.5:
            suspected.append("near_muzzle_interval_window(hypothesis_only)")
        if center0 < 2.5:
            suspected.append("near_enemy_body_interval_window(hypothesis_only)")
        suspected.append("sub_receipt_spawn_hit_despawn_possible(hypothesis_only)")
        evidence.append(f"nearest muzzle at cur ~{round(gun_d, 3)}; wave_changed={cur_course.get('fire') != prev_course.get('fire')}")

    return dict(source=source, source_confidence=conf, evidence=evidence,
                co_evidence=co, suspected_if_unknown=suspected, candidates=candidates,
                new_trap_hits=new_trap_hits, all_trap_hits_after=None)


def path_geometry(raw):
    """Decision-time visible-state path safety from two independent geometry models."""
    ctx, geom_t = project(raw, red_count=3)
    geom = geom_t.numpy()  # [17, 14]
    pr = predict(raw)
    clearance = pr["clearance"]
    borderline = 0
    for a in range(17):
        if abs(geom[a, 4]) <= BORDERLINE or abs(geom[a, 5]) <= BORDERLINE or abs(clearance[a]) <= BORDERLINE:
            borderline += 1
    stop_safe = bool(geom[0, 4] > 0 and geom[0, 5] > 0 and clearance[0] > 0)
    walk_safe_dirs, walk_borderline = [], []
    for d in range(1, 9):
        ok = bool(geom[d, 4] > 0 and geom[d, 5] > 0 and clearance[d] > 0)
        if ok:
            walk_safe_dirs.append(d)
        elif abs(geom[d, 4]) <= BORDERLINE or abs(clearance[d]) <= BORDERLINE:
            walk_borderline.append(d)
    roll_safe_dirs, roll_bullet_safe_only, roll_land_risk = [], [], []
    for r in range(8):
        a = 9 + r
        b_ok = bool(geom[a, 4] > 0 and geom[a, 5] > 0 and not pr["unsafe"][r] and clearance[a] > 0)
        l_ok = bool(geom[a, 6] > 0 and not pr["collision"][r])
        if b_ok and l_ok:
            roll_safe_dirs.append(a)
        elif b_ok:
            roll_bullet_safe_only.append(a)
        else:
            roll_land_risk.append(a)
    all_borderline = bool(borderline == 17 and not stop_safe and not walk_safe_dirs and not roll_safe_dirs)
    return dict(
        geom=geom, predict_group=pr["group"], predict_escape=pr["escape"],
        predict_walk_cells=pr["walk"], predict_safe_rolls=pr["rolls"],
        stop_safe_conservative=stop_safe,
        stop_only_safe=bool(geom[0, 4] > 0 and geom[0, 5] > 0),
        walk_safe_dirs=walk_safe_dirs, walk_borderline_dirs=walk_borderline,
        roll_safe_dirs_conservative=roll_safe_dirs,
        roll_bullet_safe_landing_risk_dirs=roll_bullet_safe_only,
        borderline_action_count=borderline, all_borderline=all_borderline,
        _pr=pr,
    )


def summarize_paths(pg, a, button, enforce_button=True):
    """Serializable decision summary for action a (policy index 0..16)."""
    geom = pg["geom"]
    pr = pg["_pr"]
    a = int(a)
    button_blocked = bool(button) and a >= 9
    if a == 0:
        chosen_safe = pg["stop_safe_conservative"]
    elif a < 9:
        chosen_safe = a in pg["walk_safe_dirs"]
    else:
        chosen_safe = (a in pg["roll_safe_dirs_conservative"])
    safe_stops = [0] if pg["stop_safe_conservative"] else []
    safe_walks = list(pg["walk_safe_dirs"])
    # Only executable rolls count in alternative pool when enforce_button=True.
    safe_rolls_exec = [r for r in pg["roll_safe_dirs_conservative"] if not (enforce_button and button)]
    exec_safe = safe_stops + safe_walks + safe_rolls_exec
    return dict(
        action=a, label=action_label(a), button_blocked_for_this_action=button_blocked,
        chosen_safe_conservative=chosen_safe,
        chosen_danger_margin=round(float(geom[a, 4]), 4),
        chosen_body_margin=round(float(geom[a, 5]), 4),
        chosen_landing_margin=round(float(geom[a, 6]), 4),
        predict_group=pg["predict_group"], predict_escape=pg["predict_escape"],
        stop_safe_conservative=pg["stop_safe_conservative"],
        stop_only_safe=pg["stop_only_safe"],
        walk_safe_dirs=safe_walks,
        walk_labels={str(d): action_label(d) for d in safe_walks},
        roll_safe_dirs_conservative=list(pg["roll_safe_dirs_conservative"]),
        roll_safe_exec_dirs=safe_rolls_exec,
        roll_bullet_safe_landing_risk_dirs=list(pg["roll_bullet_safe_landing_risk_dirs"]),
        executable_safe_actions=exec_safe,
        executable_safe_labels={str(x): action_label(x) for x in exec_safe},
        alt_kinds=sorted({("stop" if x == 0 else "walk" if x < 9 else "roll") for x in exec_safe}),
        all_borderline=pg["all_borderline"],
        borderline_action_count=pg["borderline_action_count"],
    )


def classify_injury(hit_locked, last_free, pg, a_dec, button, lock_origin_preview=None):
    """Pure four-bucket classifier. last_free is None if no free decision exists."""
    if hit_locked:
        return "locked", "locked_interval", None
    if last_free is None or pg is None:
        return "evidence_insufficient", "missing_free_decision_context", None
    s = summarize_paths(pg, a_dec, button, enforce_button=True)
    if pg["all_borderline"]:
        return "evidence_insufficient", "all_paths_borderline", s
    if s["executable_safe_actions"] and not s["chosen_safe_conservative"]:
        return "has_alternative", "chosen_unsafe_alternative_available", s
    if not s["chosen_safe_conservative"] and not s["executable_safe_actions"]:
        return "no_alternative", "all_paths_risky", s
    # Chosen path was predicted safe by both models, yet damage occurred.
    return "no_alternative", "chosen_predicted_safe", s


def policy_batch(net, xs, buttons):
    """Recompute logits/value for packed features and verify against recorded decisions."""
    out_logits, out_probs, out_no_gun_arg = [], [], []
    gun_tail = len(FIELDS) * SLOTS
    with torch.no_grad():
        for i in range(0, len(xs), 512):
            xb = torch.stack(xs[i:i + 512])
            logits, value = net(xb)
            buttons_b = torch.tensor([buttons[i + k] for k in range(min(512, len(xs) - i))], dtype=torch.bool)
            mask = torch.zeros_like(logits, dtype=torch.bool)
            mask[buttons_b, 9:] = True
            logits = logits.masked_fill(mask, -torch.inf)
            probs = logits.double().softmax(-1)
            blind = xb.clone()
            blind[:, :, -gun_tail:] = 0
            lg2, _ = net(blind)
            lg2 = lg2.masked_fill(mask, -torch.inf)
            out_logits.append(logits.numpy())
            out_probs.append(probs.numpy())
            out_no_gun_arg.append(lg2.argmax(1).numpy())
    return np.concatenate(out_logits), np.concatenate(out_probs), np.concatenate(out_no_gun_arg)


def clean_landing(o):
    return bool(o["complete"] and not o["hit"] and not o["contact"])


def stop_window_clean(loss_times, t_dec, window=STOP_WINDOW_S):
    return not any(t_dec < t <= t_dec + window + 1e-9 for t in loss_times)


def raw_gun_vec(raw):
    from etg_gym.attack_obs import gun_features
    # gun_features has shape [17 actions, 3 slots, FIELDS]. signals() indexes guns[0,:,field]
    # (action slot 0 across gun slots), matching adr194_obs.observe(raw)[2] exactly.
    return gun_features(raw)


def scan_episode_frames(net, group_code, group_cn, ep_idx, home, entry, frames, trace):
    """Build per-step frame table and per-free-decision policy/path details for one episode."""
    row = entry["row"]
    first_seq = row["first"]
    t0 = frames[0]["time"]
    locks_btn = reconstruct_lock_button(first_seq, frames, trace)
    a_rows = audit(home)
    check(abs(sum(h["amount"] for h in a_rows["losses"]) - row["damage"]) < 1e-9, "audit loss sum mismatch")

    # Free decision forward pass in batch, cross-checked with recorded choice.
    free_js, xs, buttons, rec_a, rec_logp = [], [], [], [], []
    for j, tr in enumerate(trace):
        if tr[3] is not None:
            raw = frames[j]
            ctx, geom = project(raw, red_count=3)
            x = net.pack(raw, ctx, geom)[0]
            free_js.append(j)
            xs.append(x)
            buttons.append(bool(locks_btn[j]["button"]))
            rec_a.append(int(tr[1]))
            rec_logp.append(float(tr[3][1]))
    logits, probs, blind_arg = policy_batch(net, xs, buttons)

    free_info = {}
    for k, j in enumerate(free_js):
        raw = frames[j]
        tr = trace[j]
        a = int(tr[1])
        # Verify batch argmax with button mask matches recorded action (replay already verified).
        am = int(logits[k].argmax())
        check(am == a, f"policy argmax mismatch ep {group_code}/{ep_idx} j={j}: {am} != {a}")
        check(abs(float(np.log(max(probs[k][a], 1e-30))) - rec_logp[k]) < 1e-4, "logp replay diff")
        if buttons[k]:
            check(float(probs[k][9:].sum()) < 1e-12, "button lock failed to suppress roll probabilities")
        ctx, geom = project(raw, red_count=3)
        sig = signals(raw, geom.numpy(), raw_gun_vec(raw))
        lg = logits[k]
        srt = np.sort(lg)
        margin_top = float(srt[-1] - srt[-2])  # top1 - top2 logit gap
        stop_margin = float(lg[0] - max(lg[1:]))  # stop vs best other action (ADR-194 convention)
        free_info[j] = dict(
            trace_idx=j, seq=int(raw["seq"]), t=round(float(raw["time"] - t0), 4),
            action=a, action_label=action_label(a), button=bool(buttons[k]),
            locked=False, p_stop=float(probs[k][0]), p_roll=float(probs[k][9:].sum()),
            stop_margin=round(stop_margin, 5), top1_top2_margin=round(margin_top, 5),
            top1_logit=float(srt[-1]), chosen_logit=float(lg[a]),
            gun_branch_argmax_changed=(int(blind_arg[k]) != a),
            blind_argmax=int(blind_arg[k]), blind_argmax_label=action_label(int(blind_arg[k])),
            signals=sig, _raw=raw,
        )

    # Idle time (continuous zero-move) and loss scan aligned to trace intervals.
    idle = 0.0
    losses_by_j = {}
    last_move = None
    loss_times = []
    for j, tr in enumerate(trace):
        prev, cur = frames[j], frames[j + 1]
        dt = float(cur["time"] - prev["time"])
        check(0 < dt <= MAX_DT, f"dt out of bounds {dt} in {group_code}/{ep_idx}")
        m, _ = decode(int(tr[1]))
        idle = (idle + dt) if not m else 0.0
        dead = cur["events"]["death_count"] > prev["events"]["death_count"]
        loss = prev["player"]["hp"] - (0 if dead else cur["player"]["hp"])
        if loss > 0:
            # Verify against independent audit() records.
            loss_times.append(float(cur["time"]))
            losses_by_j[j] = dict(amount=round(float(loss), 4), idle=round(idle, 4), dead=bool(dead))
    check(len(losses_by_j) == len(a_rows["losses"]), "audit loss count mismatch")
    for h, (_, got) in zip(a_rows["losses"], losses_by_j.items()):
        check(abs(h["amount"] - got["amount"]) < 1e-9 and abs(h["idle"] - got["idle"]) < 1e-4, "audit loss detail mismatch")

    # Precompute launch context lazily per roll_id.
    launch_cache = {}

    def roll_launch_summary(rid):
        if rid in launch_cache:
            return launch_cache[rid]
        o = a_rows["events"][rid - 1] if rid >= 1 and rid <= len(a_rows["events"]) else None
        res = None
        if o is not None:
            j_start = o["seq"] - first_seq - 1  # trace index transitioning into roll confirmation
            if 0 <= j_start < len(trace) and trace[j_start][3] is not None and trace[j_start][1] >= 9:
                raw_l = frames[j_start]
                ctx, geom = project(raw_l, red_count=3)
                pg_l = path_geometry(raw_l)
                a_l = int(trace[j_start][1])
                summ = summarize_paths(pg_l, a_l, locks_btn[j_start]["button"])
                # P1 roll timing/direction quality at launch.
                pr_l = pg_l["_pr"]
                r_idx = a_l - 9
                too_late = bool(pg_l["predict_group"] in ("C", "D", "E") or pg_l["predict_escape"] == 0)
                unsafe_dir = bool(pr_l["unsafe"][r_idx] or pr_l["collision"][r_idx])
                origin_alt = bool(summ["executable_safe_actions"] and not summ["chosen_safe_conservative"])
                res = dict(
                    roll_id=rid, launch_trace_idx=j_start, launch_seq=int(raw_l["seq"]),
                    launch_t=round(float(raw_l["time"] - t0), 4), launch_time_abs=float(raw_l["time"]),
                    action=a_l, label=action_label(a_l),
                    predict_group=pg_l["predict_group"], escape=pg_l["predict_escape"],
                    safe_roll_dirs=pg_l["roll_safe_dirs_conservative"],
                    chosen_dir_bullet_unsafe=bool(pr_l["unsafe"][r_idx]),
                    chosen_dir_collision=bool(pr_l["collision"][r_idx]),
                    roll_too_late=too_late, roll_unsafe_dir_choice=unsafe_dir,
                    origin_has_alternative=origin_alt,
                    roll_origin_category="has_alternative" if origin_alt else ("evidence_insufficient" if pg_l["all_borderline"] else "no_alternative"),
                    paths=summ, audit_event={k: o[k] for k in ("start", "land", "seq", "dir", "crossed", "contact", "complete", "hit", "clean_cross")},
                    start_shot_keys=sorted({b["course_id"] if "course_id" in b else b["shot_id"] for b in raw_l["projectiles"]["items"]}),
                )
        launch_cache[rid] = res
        return res

    # Extract injury records (last free decision; launch context for locked/roll cases).
    local_loss_seqs = []
    prev_loss_t = None
    injuries = []
    prior_trap_hits = set()
    trap_hit_union_before = set()
    for j in range(len(trace)):
        cur = frames[j + 1]
        # update cumulative trap hit ids from cur snapshot (Hits list per wave)
        chits = set((cur.get("course") or {}).get("hits") or [])
        # compute source before updating prior_trap_hits
        attr = attribute_source(frames[j], cur, prior_trap_hits)
        prior_trap_hits |= chits

        j_last_free = None
        for k in range(j, -1, -1):
            if trace[k][3] is not None:
                j_last_free = k
                break

        if j not in losses_by_j:
            continue
        loss_info = losses_by_j[j]
        if prev_loss_t is not None and (float(cur["time"]) - prev_loss_t) < MIN_LOSS_GAP_S:
            raise ValueError(f"suspected duplicate damage tick <{MIN_LOSS_GAP_S}s: {group_code}/{ep_idx} seq={cur['seq']}")
        prev_loss_t = float(cur["time"])
        local_loss_seqs.append(int(cur["seq"]))

        hit_locked = bool(locks_btn[j]["locked"])
        lf = free_info.get(j_last_free) if j_last_free is not None else None
        t_hit = float(cur["time"])
        t_prev = float(frames[j]["time"])
        # Most recent roll id active at this time; roll window check from audit events.
        rid_cur = int(cur["events"]["roll"]["id"])
        roll_win = None
        for idx_o, o in enumerate(a_rows["events"], start=1):
            end = (o["land"] + 0.2) if o["land"] is not None else float("inf")
            if o["start"] < t_hit <= end + 1e-8:
                roll_win = (idx_o, o)
        # Roll context for classification: active roll (locked or rolling) or within 0.2s after landing.
        roll_ctx_id = None
        if roll_win is not None:
            roll_ctx_id = roll_win[0]
        elif rid_cur > 0:
            o = a_rows["events"][rid_cur - 1]
            if t_hit - o["start"] <= 1.2 and (o["land"] is None or t_prev < o["land"] + 0.05):
                roll_ctx_id = rid_cur
        launch = roll_launch_summary(roll_ctx_id) if roll_ctx_id is not None else None
        # For locked hits, ensure lock_origin roll launch is available via rid_cur if window missed.
        if launch is None and hit_locked and rid_cur > 0:
            launch = roll_launch_summary(rid_cur)

        # Geometry + path summary at last free decision (visible state only).
        pg_lf = None
        paths_lf = None
        if lf is not None:
            pg_lf = path_geometry(lf["_raw"])
            paths_lf = summarize_paths(pg_lf, lf["action"], lf["button"])

        # Primary category uses: last free decision for non-locked; locked stays locked.
        category, subcat, summ = classify_injury(
            hit_locked, (j_last_free if j_last_free is not None else None), pg_lf,
            (lf["action"] if lf else 0), (lf["button"] if lf else False))
        # classify_injury recomputes summary via summarize_paths; attach it (already computed consistent).
        if summ is not None:
            paths_lf = summ
        elif paths_lf is not None and not hit_locked:
            # Ensure summary is present for non-locked cases.
            paths_lf = summarize_paths(pg_lf, lf["action"], lf["button"])

        # Lock-origin evaluation for locked cases (pure secondary field).
        lock_origin_eval = None
        if hit_locked and launch is not None:
            lp = launch["paths"]
            lo_cat = ("has_alternative" if (lp["executable_safe_actions"] and not lp["chosen_safe_conservative"])
                      else "evidence_insufficient" if lp["all_borderline"] else "no_alternative")
            lock_origin_eval = dict(
                evaluated_at="roll_launch_free_decision", launch_seq=launch["launch_seq"],
                launch_action=launch["action"], launch_action_label=launch["label"],
                lead_s=round(t_prev - launch["launch_time_abs"], 4), category_if_decided_there=lo_cat,
                chosen_safe_conservative=lp["chosen_safe_conservative"],
                executable_safe_actions=lp["executable_safe_actions"],
                executable_safe_labels=lp["executable_safe_labels"],
                alt_kinds=lp["alt_kinds"], roll_too_late=launch["roll_too_late"],
                roll_unsafe_dir_choice=launch["roll_unsafe_dir_choice"],
            )

        # Pre-decision visible signals at last free decision and at pre-hit frame.
        lf_sig = lf["signals"] if lf else None
        prev_sig = signals(frames[j], project(frames[j], red_count=3)[1].numpy(), raw_gun_vec(frames[j]))

        # Window geometry: trap wave slot/side/fire and visible bullet stats at last free decision.
        raw_lf = lf["_raw"] if lf else frames[j]
        course_lf = raw_lf.get("course") or {}
        trap_ids_lf = set(course_lf.get("ids") or [])
        n_trap_visible_lf = sum(1 for b in raw_lf["projectiles"]["items"] if "course_id" in b)
        # wave ids in current wave items
        cur_wave_ids = set(course_lf.get("ids") or [])
        wave_hit_flag = None
        if trap_ids_lf and attr["source"] == "trap_bullet":
            wave_hit_flag = True
        if attr["source"] == "trap_bullet":
            wave_involved = True
        else:
            # trap wave bullet near player (<2m) at last free decision or pre-hit frame
            trap_near = any(math.hypot(b["x"] - raw_lf["player"]["x"], b["y"] - raw_lf["player"]["y"]) < 2.0
                            for b in raw_lf["projectiles"]["items"] if "course_id" in b)
            wave_involved = bool(trap_near or (course_lf.get("slot") and attr["source"] == "unknown" and any(
                math.hypot(b["x"] - frames[j]["player"]["x"], b["y"] - frames[j]["player"]["y"]) < 2.0
                for b in frames[j]["projectiles"]["items"] if "course_id" in b)))

        # Roll sub-classification (P1) when a roll context exists.
        risk_tags = []
        if lf_sig and lf_sig["body"] < BODY_NEAR_DIST:
            risk_tags.append("near_enemy_center_lt2")
        if prev_sig["body"] < BODY_NEAR_DIST:
            risk_tags.append("near_enemy_at_hit_lt2")
        if lf_sig and lf_sig["muzzle"] is not None and lf_sig["muzzle"] < PREFIRE_NEAR_DIST:
            risk_tags.append("near_muzzle_lt2")
        if lf_sig and lf_sig["flags"]["prefire"]:
            risk_tags.append("prefire_any")
        if lf_sig and lf_sig["flags"]["same_gun"]:
            risk_tags.append("near_prefire_muzzle_lt2")
        if lf and lf["action"] == 0:
            risk_tags.append("stop_at_last_free")
        if loss_info["idle"] >= 0.5 - 1e-9:
            risk_tags.append("long_idle_ge_0_5s")
        if hit_locked:
            risk_tags.append("hit_while_locked")
        if frames[j]["player"]["rolling"] and cur["player"]["rolling"]:
            risk_tags.append("roll_midair")
        if roll_win is not None:
            risk_tags.append("roll_land_or_0_2s_window")
        if launch is not None and launch["origin_has_alternative"]:
            risk_tags.append("roll_origin_has_alternative")
        if lf and lf["button"]:
            risk_tags.append("roll_button_blocked_at_last_free")
        if lf and not lf["gun_branch_argmax_changed"]:
            risk_tags.append("gun_branch_argmax_unchanged")
        if subcat == "chosen_predicted_safe":
            risk_tags.append("prediction_miss_suspect")
        if attr["source"] == "unknown":
            risk_tags.append("source_unknown")

        # P1 roll timing/phase tags.
        roll_phase_tags = []
        if launch is not None and roll_ctx_id is not None:
            if launch["roll_too_late"]:
                roll_phase_tags.append("roll_too_late")
            if launch["roll_unsafe_dir_choice"]:
                roll_phase_tags.append("roll_unsafe_dir_choice")
            if launch["audit_event"]["crossed"]:
                risk_tags.append("post_cross_hit")
                roll_phase_tags.append("post_cross_hit")
            # New bullets after landing: landing time known and within 0.2s, and not in launch shot set.
            o = a_rows["events"][roll_ctx_id - 1]
            if o["land"] is not None and 0 < t_hit - o["land"] <= 0.2:
                # bullet id of matched candidate
                matched_bullet = None
                cands = attr["candidates"]
                for key in ("trap_bullet", "enemy_bullet_removed", "enemy_bullet_new", "enemy_bullet_continuing"):
                    if cands[key]:
                        matched_bullet = cands[key][0]["id"]
                        break
                if matched_bullet is None or matched_bullet not in launch["start_shot_keys"]:
                    roll_phase_tags.append("land_window_new_bullet")
            if not any(t in roll_phase_tags for t in ("roll_too_late", "roll_unsafe_dir_choice", "post_cross_hit")):
                roll_phase_tags.append("roll_unclear")

        # Land-to-hit timing and post-land age (context).
        land_t_rel = None
        if launch is not None and launch["audit_event"]["land"] is not None:
            land_t_rel = round(launch["audit_event"]["land"] - t0, 4)

        rec = dict(
            global_id=len(injuries) + 1, group=group_code, group_cn=group_cn, episode=ep_idx + 1,
            trial_dir=str(home.relative_to(ROOT)), sites=list(row["sites"]), sides=row.get("sides"),
            local_injury_seq=len(local_loss_seqs), hit_seq=int(cur["seq"]),
            interval_seq=[int(frames[j]["seq"]), int(cur["seq"])],
            t=round(t_hit - t0, 4), t_prev=round(t_prev - t0, 4), dt=round(t_hit - t_prev, 4),
            amount=loss_info["amount"], idle_s=loss_info["idle"], hp_before=frames[j]["player"]["hp"],
            hp_after=cur["player"]["hp"],
            hit_action=int(trace[j][1]), hit_action_label=action_label(trace[j][1]),
            hit_move=decode(int(trace[j][1]))[0], hit_roll=decode(int(trace[j][1]))[1],
            hit_locked=hit_locked, hit_lock_dir=int(locks_btn[j]["lock"]),
            hit_button=int(locks_btn[j]["button"]),
            rolling_prev=bool(frames[j]["player"]["rolling"]), rolling_cur=bool(cur["player"]["rolling"]),
            invuln_cur=bool(cur["player"]["invuln"]), dodge_cd_prev=frames[j]["player"]["dodge_cd"],
            last_free=(dict(
                trace_idx=j_last_free, seq=lf["seq"], lead_ticks=int(j - j_last_free),
                lead_s=round(t_prev - float(frames[j_last_free]["time"]), 4), action=lf["action"],
                action_label=lf["action_label"], button=lf["button"], p_stop=round(lf["p_stop"], 5),
                p_roll=round(lf["p_roll"], 5), stop_margin=lf["stop_margin"],
                top1_top2_margin=lf["top1_top2_margin"], chosen_logit=round(lf["chosen_logit"], 4),
                blind_argmax=lf["blind_argmax"], blind_argmax_label=lf["blind_argmax_label"],
                gun_branch_argmax_changed=lf["gun_branch_argmax_changed"],
                geometry=lf_sig,
                paths=paths_lf,
            ) if lf else None),
            pre_hit_frame=dict(geometry=prev_sig),
            projectile_context=dict(
                visible_shots_at_last_free=int(raw_lf["projectiles"]["count"]),
                trap_bullets_visible_at_last_free=n_trap_visible_lf,
                nearest_bullet_at_last_free=(round(nearest_bullet_gap(raw_lf), 4) if nearest_bullet_gap(raw_lf) is not None else None),
                nearest_bullet_at_pre_hit=(round(nearest_bullet_gap(frames[j]), 4) if nearest_bullet_gap(frames[j]) is not None else None),
                trap_wave_slot=course_lf.get("slot"), trap_wave_side=course_lf.get("side"),
                trap_wave_fire=course_lf.get("fire"), trap_wave_involved=wave_involved,
            ),
            source=attr["source"], source_confidence=attr["source_confidence"],
            source_evidence=attr["evidence"], co_evidence=attr["co_evidence"],
            source_candidates=attr["candidates"], source_unknown_hypotheses=attr["suspected_if_unknown"],
            new_trap_hits=attr["new_trap_hits"],
            category=category, subcategory=subcat,
            lock_origin=lock_origin_eval,
            roll_context=(dict(roll_id=roll_ctx_id, land_t_rel=land_t_rel,
                               land_to_hit_s=(round(t_hit - launch["audit_event"]["land"], 4)
                                              if land_t_rel is not None else None),
                               audit_event=launch["audit_event"], launch_summary={k: launch[k] for k in (
                                   "launch_seq", "launch_t", "action", "label", "predict_group", "escape",
                                   "safe_roll_dirs", "chosen_dir_bullet_unsafe", "chosen_dir_collision",
                                   "roll_too_late", "roll_unsafe_dir_choice", "origin_has_alternative",
                                   "roll_origin_category")}) if (launch is not None and roll_ctx_id is not None) else None),
            risk_tags=risk_tags, roll_phase_tags=roll_phase_tags,
            _lf_raw=lf["_raw"] if lf else None, _lf_key_data=None,
        )
        injuries.append(rec)

    # Free-decision clean stop control samples (only non-blue 23 episodes).
    stops_controls = []
    for j, info in free_info.items():
        if info["action"] != 0:
            continue
        geom = project(info["_raw"], red_count=3)[1].numpy()
        s_safe = bool(geom[0, 4] > 0 and geom[0, 5] > 0)
        key = (bool(info["signals"]["body"] < BODY_NEAR_DIST), bool(info["signals"]["flags"]["same_gun"]), s_safe)
        clean04 = stop_window_clean(loss_times, float(info["_raw"]["time"]))
        # ADR-194 style 4-tick outcome reference
        label4 = "tail"
        for jj in range(j, j + 4):
            if jj >= len(trace):
                label4 = "tail"
                break
            if trace[jj][1] != 0:
                label4 = "changed"
                break
            if frames[jj + 1]["player"]["hp"] < frames[jj]["player"]["hp"]:
                label4 = "hit"
                break
        else:
            label4 = "clean"
        stops_controls.append(dict(
            group=group_code, episode=ep_idx + 1, seq=int(info["seq"]), key=key,
            body=round(info["signals"]["body"], 4),
            muzzle=(round(info["signals"]["muzzle"], 4) if info["signals"]["muzzle"] is not None else None),
            stop_margin=info["stop_margin"], clean04=bool(clean04), outcome4=label4))

    # Roll launch controls for clean-landing comparisons.
    roll_controls = []
    for o_idx, o in enumerate(a_rows["events"], start=1):
        j_launch = o["seq"] - first_seq - 1
        if not (0 <= j_launch < len(trace)) or trace[j_launch][3] is None or trace[j_launch][1] < 9:
            continue
        raw_l = frames[j_launch]
        ctx, geom_t = project(raw_l, red_count=3)
        geom = geom_t.numpy()
        pg_l = path_geometry(raw_l)
        a_l = int(trace[j_launch][1])
        r_idx = a_l - 9
        key = (pg_l["predict_group"], bool(pg_l["_pr"]["unsafe"][r_idx]), bool(geom[9 + r_idx, 6] <= 0))
        roll_controls.append(dict(
            group=group_code, episode=ep_idx + 1, roll_id=o_idx, seq=int(raw_l["seq"]), key=key,
            clean_landing=clean_landing(o), clean_cross=bool(o["clean_cross"]),
            unsafe=r_idx in range(8) and bool(pg_l["_pr"]["unsafe"][r_idx]),
            landing_risk=bool(geom[9 + r_idx, 6] <= 0)))

    # Strip non-serializable internal raw handles before returning.
    for rec in injuries:
        lf_raw = rec.pop("_lf_raw")
        rec.pop("_lf_key_data", None)
        # attach compact serializable bucket keys for control matching
        if rec["last_free"] is not None and rec["last_free"]["geometry"] is not None:
            g = rec["last_free"]["geometry"]
            rec["_match_keys"] = dict(
                stop_key=[bool(g["body"] < BODY_NEAR_DIST), bool(g["flags"]["same_gun"]), bool(rec["last_free"]["paths"]["stop_only_safe"])] if rec["last_free"]["action"] == 0 else None)
        else:
            rec["_match_keys"] = dict(stop_key=None)
        if rec["roll_context"] is not None:
            # find corresponding roll control key by launch seq
            lseq = rec["roll_context"]["launch_summary"]["launch_seq"]
            match_c = next((c for c in roll_controls if c["seq"] == lseq), None)
            rec["_match_keys"]["roll_key"] = list(match_c["key"]) if match_c else None
        else:
            rec["_match_keys"]["roll_key"] = None

    summary_row = dict(
        group=group_code, episode=ep_idx + 1, trial_dir=str(home.relative_to(ROOT)),
        attempt=int(read_json(home / "accepted.json")["attempt"]),
        first_seq=first_seq, last_seq=int(row["last"]), steps=int(row["steps"]),
        decisions=len(free_js), locked_steps=len(trace) - len(free_js),
        max_dt=round(max(float(frames[k + 1]["time"] - frames[k]["time"]) for k in range(len(trace))), 4),
        damage=row["damage"], hits=len(losses_by_j), rolls=len(a_rows["events"]),
        clean_landing_count=sum(c["clean_landing"] for c in roll_controls),
        wire_sha256=sha256_file(home / str(read_json(home / "accepted.json")["attempt"]) / "wire.jsonl"),
        replay_verified=True, losses_seqs=local_loss_seqs,
    )
    check(len(losses_by_j) == summary_row["hits"], "internal hit count mismatch")
    return injuries, stops_controls, roll_controls, summary_row


def match_controls(injuries, all_stops, all_rolls):
    """Attach per-case matched non-hurt stop and clean-landing controls (same group preferred)."""
    by_group_stops = defaultdict(list)
    by_group_rolls = defaultdict(list)
    for s in all_stops:
        by_group_stops[s["group"]].append(s)
    for r in all_rolls:
        by_group_rolls[r["group"]].append(r)

    for rec in injuries:
        ctrl = {}
        sk = rec["_match_keys"]["stop_key"]
        if sk is not None:
            pool_g = [s for s in by_group_stops[rec["group"]] if list(s["key"]) == sk]
            scope = f"same_group:{rec['group']}"
            pool = pool_g
            if len(pool_g) < 30:
                pool = [s for s in all_stops if list(s["key"]) == sk]
                scope = "all_non_blue_23" if pool_g else "all_non_blue_23_empty_same_group"
            margins = [s["stop_margin"] for s in pool]
            ctrl["stop_control"] = dict(
                scope=scope, key=sk, pool_n=len(pool),
                clean04_frac=round(sum(s["clean04"] for s in pool) / len(pool), 4) if pool else None,
                outcome4_clean_frac=round(sum(s["outcome4"] == "clean" for s in pool) / len(pool), 4) if pool else None,
                median_stop_margin=round(statistics.median(margins), 4) if margins else None,
                case_stop_margin=rec["last_free"]["stop_margin"])
        rk = rec["_match_keys"]["roll_key"]
        if rk is not None:
            pool_g = [r for r in by_group_rolls[rec["group"]] if list(r["key"]) == rk]
            scope = f"same_group:{rec['group']}"
            pool = pool_g
            if len(pool_g) < 20:
                pool = [r for r in all_rolls if list(r["key"]) == rk]
                scope = "all_non_blue_23" if pool_g else "all_non_blue_23_empty_same_group"
            ctrl["landing_control"] = dict(
                scope=scope, key=rk, pool_n=len(pool),
                clean_landing_frac=round(sum(r["clean_landing"] for r in pool) / len(pool), 4) if pool else None,
                clean_cross_frac=round(sum(r["clean_cross"] for r in pool) / len(pool), 4) if pool else None)
        rec["controls"] = ctrl
        del rec["_match_keys"]

    # Aggregate cross tables for report (keep raw keys JSON-safe).
    def pack_stop_table(subset):
        buckets = defaultdict(list)
        for s in subset:
            buckets[s["key"]].append(s)
        rows = []
        for key, items in sorted(buckets.items(), key=lambda kv: str(kv[0])):
            rows.append(dict(
                near_enemy_center_lt2=key[0], near_prefire_muzzle_lt2=key[1], stop_geom_only_safe=key[2],
                n=len(items), clean04_frac=round(sum(x["clean04"] for x in items) / len(items), 4),
                outcome4_clean_frac=round(sum(x["outcome4"] == "clean" for x in items) / len(items), 4),
                median_stop_margin=round(statistics.median(x["stop_margin"] for x in items), 4)))
        return rows

    roll_buckets = defaultdict(list)
    for r in all_rolls:
        roll_buckets[r["key"]].append(r)
    roll_rows = []
    for key, items in sorted(roll_buckets.items(), key=lambda kv: str(kv[0])):
        roll_rows.append(dict(
            predict_group=key[0], chosen_roll_predict_unsafe=key[1], landing_enemy_risk=key[2],
            n=len(items), clean_landing_frac=round(sum(x["clean_landing"] for x in items) / len(items), 4),
            clean_cross_frac=round(sum(x["clean_cross"] for x in items) / len(items), 4)))

    return dict(
        scope="non-blue 23 frozen evaluation episodes only (sides 10 + ordinary 10 + attack 3)",
        stop_by_risk_key=pack_stop_table(all_stops),
        stop_by_risk_key_sides=pack_stop_table(by_group_stops["sides"]),
        stop_by_risk_key_ordinary=pack_stop_table(by_group_stops["ordinary"]),
        stop_total_n=len(all_stops), stop_total_clean04_frac=round(sum(s["clean04"] for s in all_stops) / len(all_stops), 4),
        roll_by_risk_key=roll_rows, roll_total_n=len(all_rolls),
        roll_total_clean_landing_frac=round(sum(r["clean_landing"] for r in all_rolls) / len(all_rolls), 4),
    )


def check_fresh_out(out_dir):
    out_dir = Path(out_dir)
    if out_dir.exists():
        check(out_dir.is_dir() and all(p.name == "run.log" for p in out_dir.iterdir()),
              f"Output directory must be fresh (only optional run.log allowed): {out_dir}")
    else:
        out_dir.mkdir(parents=True, exist_ok=False)
    return out_dir


def protected_hashes():
    return {str(p).replace("\\", "/"): sha256_file(p) for p in PROTECTED_CODE if p.exists()}


def append_global_injuries(all_injuries, episode_injuries):
    for inj in episode_injuries:
        inj["global_id"] = len(all_injuries) + 1
        all_injuries.append(inj)


def run_all(out_dir, root=ROOT):
    t_start = time.time()
    out_dir = check_fresh_out(out_dir)
    torch.set_num_threads(1)

    code_before = protected_hashes()
    model_path = Path(root) / "train/update32.pt"
    check(sha256_file(model_path) == MODEL_SHA, "update32.pt SHA mismatch")
    if FROZEN_COPY.exists():
        check(sha256_file(FROZEN_COPY) == MODEL_SHA, "frozen copy SHA mismatch")
    audit32 = read_json(Path(root) / "audit32.json")
    check(audit32["model"] == MODEL_SHA, "audit32 model mismatch")

    net = initial()
    cp = torch.load(model_path, weights_only=True)
    net.load_state_dict(cp["net"])
    net.eval()

    # Data cleaning inventory (quarantined / out-of-scope directories explicitly recorded).
    cleaning_exclusions = []
    sides01_attempt0 = Path(root) / "sides/01/0"
    if (sides01_attempt0 / "failure.txt").exists():
        cleaning_exclusions.append(dict(
            path=str(sides01_attempt0), reason="clock jump >200ms (dt_clipped, ~207ms) technical failure, not accepted",
            action="excluded_entire_attempt", failure_excerpt=(sides01_attempt0 / "failure.txt").read_text(encoding="utf-8")[:400]))
    # Scan all subdirectories under root for attempt folders not accepted.
    accepted_dirs = set()
    for gcode, _, n in GROUPS:
        for i in range(n):
            home = Path(root) / gcode / f"{i:02}"
            acc = read_json(home / "accepted.json")
            check(acc["model"] == MODEL_SHA, f"model sha mismatch in {home}")
            accepted_dirs.add((Path(root) / gcode / f"{i:02}" / str(acc["attempt"])).resolve())
    orphan_attempts = []
    for gcode in ("frozen", "sides", "ordinary", "attack", "restore"):
        base = Path(root) / gcode
        if not base.exists():
            continue
        for trial_home in sorted(base.iterdir()):
            if not trial_home.is_dir() or not trial_home.name.isdigit():
                continue
            if gcode in ("frozen", "restore"):
                orphan_attempts.append(dict(path=str(trial_home), reason=f"{gcode} outside 23-episode eval population"))
                continue
            for att in sorted(trial_home.iterdir()):
                if att.is_dir() and att.name.isdigit() and (att.resolve() not in accepted_dirs):
                    if not (att / "failure.txt").exists():
                        orphan_attempts.append(dict(path=str(att), reason="not referenced by accepted.json"))
                    else:
                        check(str(att.resolve()) == str(sides01_attempt0.resolve()),
                              f"unexpected additional failed attempt: {att}")
    # Training 128 episodes excluded from the 27-hit eval scope (recorded as scope boundary, not per-dir list of 128).
    train_ep_dirs = sorted(p.name for p in (Path(root) / "train").iterdir() if p.is_dir() and p.name.isdigit())
    check(len(train_ep_dirs) == 128, "expected 128 training episode dirs")

    setup = read_json(Path(root) / "setup.json")
    input_hashes = {str(model_path): sha256_file(model_path), str(Path(root) / "setup.json"): sha256_file(Path(root) / "setup.json"),
                    str(Path(root) / "audit32.json"): sha256_file(Path(root) / "audit32.json")}

    episode_rows, all_injuries, all_stops, all_rolls = [], [], [], []
    for gcode, gcn, n in GROUPS:
        report_path = Path(root) / gcode / "report.json"
        rep = read_json(report_path)
        input_hashes[str(report_path)] = sha256_file(report_path)
        group_inj, group_dmg = 0, 0.0
        for i in range(n):
            home = Path(root) / gcode / f"{i:02}"
            entry = read_json(home / "accepted.json")
            attempt = int(entry["attempt"])
            folder = home / str(attempt)
            for fn in ("wire.jsonl", "live.json", "pressure.json"):
                input_hashes[str(folder / fn)] = sha256_file(folder / fn)
            input_hashes[str(home / "accepted.json")] = sha256_file(home / "accepted.json")
            sites = entry["row"]["sites"]
            trap = (entry["row"].get("sides") if gcode == "sides" else False)
            row_rep, choices, pressure = verify(net, sites, folder, entry["row"]["seed"],
                                               False, trap or False, True)
            check(row_rep == entry["row"] == rep["rows"][i], f"replay row mismatch {gcode}/{i}")
            check(pressure == read_json(folder / "pressure.json"), f"pressure mismatch {gcode}/{i}")
            trace = read_json(folder / "live.json")["trace"]
            evs = []
            with (folder / "wire.jsonl").open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        evs.append(json.loads(line))
            frames = [e["raw"] for e in evs if e["kind"] == "recv"
                      and entry["row"]["first"] <= e["raw"]["seq"] <= entry["row"]["last"]]
            check(len(frames) == entry["row"]["steps"] + 1, "frame slice length mismatch")
            injuries, stops_c, rolls_c, summary_row = scan_episode_frames(
                net, gcode, gcn, i, home, entry, frames, trace)
            append_global_injuries(all_injuries, injuries)
            all_stops.extend(stops_c)
            all_rolls.extend(rolls_c)
            group_inj += len(injuries)
            group_dmg += entry["row"]["damage"]
            episode_rows.append(summary_row)
            print(f"[replay] {gcode}/{i:02} attempt={attempt} steps={entry['row']['steps']} "
                  f"damage={entry['row']['damage']} injuries={len(injuries)} verified OK", flush=True)
        exp_n, exp_d = EXPECTED[gcode]
        check(group_inj == exp_n and abs(group_dmg - exp_d) < 1e-9,
              f"group {gcode} totals mismatch: {group_inj}/{group_dmg} vs {exp_n}/{exp_d}")

    # Acceptance totals on deduplicated (group, episode, hit_seq).
    uniq = {(r["group"], r["episode"], r["hit_seq"]) for r in all_injuries}
    check(len(all_injuries) == 27 and len(uniq) == 27, f"expected 27 unique injuries, got {len(all_injuries)}/{len(uniq)}")
    total_damage = sum(r["amount"] for r in all_injuries)
    check(abs(total_damage - EXPECTED_TOTAL[1]) < 1e-9, f"total damage {total_damage} != 13.5")
    check(all(r["category"] in CATEGORIES for r in all_injuries), "invalid category")
    check(all(r["source"] in SOURCES for r in all_injuries), "invalid source")
    # Every non-locked row has last_free populated.
    check(all(r["hit_locked"] or r["last_free"] is not None for r in all_injuries), "non-locked missing last_free")

    controls = match_controls(all_injuries, all_stops, all_rolls)

    # Summary statistics.
    by_cat = Counter(r["category"] for r in all_injuries)
    by_sub = Counter(r["subcategory"] for r in all_injuries)
    by_src = Counter(r["source"] for r in all_injuries)
    by_group_cat = {g: Counter(r["category"] for r in all_injuries if r["group"] == g) for g, _, _ in GROUPS}
    tag_counts = Counter(t for r in all_injuries for t in set(r["risk_tags"]))
    roll_phase_counts = Counter(t for r in all_injuries for t in set(r["roll_phase_tags"]))
    locked_rows = [r for r in all_injuries if r["hit_locked"]]
    lock_origin_alt = sum(1 for r in locked_rows if r["lock_origin"] and r["lock_origin"]["category_if_decided_there"] == "has_alternative")

    # Changeable decisions: non-locked with alternative OR locked whose roll launch had alternative.
    check([r["global_id"] for r in all_injuries] == list(range(1, len(all_injuries) + 1)),
          "global_id must be sequential 1..N across all injuries")
    changeable_direct = [dict(global_id=r["global_id"], group=r["group"], episode=r["episode"], hit_seq=r["hit_seq"], seq=r["last_free"]["seq"],
                              decision_kind="last_free_decision", chosen=r["last_free"]["action_label"],
                              alternatives=r["last_free"]["paths"]["executable_safe_labels"])
                         for r in all_injuries if r["category"] == "has_alternative" and r["last_free"]]
    changeable_via_launch = [dict(global_id=r["global_id"], group=r["group"], episode=r["episode"], hit_seq=r["hit_seq"],
                                  seq=r["lock_origin"]["launch_seq"], decision_kind="roll_launch_decision_during_lock",
                                  chosen=r["lock_origin"]["launch_action_label"], alternatives=r["lock_origin"]["executable_safe_labels"])
                             for r in locked_rows if r["lock_origin"] and r["lock_origin"]["category_if_decided_there"] == "has_alternative"]

    n_chosen_safe = by_sub.get("chosen_predicted_safe", 0)
    n_all_risky = by_sub.get("all_paths_risky", 0)
    changeable_any = len({(x["group"], x["episode"], x["hit_seq"]) for x in changeable_direct + changeable_via_launch})
    # Dominance rule (fixed in task doc): changeable-alternative injuries form the plurality vs
    # chosen-predicted-safe + all-paths-risky injuries; no arbitrary count floor.
    if changeable_any > 0 and changeable_any >= (n_chosen_safe + n_all_risky):
        stop_verdict = "locate_changeable_decisions"
        stop_advice = (f"可定位到 {changeable_any} 次受伤对应的自由决策时点当时存在双模型一致的可执行安全替代"
                       f"（其中直接当拍自由决策 {len(changeable_direct)} 次、锁定受伤回溯到起滚自由决策 {len(changeable_via_launch)} 次）。"
                       "满足 ADR-198 停止点条件，下一步才值得讨论针对这些具体可见情境的决策改进（仍须另写验收并获批）。")
    else:
        stop_verdict = "prediction_or_observation_first"
        stop_advice = (f"可直接或回溯到起滚时定位明确安全替代的受伤仅 {changeable_any}/27；而所选路径本身预测安全却受伤 "
                       f"{n_chosen_safe} 次、全路径危险未找到替代 {n_all_risky} 次，另有锁定区间受伤 {len(locked_rows)} 次与致伤源未知 "
                       f"{by_src.get('unknown', 0)} 次。按 ADR-198 应先校准预测或补足回执间隔内的观测粒度，不宜直接进入策略学习。")

    summary = dict(
        scope="ADR-196 run01 non-blue frozen eval (sides 10 + ordinary 10 + attack 3); blue-shotgun ADR-197 excluded",
        episodes=23, replay_all_verified=True, deduplicated_injuries=len(all_injuries), total_damage_heart=round(total_damage, 4),
        group_totals={g: dict(hits=sum(r["group"] == g for r in all_injuries),
                              damage=round(sum(r["amount"] for r in all_injuries if r["group"] == g), 4))
                      for g, _, _ in GROUPS},
        categories=dict(by_cat), subcategories=dict(by_sub),
        categories_by_group={g: dict(c) for g, c in by_group_cat.items()},
        sources=dict(by_src), risk_tag_counts=dict(tag_counts), roll_phase_tag_counts=dict(roll_phase_counts),
        locked_hits=len(locked_rows), locked_with_alternative_at_roll_launch=lock_origin_alt,
        changeable_direct_count=len(changeable_direct), changeable_via_launch_count=len(changeable_via_launch),
        changeable_any_injury_count=changeable_any,
        chosen_predicted_safe_count=n_chosen_safe, all_paths_risky_count=n_all_risky,
        source_unknown_count=by_src.get("unknown", 0),
        gun_branch_argmax_unchanged_at_last_free=sum(1 for r in all_injuries if r["last_free"] and not r["last_free"]["gun_branch_argmax_changed"]),
        long_idle_ge_0_5s_hits=tag_counts.get("long_idle_ge_0_5s", 0),
        stop_at_last_free_hits=tag_counts.get("stop_at_last_free", 0),
        stop_verdict=stop_verdict, stop_advice=stop_advice,
        changeable_direct=changeable_direct, changeable_via_launch=changeable_via_launch,
        controls_overview=dict(stop_total_n=controls["stop_total_n"], stop_total_clean04_frac=controls["stop_total_clean04_frac"],
                              roll_total_n=controls["roll_total_n"], roll_total_clean_landing_frac=controls["roll_total_clean_landing_frac"]),
        acceptance=dict(
            replay_23_episodes_verified=True, injuries_27_unique=True, damage_13_5_exact=True,
            group_totals_exact=True, categories_valid=True, sources_valid=True,
            elapsed_seconds=round(time.time() - t_start, 2)),
    )

    cleaning_report = dict(
        included_groups={g: n for g, _, n in GROUPS},
        excluded_special=[dict(path=str(sides01_attempt0), reason="quarantined clock-jump failure (207ms)", action="excluded")],
        exclusions=cleaning_exclusions, out_of_scope_nonaccepted_dirs=orphan_attempts,
        training_128_dirs_excluded_count=len(train_ep_dirs),
        blue_shotgun_policy="ADR-197 mixed group is test-only and never read into this review",
        dedupe_rule="one row per (group, episode, hit_seq); minimum inter-injury gap within episode checked >= 0.25s",
        max_allowed_dt=MAX_DT,
        episode_audit=episode_rows,
        washing_counts=dict(input_non_blue_episodes=23, included_episodes=len(episode_rows), quarantined_attempts=1,
                            blue_episodes_excluded=10, training_episodes_out_of_scope=len(train_ep_dirs),
                            frozen_and_restore_dirs_out_of_scope=len(orphan_attempts) - sum(1 for o in orphan_attempts if "not referenced" in o["reason"])),
    )

    # Verify protected production code and all read-only input files unchanged after run.
    code_after = protected_hashes()
    check(code_before == code_after, "protected production code changed during offline run")
    inputs_unchanged = all(sha256_file(p) == h for p, h in input_hashes.items())
    check(inputs_unchanged, "an input file hash changed during run")

    manifest = dict(
        created=datetime.now().isoformat(timespec="seconds"), script=sha256_file(Path(__file__).resolve()),
        model_sha256=MODEL_SHA, input_files_sha256=input_hashes, protected_code_sha256=code_after,
        protected_code_unchanged=(code_before == code_after), input_files_unchanged=inputs_unchanged,
        network_used=False, live_game_connected=False, files_created=[
            "cleaning_report.json", "injuries.json", "controls.json", "summary.json", "report.md", "manifest.json"],
    )

    write_new_json(out_dir / "cleaning_report.json", cleaning_report)
    write_new_json(out_dir / "injuries.json", all_injuries)
    write_new_json(out_dir / "controls.json", controls)
    write_new_json(out_dir / "summary.json", summary)
    report_md = build_markdown(summary, cleaning_report, all_injuries, controls)
    with (out_dir / "report.md").open("x", encoding="utf-8") as f:
        f.write(report_md)
    write_new_json(out_dir / "manifest.json", manifest)
    return summary


def build_markdown(summary, cleaning_report, injuries, controls):
    L = []
    L.append("# ADR-198 首项离线复盘：非蓝霰 27 次受伤回放清洗与分类")
    L.append("")
    L.append(f"- 范围：`artifacts/adr196_ppo/run01` 冻结 `update32` 的三组非蓝霰评估（三红四向 10、普通三红 10、三红探针 3，共 23 局）。蓝霰混合组仅作泛化测试，未参与本复盘。")
    L.append(f"- 验收总结果：**全部通过**。去重后 **{summary['deduplicated_injuries']} 行 / {summary['total_damage_heart']} 心**（sides {summary['group_totals']['sides']['hits']} 次 {summary['group_totals']['sides']['damage']} 心、ordinary {summary['group_totals']['ordinary']['hits']} 次 {summary['group_totals']['ordinary']['damage']} 心、attack {summary['group_totals']['attack']['hits']} 次 {summary['group_totals']['attack']['damage']} 心）；23 局全部经 `Wire` 离线回放与 `live.json`/`pressure.json`/`accepted.json` 逐位核对通过，单拍 `dt<=0.2s` 无违规。")
    L.append(f"- 耗时 {summary['acceptance']['elapsed_seconds']} 秒；未连游戏、未改生产代码/奖励/权重、未覆盖历史文件。")
    L.append("")
    L.append("## 一、停止点结论（能否定位可改变的决策）")
    L.append("")
    L.append(f"- **停止点判断**：`{summary['stop_verdict']}`。")
    L.append(f"- **说明**：{summary['stop_advice']}")
    L.append(f"- 四个互斥主桶：有替代路径 `{summary['categories'].get('has_alternative', 0)}`、未找到路径 `{summary['categories'].get('no_alternative', 0)}`（其中 `all_paths_risky={summary['all_paths_risky_count']}`、`chosen_predicted_safe` 预测偏差候选 `{summary['chosen_predicted_safe_count']}`）、已锁定 `{summary['categories'].get('locked', 0)}`（其中回溯起滚点存在替代 `{summary['locked_with_alternative_at_roll_launch']}` 次）、证据不足 `{summary['categories'].get('evidence_insufficient', 0)}`。")
    L.append(f"- 致伤源证据分布：陷阱弹 `trap_bullet` {summary['sources'].get('trap_bullet', 0)}、敌弹 `enemy_bullet` {summary['sources'].get('enemy_bullet', 0)}、撞敌 `enemy_body_contact` {summary['sources'].get('enemy_body_contact', 0)}、**无法确认 `unknown` {summary['source_unknown_count']}**。")
    L.append(f"- 风险标签（可重叠）：近敌中心<2格 {summary['risk_tag_counts'].get('near_enemy_center_lt2', 0)}、前摇枪口<2格 {summary['risk_tag_counts'].get('near_prefire_muzzle_lt2', 0)}、最后自由决策选停 {summary['stop_at_last_free_hits']}、连停/零移动≥0.5s {summary['long_idle_ge_0_5s_hits']}、起滚点已有替代 {summary['risk_tag_counts'].get('roll_origin_has_alternative', 0)}。屏蔽枪械分支后最后自由决策 argmax 不变 {summary['gun_branch_argmax_unchanged_at_last_free']}/{summary['deduplicated_injuries']}。")
    L.append("")
    L.append("## 二、数据洗刷与隔离清单")
    L.append("")
    L.append("- 保留：`sides` 10（其中第 2 局 `sides/01` 用 `accepted.json` 指向的 attempt `1`）、`ordinary` 10、`attack` 3。")
    L.append("- **隔离失败尝试**：`sides/01/0`（`failure.txt` 记录 `dt_clipped` / 约 207 ms 时钟跳变，未被 accepted）整次剔除，零纳入。")
    L.append(f"- **范围外不混入**：`frozen`、`restore`、128 个 PPO 训练采样局（`train/000..127`，属训练母体非本次 23 局评估口径）以及 ADR-197 蓝霰 10 局。非 accepted 且无 failure 的目录检查：{len(cleaning_report['out_of_scope_nonaccepted_dirs'])} 条（明细见 `cleaning_report.json`）。")
    L.append("- **去重与重复扣血核验**：按 `(group, episode, cur.seq)` 去重；每局相邻掉血回执间隔均 ≥0.25s（最小间隔远大于回执步长），无同一击多拍重复计数；`loss` 与独立 `audit()` 逐拍一致。")
    L.append("- **动作与锁对齐**：掉血区间 `[seq-1 -> seq]` 的当拍动作为 `trace[j_hit]`；`choice=None` 为滚动方向锁步。共 " + f"{sum(r['steps'] for r in cleaning_report['episode_audit'])} 步，其中自由决策 {sum(r['decisions'] for r in cleaning_report['episode_audit'])} 步、锁定步 {sum(r['locked_steps'] for r in cleaning_report['episode_audit'])} 步。")
    L.append("")
    L.append("## 三、致伤源证据口径（为什么保留 unknown）")
    L.append("")
    L.append("C# 当前只把 `PlayerController.OnHitByProjectile` 回调接给了陷阱弹 `course.hits`；普通敌弹没有逐实例命中回执。15 Hz 决策时钟下相邻回执间隔约 0.067–0.078 游戏秒（跨多个物理帧），敌弹可能在间隔内生成→命中→销毁而不留在首尾快照。")
    L.append("因此：`trap_bullet` 以 `course.hits` 新回调或陷阱弹轨迹 ≤0.54 格确认；`enemy_body_contact` 以 `roll.contact` 本拍 False→True（`OnRolledIntoEnemy`）或敌人同拍掉血确认；`enemy_bullet` 以消失敌弹轨迹 ≤0.54 / 新生敌弹簇距玩家 ≤0.54 / 持续敌弹轨迹 ≤0.50 确认；其余全部如实标 `unknown`，`source_unknown_hypotheses` 仅作假设展示。")
    L.append("")
    L.append("## 四、同场景无伤对照（只来自非蓝霰 23 局）")
    L.append("")
    so = summary["controls_overview"]
    L.append(f"- 无伤停步对照池共 {so['stop_total_n']} 次自由选停，`0.4s` 内无伤比例整体 {so['stop_total_clean04_frac']:.3f}；无伤落地对照池共 {so['roll_total_n']} 次起滚，`clean_landing`（落地+0.2s 内无伤且无 contact）比例整体 {so['roll_total_clean_landing_frac']:.3f}。")
    L.append("- 全部自由选停按 `(近敌<2格, 前摇枪口<2格, 停步几何安全)` 分桶：")
    L.append("")
    L.append("| 近敌<2 | 前摇枪口<2 | 停步几何安全 | 样本数 | 0.4s无伤比例 | 4拍原样停住且无伤 | 停步分差中位数 |")
    L.append("|---|---|---|---:|---:|---:|---:|")
    for r in controls["stop_by_risk_key"]:
        L.append(f"| {int(r['near_enemy_center_lt2'])} | {int(r['near_prefire_muzzle_lt2'])} | {int(r['stop_geom_only_safe'])} | {r['n']} | {r['clean04_frac']:.3f} | {r['outcome4_clean_frac']:.3f} | {r['median_stop_margin']:.3f} |")
    L.append("")
    L.append("- 起滚对照按 `(起滚预测组, 所选方向预测危险, 落点碰敌风险)` 分桶（完整表见 `controls.json`）。")
    L.append("")
    L.append("## 五、27 次受伤逐次明细表")
    L.append("")
    L.append("| # | 组/局 | 掉血seq | t(s) | 致伤源 | 当拍动作/锁 | 最后自由决策(seq,动作,提前s) | 主桶/子类 | 近敌/前摇枪口 | 主要可替代动作 |")
    L.append("|---:|---|---:|---:|---|---|---|---|---|---|")
    src_cn = {"trap_bullet": "陷阱弹", "enemy_bullet": "敌弹(高置信)", "enemy_body_contact": "撞敌接触", "unknown": "未知"}
    cat_cn = {"has_alternative": "有替代", "no_alternative": "未找到路径", "locked": "已锁定", "evidence_insufficient": "证据不足"}
    for r in injuries:
        lf = r["last_free"]
        lfs = f"{lf['seq']}·{lf['action_label']}·{lf['lead_s']:.3f}" if lf else "无"
        lock_s = f"{r['hit_action_label']}" + (f"(锁向{r['hit_lock_dir']})" if r["hit_locked"] else "")
        g = lf["geometry"] if lf else r["pre_hit_frame"]["geometry"]
        near_s = f"{g['body']:.2f}/{int(g['flags']['same_gun'])}" if g else "-"
        alts = []
        if r["category"] == "has_alternative" and lf:
            alts = [v for v in lf["paths"]["executable_safe_labels"].values()][:5]
        elif r["category"] == "locked" and r["lock_origin"] and r["lock_origin"]["category_if_decided_there"] == "has_alternative":
            alts = [f"起滚点:{v}" for v in r["lock_origin"]["executable_safe_labels"].values()][:4]
        alt_s = "、".join(alts) if alts else "-"
        L.append(f"| {r['global_id']} | {r['group_cn']}/{r['episode']} | {r['hit_seq']} | {r['t']:.3f} | {src_cn[r['source']]} | {lock_s} | {lfs} | {cat_cn[r['category']]}/{r['subcategory']} | {near_s} | {alt_s} |")
    L.append("")
    L.append("> 每行完整几何、前摇、弹排、动作分差、屏蔽枪械分支对照、致伤源候选列表与匹配对照样本统计均在 `injuries.json`。")
    L.append("")
    return "\n".join(L)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    summary = run_all(args.out, args.root)
    print(json.dumps({k: summary[k] for k in ("deduplicated_injuries", "total_damage_heart", "categories",
                                              "subcategories", "sources", "stop_verdict", "acceptance")},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
