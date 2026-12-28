"""Read-only stop diagnostics on the 23 accepted ADR-196 evaluation episodes."""
import argparse
from collections import Counter
from pathlib import Path

import numpy as np
import torch

from etg_gym.attack_obs import AttackPPO, FIELDS, SLOTS
from etg_gym.course_survival import OFFSETS, TIMES_ALL, Survival, project
from etg_gym.mpc import PILOT_HIGH, PILOT_LOW, RADIUS
from scripts import adr198_injury_review as prior

REVIEW = Path("artifacts/adr198_injury_review/review_20261227_173122")
EPS = 1e-5
STEPS = (4, 8)
check = prior.check


def distances(raw):
    """Never consume a receipt or later action here. Gun origins held fixed as in v1."""
    room, p = raw["room"], raw["player"]
    pos = np.array([p["x"], p["y"]])
    base = np.array([room["base_x"], room["base_y"]])
    path = base + np.clip(pos - base + OFFSETS[:, STEPS], PILOT_LOW, PILOT_HIGH)
    enemies = room["enemies"]
    xy = np.array([[e["x"], e["y"]] for e in enemies])
    v = np.array([[e["vx"], e["vy"]] for e in enemies])
    radii = np.array([e["radius"] for e in enemies]) + RADIUS
    centers = np.linalg.norm(xy - pos, axis=-1)
    future = xy + TIMES_ALL[list(STEPS), None, None] * v
    end = (np.linalg.norm(path[:, :, None] - future, axis=-1) - radii).min(axis=-1)
    now = float((centers - radii).min())
    guns = [e["gun"] for e in enemies]
    pre = [i for i, g in enumerate(guns) if g and g["prefire"] is True]
    muzzle = np.array([[guns[i]["x"], guns[i]["y"]] for i in pre]).reshape(-1, 2)
    dist = np.linalg.norm(muzzle - pos, axis=-1)
    matched = [j for j, i in enumerate(pre) if centers[i] < prior.BODY_NEAR_DIST
               and dist[j] < prior.PREFIRE_NEAR_DIST]
    body = bool(centers.min() < prior.BODY_NEAR_DIST)
    windup = bool((dist < prior.PREFIRE_NEAR_DIST).any())
    info = dict(center=float(centers.min()), now=now, body=body, prefire=windup,
                muzzle=float(dist.min()) if pre else None, both=body and windup,
                same=bool(matched), cross=body and windup and not matched,
                sources=[enemies[pre[j]]["actor_id"] for j in matched],
                unknown=sum(g is None or g["prefire"] is None for g in guns))
    # Compare distance to the same set of threatening muzzles for every action.
    muzzle_end = None
    if matched:
        muzzle_end = np.linalg.norm(path[:, :, None] - muzzle[matched], axis=-1).min(axis=-1)
    return info, end, muzzle_end


def outcome(j, frames, trace, hits):
    """Separate observed trajectory, changed action, and right censoring."""
    start = frames[j]["time"]
    deadline = start + prior.STOP_WINDOW_S
    changed = False
    for k in range(j, len(trace)):
        changed |= trace[k][1] != 0 or trace[k][3] is None
        receipt = frames[k + 1]
        if receipt["time"] <= deadline + 1e-9 and receipt["seq"] in hits:
            return dict(result="changed_hit" if changed else "hit", hit=hits[receipt["seq"]],
                        lead=receipt["time"] - start)
        if receipt["time"] >= deadline - 1e-9:
            return dict(result="changed" if changed else "clean", hit=None)
    return dict(result="tail", hit=None)


def candidates(row, geom, end, muzzle_end, walks, rolls):
    """Compare clearance at common times. Keep swept and late margins separate."""
    row.update(stop_end=end[0].tolist(), stop_change=(end[0] - row["now"]).tolist(),
               stop_sweep=geom[0, 4:7].tolist(), safe_walk=walks, safe_roll=rolls)
    for key, actions in (("walk", walks), ("roll", rolls)):
        for name, d in (("now", end - row["now"]), ("stop", end - end[0])):
            row[f"{key}_{name}"] = (d[actions] > EPS).sum(axis=0).tolist()
        for name, col in (("near", 5), ("landing", 6)):
            row[f"{key}_{name}"] = int((geom[actions, col] > geom[0, col] + EPS).sum())
        if muzzle_end is not None:
            row[f"{key}_both"] = (((end > end[0] + EPS) &
                                    (muzzle_end > muzzle_end[0] + EPS))[actions]).sum(axis=0).tolist()
    if row["same"] or row.get("case"):
        row["end_by_action"] = end.tolist()
        if muzzle_end is not None:
            row["muzzle_by_action"] = muzzle_end.tolist()


@torch.inference_mode()
def score(net, raw, ctx, geom, button, action):
    x = net.pack(raw, ctx, geom)
    alt = x.clone()
    alt[:, :, 46:].reshape(1, 17, SLOTS, len(FIELDS))[:, :, :, FIELDS.index("prefire")] = 0.
    limit = 9 if button else 17
    logits, masked = [net(z)[0][0, :limit].double() for z in (x, alt)]
    check(int(logits.argmax()) == action, f"policy mismatch at {raw['seq']}")

    def margin(l):
        return float(l[0] - l[1:].max())

    return dict(p_stop=float(logits.softmax(0)[0]), margin=margin(logits),
                margin_effect=margin(logits) - margin(masked), masked_choice=int(masked.argmax()))


def segment_rows(rows):
    runs = []
    for r in rows:
        if (not runs or r["episode"] != runs[-1][-1]["episode"]
                or r["group"] != runs[-1][-1]["group"] or r["seq"] != runs[-1][-1]["seq"] + 1):
            runs.append([])
        runs[-1].append(r)
    return runs


def summarize(rows):
    runs = segment_rows(rows)
    hits = {r["hit"] for r in rows if r["hit"]}
    return dict(frames=len(rows), outcomes=dict(Counter(r["result"] for r in rows)),
                segments=len(runs), segments_hit=sum(any(r["hit"] for r in run) for run in runs),
                segments_clean=sum(any(r["result"] == "clean" for r in run)
                                   and not any(r["hit"] for r in run) for run in runs),
                unique_hits=sorted(hits), sustained_hits=sorted({r["hit"] for r in rows if r["result"] == "hit"}))


def compare(rows):
    result = {}
    for flag in ("all", "body", "prefire", "both", "cross", "same", "sweep_close",
                 "stop_close144", "stop_close289", "seen_bullet"):
        subset = rows if flag == "all" else [r for r in rows if r[flag]]
        result[flag] = summarize(subset)
    for flag in ("body", "prefire", "same"):
        subset = [r for r in rows if r[flag]]
        for metric in ("walk_stop", "walk_now", "walk_both") if flag == "same" else ("walk_stop", "walk_now"):
            for i, ms in enumerate((144, 289)):
                result[f"{flag}_{metric}{ms}"] = summarize([r for r in subset if r[metric][i]])
    return result


def inspect_frame(raw, button, action, case, net):
    row, end, muzzle_end = distances(raw)
    ctx, geom = project(raw, red_count=3)
    g = geom.numpy()
    # The three red enemies have the same radius. Convert the center cutoff to a surface gap.
    radii = {e["radius"] for e in raw["room"]["enemies"]}
    check(len(radii) == 1, "incomparable body radii")
    cutoff = prior.BODY_NEAR_DIST - radii.pop() - RADIUS
    row.update(seq=raw["seq"], action=action, case=case, button=button,
               invuln=raw["player"]["invuln"], seen_bullet=bool(g[0, 4] <= 0),
               sweep_close=bool(g[0, 5] < cutoff), stop_close144=bool(end[0, 0] < cutoff),
               stop_close289=bool(end[0, 1] < cutoff))
    if row["body"] or row["prefire"] or case:
        pg = prior.path_geometry(raw)
        walks = pg["walk_safe_dirs"]
        rolls = [] if button else pg["roll_safe_dirs_conservative"]
        row["stop_ok"] = pg["stop_safe_conservative"]
        candidates(row, g, end, muzzle_end, walks, rolls)
        row.update(score(net, raw, ctx, geom, button, action))
    return row


def matched_controls(rows):
    """Within the same uninterrupted run, pair the first warning with a prior clean start."""
    pairs = []
    for run_rows in segment_rows([r for r in rows if not r["invuln"]]):
        for i, warning in enumerate(run_rows):
            if not (warning["prefire"] and warning["result"] == "hit"):
                continue
            earlier = next((z for z in reversed(run_rows[:i]) if z["result"] == "clean"), None)
            pairs.append((earlier, warning))
            break
    return pairs


def first_warnings(stops):
    first = [run[0] for run in segment_rows([r for r in stops if r["prefire"] and not r["invuln"]])]
    summary = {}
    for outcome_name in sorted({r["result"] for r in first}):
        subset = [r for r in first if r["result"] == outcome_name]
        summary[outcome_name] = dict(count=len(subset), groups=dict(Counter(r["group"] for r in subset)),
                                     muzzle_range=[min(r["muzzle"] for r in subset), max(r["muzzle"] for r in subset)],
                                     seq=[r["seq"] for r in subset])
    return summary


def pair_report(rows, frames, locks, net):
    result = []
    for earlier, warning in matched_controls(rows):
        item = dict(id=warning["hit"], warning=warning["seq"], lead=warning["lead"],
                    control=earlier["seq"] if earlier else None)
        if earlier:
            endpoints = []
            for z in (earlier, warning):
                j = z["seq"] - frames[0]["seq"]
                raw = frames[j]
                ctx, geom = project(raw, red_count=3)
                z.update(score(net, raw, ctx, geom, locks[j]["button"], 0))
                endpoints.append(distances(raw)[1])
            item.update(center_delta=warning["center"] - earlier["center"],
                        max_endpoint_delta=float(np.abs(endpoints[1] - endpoints[0]).max()),
                        prefire=[earlier["prefire"], warning["prefire"]],
                        p_stop=[earlier["p_stop"], warning["p_stop"]])
        result.append(item)
    return result


def collect(net, injuries, hashes):
    import json

    stops, cases, episodes, pairs = [], [], [], []
    for group, _, n in prior.GROUPS:
        for i in range(n):
            home = prior.ROOT / group / f"{i:02}"
            acc = prior.read_json(home / "accepted.json")
            check(acc["model"] == prior.MODEL_SHA, "unexpected policy")
            folder = home / str(int(acc["attempt"]))
            wire = folder / "wire.jsonl"
            for path in (home / "accepted.json", wire, folder / "live.json"):
                check(str(path) in hashes, f"unverified {path}")
            a = acc["row"]
            trace = prior.read_json(folder / "live.json")["trace"]
            with wire.open(encoding="utf8") as f:
                frames = [o["raw"] for line in f if (o := json.loads(line))["kind"] == "recv"
                          and a["first"] <= o["raw"]["seq"] <= a["last"]]
            locks = prior.reconstruct_lock_button(a["first"], frames, trace)
            events = [r for r in injuries if (r["group"], r["episode"]) == (group, i+1)]
            losses = {v["seq"]: u["player"]["hp"] - v["player"]["hp"]
                      for u, v in zip(frames, frames[1:]) if u["player"]["hp"] > v["player"]["hp"]}
            check(losses == {r["hit_seq"]: r["amount"] for r in events}, "injury mismatch")
            hits = {r["hit_seq"]: r["global_id"] for r in events}
            misses = {r["last_free"]["seq"]: r["global_id"] for r in events
                      if r["subcategory"] == "chosen_predicted_safe"}
            episodes.append(dict(group=group, episode=i+1, attempt=acc["attempt"], steps=len(trace),
                                 locked=sum(l["locked"] for l in locks), hits=len(losses),
                                 loss=sum(losses.values())))
            start = len(stops)
            for j, (_, action, _, choice) in enumerate(trace):
                raw = frames[j]
                case = misses.get(raw["seq"])
                if choice is None or (action != 0 and not case):
                    continue
                row = inspect_frame(raw, locks[j]["button"], action, case, net)
                row.update(group=group, episode=i+1, time=raw["time"])
                row.update(outcome(j, frames, trace, hits))
                if case:
                    check(row["hit"] == case, "misaligned hit")
                    cases.append(row)
                if action == 0:
                    stops.append(row)
            pairs.extend(pair_report(stops[start:], frames, locks, net))
    return stops, cases, episodes, pairs


def run(out):
    out.mkdir(parents=True, exist_ok=False)
    manifest = prior.read_json(REVIEW / "manifest.json")
    files = {p: s for p, s in manifest["input_files_sha256"].items()
             if Path(p).name in {"accepted.json", "wire.jsonl", "live.json"}}
    check(len(files) == 69, "expected 23 accepted / live / wire triples")
    files.update(manifest["protected_code_sha256"])
    files[str(prior.FROZEN_COPY)] = prior.MODEL_SHA
    files[prior.__file__] = manifest["script"]
    for p in (REVIEW / "manifest.json", REVIEW / "injuries.json", Path(__file__)):
        files[str(p)] = prior.sha256_file(p)

    def verify():
        for p, s in files.items():
            check(prior.sha256_file(Path(p)) == s, f"hash mismatch {p}")

    verify()
    torch.set_num_threads(1)
    net = AttackPPO(Survival()).eval().requires_grad_(False)
    net.load_state_dict(torch.load(prior.FROZEN_COPY, weights_only=True, map_location="cpu")["net"])
    injuries = prior.read_json(REVIEW / "injuries.json")
    stops, cases, episodes, pairs = collect(net, injuries, files)
    totals = {k: sum(r[k] for r in episodes) for k in ("steps", "locked", "hits", "loss")}
    check(tuple(totals.values()) == (20156, 1765, 27, 13.5), "wrong inventory")
    check((len(stops), len(cases)) == (10823, 15), "wrong decision scope")
    groups = {g: compare([r for r in stops if r["group"] == g]) for g, _, _ in prior.GROUPS}
    same = [r for r in stops if r["same"]]
    segments = []
    for run_rows in segment_rows(same):
        r = run_rows[0]
        segments.append(dict(group=r["group"], episode=r["episode"], first=r["seq"],
                             last=run_rows[-1]["seq"], sources=sorted({s for x in run_rows for s in x["sources"]}),
                             first_result=r["result"], lead=r.get("lead"), **summarize(run_rows)))
    summary = dict(totals=totals, episodes=episodes, overall=compare(stops), groups=groups,
                   same_segments=segments, pairs=pairs, first_warnings=first_warnings(stops))
    verify()
    for name, obj in (("stops", stops), ("cases", cases), ("summary", summary), ("hashes", files)):
        prior.write_new_json(out / f"{name}.json", obj)
    print(totals, "stops", len(stops), "cases", len(cases), "same", summary["overall"]["same"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
