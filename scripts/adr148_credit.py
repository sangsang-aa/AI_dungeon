"""Read-only ADR-148 comparisons. Trials use private models, never the next episode."""
import argparse
from dataclasses import replace
from pathlib import Path

import numpy as np
import torch

from etg_gym import roll_ppo as rp
from etg_gym.roll_credit_audit import audit_windows

HISTORY = rp.ROOT / "artifacts/adr146_cross_potential/train_20261225_163116/redonly"
PAIRED = rp.ROOT / "artifacts/adr147_settlement/check_20261225_1941/paired"
CFG = rp.preset_config("adr148_mix")


def independent_rows(original, cases):
    """Construct the ADR-147 baseline from the independent whole-window audit."""
    rows = [original[0]]
    due = {c["end"]: [] for c in cases if c["clean"]}
    for c in cases:
        if c["clean"]:
            due[c["end"]].append(dict(roll_id=c["roll_id"], native=True, credit=.5))
    for i, r in enumerate(original[1:], 1):
        events = due.get(i, [])
        paid = .5 * len(events)
        info = dict(r["info"], roll_settlements=events, effective_dodge=bool(events),
                    candidate_bonus=paid, applied_bonus=paid)
        difference = paid - r["info"]["applied_bonus"]
        assert difference >= 0.
        rows.append(dict(r, info=info, reward=r["reward"] + difference))
    assert sum(c["recorded"] for c in audit_windows(rows)) == sum(c["clean"] for c in cases)
    return rows


def compare_buffers(model, cfg, rows, cases, actual=None):
    locks = [r["info"]["effective_move"] if r["info"]["roll_direction_locked"] else 0
             for r in rows[1:]]
    delayed = [r["reward"] for r in rows]
    moved, transfers = rp.training_rewards(rows, cfg, train=True, bonus=True,
                                           trace=["native"] * len(locks))
    assert transfers == [dict(roll_id=c["roll_id"], launch=c["step"], settled=c["end"], amount=.5)
                         for c in cases if c["clean"]]
    expected = delayed.copy()
    for t in transfers:
        expected[t["launch"]] += t["amount"]
        expected[t["settled"]] -= t["amount"]
    np.testing.assert_allclose(moved, expected, rtol=0., atol=1e-12)
    assert abs(sum(delayed) - sum(moved)) < 1e-9
    before, _ = rp.build_buffer(model, rows, locks)
    after, _ = rp.build_buffer(model, rows, locks, rewards=moved)
    for key in ("locks", "actions", "observations", "values", "log_probs", "episode_starts"):
        np.testing.assert_array_equal(getattr(before, key), getattr(after, key))
    if actual is not None:
        for key in ("rewards", "returns", "advantages", "actions", "locks", "log_probs"):
            np.testing.assert_array_equal(getattr(actual, key), getattr(after, key))
        after = actual
    gains = []
    for case in cases:
        if not case["clean"]:
            continue
        i, j, end = case["step"], case["next_start"], case["end"]
        assert not locks[i - 1]
        # Both comparisons exclude exactly the same payment from their own timelines.
        samples = {}
        for label, buffer, rewards, at in (("due", before, delayed, end), ("launch", after, moved, i)):
            removed = rewards.copy()
            removed[at] -= .5
            control, _ = rp.build_buffer(model, rows, locks, rewards=removed)
            gain = (buffer.advantages - control.advantages).ravel()
            expected_gain = np.zeros(len(locks))
            expected_gain[:at] = .5 * .95 ** np.arange(at-1, -1, -1)
            np.testing.assert_allclose(gain, expected_gain, atol=2e-5, rtol=0.)
            samples[label] = dict(start=float(gain[i-1]), following=float(gain[j-1]) if j else None)
        gains.append(dict(start=i, next_start=j, end=end, **samples))
    return before, after, gains


@torch.no_grad()
def probabilities(model, x, starts, directions):
    # Use the unsharpened P(direction, roll) in both arms.
    p, q = rp.probabilities(model.policy, x[starts-1], False)
    return (p * q[:, :, 1])[torch.arange(len(starts)), directions].numpy()


def paired_update(models, cfg, rows, buffers, cases, seed):
    starts = np.array([i for i, r in enumerate(rows) if r["info"].get("roll_started")])
    directions = [rows[i]["action"][0] for i in starts]
    effective = {c["step"] for c in cases if c["clean"]}
    following = {c["next_start"] for c in cases if c["clean"] and c["next_start"]}
    hurt = {r["raw"]["events"]["roll"]["id"] for r in rows[1:]
            if r["info"]["damage_taken"] and (r["info"]["roll_started"] or r["info"]["roll_direction_locked"])}
    groups = []
    for i in starts:
        ev = rows[i]["raw"]["events"]["roll"]
        idle = ev["vulnerable"] and not ev["threats"]
        groups.append(dict(effective=i in effective, next_idle=i in following and idle,
                           idle=idle, hurt=ev["id"] in hurt))
    x = torch.from_numpy(buffers[0].observations[:, 0].copy())
    records = {}
    initial = probabilities(models[0], x, starts, directions)
    for label, model, buf in zip(("due", "launch"), models, buffers, strict=True):
        np.testing.assert_array_equal(initial, probabilities(model, x, starts, directions))
        with torch.no_grad(), model.policy.mixed(cfg.sharpen_moves), model.policy.locked(buf.locks):
            v, lp, _ = model.policy.evaluate_actions(x, torch.as_tensor(buf.actions[:, 0]).long())
        np.testing.assert_allclose(lp.numpy(), buf.log_probs.ravel(), atol=1e-3, rtol=0)
        np.testing.assert_allclose(v.numpy().ravel(), buf.values.ravel(), atol=1e-5, rtol=0)
        target = buf.returns.ravel().copy()
        # DirectedBuffer.get() must bind minibatch locks to the model being updated.
        assert buf.policy is model.policy
        np.random.seed(seed + 1000)
        stats = rp.optimize(model, buf, replace(cfg, credit_at_launch=label == "launch"))
        p = probabilities(model, x, starts, directions)
        with torch.no_grad():
            mse = float(np.mean((model.policy.predict_values(x).numpy().ravel() - target)**2))
        records[label] = dict(update=stats, mse=mse, joint=p.tolist())
    if not effective:
        assert records["due"] == records["launch"]
        for k, v in models[0].policy.state_dict().items():
            assert torch.equal(v, models[1].policy.state_dict()[k])
    return dict(starts=starts.tolist(), groups=groups, initial=initial.tolist(), **records)


def summarize(trials):
    result = {}
    for key in ("effective", "next_idle", "idle", "hurt"):
        data = [(t["initial"][i], t["due"]["joint"][i], t["launch"]["joint"][i])
                for t in trials for i, g in enumerate(t["groups"]) if g[key]]
        if data:
            a, b, c = np.array(data).T
            result[key] = dict(n=len(a), initial=float(a.mean()), due=float(b.mean()),
                               launch=float(c.mean()), increased=int((c>b).sum()),
                               decreased=int((c<b).sum()), same=int((c==b).sum()))
    for mode in ("due", "launch"):
        result[mode] = dict(mean_episode_mse=float(np.mean([t[mode]["mse"] for t in trials])),
                            max_kl=max(t[mode]["update"][k] for k in ("base_kl", "kl") for t in trials))
    return result


def run():
    torch.set_num_threads(1)
    base144 = (rp.ROOT / rp.PRESETS["adr145"].init_from).parent
    base145 = (rp.ROOT / CFG.init_from).parent
    roots = (base144, base145, HISTORY, PAIRED)
    hashes = [rp._snapshot_shas(p) for p in roots]
    model, bc = rp.build_initial_model(CFG)
    episodes, trials = {}, {}
    for label, base, numbers in (("adr144", base144, range(17, 25)), ("adr145", base145, range(1, 17)),
                                 ("adr146", HISTORY, range(1, 14))):
        for n in numbers:
            name = f"train{n:02}"
            meta = rp.load_json(base / f"{name}.json")
            assert meta["p_guide"] == 0. and not meta["rejected"]
            rows = rp.read_rows(base / name / "0" / f"{name}.jsonl")
            cases = audit_windows(rows)
            rows = independent_rows(rows, cases)
            tag = f"{label}/{name}"
            if label == "adr146":
                if n == 1:
                    models = [rp.build_initial_model(CFG, bc=bc)[0] for _ in range(2)]
                else:
                    prev = base / f"train{n-1:02}.zip"
                    assert rp.sha256(prev) == rp.load_json(prev.with_suffix(".json"))["sha256"]
                    models = [rp.load_roll_weights(prev, model) for _ in range(2)]
                before, after, gains = compare_buffers(models[0], CFG, rows, cases)
                after.bind(models[1].policy, after.locks)
                trials[tag] = paired_update(models, CFG, rows, (before, after), cases, meta["seed"])
                for replica in models:
                    replica.env.close()
            else:
                _, _, gains = compare_buffers(model, CFG, rows, cases)
            episodes[tag] = gains
            print(tag, "settlements", len(gains), flush=True)
    assert sum(map(len, episodes.values())) == 34
    recovered = [g for events in episodes.values() for g in events if g["next_start"]]
    assert len(recovered) == 22
    frozen = {}
    for arm in ("mix", "base"):
        cfg = rp.preset_config("adr148_" + arm)
        for _, name, seed, train, det in list(cfg.plan())[:2]:
            models = [rp.build_initial_model(cfg, bc=bc)[0] for _ in range(2)]
            stats, actual, folder = rp.run_single_episode(PAIRED / arm, name, arm, models[1],
                                                         seed, train, det, False, cfg)
            rows = rp.read_rows(folder / f"{name}.jsonl")
            cases = audit_windows(rows)
            before, after, gains = compare_buffers(models[0], cfg, rows, cases, actual)
            assert len(stats["credit_transfers"]) == stats["effective"] == len(gains)
            tag = f"adr147/{arm}/{name}"
            trial = paired_update(models, cfg, rows, (before, after), cases, seed)
            if name == "train01":
                old = rp.load_json(PAIRED / arm / f"{name}.json")["trial_update"]
                assert all(old[k] == v for k, v in trial["due"]["update"].items())
            trials[tag] = trial
            frozen[tag] = dict(gains=gains, transfers=stats["credit_transfers"])
            for replica in models:
                replica.env.close()
            print(tag, "wire and paired update OK", flush=True)
    assert sum(len(e["gains"]) for e in frozen.values()) == 4
    model.env.close()
    bc.check()
    assert hashes == [rp._snapshot_shas(p) for p in roots]
    combined = summarize(list(trials.values()))
    print(combined)
    return dict(episodes=episodes, frozen=frozen, trials=trials, combined=combined,
                by_run={run: summarize([v for k, v in trials.items() if k.startswith(run)])
                        for run in ("adr146", "adr147")}, sources_unchanged=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    path = parser.parse_args().output
    if path.exists():
        parser.error("Choose a new output file")
    rp.save_new_json(path, run())
