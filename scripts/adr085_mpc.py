"""Offline paired BC comparison, then optional real-game PPO calibration and eval."""
from pathlib import Path
import argparse
import hashlib
import json
import sys
import time

import gymnasium as gym
import numpy as np
import torch
from stable_baselines3 import PPO

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from etg_gym.bc_data import reconstruct_raw
from etg_gym.mpc import features, DirectionScores, WIDTH, stop_guard
from etg_gym.env import EtgGymEnv
from etg_gym.wrappers import DemoAActionWrapper

OUT = ROOT / "artifacts/adr085_mpc_human"
LEARNED_OUT = ROOT / "artifacts/adr087_learned_risk"
SEED = 20261221


def save(file, payload):
    with (OUT / file).open("x", encoding="utf8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)


class Arena(gym.Env):
    observation_space = gym.spaces.Box(-2., 2., shape=(9, WIDTH), dtype=np.float32)
    action_space = gym.spaces.Discrete(9)

    def __init__(self, predictive=True):
        self.predictive = predictive
        self.base = None

    def observe(self):
        r = self.base.last_raw_obs
        if r["room"].get("escape_count") != 0 or self.base.nonfinite_obs_fields:
            raise ValueError("Invalid game state")
        return features(r, self.previous, self.age, predictive=self.predictive)

    def reset(self, *, seed=None, options=None):
        super().reset(seed=seed)
        if self.base is None:
            self.base = EtgGymEnv(strict_arena_reset=True)
            self.game = DemoAActionWrapper(self.base, roll_enabled=False, move_only=True)
        _, info = self.game.reset()
        self.previous, self.age = 0, 0.
        return self.observe(), info

    def step(self, action):
        move = int(action)
        _, reward, ended, truncated, info = self.game.step(np.array([move, 0]))
        self.age = (self.age if move == self.previous else 0.) + info["dt"]
        self.previous = move
        return self.observe(), reward, ended, truncated, info

    def close(self):
        if self.base is not None:
            self.game.close()


def demos():
    root = ROOT / "artifacts/adr065_human_teleop/sessions"
    sessions = sorted(p for p in root.iterdir() if p.is_dir())
    assert len(sessions) == 3
    result = []
    timings = []
    for folder in sessions:
        samples = []
        files = sorted(folder.glob("episode_*.jsonl"))
        assert len(files) == 5
        for path in files:
            with path.open(encoding="utf8") as f:
                rows = [json.loads(line) for line in f]
            age = 0.
            for i, (r, nxt) in enumerate(zip(rows, rows[1:])):
                assert r["episode"] == nxt["episode"] and r["seq"] < nxt["seq"]
                a, target = r["info"]["human_move"], nxt["info"]["human_move"]
                assert r["action"] == [a, 0] and not r["player"]["rolling"]
                if i:
                    if a != rows[i-1]["info"]["human_move"]:
                        age = 0.
                    age += min(.2, r["t"] - rows[i-1]["t"])
                raw = reconstruct_raw(r)
                start = time.perf_counter()
                obs = features(raw, a, age)
                timings.append(1000 * (time.perf_counter() - start))
                assert Arena.observation_space.contains(obs)
                samples.append((obs, a, target))
        result.append(samples)
    print("Feature ms p50/p95", np.percentile(timings, [50,95]), flush=True)
    return result, [s.name for s in sessions], np.percentile(timings, [50,95]).tolist()


def tensors(samples):
    x, prev, y = zip(*samples)
    return torch.from_numpy(np.stack(x)), torch.tensor(prev), torch.tensor(y)


def new_model(env, fixed_penalty=True):
    return PPO("MlpPolicy", env, policy_kwargs=dict(features_extractor_class=DirectionScores,
               features_extractor_kwargs=dict(fixed_penalty=fixed_penalty),
               net_arch=[], ortho_init=False), learning_rate=1e-4, n_steps=512,
               batch_size=128, n_epochs=4, target_kl=.015, seed=SEED, device="cpu")


def assess(policy, data):
    x, prev, target = data
    with torch.no_grad():
        pred = policy.get_distribution(x).distribution.logits.argmax(dim=1)
    change = prev != target
    return dict(steps=len(x), changes=int(change.sum()), hits=int((pred == target).sum()),
                change_hits=int(((pred==target)&change).sum()),
                held_hits=int(((pred==target)&~change).sum()),
                predicted_switches=int((pred!=prev).sum()))


def fit_bc(train, name):
    model = new_model(Arena(predictive=name != "control"), fixed_penalty=name != "learned")
    policy = model.policy
    with torch.no_grad():
        policy.action_net.weight.copy_(torch.eye(9))
        policy.action_net.bias.zero_()
    opt = torch.optim.Adam(policy.features_extractor.parameters(), lr=.003)
    x, prev, y = train
    if name == "control":
        x = x.clone()
        x[:, :, :5] = 0
    for epoch in range(20):
        for ids in torch.randperm(len(x)).split(128):
            dist = policy.get_distribution(x[ids])
            loss = -(dist.log_prob(y[ids]) * (1. + 2 * (prev[ids]!=y[ids]))).mean()
            policy.zero_grad()
            loss.backward()
            opt.step()
    return model


def offline(variants):
    episodes, sessions, ms = demos()
    train = tensors(episodes[0]+episodes[1])
    valid = tensors(episodes[2])
    evidence = dict(sessions=sessions, timing_ms=ms, training_pairs=len(train[0]))
    for name in variants:
        model = fit_bc(train, name)
        policy = model.policy
        vx = valid[0].clone()
        if name=="control":
            vx[:, :, :5] = 0
        evidence[name] = assess(policy, (vx, *valid[1:]))
        model.save(OUT / name)
        if name == "learned":
            restored = PPO.load(OUT / "learned.zip", device="cpu").policy
            assert not restored.features_extractor.fixed_penalty
            assert assess(restored, valid) == evidence[name]
            masked = vx.clone()
            masked[:, :, :5] = 0
            with torch.no_grad():
                full = restored.get_distribution(vx).distribution.logits
                blank = restored.get_distribution(masked).distribution.logits
                evidence["changed_actions"] = int((full.argmax(1) != blank.argmax(1)).sum())
            evidence["masked"] = assess(restored, (masked, *valid[1:]))
            evidence.update(predictive=True, fixed_penalty=False, seed=SEED)
        print(name, evidence[name], flush=True)
    save("offline.json", evidence)


@torch.inference_mode()
def sample_tempered(policy, obs, temperature):
    policy.set_training_mode(False)
    x, _ = policy.obs_to_tensor(obs)
    logits = policy.get_distribution(x).distribution.logits
    return torch.distributions.Categorical(logits=logits / temperature).sample().item()


@torch.inference_mode()
def guard_action(policy, obs, raw, proposed):
    if proposed:
        return proposed
    choices = stop_guard(raw)
    if not choices:
        return proposed
    x, _ = policy.obs_to_tensor(obs)
    scores = policy.get_distribution(x).distribution.logits[0]
    return choices[scores[choices].argmax().item()]


def live(evaluate_only=False, variant="ppo", temperature=None, episode_count=20, guard=False):
    import statistics
    from etg_gym.telemetry import pack_step

    if temperature is not None and (not evaluate_only or variant != "ppo"
                                    or not 0 < temperature <= 1):
        raise ValueError("Temperature requires frozen PPO and 0 < T <= 1")
    if not evaluate_only and variant != "ppo":
        raise ValueError("Ablations require --evaluate")
    env = Arena(predictive=variant != "control")
    source = ROOT / "artifacts/adr085_mpc_human" if evaluate_only and variant != "learned" else OUT
    checkpoint = source / f"{variant}.zip"
    if evaluate_only and not checkpoint.is_file():
        raise FileNotFoundError(checkpoint)
    if (OUT / "eval.json").exists():
        raise FileExistsError("Preserving evaluation")
    if temperature is not None:
        digest = hashlib.sha256(checkpoint.read_bytes()).hexdigest()
        if digest != "fa5391e029223ed33f010f110486dc19404c1d2ee3c127e458235f0265922a92":
            raise ValueError("Expected the archived ADR-085 PPO")
    model = PPO.load(checkpoint if checkpoint.exists() else OUT / "mpc.zip",
                     env=env, device="cpu")
    try:
        fixed_penalty = model.policy.features_extractor.fixed_penalty
        if fixed_penalty != (variant != "learned"):
            raise ValueError("Checkpoint penalty setting does not match the evaluation")
        if not checkpoint.exists():
            before = model.policy.action_net.weight.detach().clone()
            model.learn(total_timesteps=2048)
            delta = float((model.policy.action_net.weight.detach()-before).abs().max())
            assert delta > 0 and np.isfinite(delta)
            model.save(checkpoint)
            print("PPO steps", model.num_timesteps, "max weight change", delta, flush=True)
            save("train.json", dict(steps=model.num_timesteps, max_change=delta))
        torch.manual_seed(SEED)
        session = OUT / ("eval_" + str(time.time_ns()))
        session.mkdir()
        episodes = []
        for i in range(episode_count):
            det = temperature is None and i%2 == 0
            x, _ = env.reset()
            if i == 0:
                connection = env.base.client.sock
            duration = damage = 0.
            switches = 0
            last = None
            with (session / f"episode_{i+1:04d}.jsonl").open("x", encoding="utf8") as f:
                for step in range(2000):
                    if temperature is None:
                        action, _ = model.predict(x, deterministic=det)
                        a = int(action)
                    else:
                        a = sample_tempered(model.policy, x, temperature)
                    if guard:
                        proposed = a
                        a = guard_action(model.policy, x, env.base.last_raw_obs, proposed)
                    switches += int(last is not None and last != a)
                    last = a
                    x, reward, ended, timeout, info = env.step(a)
                    if connection is None or env.base.client.sock is not connection:
                        raise ConnectionError("Socket changed during evaluation")
                    duration += info["dt"]
                    damage += info["damage_taken"]
                    assert info["fixed"] and info["escape_count"]==0 and not info["effective_roll"]
                    row = pack_step(env.base.last_raw_obs, [a,0], reward, info, i+1, "step",
                                    run_kind="eval")
                    if temperature is not None:
                        row["info"].update(dt=info["dt"], damage_taken=info["damage_taken"])
                    if guard:
                        row["info"]["proposed_move"] = proposed
                    f.write(json.dumps(row, separators=(",",":"))+"\n")
                    if ended or timeout:
                        break
                else:
                    raise RuntimeError("episode exceeded limit")
            rec = dict(index=i+1, deterministic=det, survival_s=round(min(duration,60.),3),
                       damage=damage, switches=switches, steps=step+1,
                       reason=info["episode_reason"])
            episodes.append(rec)
            print(rec, flush=True)
        out = dict(session=session.name, episodes=episodes, reconnects=0,
                   variant=variant, predictive=env.predictive, seed=SEED, fixed_penalty=fixed_penalty,
                   nonfinite=env.base.nonfinite_obs_fields)
        if temperature is not None:
            out.update(temperature=temperature, checkpoint_sha256=digest)
        if guard:
            out["stop_guard"] = True
        for det, key in [(True,"det"),(False,"sampled")]:
            group = [r for r in episodes if r["deterministic"]==det]
            if not group:
                continue
            times = [r["survival_s"] for r in group]
            out[key] = dict(mean=statistics.mean(times), median=statistics.median(times),
                            mean_damage=statistics.mean(r["damage"] for r in group),
                            success=sum(r["reason"]=="timeout" for r in group),
                            switches_s=sum(r["switches"] for r in group)/sum(times))
            print(key, out[key])
        save("eval.json", out)
    finally:
        env.close()


if __name__ == "__main__":
    torch.set_num_threads(1)
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", action="store_true")
    modes.add_argument("--evaluate", action="store_true")
    modes.add_argument("--temperature", type=float, help="Evaluate frozen ADR-085 PPO for 20 sampled games")
    modes.add_argument("--ablation", action="store_true",
                       help="Evaluate the two frozen pre-PPO checkpoints in sequence")
    parser.add_argument("--learned-risk", action="store_true",
                        help="ADR-087: train BC without the fixed penalty, or reload it with --evaluate")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--stop-guard", action="store_true", help="Redirect imminent stop collisions")
    parser.add_argument("--episodes", type=int, default=20,
                        help="episode count for --temperature (default 20; demos only)")
    args = parser.parse_args()
    if args.stop_guard and args.temperature is None:
        parser.error("--stop-guard requires --temperature")
    if args.episodes < 1:
        parser.error("--episodes must be >= 1")
    if args.temperature is None and args.episodes != 20:
        parser.error("--episodes only applies to --temperature")
    if args.learned_risk and (args.live or args.ablation or args.temperature is not None):
        parser.error("--learned-risk supports only offline training or --evaluate")
    if args.temperature is not None:
        OUT = ROOT / "artifacts" / ("adr090_guard" if args.stop_guard else "adr088_temperature")
    OUT = args.out or (LEARNED_OUT if args.learned_risk else OUT)
    OUT.mkdir(exist_ok=True, parents=True)
    if args.temperature is not None:
        live(evaluate_only=True, temperature=args.temperature, episode_count=args.episodes,
             guard=args.stop_guard)
    elif args.ablation:
        root = OUT
        for variant in ("mpc", "control"):
            OUT = root / variant
            OUT.mkdir(exist_ok=True, parents=True)
            print("Evaluating", variant, flush=True)
            live(True, variant)
    elif args.live or args.evaluate:
        live(args.evaluate, "learned" if args.learned_risk else "ppo")
    else:
        variants = ("learned",) if args.learned_risk else ("control", "mpc")
        if (OUT / "offline.json").exists() or any((OUT / f"{v}.zip").exists() for v in variants):
            raise FileExistsError("Preserving offline evidence")
        offline(variants)
