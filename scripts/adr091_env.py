"""Frozen, no-training probe of the actual ADR-085 PPO environment."""
import argparse
from itertools import groupby
import json
from pathlib import Path

import numpy as np
import torch

if __package__:
    from .adr085_mpc import Arena, PPO, ROOT, SEED
else:
    from adr085_mpc import Arena, PPO, ROOT, SEED
from etg_gym.mpc import DIR, features

BASE = ROOT / "artifacts/adr085_mpc_human"
OUT = ROOT / "artifacts/adr091_env"
# Every direction has a distinct onset and three more commands. Opposites cancel.
PROBE = [a for d in (1, 5, 3, 7, 2, 6, 4, 8) for a in (0, 0, d, d, d, d)] * 2
BLIND = dict(corner=[6], reversing=[1, 5], square=[1]*12+[3]*12+[5]*12+[7]*12)


def capture(out, blind=False):
    out.mkdir(parents=True, exist_ok=False)
    torch.set_num_threads(1)
    env = Arena()
    policy = PPO.load(BASE / "ppo.zip", env=env, device="cpu")
    torch.manual_seed(SEED)
    try:
        for mode in (BLIND if blind else ("probe", "idle", "det", "sampled")):
            x, info = env.reset()
            if mode in ("probe", "corner"):
                socket = env.base.client.sock
            with (out / (mode + ".jsonl")).open("x", encoding="utf8") as f:
                def record(a, r, term, trunc):
                    assert env.observation_space.contains(x)
                    assert env.base.client.sock is socket
                    data = dict(action=a, reward=r, terminated=term, truncated=trunc,
                                info=info, raw=env.base.last_raw_obs, seq=env.base.client.seq,
                                obs=x.tolist())
                    f.write(json.dumps(data, allow_nan=False) + "\n")
                record(None, 0., False, False)
                for i in range(len(PROBE) if mode == "probe" else 2000):
                    if mode in BLIND:
                        a = BLIND[mode][i % len(BLIND[mode])]
                    elif mode == "probe":
                        a = PROBE[i]
                    elif mode == "idle":
                        a = 0
                    else:
                        a = int(policy.predict(x, deterministic=mode == "det")[0])
                    x, r, term, trunc, info = env.step(a)
                    record(a, r, term, trunc)
                    if term or trunc:
                        break
                print(mode, i+1, info["episode_reason"], info["dt_clipped_steps"], flush=True)
    finally:
        env.close()


def reward_reference(history, dt, loss, death):
    """Independent reconstruction from positions, without the env's info factors."""
    delta = np.diff(np.asarray(history[-9:]), axis=0)
    lengths = np.linalg.norm(delta, axis=1)
    if len(delta) < 8:
        factor = min(1., (lengths[-1] / .2) ** 2)
    else:
        net = np.linalg.norm(delta.sum(axis=0))
        heading = delta / np.maximum(lengths[:, None], 1e-9)
        coherence = np.linalg.norm(heading.mean(axis=0))
        factor = max(.15, min(1., max(.15, net**2)) * min(1., max(.25, (coherence/.6)**2)))
    return float(np.clip(dt * factor - loss - 10 * death, -12., 2.))


def metrics(actions, pinned):
    freq = np.bincount(actions, minlength=9) / len(actions)
    nz = freq[freq > 0]
    return dict(entropy_nats=float(-np.dot(nz, np.log(nz))), dominant=float(freq.max()),
                changes=int(np.count_nonzero(np.diff(actions))), pinned=pinned / len(actions))


def is_pinned(raw, displacement):
    p, room = raw["player"], raw["room"]
    x, y = p["x"] - room["base_x"], p["y"] - room["base_y"]
    return min(x, y, 20-x, 20-y) < 2.2 and displacement < .05


def longest_stop(rows):
    """Report a local failure even when whole-episode action entropy is high."""
    runs = (list(group) for action, group in groupby(
        range(1, len(rows)), key=lambda i: rows[i]["action"]) if action == 0)
    run = max(runs, key=len, default=[])
    if not run:
        return None
    hits = [i for i in run if rows[i]["info"]["damage_taken"] > 0]
    return dict(first=run[0], last=run[-1], steps=len(run),
                seconds=round(sum(rows[i]["info"]["dt"] for i in run), 4),
                damage=sum(rows[i]["info"]["damage_taken"] for i in run),
                death=rows[run[-1]]["terminated"],
                # The policy chooses step i from the observation at i - 1.
                hits=[dict(step=i, stop_cost=rows[i-1]["obs"][0][0],
                           best_move_cost=min(o[0] for o in rows[i-1]["obs"][1:])) for i in hits])


def verify(mode, file, model):
    with file.open(encoding="utf8") as stream:
        rows = [json.loads(line) for line in stream]
    first = rows[0]
    assert first["info"]["reset_ok"] and first["seq"] == first["raw"]["reset_ack_seq"]
    assert first["raw"]["player"]["hp"] == 3 and not first["raw"]["projectiles"]["items"]
    history, actions, inputs = [], [], []
    age = loss = 0.
    previous = pinned = seen = bullet_effect = enemy_effect = 0
    onset = []
    change_errors = []
    tick = []
    for i, row in enumerate(rows):
        raw, info = row["raw"], row["info"]
        p, room, shots = raw["player"], raw["room"], raw["projectiles"]
        assert row["seq"] == raw["last_action_seq"] == first["seq"] + i
        assert raw["seq"] == first["raw"]["seq"] + i
        assert not info["dt_clipped"] and not info["nonfinite_obs_fields"]
        assert room["fixed"] and room["escape_count"] == 0 and len(room["enemies"]) == 3
        assert len(shots["items"]) == shots["enemy"] and not p["rolling"]
        history.append((p["x"], p["y"]))
        if i:
            old = rows[i-1]["raw"]
            dt = raw["time"] - old["time"]
            assert raw["seq"] > old["seq"] and 0 < dt <= .2 and dt == info["dt"]
            tick.append(dt)
            a = row["action"]
            assert a in range(9) and not info["effective_roll"] and info["move_only"]
            actions.append(a)
            d = np.subtract(history[-1], history[-2])
            pinned += int(is_pinned(raw, np.linalg.norm(d)))
            if mode == "probe":
                assert a == PROBE[i-1]
                if a != previous:
                    change_errors.append([np.linalg.norm(d - 7*dt*DIR[u]) for u in (a, previous)])
                    if a:
                        onset.append(float(d @ DIR[a]))
            if mode in BLIND:
                assert a == BLIND[mode][(i-1) % len(BLIND[mode])]
            age = (age if a == previous else 0.) + dt
            previous = a
            damage = max(0., old["player"]["hp"] - p["hp"])
            assert damage == info["damage_taken"]
            loss += damage
            deaths = raw["events"]["death_count"] - first["raw"]["events"]["death_count"]
            assert row["terminated"] == (deaths > 0)
            assert row["truncated"] == (raw["time"] - first["raw"]["time"] >= 60.)
            assert not (row["terminated"] or row["truncated"]) or i == len(rows)-1
            assert abs(row["reward"] - reward_reference(history, dt, damage, deaths)) < 1e-8
        x = np.asarray(row["obs"], dtype=np.float32)
        assert Arena.observation_space.contains(x)
        assert np.array_equal(x[:, 5], np.arange(9) == previous)
        assert np.allclose(x[:, 12], min(1., age/.5))
        assert np.array_equal(x, features(raw, previous, age))
        if shots["items"]:
            seen += 1
            blank = dict(raw, projectiles={"items": []})
            bullet_effect += int(not np.array_equal(features(blank, previous, age)[:, :5], x[:, :5]))
        empty = dict(raw, room=dict(room, enemies=[]))
        enemy_effect += int(not np.array_equal(features(empty, previous, age)[:, :5], x[:, :5]))
        inputs.append(x)
    reason = rows[-1]["info"]["episode_reason"]
    assert reason == ("death" if rows[-1]["terminated"] else
                      "timeout" if rows[-1]["truncated"] else "running")
    if mode == "probe":
        assert actions == PROBE
    result = dict(steps=len(actions), reason=reason, damage=loss, dt_mean=float(np.mean(tick)),
                  bullet_steps=seen, bullet_effect=bullet_effect, enemy_effect=enemy_effect,
                  initial_invuln_steps=next((j for j, r in enumerate(rows)
                                             if not r["raw"]["player"]["invuln"]), len(rows)),
                  reset_invuln=first["raw"]["player"]["invuln"], **metrics(actions, pinned))
    seconds = min(60., sum(tick))
    credit = sum(r["info"]["reward_effective_dt"] for r in rows)
    result.update(seconds=seconds, score=sum(r["reward"] for r in rows),
                  candidate=candidate_score(seconds, credit, loss) - 10 * int(reason == "death"))
    if mode == "probe":
        current, lag = np.mean(change_errors, axis=0)
        assert len(onset) == 16 and min(onset) > 0 and current < lag
        result.update(min_onset=min(onset), current_error=float(current), previous_error=float(lag))
    if mode in ("det", "sampled"):
        result["longest_stop"] = longest_stop(rows)
        x = np.stack(inputs[:-1])
        choice = model.predict(x, deterministic=True)[0]
        if mode == "det":
            assert np.array_equal(choice, actions)
        else:
            result["argmax_agreement"] = float((choice == actions).mean())
        x[:, :, :5] = 0
        result["changed_without_risk"] = int((model.predict(x, deterministic=True)[0] != choice).sum())
    return result


def inversions(records, key):
    # Each pair with different losses is counted once, lower loss first.
    pairs = [(a, b) for a in records for b in records if a["damage"] < b["damage"]]
    return dict(worse_scores_more=sum(a[key] < b[key] for a, b in pairs), comparable=len(pairs))


def candidate_score(seconds, credit, damage):
    # Offline only. Cap movement's total influence at 0.30 per 60s.
    return .995 * seconds + .005 * min(credit, seconds) - damage


def archive():
    report = json.loads((BASE / "eval.json").read_text(encoding="utf8"))
    files = sorted((BASE / report["session"]).glob("episode_*.jsonl"))
    assert len(files) == len(report["episodes"]) == 20
    results = {}
    for det, key in [(True, "det"), (False, "sampled")]:
        rec = []
        for ep, file in zip(report["episodes"], files):
            if ep["deterministic"] != det:
                continue
            with file.open(encoding="utf8") as f:
                rows = [json.loads(line) for line in f]
            assert ep["reason"] == "timeout" and ep["survival_s"] == 60 and ep["steps"] == len(rows)
            actions = [r["action"][0] for r in rows]
            pinned = sum(is_pinned(r, r["info"]["displacement"]) for r in rows)
            score = sum(r["reward"] for r in rows)
            credit = sum(r["info"]["reward_effective_dt"] for r in rows)
            assert abs(score - (credit - ep["damage"])) < .000051 * len(rows)
            rec.append(dict(index=ep["index"], damage=ep["damage"], score=round(score, 4),
                            candidate=candidate_score(60., credit, ep["damage"]),
                            **metrics(actions, pinned)))
        assert len(rec) == 10
        results[key] = dict(**inversions(rec, "score"), candidate=inversions(rec, "candidate"), episodes=rec)
    return results


def synthetic():
    # Counterfactual equal-duration, damage-free trajectories through the same reward.
    patterns = dict(static=[0], reversing=[1, 5], square=[1]*12+[3]*12+[5]*12+[7]*12)
    scores = {}
    for name, pattern in patterns.items():
        history = [np.zeros(2)]
        score = 0.
        for i in range(900):
            history.append(history[-1] + DIR[pattern[i % len(pattern)]] * (7/15))
            score += reward_reference(history, 1/15, 0, 0)
        scores[name] = dict(legacy=round(score, 3), candidate=round(candidate_score(60, score, 0), 3))
    return scores


def audit(out):
    torch.set_num_threads(1)
    model = PPO.load(BASE / "ppo.zip", device="cpu")
    live = {m: verify(m, out / (m + ".jsonl"), model) for m in ("probe", "idle", "det", "sampled")}
    if (out / "blind").is_dir():
        live.update({m: verify(m, out / "blind" / (m + ".jsonl"), model) for m in BLIND})
    historical = archive()
    det = live["det"]
    gates = dict(boundaries=live["idle"]["reason"] == "death" and det["reason"] == "timeout"
                 and live["sampled"]["reason"] == "timeout",
                 risk=bool(det["changed_without_risk"] and det["bullet_effect"] and det["enemy_effect"]),
                 reset_consistent=all(not e["reset_invuln"] for e in live.values()),
                 blind_checked=all(m in live and live[m]["reason"] == "death" for m in BLIND),
                 diversity=all(e["changes"] > 0 for e in historical["det"]["episodes"] + [det]),
                 ranking=all(g["worse_scores_more"] == 0 for g in historical.values()))
    result = dict(live=live, historical=historical, synthetic=synthetic(), gamma=model.gamma,
                  gates=gates, allow_training=all(gates.values()))
    print(json.dumps(result, allow_nan=False))
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--capture", action="store_true")
    modes.add_argument("--capture-blind", action="store_true")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    if args.capture:
        capture(args.out)
    if args.capture_blind:
        capture(args.out / "blind", blind=True)
    if not audit(args.out)["allow_training"]:
        raise SystemExit(1)
