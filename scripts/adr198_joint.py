"""ADR-198. Frozen offline sensitivity and measured roll destinations."""
import argparse
import json
from pathlib import Path

import numpy as np
import torch

from etg_gym.attack_obs import AttackPPO, FIELDS, SLOTS
from etg_gym.course_survival import OFFSETS, TIMES_ALL, Survival, project
from etg_gym.mpc import PILOT_HIGH, PILOT_LOW
from scripts import adr198_injury_review as old
from scripts.adr198_stop import REVIEW, check

MODES = ("original", "gun", "sweep", "late_body")


def point(item):
    return np.array([item["x"], item["y"]])


def body(raw):
    return min(float(np.linalg.norm(point(raw["player"]) - point(e))) for e in raw["room"]["enemies"])


def near_gun(raw):
    return any(g and g["prefire"] is True and np.linalg.norm(point(raw["player"]) - point(g)) < 2
               for e in raw["room"]["enemies"] if (g := e["gun"]))


def endpoints(raw):
    room = raw["room"]
    base = np.array([room["base_x"], room["base_y"]])
    path = base + np.clip(point(raw["player"]) - base + OFFSETS[9:, 20], PILOT_LOW, PILOT_HIGH)
    enemies = np.stack([point(e) + TIMES_ALL[20] * np.array([e["vx"], e["vy"]])
                        for e in room["enemies"]])
    return path, np.linalg.norm(path[:, None] - enemies, axis=-1).min(axis=1)


def change_input(x, mode):
    if mode == "original":
        return x
    y = x.clone()
    if mode == "gun":
        y[:, :, -SLOTS * len(FIELDS):] = 0
    else:
        col = {"sweep": 5, "late_body": 6}[mode]
        y[:, :, col] = x[:, 0:1, col]
    return y


def choices(logits, buttons):
    scores = logits.clone()
    scores[buttons, 9:] = -torch.inf
    return scores.argmax(1).tolist(), (9 + logits[:, 9:].argmax(1)).tolist()


def evaluate(net, rows, packed):
    for start in range(0, len(rows), 256):
        batch = rows[start:start+256]
        x = torch.cat(packed[start:start+256])
        buttons = torch.tensor([bool(r["button"]) for r in batch])
        for mode in MODES:
            scores = net(change_input(x, mode))[0]
            best, direction = choices(scores, buttons)
            for idx, (r, a, d) in enumerate(zip(batch, best, direction)):
                if mode == "original":
                    check(a == r["action"], f"argmax mismatch {r['seq']}")
                r[mode] = a
                if r["action"] >= 9:
                    r[mode + "_roll"] = d
                    if mode == "original":
                        r["roll_scores"] = scores[idx, 9:].tolist()


def roll_row(raw, land, event, row, events):
    a = row["action"]
    check(not row["button"] and event["start"] == raw["time"] and event["dir"] == a-8,
          "wrong launch or button")
    check(event["complete"] and land["time"] == event["land"] and not land["player"]["rolling"],
          "missing landing or follow-up")
    path, centers = endpoints(raw)
    pg = old.path_geometry(raw)
    safe = old.summarize_paths(pg, a, row["button"])["executable_safe_actions"]
    pr = pg["_pr"]
    hits = [h for h in events if raw["time"] < h["t"] <= land["time"] + .2 + 1e-8]
    check(bool(hits) == event["hit"], "hit mismatch")
    k = a - 9
    return dict(**row, land_seq=land["seq"], duration=land["time"]-raw["time"],
                predicted_xy=path[k].tolist(), actual_xy=point(land["player"]).tolist(),
                position_error=float(np.linalg.norm(point(land["player"]) - path[k])),
                predicted_center=float(centers[k]), actual_center=body(land),
                all_centers=centers.tolist(), land_gun=near_gun(land),
                shot_or_body=pr["unsafe"][k], swept_contact=pr["collision"][k],
                geom=pg["geom"][a, 3:9].tolist(), safe=safe, chosen_ok=a in safe,
                roll_geom=pg["geom"][9:, 3:9].tolist(),
                alt_rolls=[d for d in safe if d >= 9 and d != a],
                alt_nonroll=[d for d in safe if d < 9],
                crossed=event["crossed"], contact=event["contact"], hit=event["hit"],
                clean=old.clean_landing(event), hit_seq=[h["seq"] for h in hits],
                after_land=any(h["t"] > land["time"] for h in hits))


def sensitivity(rows):
    launches = [r for r in rows if r["action"] >= 9]
    return dict(n=len(rows), rolls=len(launches),
                no_longer_roll={m:sum(r[m] < 9 for r in launches) for m in MODES[1:]},
                changed={m:sum(r[m] != r["action"] for r in rows) for m in MODES[1:]},
                direction_changed={m:sum(r[m+"_roll"] != r["action"] for r in launches) for m in MODES[1:]})


def roll_stats(rows):
    def count(key):
        return sum(bool(r[key]) for r in rows)

    return dict(**sensitivity(rows), clean=count("clean"), hit=count("hit"),
                contact=count("contact"), after_land=count("after_land"),
                prefire_near=sum(r["near_gun"] for r in rows), land_gun=count("land_gun"),
                predicted_near=sum(r["predicted_center"] < 2 for r in rows),
                actual_near=sum(r["actual_center"] < 2 for r in rows),
                missed=sum(r["actual_center"] < 2 <= r["predicted_center"] for r in rows),
                false_alarm=sum(r["predicted_center"] < 2 <= r["actual_center"] for r in rows),
                chosen_ok=count("chosen_ok"), alt_rolls=count("alt_rolls"), alt_nonroll=count("alt_nonroll"),
                swept_contact=count("swept_contact"), crossed=count("crossed"))


def quantiles(values):
    return np.percentile(values, [50, 90, 100]).tolist()


@torch.inference_mode()
def run(out):
    out.mkdir(parents=True, exist_ok=False)
    hashes = old.read_json(Path("artifacts/adr198_stop/check02/hashes.json"))
    hashes[str(Path(__file__))] = old.sha256_file(Path(__file__))
    for code in ("scripts/adr190_audit.py", "scripts/adr176_action_audit.py"):
        hashes[code] = old.sha256_file(Path(code))

    def verify():
        for p, s in hashes.items():
            check(old.sha256_file(Path(p)) == s, f"hash mismatch {p}")

    verify()
    torch.set_num_threads(1)
    net = AttackPPO(Survival()).eval().requires_grad_(False)
    net.load_state_dict(torch.load(old.FROZEN_COPY, weights_only=True, map_location="cpu")["net"])
    injuries = old.read_json(REVIEW / "injuries.json")
    damage = {(r["group"], r["episode"], r["hit_seq"]):r["global_id"] for r in injuries}
    all_rows, rolls, seen = [], [], set()
    for group, _, n in old.GROUPS:
        for i in range(n):
            home = old.ROOT / group / f"{i:02}"
            acc = old.read_json(home / "accepted.json")
            folder = home / str(acc["attempt"])
            if "waves" in acc["row"]:
                log = folder / "plugin.log"
                hashes[str(log)] = old.sha256_file(log)
            audit = old.audit(home)
            trace = old.read_json(folder / "live.json")["trace"]
            with (folder / "wire.jsonl").open(encoding="utf8") as f:
                frames = [o["raw"] for line in f if (o := json.loads(line))["kind"] == "recv"
                          and audit["first"] <= o["raw"]["seq"] <= audit["last"]]
            locks = old.reconstruct_lock_button(audit["first"], frames, trace)
            by_time = {r["time"]: r for r in frames}
            launches = {o["seq"]-1:o for o in audit["events"]}
            rows, packed = [], []
            for j, (_, a, _, choice) in enumerate(trace):
                if choice is None:
                    continue
                raw = frames[j]
                ctx, geom = project(raw, red_count=3)
                packed.append(net.pack(raw, ctx, geom))
                rows.append(dict(group=group, episode=i+1, seq=raw["seq"], action=a,
                                 button=locks[j]["button"], center=body(raw), near_gun=near_gun(raw)))
            evaluate(net, rows, packed)
            all_rows.extend(rows)
            for h in audit["losses"]:
                seen.add((group, i+1, h["seq"]))
            for r in rows:
                if r["action"] < 9:
                    continue
                ev = launches.pop(r["seq"])
                raw = frames[r["seq"] - audit["first"]]
                rr = roll_row(raw, by_time[ev["land"]], ev, r, audit["losses"])
                rr["hit_ids"] = [damage[group, i+1, seq] for seq in rr["hit_seq"]]
                rolls.append(rr)
            check(not launches, "missing roll")
    check(len(all_rows) == 18391 and len(rolls) == 187 and seen == set(damage) and len(seen) == 27,
          "wrong audit population")
    decisions = {(r["group"], r["episode"], r["seq"]):r for r in all_rows}
    last = [dict(**decisions[h["group"], h["episode"], h["last_free"]["seq"]],
                 id=h["global_id"], source=h["source"]) for h in injuries]
    report = dict(free=sensitivity(all_rows),
                  near=sensitivity([r for r in all_rows if r["center"] < 2]),
                  prefire=sensitivity([r for r in all_rows if r["near_gun"]]),
                  injury=sensitivity(last), rolls=roll_stats(rolls),
                  hit=roll_stats([r for r in rolls if r["hit"]]),
                  clean=roll_stats([r for r in rolls if r["clean"]]),
                  near_landing=roll_stats([r for r in rolls if r["actual_center"] < 2]),
                  groups={g:roll_stats([r for r in rolls if r["group"] == g]) for g, _, _ in old.GROUPS},
                  duration=quantiles([r["duration"] for r in rolls]),
                  position_error=quantiles([r["position_error"] for r in rolls]),
                  center_error=quantiles([abs(r["predicted_center"]-r["actual_center"]) for r in rolls]))
    verify()
    for name, obj in (("summary", report), ("rolls", rolls), ("last", last), ("hashes", hashes)):
        old.write_new_json(out / f"{name}.json", obj)
    print(report["free"], report["rolls"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    run(parser.parse_args().out)
