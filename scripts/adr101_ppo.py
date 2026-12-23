"""On-policy PPO calibration with one complete episode per rollout."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import numpy as np
import torch

if __package__:
    from .adr085_mpc import ROOT, demos, tensors
    from .adr094_stop import restart_metrics
    from .adr100_episodes import (BC_SHA, PPO, SEED, between, candidate, collect, read_rows,
                                  save_json, traced_arena, verify_episode)
else:
    from adr085_mpc import ROOT, demos, tensors
    from adr094_stop import restart_metrics
    from adr100_episodes import (BC_SHA, PPO, SEED, between, candidate, collect, read_rows,
                                 save_json, traced_arena, verify_episode)


class StopMonitor:
    def __init__(self, evaluating):
        self.evaluating = evaluating
        self.run = self.hits = self.long_hits = 0

    def __call__(self, action, info):
        if action:
            self.run = self.hits = 0
            return
        self.run += 1
        if info["damage_taken"] > 0:
            self.hits += 1
            self.long_hits += int(self.run >= 7)
            if self.hits >= 2 or (self.evaluating and self.long_hits >= 2):
                raise RuntimeError(f"Stop damage: run={self.run} hits={self.hits} long_hits={self.long_hits}")


def check_stats(stats, evaluating):
    flags = stats["behavior_flags"]
    if evaluating:
        bad = list(flags)
        if stats["long_hits"] >= 2:
            bad.append("long_stop_damage")
    else:
        bad = [k for k in flags if k != "survival"]
    if bad:
        raise RuntimeError(f"Behavior checks failed: {bad}")


def heldout():
    sessions, names, _ = demos()
    x, prev, y = tensors(sessions[2])
    times = []
    root = ROOT / "artifacts/adr065_human_teleop/sessions" / names[2]
    for path in sorted(root.glob("episode_*.jsonl")):
        rows = read_rows(path)
        times.extend(1 - (row["t"] - rows[0]["t"])/60 for row in rows[:-1])
    assert len(times) == len(x) == 4367 and min(times) >= 0 and max(times) <= 1
    clock = torch.tensor(times, dtype=torch.float32)[:, None, None].expand(-1, 9, 1)
    return torch.cat([x, clock], dim=2), prev, y


@torch.no_grad()
def human(model, data):
    x, prev, y = data
    pred = model.policy.get_distribution(x).distribution.logits.argmax(1)
    return restart_metrics(pred, prev, y)


def update(model, buf, checkpoint, *, preserve_shuffle=False, restore_distribution=None):
    if not buf.full or buf.buffer_size < 2:
        raise ValueError("Incomplete rollout")
    start = perf_counter()
    p = model.policy
    x = torch.from_numpy(buf.observations[:, 0].copy())
    with torch.no_grad():
        before = p.get_distribution(x).distribution
        old_values = p.predict_values(x).flatten()
        actions = torch.from_numpy(buf.actions[:, 0, 0].copy())
        torch.testing.assert_close(before.log_prob(actions), torch.from_numpy(buf.log_probs[:, 0]))
        torch.testing.assert_close(old_values, torch.from_numpy(buf.values[:, 0]))
    model.rollout_buffer = buf
    model.batch_size = min(128, buf.buffer_size)
    while buf.buffer_size % model.batch_size == 1:
        model.batch_size -= 1
    model.num_timesteps += buf.buffer_size
    model.train()
    elapsed = perf_counter() - start
    p.set_training_mode(False)
    with torch.no_grad():
        assert all(torch.isfinite(v).all() for v in p.parameters())
        after = p.get_distribution(x).distribution
        kl = float(torch.distributions.kl_divergence(before, after).mean())
        action_delta = float((after.probs - before.probs).abs().max())
        value_delta = float((p.predict_values(x).flatten() - old_values).abs().max())
        assert np.isfinite([kl, action_delta, value_delta]).all()
        assert action_delta > 0 and value_delta > 0
        if kl > .03:
            raise RuntimeError(f"Policy KL too high: {kl}")
        model.save(checkpoint)
        # Loading a checkpoint reseeds NumPy. Preserve the ongoing minibatch
        # stream for new runs, while leaving ADR-101 replay unchanged.
        shuffle = np.random.get_state() if preserve_shuffle else None
        try:
            restored = PPO.load(checkpoint, device="cpu")
        finally:
            if shuffle is not None:
                np.random.set_state(shuffle)
        assert restored.num_timesteps == model.num_timesteps
        if restore_distribution is not None:
            restore_distribution(restored.policy)
        assert not restored.policy.pi_features_extractor.fixed_penalty
        for k, v in p.state_dict().items():
            assert torch.equal(v, restored.policy.state_dict()[k])
        torch.testing.assert_close(after.probs, restored.policy.get_distribution(x).distribution.probs)
    return dict(total_steps=model.num_timesteps, epochs=model._n_updates,
                batch_size=model.batch_size, update_ms=round(elapsed*1000, 3),
                kl=kl, max_prob_delta=action_delta, max_value_delta=value_delta)


def run(folder):
    torch.set_num_threads(1)
    audit = json.loads((ROOT / "artifacts/adr100_episodes/audit.json").read_text(encoding="utf8"))
    assert audit["env_pass"] and audit["bc"] == BC_SHA and len(audit["samples"]) == 2
    assert audit == json.loads((ROOT / "docs/30-reports/adr100-episodes.json").read_text(encoding="utf8"))
    folder.mkdir(parents=True, exist_ok=False)
    env = traced_arena()
    model = candidate(env)
    results = {}
    conn = previous = None
    try:
        human_data = heldout()
        results["human_before"] = human(model, human_data)
        assert results["human_before"]["total_hits"] == 3003
        for i, name in enumerate(["train1", "train2", "train3", "train4", "det", "sampled"]):
            evaluating = i >= 4
            if i == 4:
                model = PPO.load(folder / "train4.zip", device="cpu")
                results["human_after"] = human(model, human_data)
                save_json(folder / "human.json", results)
            seed = SEED + 1000 + i
            print("Starting", name, seed, flush=True)
            collect(folder, name, env, model, seed, det=name == "det", connection=conn,
                    monitor=StopMonitor(evaluating))
            conn = env.env.base.client.sock
            stats, buf = verify_episode(folder, name, model, seed, det=name == "det")
            stats["seed"] = seed
            if previous:
                stats["boundary"] = between(folder, previous, name)
            results[name] = stats
            print(name, stats, flush=True)
            check_stats(stats, evaluating)
            if not evaluating:
                stats["update"] = update(model, buf, folder / (name + ".zip"))
                print("Update", stats["update"], flush=True)
            save_json(folder / (name + ".json"), stats)
            previous = name
        results["short_pass"] = True
    except Exception as exc:
        results["short_pass"] = False
        results["error"] = repr(exc)
        raise
    finally:
        env.close()
        save_json(folder / "summary.json", results)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    run(parser.parse_args().folder)
