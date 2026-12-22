"""Read-only replay of ADR-101 decisions, mini-batches and frozen policy scores."""
import json

import numpy as np
import torch
from stable_baselines3.common.logger import Logger

if __package__:
    from .adr100_episodes import PPO, SEED, candidate, read_rows, replay_env, traced_arena, verify_episode
    from .adr101_ppo import ROOT
else:
    from adr100_episodes import PPO, SEED, candidate, read_rows, replay_env, traced_arena, verify_episode
    from adr101_ppo import ROOT

from etg_gym.mpc import paths, threat_gaps

FOLDER = ROOT / "artifacts/adr101_ppo"


def prior_stops(actions):
    """At the decision for action i, count stops strictly before i."""
    age = np.zeros(len(actions), dtype=int)
    for i in range(1, len(actions)):
        age[i] = age[i-1] + 1 if actions[i-1] == 0 else 0
    return age


def hit_component(loss, lam=.95):
    """Direct loss terms in GAE with fixed states and fixed pre-update values."""
    result = np.zeros(len(loss), dtype=float)
    future = 0.
    for i in reversed(range(len(loss))):
        future = -loss[i] + lam * future
        result[i] = future
    return result


def hazard(raw):
    _, curve = paths(raw)
    gaps = np.minimum(*threat_gaps(raw, curve))
    safe = gaps[1:].min(-1).max(-1) > 0
    valid = not raw["player"]["invuln"] and bool(safe.any())
    return valid and gaps[0, 0].min() <= 0, valid and gaps[0, 0, :3].min() <= 0


def describe(rows):
    x = torch.tensor([r["obs"] for r in rows[:-1]], dtype=torch.float32)
    a = np.array([r["action"] for r in rows[1:]])
    loss = np.array([r["info"]["damage_taken"] for r in rows[1:]])
    risk, near = np.array([hazard(r["raw"]) for r in rows[:-1]]).T
    age = prior_stops(a)
    assert np.array_equal(x[1:, 0, 15].numpy(), a[:-1] == 0)
    return x, dict(action=a, age=age, risk=risk, near=near, loss=loss,
                   capped=(x[:, 0, 12].numpy() == 1) & (age > 0),
                   reward=np.array([r["reward"] for r in rows[1:]]))


def masks(d):
    stop = d["action"] == 0
    prior = d["age"] > 0
    late = d["age"] >= 6
    risk = d["risk"]
    hit = d["loss"] > 0
    return dict(all=np.ones_like(stop), stop=stop, hit=hit, stop_hit=stop & hit,
                risk_stop=risk & stop, risk_restart=prior & risk & ~stop,
                long_stop=late & stop, long_risk_stop=late & risk & stop,
                long_risk_restart=late & risk & ~stop, long_clear_stop=late & ~risk & stop)


def coverage(d):
    a, age = d["action"], d["age"]
    stop = a == 0
    out = dict(steps=len(a), stops=int(stop.sum()), segments=int((stop & (age == 0)).sum()),
               longest=int(np.where(stop, age+1, 0).max()), hits=int((d["loss"] > 0).sum()))
    for name, mask in dict(any=np.ones_like(stop), prior=age > 0, late=age >= 6,
                           capped=d["capped"], prior_26=age >= 26, prior_50=age >= 50).items():
        out[name] = {}
        for label, eligible in dict(all=mask, risk=mask & d["risk"], near=mask & d["near"]).items():
            held = eligible & stop
            out[name][label] = dict(opportunities=int(eligible.sum()), stopped=int(held.sum()),
                                    moved=int((eligible & ~stop).sum()),
                                    hit_stopped=int((held & (d["loss"] > 0)).sum()))
    return out


def normalize(adv):
    return (adv - adv.mean()) / (adv.std() + 1e-8)


def replay_update(model, buf, after, meta):
    """Capture mini-batch order on a disposable model. Verify every saved tensor."""
    assert model.normalize_advantage and model.seed == SEED and model.n_epochs == 4
    assert model.num_timesteps + buf.buffer_size == after.num_timesteps == meta["total_steps"]
    model.set_logger(Logger(None, []))
    model.rollout_buffer = buf
    model.batch_size = meta["batch_size"]
    model.num_timesteps += buf.buffer_size
    raw = buf.advantages[:, 0].copy()
    z = np.full((buf.buffer_size, model.n_epochs), np.nan, dtype=np.float32)
    seen = np.zeros(len(raw), dtype=int)
    original = buf._get_samples

    def watch(indices, *args, **kwargs):
        batch = original(indices, *args, **kwargs)
        np.testing.assert_array_equal(raw[indices], batch.advantages.numpy())
        z[indices, seen[indices]] = normalize(batch.advantages).numpy()
        seen[indices] += 1
        return batch

    buf._get_samples = watch
    try:
        model.train()
    finally:
        del buf._get_samples
    assert (seen == 4).all() and np.isfinite(z).all()
    assert model._n_updates == after._n_updates == meta["epochs"]
    for k, v in model.policy.state_dict().items():
        if not torch.equal(v, after.policy.state_dict()[k]):
            raise RuntimeError(f"Replayed update differs at {k}")
    return raw, z


@torch.no_grad()
def scores(model, x):
    log = model.policy.get_distribution(x).distribution.logits.double()
    return dict(p=log[:, 0].exp().numpy(), gap=(log[:, 0]-log[:, 1:].amax(1)).numpy(),
                stop=(log.argmax(1) == 0).numpy())


def avg(x):
    return round(float(np.mean(x)), 7)


def signal(d, mask):
    if not mask.any():
        return dict(n=0)
    raw, z = d["adv"][mask], d["z"][mask]
    delta = d["delta"][mask]
    return dict(n=int(mask.sum()), reward=avg(d["reward"][mask]), advantage=avg(raw),
                negative=int((raw < 0).sum()), direct_damage=avg(d["direct"][mask]),
                normalized=avg(z), negative_uses=int((z < 0).sum()), uses=z.size,
                negative_all_epochs=int((z < 0).all(1).sum()),
                mean_stop_delta=avg(delta), stop_decreased=int((delta < 0).sum()))


def compare(sc, mask):
    if not mask.any():
        return dict(n=0)
    p = sc["p"][mask]
    return dict(n=len(p), first=int(sc["stop"][mask].sum()), p=avg(p),
                margin=avg(sc["gap"][mask]), majority=int((p > .5).sum()))


@torch.no_grad()
def sampling_probe(model, x, risk):
    """Fixed states only. The path ends as soon as a sampled action diverges."""
    logits = model.policy.get_distribution(x).distribution.logits.double()
    start = int(np.flatnonzero(risk)[0])
    result = {}
    for t in (1., .55, .25):
        logp = (logits/t).log_softmax(-1)[:, 0]
        result[str(t)] = dict(
            before_first_warning=start,
            reach_warning=float(logp[:start].sum().exp()),
            move_at_warning=float(1-logp[start].exp()),
            all_stop=float(logp.sum().exp()))
    return result


def fixed_trace(rows, model):
    env = replay_env(rows)
    x, _ = env.reset()
    for row in rows[1:]:
        a = int(model.predict(x, deterministic=True)[0])
        assert a == row["action"]
        x, reward, done, trunc, info = env.step(a)
        assert not (done or trunc) and info == row["info"] and reward == row["reward"]
        np.testing.assert_array_equal(x, row["obs"])
    env.close()


def audit():
    torch.set_num_threads(1)
    meta = json.loads((FOLDER / "summary.json").read_text(encoding="utf8"))
    assert meta == json.loads((ROOT / "docs/30-reports/adr101-ppo.json").read_text(encoding="utf8"))
    frozen = [candidate(traced_arena())] + [PPO.load(FOLDER / f"train{i}.zip", device="cpu")
                                          for i in range(1, 5)]
    assert not any(m.policy.pi_features_extractor.fixed_penalty for m in frozen)
    rows = read_rows(FOLDER / "det.jsonl")
    assert len(rows) == 383
    fixed_trace(rows, frozen[-1])
    x, det = describe(rows)
    frame = np.arange(1, len(x)+1)
    run = frame >= 332
    assert det["age"][331] == 0 and det["age"][-1] == 50 and (det["action"][run] == 0).all()
    assert frame[det["loss"] > 0].tolist() == [358, 382]
    probe = sampling_probe(frozen[-1], x[run], det["risk"][run])
    per_model = {}
    for label, m in zip(["bc", "train1", "train2", "train3", "train4"], frozen):
        sc = scores(m, x)
        per_model[label] = dict(segment=compare(sc, run), risk=compare(sc, run & det["risk"]),
                                near=compare(sc, run & det["near"]),
                                path_probability=float(np.prod(sc["p"][run])),
                                move_steps=frame[run & ~sc["stop"]].tolist(),
                                entry=compare(sc, frame == 332),
                                warnings=[dict(step=int(i+1), p=round(float(sc["p"][i]), 6),
                                               margin=round(float(sc["gap"][i]), 6),
                                               risk=bool(det["risk"][i]), near=bool(det["near"][i]))
                                          for i in np.flatnonzero(((frame >= 353) & (frame <= 358))
                                                                | (frame >= 377))])
    assert per_model["train4"]["segment"]["first"] == 51
    np.testing.assert_allclose(probe["1.0"]["all_stop"], per_model["train4"]["path_probability"],
                               rtol=1e-5, atol=0)
    batches, train, events = {}, [], []
    for i in range(1, 5):
        name = f"train{i}"
        # Recreate the same RNG initialization as ADR-101 at the start of each rollout.
        model = candidate(traced_arena()) if i == 1 else PPO.load(FOLDER / f"train{i-1}.zip", device="cpu")
        stats, buf = verify_episode(FOLDER, name, model, meta[name]["seed"])
        assert all(meta[name][key] == val for key, val in stats.items())
        rows = read_rows(FOLDER / (name + ".jsonl"))
        x, d = describe(rows)
        pre, post = scores(model, x), scores(frozen[i], x)
        adv, z = replay_update(model, buf, frozen[i], meta[name]["update"])
        d.update(adv=adv, z=z, direct=hit_component(d["loss"]), delta=post["p"]-pre["p"])
        for j in np.flatnonzero((d["loss"] > 0) & (d["action"] == 0)):
            window = []
            for k in range(j-d["age"][j], j+1):
                window.append(dict(step=int(k+1), reward=float(d["reward"][k]), risk=bool(d["risk"][k]),
                                   advantage=float(adv[k]), normalized=z[k].tolist(),
                                   direct_this_hit=float(-d["loss"][j]*.95**(j-k)),
                                   before=float(pre["p"][k]), after=float(post["p"][k])))
            events.append(dict(episode=i, hit_step=int(j+1), window=window))
        batches[name] = dict(coverage=coverage(d), matched_parameters=True,
                             gae_error=stats["gae_error"], kl=meta[name]["update"]["kl"])
        train.append(d)
    full = {k: np.concatenate([d[k] for d in train]) for k in train[0]}
    assert len(full["action"]) == 3491
    return dict(training=coverage(full), signals={k: signal(full, v) for k, v in masks(full).items()},
                episodes=batches, stop_hits=events, deterministic=coverage(det),
                segment=coverage({k: v[run] for k, v in det.items()}),
                frozen_scores=per_model, sampling_probe=probe)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    print(json.dumps(audit(), indent=2, allow_nan=False))
