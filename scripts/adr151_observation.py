"""Offline input, policy and reward sensitivity checks for ADR-149."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import torch

from etg_gym.mpc import DIR, features
from etg_gym.roll_guide import bullet_roll_features, threat_bullets, cross_potential_factor
from etg_gym.roll_prediction import LOW, HIGH, DISTANCES, roll_features
from etg_gym.roll_credit_audit import audit_windows
from scripts.adr150_velocity import rp, scale_raw, xy
from scripts.adr151_physics import describe


SCALE = .6251555033354672  # ADR-150 due/train01, diagnostic only


def rebuild(raw, previous, age, clock, history):
    x = features(raw, previous, age)
    history.append(x)
    diff = [x-history[max(0, len(history)-1-lag)] for lag in (1, 3, 6)]
    return np.column_stack([x, *diff, np.full(9, clock, np.float32),
                            roll_features(raw), bullet_roll_features(raw)])


def changed_columns(original, trial):
    diff = np.abs(original-trial)
    return dict(frames=len(diff), changed=int((diff > 1e-6).any(axis=(1, 2)).sum()),
                per_column=(diff > 1e-6).any(axis=1).sum(axis=0).tolist(),
                maximum=diff.max(axis=(0, 1)).tolist())


@torch.no_grad()
def policy_audit(model, rows, trial, training):
    policy = model.policy
    x = torch.tensor(np.asarray([r["obs"] for r in rows[:-1]], np.float32))
    y = torch.tensor(np.asarray(trial[:-1], np.float32))
    actions = torch.tensor([r["action"] for r in rows[1:]])
    lock = torch.tensor([r["info"]["effective_move"] if r["raw"]["player"]["rolling"] else 0
                         for r in rows[:-1]])
    assert torch.equal(lock != 0, torch.tensor([r["info"]["roll_direction_locked"] for r in rows[1:]]))
    with policy.mixed(training), policy.locked(lock):
        v, lp, _ = policy.evaluate_actions(x, actions)
        v_err = float((v.flatten()-torch.tensor([r["value"] for r in rows[1:]])).abs().max())
        lp_err = float((lp-torch.tensor([r["logp"] for r in rows[1:]])).abs().max())
        assert lp_err < .001 and v_err < 1e-5
        a = policy.get_distribution(x).joint().flatten(1)
        b = policy.get_distribution(y).joint().flatten(1)
        tv = .5*(a-b).abs().sum(1)
        different = a.argmax(1) != b.argmax(1)
        assert not tv[lock != 0].any()
        dv = (v-policy.predict_values(y)).abs().flatten()
    result = dict(logp_err=lp_err, value_err=v_err)
    for name, mask in (("free", lock == 0), ("locked", lock != 0)):
        result[name] = dict(**changed_columns(x[mask].numpy(), y[mask].numpy()),
                            mode_changes=int(different[mask].sum()), tv_sum=float(tv[mask].sum()),
                            tv_over_10pct=int((tv[mask] > .1).sum()), value_abs_sum=float(dv[mask].sum()))
    return result


def event_audit(rows, cfg, training, values):
    effective = {w["step"] for w in audit_windows(rows) if w["clean"]}
    counts, starts = Counter(), []
    for i, row in enumerate(rows[1:], 1):
        info, raw = row["info"], row["raw"]
        if not info["roll_started"]:
            continue
        before = rows[i-1]["raw"]
        d = row["action"][0]
        ev = raw["events"]["roll"]
        old = set(threat_bullets(before))
        trial = set(threat_bullets(scale_raw(before, SCALE)))
        flag = bool(ev["threats"])
        counts["starts"] += 1
        counts["vulnerable"] += int(ev["vulnerable"])
        counts["vulnerable_disagreement"] += int(ev["vulnerable"] == before["player"]["invuln"])
        counts["plugin"] += int(flag)
        counts["nominal"] += int(bool(old))
        counts["scaled"] += int(bool(trial))
        counts["plugin_vs_nominal"] += int(flag != bool(old))
        counts["plugin_vs_scaled"] += int(flag != bool(trial))
        counts["changed_set"] += int(old != trial)
        counts["lost_all"] += int(bool(old) and not trial)
        counts["gained"] += int(not old and bool(trial))
        j = i
        while j < len(rows)-1 and rows[j]["raw"]["player"]["rolling"]:
            j += 1
        last = rows[j]["raw"]
        end = last["events"]["roll"]
        for key, active in (("crossed", end["crossed"]), ("matched", end["matched"]),
                            ("effective", i in effective)):
            if active:
                counts[key] += 1
                counts[key+"_no_scaled"] += int(not trial)
                counts[key+"_diff_set"] += int(old != trial)
        if not last["player"]["rolling"] and not rows[j]["terminated"]:
            room = before["room"]
            pos = xy(before["player"]) - [room["base_x"], room["base_y"]]
            pred = np.clip(pos+DIR[d]*DISTANCES[-1], LOW, HIGH)
            actual = xy(last["player"]) - [room["base_x"], room["base_y"]]
            values["landing_error"].append(float(np.linalg.norm(pred-actual)))
            values["duration"].append(last["time"]-before["time"])
            sep = min(np.linalg.norm(xy(last["player"])-xy(e)) for e in last["room"]["enemies"])
            values["land_enemy_error"].append(abs(float(sep)-10*rows[i-1]["obs"][d][66]))
            near = min(np.linalg.norm(xy(r["raw"]["player"])-xy(e)) for r in rows[i-1:j+1]
                       for e in r["raw"]["room"]["enemies"]) < 2.
            pred_near = rows[i-1]["obs"][d][67] < float(np.float32(.2))
            counts["near"] += int(near)
            counts["pred_near"] += int(pred_near)
            counts["true_near"] += int(near and pred_near)
        eligible = flag and ev["vulnerable"] and training
        cp = [cfg.cross_potential_bonus*cross_potential_factor(r, d)
              for r in (raw, before, scale_raw(raw, SCALE), scale_raw(before, SCALE))] if eligible else [0.]*4
        counts["cp_paid"] += int(info["cross_potential_bonus"] > 0)
        starts.append(dict(step=i, plugin=ev["threats"], nominal=sorted(old), scaled=sorted(trial),
                           matched=end["matched"], effective=i in effective, crossed=end["crossed"],
                           paid=info["cross_potential_bonus"], potential=cp))
    for k, key in enumerate(("post", "pre", "scaled_post", "scaled_pre")):
        paid = 0
        for item in starts:
            amount = item["potential"][k]
            if paid >= cfg.cross_potential_max_paid or amount <= 1e-6:
                amount = 0.
            if k == 0:
                assert amount == item["paid"]
            paid += int(amount > 0)
            counts["cp_"+key] += amount
    return dict(counts=dict(counts), rolls=starts)


def episode(path, rec, model, cfg, values):
    rows = rp.read_rows(path)
    rp._require_complete_episode(rows)
    wire = rp.Wire(rp.read_rows(path.with_suffix(".wire.jsonl")))
    env = rp.make_roll_env(wire, **rp._env_kwargs(cfg, rec["training"]))
    history, alt, trial = [], [], []
    age, previous = 0., 0
    origin = rows[0]["raw"]["time"]
    try:
        for i, r in enumerate(rows):
            raw = r["raw"]
            player = raw["player"]
            if not i:
                x, info = env.reset()
            else:
                x, reward, done, truncated, info = env.step(r["action"])
                assert reward == r["reward"] and done == r["terminated"] and not truncated
                move = r["action"][0]
                prior = rows[i-1]["raw"]
                dt = raw["time"]-prior["time"]
                age = (age if move == previous else 0.)+dt
                previous = move
                dead = raw["events"]["death_count"] > prior["events"]["death_count"]
                loss = prior["player"]["hp"] - (0 if dead else player["hp"])
                assert loss == info["damage_taken"]
                assert raw["frame"] > prior["frame"]
                assert raw["events"]["roll"]["id"]-prior["events"]["roll"]["id"] == r["action"][1]
                assert info["effective_move"] == move
                values["latency_ms"].append(raw["last_action_latency_ms"])
                if not prior["player"]["rolling"] and not r["action"][1] and not dead:
                    delta = xy(player)-xy(prior["player"])
                    values["walk_step_error"].append(float(np.linalg.norm(delta-DIR[move]*7.*dt)))
            assert info == r["info"] and env.last_raw == raw and wire.seq == r["seq"]
            assert player["dodge_cd"] == int(player["rolling"])
            assert raw["projectiles"]["enemy"] == len(raw["projectiles"]["items"])
            assert raw["room"]["fixed"] and raw["room"]["escape_count"] == 0
            assert raw["room"]["walls"] == rows[0]["raw"]["room"]["walls"]
            remaining = max(0., 180.-(raw["time"]-origin))
            assert abs(info["remaining_s"]-remaining) < 1e-7
            reconstructed = rebuild(raw, previous, age, remaining/180., history)
            assert np.array_equal(x, r["obs"]) and np.array_equal(x, reconstructed), (path, i)
            trial.append(rebuild(scale_raw(raw, SCALE), previous, age, remaining/180., alt))
        wire.finish()
    finally:
        env.close()
    assert len(rows) == rec["steps"]+1
    report = event_audit(rows, cfg, rec["training"], values)
    for key in ("starts", "crossed", "matched", "effective"):
        assert report["counts"].get(key, 0) == rec[key]
    report["policy"] = policy_audit(model, rows, trial, rec["training"])
    report["rewards"] = {k: sum(r["info"][k] for r in rows[1:]) for k in
                         ("survival_reward", "idle_roll_penalty", "wall_pin_penalty",
                          "cross_potential_bonus", "applied_bonus", "damage_taken")}
    assert abs(sum(r["reward"] for r in rows[1:])-rec["score"]) < 1e-5
    return report


def aggregate(batch):
    counts = Counter()
    rewards = Counter()
    result = {}
    for rec in batch:
        counts.update(rec["counts"])
        rewards.update(rec["rewards"])
    for group in ("free", "locked"):
        s = [r["policy"][group] for r in batch]
        result[group] = {k: sum(v[k] for v in s) for k in
                         ("frames", "changed", "mode_changes", "tv_sum", "tv_over_10pct", "value_abs_sum")}
        result[group]["per_column"] = np.sum([v["per_column"] for v in s], axis=0).tolist()
    return dict(**result, counts=dict(counts), rewards=dict(rewards),
                logp_err=max(r["policy"]["logp_err"] for r in batch),
                value_err=max(r["policy"]["value_err"] for r in batch))


def run(root):
    torch.set_num_threads(1)
    games = rp.load_json(root/"progress.json")
    values, records, hashes = defaultdict(list), {}, {}
    base, _ = rp.build_initial_model(rp.preset_config("adr147_mix"))
    try:
        for arm, preset in (("due", "adr147_mix"), ("launch", "adr148_mix")):
            cfg = rp.preset_config(preset)
            assert cfg.sharpen_moves and cfg.horizon == 180 and cfg.roll_lambda == 0
            for name, rec in games[arm].items():
                src = root/arm/name/str(len(rec["rejected"]))/(name+".jsonl")
                for path in (src, src.with_suffix(".wire.jsonl")):
                    hashes[str(path.relative_to(root))] = rp.sha256(path)
                prev = int(name[-2:])-1 if rec["training"] else 6
                model = base
                if prev:
                    path = root/arm/f"train{prev:02}.zip"
                    hashes[str(path.relative_to(root))] = digest = rp.sha256(path)
                    assert digest == games[arm][path.stem]["sha256"]
                    model = rp.load_roll_weights(path, base, freeze=True)
                try:
                    records[arm+"_"+name] = episode(src, rec, model, cfg, values)
                    print("Verified", arm, name, rec["steps"], flush=True)
                finally:
                    if model is not base:
                        model.env.close()
    finally:
        base.env.close()
    assert len(records) == 16
    stats = {label: aggregate([v for k, v in records.items() if label in k])
             for label in ("train", "det1", "sample1", "")}
    assert stats[""]["counts"]["starts"] == 1696
    stats["all"] = stats.pop("")
    return dict(script=rp.sha256(Path(__file__)), sources=hashes, scale=SCALE,
                stats=stats, geometry={k: describe(v) for k, v in values.items()}, episodes=records)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve().is_relative_to(args.root.resolve()):
        parser.error("Choose a new file outside the recordings")
    result = run(args.root.resolve())
    rp.save_new_json(args.output, result)
    print("PASS", result["stats"]["all"]["counts"])
