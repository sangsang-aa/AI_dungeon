"""Small on-policy updates from ADR-111 BC. Never train on a replay or evaluation."""
import argparse
from io import BytesIO
import json
from pathlib import Path

import numpy as np
import torch
from stable_baselines3 import __version__ as sb3_version
from stable_baselines3.common.logger import Logger

if __package__:
    from .adr100_episodes import (DirectionScores, PPO, SEED, collect, decision, frame_ok, read_rows,
                                  replay_env, save_json, summarize, traced_arena, verify_episode, verify_wire)
    from .adr101_ppo import ROOT, StopMonitor, check_stats, human, update
    from .adr102_coverage import describe
    from .adr103_temperature import counts, warm_sampling
    from .adr110_clean import REPORTS, sha
    from .adr112_starts import heldout
    from .adr113_watch import FrozenBC, stop_contact, stop_runs
else:
    from adr100_episodes import (DirectionScores, PPO, SEED, collect, decision, frame_ok, read_rows,
                                 replay_env, save_json, summarize, traced_arena, verify_episode, verify_wire)
    from adr101_ppo import ROOT, StopMonitor, check_stats, human, update
    from adr102_coverage import describe
    from adr103_temperature import counts, warm_sampling
    from adr110_clean import REPORTS, sha
    from adr112_starts import heldout
    from adr113_watch import FrozenBC, stop_contact, stop_runs


PARAMS = dict(learning_rate=5e-5, batch_size=128, n_epochs=3, gamma=1., gae_lambda=.95,
              clip_range=.10, clip_range_vf=None, normalize_advantage=True, ent_coef=0.,
              vf_coef=.5, max_grad_norm=.5, target_kl=.003)
EPISODE_KL = .003
BC_KL = .005


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def new_ppo(bc, env=None):
    model = PPO("MlpPolicy", traced_arena() if env is None else env, seed=SEED, device="cpu", n_steps=512, **PARAMS,
                policy_kwargs=dict(features_extractor_class=DirectionScores,
                                   share_features_extractor=False, ortho_init=False, net_arch=[],
                                   features_extractor_kwargs=dict(fixed_penalty=False),
                                   optimizer_kwargs=dict(eps=1e-5)))
    model.set_logger(Logger(None, []))
    p = model.policy
    critic = [t.clone() for t in p.vf_features_extractor.parameters()]
    actor = bc.policy.pi_features_extractor.state_dict()
    extra = model.observation_space.shape[-1] - 16
    actor["score.0.weight"] = torch.nn.functional.pad(actor["score.0.weight"], (0, extra))
    p.pi_features_extractor.load_state_dict(actor)
    p.action_net.load_state_dict(bc.policy.action_net.state_dict())
    assert not set(p.pi_features_extractor.parameters()).intersection(p.vf_features_extractor.parameters())
    assert all(torch.equal(v, t) for v, t in zip(critic, p.vf_features_extractor.parameters(), strict=True))
    assert p.pi_features_extractor.score[0].weight[:, 16:].count_nonzero() == 0
    assert not model.num_timesteps and not p.optimizer.state
    assert isinstance(p.optimizer, torch.optim.Adam) and p.optimizer.defaults["eps"] == 1e-5
    p.set_training_mode(False)
    return model


def references():
    data = load(REPORTS / "adr110-clean-bc.json")["data"]
    games, (x, prev, target) = heldout(data["sessions"][2], data["files"])
    times = [1.-(r["t"]-game[0]["t"])/60 for game in games for r in game[:-1]]
    clock = torch.tensor(times, dtype=torch.float32)[:, None, None].expand(-1, 9, 1)
    assert len(x) == 4367 and 0 <= clock.min() <= clock.max() <= 1
    demo = (torch.cat([x, clock], dim=-1), prev, target)
    paths = [ROOT / "artifacts/adr113_watch"] + [
        ROOT / f"artifacts/adr114_stability/game{i}" for i in range(2, 5)]
    states, actions, near = [], [], []
    for folder in paths:
        rows = read_rows(folder / "det.jsonl")
        obs, d = describe(rows)
        states.append(obs)
        actions.extend(d["action"].tolist())
        near.extend(((d["age"] >= 6) & d["near"]).tolist())
    assert len(actions) == 3326 and sum(near) == 8
    return demo, torch.cat(states), torch.tensor(actions), torch.tensor(near)


@torch.no_grad()
def drift(model, reference):
    demo, x, actions, near, base = reference
    logits = model.policy.get_distribution(x).distribution.logits.double().log_softmax(-1)
    kl = (base.exp() * (base-logits)).sum(1)
    top = logits.argmax(1)
    assert torch.isfinite(kl).all()
    return dict(bc_kl=float(kl.mean()), changes=int((top != actions).sum()),
                near_actions=top[near].tolist(), human=human(model, demo))


def limits(episode, cumulative):
    if not (np.isfinite([episode, cumulative]).all() and episode <= EPISODE_KL and cumulative <= BC_KL):
        raise RuntimeError(f"KL budget exceeded: episode={episode} reference={cumulative}")


@torch.no_grad()
def initialize():
    torch.set_num_threads(1)
    frozen = FrozenBC()
    env_check = load(REPORTS / "adr100-episodes.json")
    assert env_check["env_pass"] and env_check == load(ROOT / "artifacts/adr100_episodes/audit.json")
    stability = load(REPORTS / "adr114-stability.json")
    assert stability["passed"] and stability["sha256"] == frozen.digest
    assert stability == load(ROOT / "artifacts/adr114_stability/summary.json")
    model = new_ppo(frozen.bc)
    demo, x, actions, near = references()
    all_x = torch.cat([x, demo[0]])
    bc = frozen.bc.policy.get_distribution(all_x[..., :16]).distribution
    ppo = model.policy.get_distribution(all_x).distribution
    torch.testing.assert_close(ppo.probs, bc.probs, atol=2e-6, rtol=0)
    assert torch.equal(ppo.logits.argmax(1), bc.logits.argmax(1))
    assert torch.equal(ppo.logits[:len(x)].argmax(1), actions)
    ref = demo, x, actions, near, bc.logits[:len(x)].double().log_softmax(-1)
    start = drift(model, ref)
    assert start["human"] == load(REPORTS / "adr111-paired-bc.json")["zero"]["metrics"]["restart"]
    assert start["changes"] == 0
    frozen.check()
    return model, ref, dict(bc=frozen.digest, seed=SEED, sb3=sb3_version, params=PARAMS,
                            episode_kl_limit=EPISODE_KL, bc_kl_limit=BC_KL,
                            initial_states=len(all_x), max_prob_error=float((ppo.probs-bc.probs).abs().max()),
                            initial=start)


def plan(formal=False):
    if formal:
        return [(f"{mode}{i+1:02d}", SEED+2000+2*i+j, mode == "det", False)
                for i in range(10) for j, mode in enumerate(("det", "sampled"))]
    return [(name, SEED+1000+i, name == "det", i < 4) for i, name in
            enumerate(("train1", "train2", "train3", "train4", "det", "sampled"))]


def play(folder, model, name, seed, det, train):
    model.policy.set_training_mode(False)
    warm_sampling(model)
    decision(model, np.zeros((9, 17), dtype=np.float32), True)
    env = traced_arena()
    try:
        collect(folder, name, env, model, seed, det=det, monitor=StopMonitor(not train))
    finally:
        env.close()


def measure(folder, model, name, seed, det, train, *, replay_factory=replay_env):
    stats, buf = verify_episode(folder, name, model, seed, det=det, replay_factory=replay_factory)
    rows = read_rows(folder / (name + ".jsonl"))
    _, d = describe(rows)
    runs = stop_runs(rows)
    stats.update(seed=seed, deterministic=det, training=train, groups=counts(d),
                 max_dt_ms=round(max(r["info"]["dt"] for r in rows[1:])*1000, 3),
                 longest_s=max((r["seconds"] for r in runs), default=0.),
                 starts=sum(bool(r["restart"]) for r in runs),
                 starts_moved=sum((r["displacement"] or 0) > 0 for r in runs),
                 long_share=stats["long_steps"]/stats["steps"])
    assert stats["max_dt_ms"] <= 200 and stats["groups"]["late"]["held"] == stats["long_steps"]
    return stats, buf


def optimize(model, buf, dest, reference):
    result = update(model, buf, dest, preserve_shuffle=True)
    del result["update_ms"]  # Wall time is not a reproducible optimization metric.
    logs = model.logger.name_to_value
    result.update(clip_fraction=float(logs["train/clip_fraction"]),
                  approx_kl=float(logs["train/approx_kl"]),
                  value_loss=float(logs["train/value_loss"]),
                  optimizer_steps=int(model.policy.optimizer.state[model.policy.action_net.weight]["step"]),
                  reference=drift(model, reference))
    return result


def frozen_final(root, setup):
    summary = load(root / "summary.json")
    assert summary["passed"] and summary["setup"] == setup
    path = root / "train4.zip"
    assert sha(path) == summary["frozen_sha256"]
    model = PPO.load(path, device="cpu")
    model.policy.requires_grad_(False)
    model.policy.set_training_mode(False)
    return model


@torch.no_grad()
def verify_stop(folder, model, expected):
    """Replay the failed deterministic prefix without treating it as a terminal rollout."""
    failure = load(folder / "failure.json")
    name = failure["name"]
    assert name == "det01" and not expected["passed"] and not expected["games"]
    rows = read_rows(folder / (name+".jsonl"))
    wire = verify_wire(folder / (name+".wire.jsonl"), rows)
    assert not wire["pending_events"] and failure["step"] == len(rows)-1
    assert failure["raw"] == rows[-1]["raw"] and failure["requested"] == rows[-1]["seq"]
    env, monitor = replay_env(rows), StopMonitor(True)
    error = None
    try:
        x, info = env.reset()
        np.testing.assert_array_equal(x, rows[0]["obs"])
        assert dict(rows[0]["info"], reset_wait_s=0.) == info
        for i, row in enumerate(rows[1:], 1):
            action, value, logp = decision(model, x, True)
            assert (action, value, logp) == (row["action"], row["value"], row["logp"])
            x, reward, done, trunc, info = env.step(action)
            frame_ok(row["raw"])
            np.testing.assert_array_equal(x, row["obs"])
            assert reward == row["reward"] and info == row["info"]
            assert not (done or trunc or row["terminated"] or row["truncated"])
            try:
                monitor(action, info)
            except RuntimeError as exc:
                assert i == len(rows)-1
                error = repr(exc)
    finally:
        env.close()
    assert error and error == failure["error"] == expected["error"]
    obs, d = describe(rows)
    original = FrozenBC().bc.policy.get_distribution(obs[..., :16]).distribution.probs
    final = model.policy.get_distribution(obs).distribution.probs
    assert final.argmax(1).tolist() == d["action"].tolist()
    runs = stop_runs(rows)
    events = []
    for idx in np.flatnonzero((d["loss"] > 0) | ((d["age"] >= 6) & d["near"])):
        i = int(idx)
        events.append(dict(step=i+1, seconds=round(60-rows[i+1]["info"]["remaining_s"], 4),
                           prior=int(d["age"][i]), near=bool(d["near"][i]), loss=float(d["loss"][i]),
                           bc=int(original[i].argmax()), ppo=int(final[i].argmax()),
                           bc_stop=float(original[i, 0]), ppo_stop=float(final[i, 0]),
                           predicted_contact=stop_contact(rows[i]["raw"])))
    stats = summarize(rows, "det", model)
    assert stats["reason"] == "running" and stats["long_hits"] == 2
    return dict(error=error, checkpoint=expected["frozen_sha256"], wire=wire, stats=stats,
                max_dt_ms=round(max(r["info"]["dt"] for r in rows[1:])*1000, 3),
                groups=counts(d), events=events,
                changed_steps=(torch.where(original.argmax(1) != final.argmax(1))[0]+1).tolist(),
                hit_runs=[r for r in runs if any(e["loss"] and r["first"] <= e["step"] <= r["last"]
                                                 for e in events)])


def run(root, live, formal=False):
    model, reference, setup = initialize()
    folder = root / "formal" if formal else root
    result = dict(setup=setup, games={}, passed=False)
    if formal:
        model.env.close()
        model = frozen_final(root, setup)
    if live:
        folder.mkdir(parents=True, exist_ok=False)
    expected = None if live else load(folder / "summary.json")
    try:
        if formal and not live and not expected["passed"]:
            assert expected["frozen_sha256"] == sha(root / "train4.zip")
            assert expected["setup"] == setup and expected["final"] == drift(model, reference)
            report = verify_stop(folder, model, expected)
            archive = REPORTS / "adr115-stop.json"
            if archive.exists():
                assert report == load(archive)
            print(json.dumps(report, indent=2, allow_nan=False))
            return
        for name, seed, det, train in plan(formal):
            if not train and "frozen_sha256" not in result:
                path = root / "train4.zip"
                if not formal:
                    model.env.close()
                    model = PPO.load(path, device="cpu")
                    model.policy.requires_grad_(False)
                    model.policy.set_training_mode(False)
                result["frozen_sha256"] = sha(path)
                result["final"] = drift(model, reference)
                if not formal:
                    assert result["final"] == result["games"]["train4"]["update"]["reference"]
            print("Starting", name, seed, flush=True)
            if live:
                play(folder, model, name, seed, det, train)
            stats, buf = measure(folder, model, name, seed, det, train)
            result["games"][name] = stats
            print(name, {k: stats[k] for k in ("seconds", "damage", "long_hits", "max_dt_ms",
                                               "switches_s", "behavior_flags")}, flush=True)
            check_stats(stats, not train)
            if train:
                path = folder / (name+".zip")
                stats["update"] = u = optimize(model, buf, path if live else BytesIO(), reference)
                if not live:
                    shuffle = np.random.get_state()
                    restored = PPO.load(path, device="cpu")
                    np.random.set_state(shuffle)
                    assert all(torch.equal(v, restored.policy.state_dict()[k])
                               for k, v in model.policy.state_dict().items())
                print("Update", u, flush=True)
                limits(u["kl"], u["reference"]["bc_kl"])
            else:
                assert sha(root / "train4.zip") == result["frozen_sha256"]
            if live:
                save_json(folder / (name+".json"), stats)
            else:
                assert stats == expected["games"][name]
        result["passed"] = True
        if not live:
            assert result == expected
            if not formal:
                assert result == load(REPORTS / "adr115-ppo.json")
    except Exception as exc:
        result["error"] = repr(exc)
        raise
    finally:
        if model.env is not None:
            model.env.close()
        if live:
            save_json(folder / "summary.json", result)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--formal", action="store_true")
    args = parser.parse_args()
    if args.folder:
        run(args.folder, args.live, args.formal)
    else:
        model, _, setup = initialize()
        model.env.close()
        print(setup)
