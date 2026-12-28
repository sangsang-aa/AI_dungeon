"""ADR-220 stress survival: timescale=1 vs timescale=2 counterbalanced live benchmark.

Pre-registration: docs/20-tasks/adr220-timescale-survival.md
No weight / reward / C# / DLL changes. Temporarily edits only Timescale and AutoBoot lines
of BepInEx cfg (AutoBoot=true lets the stock plugin boot Pilot into the 20x20 fixed arena),
then restores original cfg bytes byte-identically in finally and restarts back to timescale=2.
"""
import argparse
import hashlib
import json
import math
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import torch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT))

from scripts import adr220_endurance as ad
from scripts.adr209_finish import evaluation_clock

MODEL_NAME = "adr220_timescale_survival_v1"
GAME_PROC_IMAGE = "EtG.exe"
GAME_TITLE = "Enter the Gungeon"
STEAM_URI = "steam://rungameid/311690"
BUDGET_MS = {1: 66.67, 2: 33.33}


# ---------------------------------------------------------------------------
# Pure math / stats functions (unit-tested offline)
# ---------------------------------------------------------------------------

def kaplan_meier(times, events):
    """Return [(t, S(t))] step points at event times only (plus implicit (0, 1.0))."""
    obs = sorted(zip((float(t) for t in times), (int(e) for e in events)), key=lambda x: (x[0], -x[1]))
    pts = []
    n = len(obs)
    s = 1.0
    i = 0
    while i < n:
        t = obs[i][0]
        risk = n - i
        d = 0
        while i < n and obs[i][0] == t:
            d += obs[i][1]
            i += 1
        if d > 0 and risk > 0:
            s *= (1.0 - d / risk)
            pts.append((t, s))
    return pts


def km_survival_at(pts, t):
    s = 1.0
    for tt, ss in pts:
        if tt <= t + 1e-12:
            s = ss
        else:
            break
    return s


def km_median(pts):
    for t, s in pts:
        if s <= 0.5 + 1e-12:
            return float(t)
    return None


def restricted_mean_survival(pts, horizon):
    """Exact area under right-continuous KM step function on [0, horizon]."""
    h = float(horizon)
    bounds = [0.0] + sorted({min(t, h) for t, _ in pts if t < h}) + [h]
    area = 0.0
    for a, b in zip(bounds[:-1], bounds[1:]):
        area += km_survival_at(pts, a) * (b - a)
    return float(area)


def logrank_stat(times_a, events_a, times_b, events_b):
    """Standard two-sample log-rank O - E variance statistic (chi-square df=1)."""
    all_t = sorted({float(t) for t in list(times_a) + list(times_b)})
    o_sum = e_sum = var_sum = 0.0
    for t in all_t:
        na = sum(1 for x in times_a if x >= t - 1e-9)
        nb = sum(1 for x in times_b if x >= t - 1e-9)
        da = sum(1 for x, e in zip(times_a, events_a) if e and abs(x - t) <= 1e-9)
        db = sum(1 for x, e in zip(times_b, events_b) if e and abs(x - t) <= 1e-9)
        n = na + nb
        d = da + db
        if n <= 1 or d == 0:
            continue
        e = d * na / n
        v = (na * nb * d * (n - d)) / (n * n * (n - 1))
        o_sum += da
        e_sum += e
        var_sum += v
    stat = (o_sum - e_sum) ** 2 / var_sum if var_sum > 0 else 0.0
    return float(o_sum - e_sum), float(var_sum), float(stat)


def logrank_pvalue(times_a, events_a, times_b, events_b):
    _, _, stat = logrank_stat(times_a, events_a, times_b, events_b)
    return float(math.erfc(math.sqrt(max(0.0, stat) / 2.0)))


def percentile(sorted_vals, q):
    if not sorted_vals:
        return None
    arr = sorted(sorted_vals)
    pos = (len(arr) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(arr[lo])
    return float(arr[lo] + (arr[hi] - arr[lo]) * (pos - lo))


def summarize_group(times, events, horizon=240.0):
    pts = kaplan_meier(times, events)
    return dict(
        n=len(times),
        deaths=int(sum(events)),
        censored=int(len(events) - sum(events)),
        median=km_median(pts),
        rmst=restricted_mean_survival(pts, horizon),
        km={str(int(t)): round(km_survival_at(pts, float(t)), 4) for t in (30, 60, 120, 180, 240)},
        curve=[[round(t, 4), round(s, 6)] for t, s in pts],
    )


def compare_groups(times_a, events_a, times_b, events_b, horizon=240.0, seed=20261228, n_boot=10000):
    """Group A vs Group B (diff = A - B). Bootstrap CI on RMST diff and survival prob diffs."""
    ga = summarize_group(times_a, events_a, horizon)
    gb = summarize_group(times_b, events_b, horizon)
    diff_rmst = ga["rmst"] - gb["rmst"]
    rng = np.random.default_rng(seed)
    ta, ea = np.asarray(times_a, dtype=float), np.asarray(events_a, dtype=int)
    tb, eb = np.asarray(times_b, dtype=float), np.asarray(events_b, dtype=int)
    boot_diffs = []
    boot_surv = {60: [], 120: []}
    for _ in range(n_boot):
        ia = rng.integers(0, len(ta), size=len(ta))
        ib = rng.integers(0, len(tb), size=len(tb))
        ra = restricted_mean_survival(kaplan_meier(ta[ia], ea[ia]), horizon)
        rb = restricted_mean_survival(kaplan_meier(tb[ib], eb[ib]), horizon)
        boot_diffs.append(ra - rb)
        for t_mark in (60, 120):
            sa = km_survival_at(kaplan_meier(ta[ia], ea[ia]), float(t_mark))
            sb = km_survival_at(kaplan_meier(tb[ib], eb[ib]), float(t_mark))
            boot_surv[t_mark].append(sa - sb)
    _, _, lr_stat = logrank_stat(times_a, events_a, times_b, events_b)
    lr_p = logrank_pvalue(times_a, events_a, times_b, events_b)
    # permutation p on log-rank statistic and on RMST diff
    pooled_t = list(times_a) + list(times_b)
    pooled_e = list(events_a) + list(events_b)
    n_a = len(times_a)
    perm_stat_ge = perm_rmst_le_abs = 0
    rmst_a = ga["rmst"]
    rmst_b = gb["rmst"]
    abs_obs_rmst = abs(rmst_a - rmst_b)
    for _ in range(n_boot):
        perm = rng.permutation(len(pooled_t))
        pa = [pooled_t[i] for i in perm[:n_a]]
        ea_p = [pooled_e[i] for i in perm[:n_a]]
        pb = [pooled_t[i] for i in perm[n_a:]]
        eb_p = [pooled_e[i] for i in perm[n_a:]]
        _, _, s_perm = logrank_stat(pa, ea_p, pb, eb_p)
        if s_perm >= lr_stat - 1e-12:
            perm_stat_ge += 1
        d_rmst = abs(restricted_mean_survival(kaplan_meier(pa, ea_p), horizon)
                     - restricted_mean_survival(kaplan_meier(pb, eb_p), horizon))
        if d_rmst >= abs_obs_rmst - 1e-9:
            perm_rmst_le_abs += 1
    return dict(
        group_A=ga, group_B=gb,
        rmst_diff_A_minus_B=round(diff_rmst, 4),
        rmst_diff_95ci=[round(percentile(boot_diffs, 0.025), 4), round(percentile(boot_diffs, 0.975), 4)],
        rmst_diff_perm_p=round((perm_rmst_le_abs + 1) / (n_boot + 1), 5),
        surv_diff_A_minus_B_60_120={str(k): dict(
            point=round(ga["km"][str(k)] - gb["km"][str(k)], 4),
            ci=[round(percentile(boot_surv[k], 0.025), 4), round(percentile(boot_surv[k], 0.975), 4)])
            for k in (60, 120)},
        logrank_chi2=round(lr_stat, 4),
        logrank_p=round(lr_p, 5),
        logrank_perm_p=round((perm_stat_ge + 1) / (n_boot + 1), 5),
        n_boot=n_boot, seed=seed,
    )


# ---------------------------------------------------------------------------
# Cfg byte-exact patch helpers
# ---------------------------------------------------------------------------

def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def patch_cfg_bytes(orig_bytes, timescale, auto_boot):
    text = orig_bytes.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    out, seen_ts, seen_ab = [], False, False
    for line in lines:
        if line.startswith("Timescale ="):
            out.append(f"Timescale = {timescale}")
            seen_ts = True
        elif line.startswith("AutoBoot ="):
            out.append(f"AutoBoot = {'true' if auto_boot else 'false'}")
            seen_ab = True
        else:
            out.append(line)
    assert seen_ts and seen_ab, "expected Timescale and AutoBoot keys in cfg"
    patched = newline.join(out).encode("utf-8")
    # only those two line kinds may differ
    new_lines = patched.decode("utf-8").split(newline)
    diff_keys = {a.split(" =")[0] for a, _ in zip_lines_diff(lines, new_lines)}
    assert diff_keys <= {"Timescale", "AutoBoot"}, f"unexpected cfg lines changed: {diff_keys}"
    return patched


def zip_lines_diff(a, b):
    assert len(a) == len(b)
    for x, y in zip(a, b):
        if x != y:
            yield x, y


# ---------------------------------------------------------------------------
# Episode metric extraction (pure parsing from wire.jsonl / live.json / plugin.log)
# ---------------------------------------------------------------------------

def verify_attempt_timescale(attempt_dir, expected_ts):
    attempt_dir = Path(attempt_dir)
    log_txt = (attempt_dir / "plugin.log").read_text(encoding="utf-8", errors="replace")
    token = f"timescale={expected_ts:.2f}"
    has_log_ts = "decision clock started hz=15" in log_txt and token in log_txt
    ratios = []
    lat = []
    seen = set()
    prev_time = None
    prev_ns = None
    frames = []
    with (attempt_dir / "wire.jsonl").open(encoding="utf-8") as wf:
        lines = wf.readlines()
    for line in lines:
        e = json.loads(line)
        if e.get("kind") != "recv" or "raw" not in e:
            continue
        r = e["raw"]
        seq = r.get("seq")
        if seq in seen:
            continue
        seen.add(seq)
        ns = e.get("at_ns")
        t = r.get("time")
        if prev_time is not None and ns is not None and prev_ns is not None:
            dt_wall = (ns - prev_ns) / 1e9
            dt_game = t - prev_time
            if 0.005 < dt_wall < 0.5 and 0 < dt_game <= 0.2:
                ratios.append(dt_game / dt_wall)
        prev_time, prev_ns = t, ns
        if r.get("player", {}).get("hp", 0) > 0 and r.get("room", {}).get("enemies"):
            frames.append(r)
            l = r.get("last_action_latency_ms")
            if l is not None and r.get("last_action_seq", 0) > 1:
                lat.append(float(l))
    med_ratio = statistics.median(ratios) if ratios else None
    lo, hi = (0.85, 1.15) if expected_ts == 1 else (1.85, 2.15)
    ratio_ok = med_ratio is not None and lo <= med_ratio <= hi
    if not (has_log_ts and ratio_ok):
        raise RuntimeError(f"timescale verification failed in {attempt_dir}: log={has_log_ts} med_ratio={med_ratio}")

    t0 = frames[0]["time"]
    hp_t = []
    for r in frames:
        hp_t.append((r["time"] - t0, r["player"]["hp"]))

    def hp_at(sec):
        vals = [h for t, h in hp_t if t <= sec + 1e-6]
        return round(vals[-1], 3) if vals else None

    lat_sorted = sorted(lat)
    n_lat = len(lat_sorted)
    budget = BUDGET_MS[expected_ts]
    return dict(
        log_timescale_verified=has_log_ts,
        wire_median_ratio=round(med_ratio, 4),
        latency_ms=dict(
            n=n_lat,
            mean=round(statistics.mean(lat), 2),
            p50=round(percentile(lat_sorted, 0.5), 2),
            p90=round(percentile(lat_sorted, 0.9), 2),
            p99=round(percentile(lat_sorted, 0.99), 2),
            max=round(max(lat), 2) if lat else None,
            over_budget_pct=round(100.0 * sum(1 for x in lat if x > budget) / max(1, n_lat), 2),
            over_33ms_pct=round(100.0 * sum(1 for x in lat if x > 33.33) / max(1, n_lat), 2),
        ),
        hp_at={str(s): hp_at(s) for s in (30, 60, 120, 180)},
    )


def isolated_attempt_info(home, accepted_attempt):
    out = []
    for p in sorted(Path(home).iterdir(), key=lambda x: int(x.name) if x.name.isdigit() else -1):
        if not p.is_dir() or not p.name.isdigit():
            continue
        if int(p.name) == accepted_attempt:
            continue
        ftxt = (p / "failure.txt").read_text(encoding="utf-8", errors="replace") if (p / "failure.txt").exists() else ""
        prefix_s = None
        wire = p / "wire.jsonl"
        if wire.exists():
            times = []
            with wire.open(encoding="utf-8") as wf:
                for line in wf:
                    e = json.loads(line)
                    if e.get("kind") == "recv" and "raw" in e and "time" in e["raw"]:
                        times.append(e["raw"]["time"])
            if len(times) >= 2:
                prefix_s = round(times[-1] - times[0], 3)
        is_clock = "'dt_clipped': True" in ftxt
        out.append(dict(attempt=int(p.name), prefix_s=prefix_s, dt_clipped=is_clock,
                        failure_tail=ftxt.strip().splitlines()[-1][:240] if ftxt.strip() else "unknown"))
    return out


# ---------------------------------------------------------------------------
# Live execution (block mode & orchestrate mode)
# ---------------------------------------------------------------------------

def confirm_clean_disconnect(home):
    home = Path(home)
    attempts = [p for p in home.iterdir() if p.is_dir() and p.name.isdigit()] if home.exists() else []
    assert attempts, f"no attempt dir after failure in {home}"
    latest = max(attempts, key=lambda p: int(p.name))
    log_txt = (latest / "plugin.log").read_text(encoding="utf-8", errors="replace")
    assert (latest / "failure.txt").exists() and "[idle] tcp-disconnect paused=True" in log_txt, \
        f"unconfirmed clean disconnect in {latest}"


def startup_only_transition_quirk(home):
    """True iff the latest failed attempt died with Inconsistent transition within <=3 action packets."""
    home = Path(home)
    attempts = [p for p in home.iterdir() if p.is_dir() and p.name.isdigit()]
    latest = max(attempts, key=lambda p: int(p.name))
    if (home / "accepted.json").exists() or not (latest / "failure.txt").exists():
        return False, None, "accepted or missing failure"
    ftxt = (latest / "failure.txt").read_text(encoding="utf-8", errors="replace")
    if "Inconsistent transition" not in ftxt:
        return False, None, "not Inconsistent transition"
    sends = 0
    with (latest / "wire.jsonl").open(encoding="utf-8") as wf:
        for line in wf:
            e = json.loads(line)
            if e.get("kind") == "send" and not e.get("request", {}).get("reset"):
                sends += 1
    log_txt = (latest / "plugin.log").read_text(encoding="utf-8", errors="replace")
    if not (sends <= 3 and "[idle] tcp-disconnect paused=True" in log_txt):
        return False, sends, "too many packets or dirty disconnect"
    return True, sends, str(latest)


def safe_restore(net, home):
    home = Path(home)
    for k in range(4):
        try:
            return ad.t.restore(net, home, True)
        except ValueError as exc:
            if k == 3 or "unexpected player origin" not in str(exc):
                raise
            print(f"restore origin offset isolated ({home}), retrying", flush=True)


def execute_slot(net, home, item, expected_ts, horizon, slot_idx):
    """Execute one pre-registered slot into a brand-new directory `home`. Never retries gameplay outcomes."""
    home = Path(home)
    home.parent.mkdir(parents=True, exist_ok=True)
    home.mkdir(parents=True, exist_ok=False)
    t0 = time.monotonic()
    row = None
    slot_error = None
    outer_quirks = []
    try:
        for outer in range(4):
            try:
                with evaluation_clock():
                    with ad.endurance(horizon):
                        row, _ = ad.e.s.accepted(net, ad.MODEL, home, item, True, False)
                break
            except RuntimeError:
                ok, sends, info = startup_only_transition_quirk(home)
                if not ok or outer == 3:
                    slot_error = traceback_str()
                    break
                confirm_clean_disconnect(home)
                outer_quirks.append(dict(outer=outer, sends=sends, folder=info))
                print(f"[slot {slot_idx}] isolated startup stale-receipt quirk (sends={sends}), retrying", flush=True)
    except Exception:
        slot_error = traceback_str()

    try:
        acc = ad.read(home / "accepted.json") if (home / "accepted.json").exists() else None
    except Exception:
        acc = None
    wall_s = round(time.monotonic() - t0, 2)
    res = dict(slot=slot_idx, home_name=home.name, expected_ts=expected_ts, horizon=horizon, wall_seconds=wall_s,
               outer_startup_quirks=outer_quirks, error=slot_error if row is None else None)
    if row is not None and acc is not None:
        ad.check(row == acc["row"], "returned row differs from accepted.json")
        att_dir = home / str(acc["attempt"])
        ts_check = verify_attempt_timescale(att_dir, expected_ts)
        counts = row.get("counts") or {}
        iso = isolated_attempt_info(home, acc["attempt"])
        res.update(
            valid=True, attempt=acc["attempt"],
            seconds=float(row["seconds"]), death=bool(row["death"]), censored=not bool(row["death"]),
            damage=float(row["damage"]), rolls=int(row.get("rolls", 0)),
            loss_enemy_bullet=int(counts.get("loss_enemy_bullet", 0)),
            loss_trap_bullet=int(counts.get("loss_trap_bullet", 0)),
            ts_check=ts_check, isolated_attempts=iso,
            isolated_dt_clipped_prefixes_s=[x["prefix_s"] for x in iso if x["dt_clipped"] and x["prefix_s"] is not None],
            model_sha=ad.DIGEST,
        )
    else:
        res.update(valid=False, isolated_attempts=[], isolated_dt_clipped_prefixes_s=[],
                   error_tail=(slot_error or "").strip().splitlines()[-1] if slot_error else "unknown")
    with (home / "slot_result.json").open("x", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)
    print(f"[ts={expected_ts}] {home.name} done valid={res['valid']} sec={res.get('seconds')} "
          f"death={res.get('death')} dmg={res.get('damage')} wall={wall_s}s", flush=True)
    return res


def zero_gameplay_packets(home):
    """True iff across ALL attempts in home, only reset=1 requests were ever sent (0 gameplay actions)."""
    home = Path(home)
    saw_any_send = False
    for p in home.iterdir():
        if not p.is_dir() or not p.name.isdigit():
            continue
        wire = p / "wire.jsonl"
        if not wire.exists():
            continue
        with wire.open(encoding="utf-8") as f:
            for line in f:
                e = json.loads(line)
                if e.get("kind") == "send":
                    saw_any_send = True
                    if not e.get("request", {}).get("reset"):
                        return False
    return True  # even if no sends happened at all, zero gameplay actions were executed


def run_block(out_dir, expected_ts, n_slots, horizon):
    ad.check(expected_ts in (1, 2), "expected_ts must be 1 or 2")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(1)
    ad.check(ad.sha(ad.t.d.DLL) == ad.PLUGIN, "plugin DLL drift")
    net = ad.load_policy()
    item = ad.plan()[-1]
    results = []
    for j in range(n_slots):
        res = execute_slot(net, out_dir / f"slot_{j:02d}", item, expected_ts, horizon, j)
        if not res["valid"]:
            try:
                safe_restore(net, out_dir / f"slot_{j:02d}_cleanup_restore")
            except Exception as ce:
                print(f"cleanup restore failed after slot {j}: {ce!r}", flush=True)
        results.append(res)
    return results


def traceback_str():
    import traceback
    s = traceback.format_exc()
    print(s, flush=True)
    return s


# --- Windows process management via ctypes / tasklist (no PowerShell needed) ---

def list_etg_pids():
    out = subprocess.check_output(["tasklist", "/FI", f"IMAGENAME eq {GAME_PROC_IMAGE}", "/FO", "CSV", "/NH"],
                                  text=True, errors="replace")
    pids = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.strip().split(",")]
        if len(parts) >= 2 and parts[0].lower() == GAME_PROC_IMAGE.lower():
            pids.append(int(parts[1]))
    return pids


def close_game(timeout_s=30):
    pids = list_etg_pids()
    if not pids:
        return
    import ctypes
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    hwnd = u.FindWindowW(None, GAME_TITLE)
    if hwnd:
        u.PostMessageW(ctypes.c_void_p(hwnd), 0x0010, None, None)  # WM_CLOSE
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if not list_etg_pids():
            time.sleep(2.0)
            return
        time.sleep(1.0)
    for pid in list_etg_pids():
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], check=False, capture_output=True)
    time.sleep(3.0)


def boot_game_and_verify(verify_home):
    """Launch via Steam, wait for [BOOT] READY in fresh LogOutput.log, then verify TCP + fixed arena."""
    import subprocess as sp
    log_path = Path("D:/steam/steamapps/common/Enter the Gungeon/BepInEx/LogOutput.log")
    t_launch = time.time()
    os.startfile(STEAM_URI)
    deadline = time.monotonic() + 300.0
    ready = False
    last_note = ""
    while time.monotonic() < deadline:
        if list_etg_pids() and log_path.exists():
            try:
                if log_path.stat().st_mtime >= t_launch - 5:
                    txt = log_path.read_text(encoding="utf-8", errors="replace")
                    if "EtgGym 0.1.0 loaded" in txt and "[BOOT] READY" in txt:
                        ready = True
                        break
                    if "ensure failed" in txt.lower() or "fixed_arena_fallback=" in txt:
                        if "fixed_arena_fallback=none" not in txt:
                            last_note = "fallback marker seen"
            except OSError:
                pass
        time.sleep(2.0)
    if not ready:
        raise RuntimeError(f"game boot did not reach [BOOT] READY in time ({last_note})")
    time.sleep(4.0)
    # TCP + restore verification (ensures fixed 20x20 arena, full HP, clean plugin-owned pause)
    torch.set_num_threads(1)
    net = ad.load_policy()
    seq = safe_restore(net, Path(verify_home) / "boot_restore")
    print(f"boot verified via restore seq={seq}", flush=True)
    return seq


def restart_game_with_ts(orig_cfg_bytes, ts, cfg_path, boot_home):
    patched = patch_cfg_bytes(orig_cfg_bytes, ts, True)  # AutoBoot=true temporarily for hands-free boot
    close_game()
    cfg_path.write_bytes(patched)
    return boot_game_and_verify(boot_home)


# ---------------------------------------------------------------------------
# Report & summary aggregation
# ---------------------------------------------------------------------------

def build_report(summary):
    c = summary["comparison_A_ts1_minus_B_ts2"]
    L = []
    L.append("# ADR-220 高压弹幕生存：1 倍速 vs 2 倍速对照结果\n")
    L.append(f"- 正式目录：`{summary['out_dir']}`")
    L.append(f"- 固定布局 sites={summary['item']['sites']}，horizon={summary['horizon']} 游戏秒，每 slot 最多一次有效局（绝不因早死重跑）。")
    L.append(f"- cfg 字节级恢复校验：`cfg_restored_exact={summary['cfg_restored_exact']}`；模型 SHA 校验：`model_unchanged={summary['model_unchanged']}`。")
    L.append(f"- 有效完成局数：ts=1 组 {c['group_A']['n']} 局，ts=2 组 {c['group_B']['n']} 局（硬门槛每组 >=6）。\n")
    L.append("## 1. 核心生存指标对比\n")
    L.append("| 指标 | ts=1（预算 66.7ms/拍） | ts=2（预算 33.3ms/拍） | 差值 (ts1 - ts2) |")
    L.append("|---|---:|---:|---:|")
    ga, gb = c["group_A"], c["group_B"]
    L.append(f"| RMST(0–240s) 平均生存积分（游戏秒） | {ga['rmst']:.2f} | {gb['rmst']:.2f} | {c['rmst_diff_A_minus_B']:+.2f} |")
    L.append(f"| KM 中位生存时间（游戏秒） | {ga['median']} | {gb['median']} | — |")
    L.append(f"| 满 240s 未死（删失存活数） | {ga['censored']} | {gb['censored']} | — |")
    for t_mark in (30, 60, 120, 180, 240):
        L.append(f"| {t_mark}s 生存率 S({t_mark}) | {ga['km'][str(t_mark)]:.3f} | {gb['km'][str(t_mark)]:.3f} | {ga['km'][str(t_mark)]-gb['km'][str(t_mark)]:+.3f} |")
    L.append("")
    L.append(f"- RMST 差值 bootstrap 95% CI：`{c['rmst_diff_95ci']}`，置换检验 p = `{c['rmst_diff_perm_p']}`。")
    L.append(f"- log-rank χ² = `{c['logrank_chi2']}`，p = `{c['logrank_p']}`（置换 p = `{c['logrank_perm_p']}`）。")
    L.append("")
    L.append("## 2. 机制指标（延迟、预算占用与掉血来源）\n")
    L.append("| 指标 | ts=1 | ts=2 |")
    L.append("|---|---:|---:|")
    lat = summary["mechanism"]
    for k, label in [("lat_mean", "动作延迟均值 ms"), ("lat_p90", "动作延迟 p90 ms"), ("lat_p99", "动作延迟 p99 ms"),
                     ("over_budget_pct", "超过各自单拍预算 %"), ("over_33ms_pct", "超过 33.3ms %"),
                     ("hp_loss_per_min", "平均每 60 游戏秒掉血（心）"), ("loss_enemy_bullet", "敌弹致伤次数合计"),
                     ("loss_trap_bullet", "陷阱弹致伤次数合计"), ("dt_clipped_isolations", "时钟跳变隔离 attempt 次数")]:
        L.append(f"| {label} | {lat['ts1'][k]} | {lat['ts2'][k]} |")
    L.append("")
    sens = summary["sensitivity_km_with_dt_clipped_censoring"]
    L.append("## 3. 敏感性检验（把时钟跳变隔离的非致命前缀按删失并入 KM）\n")
    L.append(f"- ts=1 敏感性 RMST = {sens['ts1_rmst']:.2f}；ts=2 敏感性 RMST = {sens['ts2_rmst']:.2f}；差值 = {sens['diff_ts1_minus_ts2']:+.2f}。")
    L.append("")
    L.append("## 4. 逐局明细\n")
    L.append("| 组别 | slot | 全局序号 | 存活游戏秒 | 死亡? | 掉血 | 敌弹伤 | 陷阱伤 | p90延迟ms | 隔离尝试数 |")
    L.append("|---|---:|---:|---:|---|---:|---:|---:|---:|---:|")
    for r in summary["all_slots"]:
        if r.get("valid"):
            L.append(f"| ts={r['expected_ts']} | {r['block_id']} | {r['slot']} | {r['seconds']:.2f} | {r['death']} | {r['damage']} | "
                     f"{r['loss_enemy_bullet']} | {r['loss_trap_bullet']} | {r['ts_check']['latency_ms']['p90']} | {len(r['isolated_attempts'])} |")
        else:
            L.append(f"| ts={r['expected_ts']} | {r['block_id']} | {r['slot']} | INVALID ({r.get('error_reason','')[:50]}) | - | - | - | - | - | - |")
    L.append("")
    return "\n".join(L)


def aggregate_and_write(out_dir, horizon, orig_cfg_sha, model_sha, extra=None):
    out_dir = Path(out_dir)
    blocks_spec = [(0, 2), (1, 1), (2, 2), (3, 1)]
    all_slots = []
    for bid, ts in blocks_spec:
        bdir = out_dir / f"block_{bid}_ts{ts}"
        for j in range(4):
            p = bdir / f"slot_{j:02d}" / "slot_result.json"
            if p.exists():
                r = json.loads(p.read_text(encoding="utf-8"))
                r["block_id"] = bid
                all_slots.append(r)
            else:
                all_slots.append(dict(block_id=bid, slot=j, expected_ts=ts, valid=False, error_reason="missing slot_result.json"))
    ts1_rows = [r for r in all_slots if r["expected_ts"] == 1 and r.get("valid")]
    ts2_rows = [r for r in all_slots if r["expected_ts"] == 2 and r.get("valid")]

    def mech(rows, ts):
        return mech_summary(rows)

    t1, e1 = [r["seconds"] for r in ts1_rows], [1 if r["death"] else 0 for r in ts1_rows]
    t2, e2 = [r["seconds"] for r in ts2_rows], [1 if r["death"] else 0 for r in ts2_rows]

    sens_t1 = list(t1) + [x for r in ts1_rows for x in r["isolated_dt_clipped_prefixes_s"]]
    sens_e1 = list(e1) + [0] * sum(len(r["isolated_dt_clipped_prefixes_s"]) for r in ts1_rows)
    sens_t2 = list(t2) + [x for r in ts2_rows for x in r["isolated_dt_clipped_prefixes_s"]]
    sens_e2 = list(e2) + [0] * sum(len(r["isolated_dt_clipped_prefixes_s"]) for r in ts2_rows)
    r1s = restricted_mean_survival(kaplan_meier(sens_t1, sens_e1), horizon)
    r2s = restricted_mean_survival(kaplan_meier(sens_t2, sens_e2), horizon)

    model_unchanged = (ad.sha(ad.MODEL) == ad.DIGEST == model_sha)
    summary = dict(
        version=MODEL_NAME, out_dir=str(out_dir), horizon=horizon,
        item=ad.plan()[-1], model=str(ad.MODEL), model_sha=ad.DIGEST, model_unchanged=model_unchanged,
        orig_cfg_sha256=orig_cfg_sha,
        cfg_restored_exact=(sha256_bytes(Path(ad.t.d.CONFIG).read_bytes()) == orig_cfg_sha),
        valid_n=dict(ts1=len(ts1_rows), ts2=len(ts2_rows)),
        acceptance_ok=(len(ts1_rows) >= 6 and len(ts2_rows) >= 6 and model_unchanged
                       and sha256_bytes(Path(ad.t.d.CONFIG).read_bytes()) == orig_cfg_sha),
        comparison_A_ts1_minus_B_ts2=(compare_groups(t1, e1, t2, e2, horizon) if (t1 and t2) else None),
        mechanism=dict(ts1=mech(ts1_rows, 1), ts2=mech(ts2_rows, 2)),
        sensitivity_km_with_dt_clipped_censoring=dict(
            ts1_rmst=round(r1s, 4), ts2_rmst=round(r2s, 4), diff_ts1_minus_ts2=round(r1s - r2s, 4)),
        all_slots=all_slots,
    )
    if extra:
        summary.update(extra)
    with (out_dir / "summary.json").open("x", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    if summary["comparison_A_ts1_minus_B_ts2"] is not None:
        (out_dir / "report.md").write_text(build_report(summary), encoding="utf-8")
    return summary


def orchestrate(out_dir, horizon):
    out_dir = Path(out_dir)
    if out_dir.exists():
        ad.check(out_dir.is_dir() and all(p.name == "run.log" for p in out_dir.iterdir()),
                 "refusing to overwrite non-empty directory: " + str(out_dir))
    out_dir.mkdir(parents=True, exist_ok=True)

    cfg_path = Path(ad.t.d.CONFIG)
    orig_cfg_bytes = cfg_path.read_bytes()
    orig_cfg_sha = sha256_bytes(orig_cfg_bytes)
    expected_cfg = ad.read(ad.FROZEN / "setup.json")["cfg"]
    ad.check(orig_cfg_sha == expected_cfg, "cfg hash differs from frozen setup before starting")
    model_sha = ad.DIGEST
    ad.check(ad.sha(ad.MODEL) == model_sha, "model sha mismatch")

    env = dict(os.environ)
    env["PYTHONPATH"] = f"{ROOT / 'python'};{ROOT}"

    orch_error = None
    final_restore_error = None
    try:
        # Block 0: ts=2 in the CURRENT already-running game (no restart)
        blocks = [(0, 2, False), (1, 1, True), (2, 2, True), (3, 1, True)]
        for bid, ts, need_restart in blocks:
            print(f"=== Starting Block {bid} (ts={ts}) restart={need_restart} ===", flush=True)
            if need_restart:
                restart_game_with_ts(orig_cfg_bytes, ts, cfg_path, out_dir / f"boot_block_{bid}")
            bdir = out_dir / f"block_{bid}_ts{ts}"
            bdir.mkdir(parents=True, exist_ok=False)
            cmd = [sys.executable, "-B", str(Path(__file__).resolve()), "--mode", "block",
                   "--out", str(bdir), "--ts", str(ts), "--slots", "4", "--horizon", str(horizon)]
            t_b = time.monotonic()
            log_p = bdir / "block.log"
            with log_p.open("w", encoding="utf-8") as lf:
                proc = subprocess.run(cmd, cwd=str(ROOT), env=env, stdout=lf, stderr=subprocess.STDOUT, timeout=3600)
                code = proc.returncode
                lf.write(f"\nBLOCK_EXIT={code}\n")
            print(f"Block {bid} finished code={code} wall_s={round(time.monotonic()-t_b,1)}", flush=True)
    except Exception as exc:
        import traceback
        orch_error = traceback.format_exc()
        print(orch_error, flush=True)
    finally:
        # Always restore byte-identical cfg and restart game into clean timescale=2 paused fixed arena.
        try:
            restart_game_with_ts(orig_cfg_bytes, 2, cfg_path, out_dir / "final_boot_ts2")
            # now write exact original cfg bytes (Timescale=2, AutoBoot=false) while game runs (AutoBoot read only at Awake)
            cfg_path.write_bytes(orig_cfg_bytes)
        except Exception as exc:
            import traceback
            final_restore_error = traceback.format_exc()
            print("FINAL RESTORE ERROR:", final_restore_error, flush=True)
            try:
                cfg_path.write_bytes(orig_cfg_bytes)
            except Exception:
                pass

    summary = aggregate_and_write(out_dir, horizon, orig_cfg_sha, model_sha,
                                  extra=dict(orchestrator_error=orch_error, final_restore_error=final_restore_error))
    print(json.dumps(dict(acceptance_ok=summary["acceptance_ok"],
                          comparison=summary["comparison_A_ts1_minus_B_ts2"],
                          mechanism=summary["mechanism"],
                          cfg_restored_exact=summary["cfg_restored_exact"],
                          model_unchanged=summary["model_unchanged"]), ensure_ascii=False), flush=True)


def mech_summary(rows):
    lat_n_sum = sum(r["ts_check"]["latency_ms"]["n"] for r in rows)
    lat_mean = sum(r["ts_check"]["latency_ms"]["mean"] * r["ts_check"]["latency_ms"]["n"] for r in rows) / max(1, lat_n_sum)
    p90_med = statistics.median(r["ts_check"]["latency_ms"]["p90"] for r in rows) if rows else None
    p99_med = statistics.median(r["ts_check"]["latency_ms"]["p99"] for r in rows) if rows else None
    ob_w = sum(r["ts_check"]["latency_ms"]["over_budget_pct"] * r["ts_check"]["latency_ms"]["n"] for r in rows) / max(1, lat_n_sum)
    o33_w = sum(r["ts_check"]["latency_ms"]["over_33ms_pct"] * r["ts_check"]["latency_ms"]["n"] for r in rows) / max(1, lat_n_sum)
    tot_sec = sum(r["seconds"] for r in rows)
    tot_dmg = sum(r["damage"] for r in rows)
    return dict(
        n=len(rows),
        lat_mean=round(lat_mean, 2),
        lat_p90=round(p90_med, 2) if p90_med is not None else None,
        lat_p99=round(p99_med, 2) if p99_med is not None else None,
        over_budget_pct=round(ob_w, 2), over_33ms_pct=round(o33_w, 2),
        hp_loss_per_min=round(60.0 * tot_dmg / max(1e-9, tot_sec), 3),
        loss_enemy_bullet=sum(r["loss_enemy_bullet"] for r in rows),
        loss_trap_bullet=sum(r["loss_trap_bullet"] for r in rows),
        dt_clipped_isolations=sum(1 for r in rows for x in r["isolated_attempts"] if x["dt_clipped"]),
    )


# ---------------------------------------------------------------------------
# Supplement ts=1 session with foreground protection and pre-action env-pause handling
# ---------------------------------------------------------------------------

def ensure_game_front_and_size(client_w=1600, client_h=1200):
    import ctypes
    u = ctypes.windll.user32
    k = ctypes.windll.kernel32
    u.FindWindowW.restype = ctypes.c_void_p
    hwnd = u.FindWindowW(None, GAME_TITLE)
    if not hwnd:
        raise RuntimeError("game window not found")
    hp = ctypes.c_void_p(hwnd)
    fg = u.GetForegroundWindow()
    fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
    my_tid = k.GetCurrentThreadId()
    if fg_tid and fg_tid != my_tid:
        u.AttachThreadInput(my_tid, fg_tid, True)
    try:
        u.ShowWindow(hp, 9)  # SW_RESTORE
        u.BringWindowToTop(hp)
        u.SetForegroundWindow(hp)
    finally:
        if fg_tid and fg_tid != my_tid:
            u.AttachThreadInput(my_tid, fg_tid, False)
    time.sleep(0.3)
    class RECT(ctypes.Structure):
        _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long), ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
    cr, wr = RECT(), RECT()
    u.GetClientRect(hp, ctypes.byref(cr))
    u.GetWindowRect(hp, ctypes.byref(wr))
    bw = (wr.right - wr.left) - cr.right
    bh = (wr.bottom - wr.top) - cr.bottom
    w_out, h_out = client_w + bw, client_h + bh
    x = max(0, (u.GetSystemMetrics(0) - w_out) // 2)
    y = max(0, (u.GetSystemMetrics(1) - h_out) // 2)
    # SWP_NOZORDER only (keep foreground)
    u.SetWindowPos(hp, None, x, y, w_out, h_out, 0x0004)
    time.sleep(0.3)
    return bool(u.GetForegroundWindow() == hwnd)


def click_pause_continue_once():
    import ctypes
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    hwnd = u.FindWindowW(None, GAME_TITLE)
    hp = ctypes.c_void_p(hwnd)
    class RECT(ctypes.Structure):
        _fields_ = [('left', ctypes.c_long), ('top', ctypes.c_long), ('right', ctypes.c_long), ('bottom', ctypes.c_long)]
    r = RECT()
    u.GetClientRect(hp, ctypes.byref(r))
    pt = (ctypes.c_long * 2)(0, 0)
    u.ClientToScreen(hp, pt)
    cx, cy = pt[0] + int(r.right * 0.5), pt[1] + int(r.bottom * 0.36)
    u.SetCursorPos(cx, cy)
    time.sleep(0.12)
    u.mouse_event(0x0002, 0, 0, 0, 0)
    time.sleep(0.05)
    u.mouse_event(0x0004, 0, 0, 0, 0)
    time.sleep(0.8)
    u.SetCursorPos(4, 4)  # park mouse off game controls


def recover_unpaused_clean(net, tag_dir):
    tag_dir = Path(tag_dir)
    ensure_game_front_and_size()
    try:
        return safe_restore(net, tag_dir / "r0")
    except Exception as e1:
        print(f"clean restore r0 failed ({type(e1).__name__}), clicking Continue once and retrying", flush=True)
        click_pause_continue_once()
        ensure_game_front_and_size()
        return safe_restore(net, tag_dir / "r1")


def launch_and_wait_ready(timeout_s=240):
    log_path = Path("D:/steam/steamapps/common/Enter the Gungeon/BepInEx/LogOutput.log")
    t_launch = time.time()
    os.startfile(STEAM_URI)
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if list_etg_pids() and log_path.exists():
            try:
                if log_path.stat().st_mtime >= t_launch - 5:
                    txt = log_path.read_text(encoding="utf-8", errors="replace")
                    if "EtgGym 0.1.0 loaded" in txt and "[BOOT] READY" in txt:
                        time.sleep(4.0)
                        return True
            except OSError:
                pass
        time.sleep(2.0)
    raise RuntimeError("boot timed out waiting for [BOOT] READY")


def run_supplement_ts1(out_dir, horizon=240.0, target_n=8, primary_dir=None):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    cfg_path = Path(ad.t.d.CONFIG)
    orig_cfg_bytes = cfg_path.read_bytes()
    orig_cfg_sha = sha256_bytes(orig_cfg_bytes)
    expected_cfg = ad.read(ad.FROZEN / "setup.json")["cfg"]
    ad.check(orig_cfg_sha == expected_cfg, "cfg not original before supplement")
    ad.check(ad.sha(ad.t.d.DLL) == ad.PLUGIN and ad.sha(ad.MODEL) == ad.DIGEST, "DLL or model drift")

    torch.set_num_threads(1)
    net = ad.load_policy()
    item = ad.plan()[-1]
    target_rows = []
    attempted_homes = []
    env_aborted = []
    orch_error = None
    final_restore_error = None
    slots_dir = out_dir / "slots"

    try:
        # Boot into clean ts=1 session (up to 4 full boot attempts until pre-flight restore passes)
        booted = False
        for bt in range(4):
            close_game()
            cfg_path.write_bytes(patch_cfg_bytes(orig_cfg_bytes, 1, True))
            launch_and_wait_ready()
            try:
                seq = recover_unpaused_clean(net, out_dir / f"boot_try_{bt}")
                print(f"ts=1 clean session booted on try {bt}, restore seq={seq}", flush=True)
                booted = True
                break
            except Exception as exc:
                print(f"ts=1 boot pre-flight restore failed on try {bt}: {exc!r}", flush=True)
        if not booted:
            raise RuntimeError("could not establish clean unpaused timescale=1 session after 4 boot tries")

        for j in range(target_n):
            filled = None
            for env_att in range(3):
                fg_lost_before = ensure_game_front_and_size()
                hname = f"slot_{j:02d}" if env_att == 0 else f"slot_{j:02d}_env{env_att}"
                home = slots_dir / hname
                res = execute_slot(net, home, item, 1, horizon, j)
                res["fg_lost_recovered_before_slot"] = fg_lost_before
                with (home / "slot_foreground_flag.json").open("x", encoding="utf-8") as f:
                    json.dump(dict(fg_lost_recovered_before_slot=fg_lost_before), f)
                attempted_homes.append(dict(home_name=hname, target_slot=j, result=res))
                if res["valid"]:
                    filled = res
                    break
                # invalid slot: only allow retry for target j if ZERO gameplay action packets were sent
                if zero_gameplay_packets(home):
                    env_aborted.append(dict(home_name=hname, target_slot=j,
                                            error_tail=res.get("error_tail"), reason="zero_gameplay_packets_env_pause"))
                    print(f"slot {j} attempt env_att={env_att} aborted BEFORE any gameplay action (env pause); recovering and retrying", flush=True)
                    try:
                        recover_unpaused_clean(net, out_dir / f"env_recover_j{j}_e{env_att}")
                    except Exception as rexc:
                        print(f"env recovery restore failed (will continue): {rexc!r}", flush=True)
                    continue
                # post-action failure must NOT be retried for cherry-picking
                print(f"slot {j} failed AFTER gameplay started; keeping invalid slot without replacement (no cherry-pick)", flush=True)
                try:
                    recover_unpaused_clean(net, out_dir / f"postfail_restore_j{j}_e{env_att}")
                except Exception as rexc:
                    print(f"post-fail restore failed: {rexc!r}", flush=True)
                break
            target_rows.append(filled)
    except Exception:
        orch_error = traceback_str()
    finally:
        try:
            close_game()
            cfg_path.write_bytes(patch_cfg_bytes(orig_cfg_bytes, 2, True))
            launch_and_wait_ready()
            recover_unpaused_clean(net, out_dir / "final_boot_ts2")
            cfg_path.write_bytes(orig_cfg_bytes)
            ensure_game_front_and_size()
        except Exception:
            final_restore_error = traceback_str()
            try:
                cfg_path.write_bytes(orig_cfg_bytes)
            except Exception:
                pass

    # Collect ts=2 valid rows from the primary run blocks 0 & 2
    primary_dir = Path(primary_dir)
    ts2_rows = []
    for bid, ts in [(0, 2), (2, 2)]:
        bdir = primary_dir / f"block_{bid}_ts{ts}"
        for j in range(4):
            p = bdir / f"slot_{j:02d}" / "slot_result.json"
            if p.exists():
                r = json.loads(p.read_text(encoding="utf-8"))
                r["block_id"] = bid
                if r.get("valid"):
                    ts2_rows.append(r)
    ts1_rows = [r for r in target_rows if r is not None and r.get("valid")]
    t1, e1 = [r["seconds"] for r in ts1_rows], [1 if r["death"] else 0 for r in ts1_rows]
    t2, e2 = [r["seconds"] for r in ts2_rows], [1 if r["death"] else 0 for r in ts2_rows]

    sens_t1 = list(t1) + [x for r in ts1_rows for x in r["isolated_dt_clipped_prefixes_s"]]
    sens_e1 = list(e1) + [0] * sum(len(r["isolated_dt_clipped_prefixes_s"]) for r in ts1_rows)
    sens_t2 = list(t2) + [x for r in ts2_rows for x in r["isolated_dt_clipped_prefixes_s"]]
    sens_e2 = list(e2) + [0] * sum(len(r["isolated_dt_clipped_prefixes_s"]) for r in ts2_rows)
    r1s = restricted_mean_survival(kaplan_meier(sens_t1, sens_e1), horizon)
    r2s = restricted_mean_survival(kaplan_meier(sens_t2, sens_e2), horizon)

    summary = dict(
        version="adr220_timescale_survival_combined_v1",
        supplement_dir=str(out_dir), primary_dir=str(primary_dir), horizon=horizon,
        item=item, model=str(ad.MODEL), model_sha=ad.DIGEST,
        model_unchanged=(ad.sha(ad.MODEL) == ad.DIGEST),
        cfg_restored_exact=(sha256_bytes(cfg_path.read_bytes()) == orig_cfg_sha == expected_cfg),
        orig_cfg_sha256=orig_cfg_sha,
        valid_n=dict(ts1=len(ts1_rows), ts2=len(ts2_rows)),
        acceptance_ok=(len(ts1_rows) >= 6 and len(ts2_rows) >= 6
                       and ad.sha(ad.MODEL) == ad.DIGEST
                       and sha256_bytes(cfg_path.read_bytes()) == expected_cfg),
        comparison_A_ts1_minus_B_ts2=(compare_groups(t1, e1, t2, e2, horizon, seed=20261228, n_boot=10000) if (t1 and t2) else None),
        mechanism=dict(ts1=mech_summary(ts1_rows), ts2=mech_summary(ts2_rows)),
        sensitivity_km_with_dt_clipped_censoring=dict(
            ts1_rmst=round(r1s, 4), ts2_rmst=round(r2s, 4), diff_ts1_minus_ts2=round(r1s - r2s, 4)),
        ts1_valid_rows=ts1_rows, ts2_valid_rows=ts2_rows,
        env_aborted_zero_action_homes=env_aborted,
        excluded_primary_blocks_note=dict(
            block_1_ts1="4 slots aborted by external focus-loss pause (09:28:10 focus=False -> paused=True fg=WorkBuddy); raw dirs retained in primary_dir, excluded from gameplay sample",
            block_3_ts1="0 gameplay episodes started; boot pre-flight restore failed with reset timeout / pause unconfirmed; raw dirs retained",
            ts1_valid_composition="all valid ts=1 episodes come from this supplement single session",
            ts2_valid_composition="8 valid ts=2 episodes from primary run Block 0 (slots 0-3) and Block 2 (slots 0-3)",
        ),
        post_action_invalid_targets=[i for i, r in enumerate(target_rows) if r is None],
        attempted_homes=attempted_homes,
        orchestrator_error=orch_error, final_restore_error=final_restore_error,
    )
    with (out_dir / "combined_summary.json").open("x", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    if summary["comparison_A_ts1_minus_B_ts2"] is not None:
        with (out_dir / "combined_report.md").open("x", encoding="utf-8") as f:
            f.write(render_combined_md(summary))
    print(json.dumps(dict(acceptance_ok=summary["acceptance_ok"], valid_n=summary["valid_n"],
                          comparison=summary["comparison_A_ts1_minus_B_ts2"],
                          mechanism=summary["mechanism"], cfg_restored_exact=summary["cfg_restored_exact"]), ensure_ascii=False), flush=True)
    return summary


def render_combined_md(s):
    c = s["comparison_A_ts1_minus_B_ts2"]
    ga, gb = c["group_A"], c["group_B"]
    L = [
        "# ADR-220 高压弹幕生存：1 倍速 vs 2 倍速合并对照结果\n",
        f"- 合并目录：`{s['supplement_dir']}`；ts=2 来源目录：`{s['primary_dir']}`",
        f"- 权重未变：`{s['model_unchanged']}`；配置逐字节恢复：`{s['cfg_restored_exact']}`。",
        f"- 有效局数：ts=1 **{s['valid_n']['ts1']}** 局、ts=2 **{s['valid_n']['ts2']}** 局（硬门槛每组 >=6）。\n",
        "## 1. 生存曲线核心指标\n",
        "| 指标 | ts=1（66.7ms 预算） | ts=2（33.3ms 预算） | 差值 (ts1 - ts2) |",
        "|---|---:|---:|---:|",
        f"| RMST(0–240s)（游戏秒） | {ga['rmst']:.2f} | {gb['rmst']:.2f} | {c['rmst_diff_A_minus_B']:+.2f} |",
        f"| KM 中位生存时间（游戏秒） | {ga['median']} | {gb['median']} | — |",
        f"| 满 240s 未死局数 | {ga['censored']} | {gb['censored']} | — |",
    ]
    for t_mark in (30, 60, 120, 180, 240):
        L.append(f"| {t_mark}s 生存率 S({t_mark}) | {ga['km'][str(t_mark)]:.3f} | {gb['km'][str(t_mark)]:.3f} | {ga['km'][str(t_mark)]-gb['km'][str(t_mark)]:+.3f} |")
    L += [
        "",
        f"- RMST 差值 bootstrap 95% CI：`{c['rmst_diff_95ci']}`，置换 p = `{c['rmst_diff_perm_p']}`。",
        f"- log-rank χ² = `{c['logrank_chi2']}`，p = `{c['logrank_p']}`（置换 p = `{c['logrank_perm_p']}`）。",
        "",
        "## 2. 机制指标（延迟预算与致伤来源）\n",
        "| 指标 | ts=1 | ts=2 |",
        "|---|---:|---:|",
    ]
    for k, label in [("lat_mean", "动作延迟均值 ms"), ("lat_p90", "各局延迟 p90 的中位数 ms"), ("lat_p99", "各局延迟 p99 的中位数 ms"),
                     ("over_budget_pct", "超各自单拍预算 %"), ("over_33ms_pct", "超 33.3ms %"),
                     ("hp_loss_per_min", "每 60 游戏秒平均掉血（心）"), ("loss_enemy_bullet", "敌弹致伤合计"),
                     ("loss_trap_bullet", "陷阱弹致伤合计"), ("dt_clipped_isolations", "时钟跳变隔离次数")]:
        L.append(f"| {label} | {s['mechanism']['ts1'][k]} | {s['mechanism']['ts2'][k]} |")
    sens = s["sensitivity_km_with_dt_clipped_censoring"]
    L += [
        "",
        f"敏感性 KM（并入时钟隔离前缀删失）：ts=1 RMST {sens['ts1_rmst']:.2f} vs ts=2 RMST {sens['ts2_rmst']:.2f}（差 {sens['diff_ts1_minus_ts2']:+.2f}）。",
        "",
        "## 3. 排除与未发生游戏局的环境故障披露（防挑样本）\n",
        f"- {s['excluded_primary_blocks_note']['block_1_ts1']}",
        f"- {s['excluded_primary_blocks_note']['block_3_ts1']}",
        f"- 补跑期间“零游戏动作即因外部暂停中断”的 home 数：{len(s['env_aborted_zero_action_homes'])}（详情见 `combined_summary.json` 的 `env_aborted_zero_action_homes`）。",
        f"- 补跑中游戏已开始后失败而不予替换的目标 slot 索引：`{s['post_action_invalid_targets']}`（空列表表示所有有效局均一次通过或仅排除了开局前环境暂停）。",
        "",
        "## 4. 逐局明细\n",
        "| 组别 | 存活游戏秒 | 死亡? | 掉血 | 敌弹伤 | 陷阱伤 | p90延迟ms | 满240s? |",
        "|---|---:|---|---:|---:|---:|---:|---|",
    ]
    for r in s["ts1_valid_rows"]:
        L.append(f"| ts=1 | {r['seconds']:.2f} | {r['death']} | {r['damage']} | {r['loss_enemy_bullet']} | {r['loss_trap_bullet']} | {r['ts_check']['latency_ms']['p90']} | {r['censored']} |")
    for r in s["ts2_valid_rows"]:
        L.append(f"| ts=2 | {r['seconds']:.2f} | {r['death']} | {r['damage']} | {r['loss_enemy_bullet']} | {r['loss_trap_bullet']} | {r['ts_check']['latency_ms']['p90']} | {r['censored']} |")
    L.append("")
    return "\n".join(L)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--mode", choices=["block", "orchestrate", "supplement_ts1"], default="orchestrate")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--ts", type=int, default=0)
    p.add_argument("--slots", type=int, default=4)
    p.add_argument("--horizon", type=float, default=240.0)
    p.add_argument("--primary-dir", type=Path, default=None)
    args = p.parse_args()
    if args.mode == "supplement_ts1":
        ad.check(args.primary_dir is not None, "--primary-dir required for supplement_ts1")
        s = run_supplement_ts1(args.out, args.horizon, 8, args.primary_dir)
        sys.exit(0 if s["acceptance_ok"] and s["final_restore_error"] is None else 1)
    if args.mode == "block":
        res = run_block(args.out, args.ts, args.slots, args.horizon)
        n_ok = sum(1 for r in res if r["valid"])
        print(f"block complete: {n_ok}/{len(res)} valid slots", flush=True)
        sys.exit(0 if n_ok >= len(res) else 2)
    orchestrate(args.out, args.horizon)


if __name__ == "__main__":
    main()
