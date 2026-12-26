"""ADR-164: fresh whole-episode direction PPO. No training from imported tapes."""
from copy import deepcopy
from dataclasses import replace
import json
import math
from pathlib import Path

import numpy as np
import torch
from torch import nn

from . import roll_ppo as rp
from .roll_credit_audit import audit_windows
from .roll_residual import ResidualRollHead, SplitActions
from .roll_trial import DirectionSample, DirectionTrial

SOURCE = rp.ROOT/"artifacts/adr149_paired/pair_20261225_2025/run/launch/train06.zip"
WEIGHTS = "efb7c48d8b5b1339ca3a18cd8e0df50e423cf06ebef8dc70c0338c280ebb94db"
DLL = "e2cefbcca1ade1a7edbbefa954368c698b84d67976c62a855ea986a054855cd4"
PLUGIN = rp.PERF_LOG.parent/"plugins/EtgGym/EtgGym.dll"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_file(path, expected):
    require(rp.sha256(path) == expected, f"Digest mismatch: {path}")


def state_equal(a, b):
    if isinstance(a, torch.Tensor):
        return torch.equal(a, b)
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(state_equal(v, b[k]) for k, v in a.items())
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(state_equal(x, y) for x, y in zip(a, b))
    return a == b


def joint_kl(old, new):
    # Direction is the only branch that changes. Locked rows have zero roll mass.
    conditional = (old.roll.exp()*(old.roll-new.roll)).sum(1)
    return float((old.branch[:, 1].exp()*conditional).mean())


class Learner:
    """Isolated trainable modules. Candidate updates commit only after verification."""

    head_type = ResidualRollHead

    def __init__(self, frozen):
        self.head = self.head_type()
        self.value = deepcopy(nn.Sequential(frozen.vf_features_extractor,
                                             frozen.mlp_extractor.value_net,
                                             frozen.value_net)).requires_grad_(True)
        self.params = list(self.head.parameters()) + list(self.value.parameters())
        self.opt = torch.optim.Adam(self.params, lr=rp.PARAMS["learning_rate"], eps=1e-5)
        self.episodes = self.steps = 0

    def state(self):
        return dict(head=self.head.state_dict(), value=self.value.state_dict(),
                    optimizer=self.opt.state_dict(), episodes=self.episodes, steps=self.steps)

    def load(self, state):
        self.head.load_state_dict(state["head"])
        self.value.load_state_dict(state["value"])
        self.opt.load_state_dict(state["optimizer"])
        self.episodes, self.steps = state["episodes"], state["steps"]
        self.validate()
        require(state_equal(self.state(), state), "Checkpoint did not round-trip")

    def validate(self):
        for p in self.params:
            require(torch.isfinite(p).all(), "Nonfinite parameter")
            for item in self.opt.state.get(p, {}).values():
                require(torch.isfinite(item).all(), "Nonfinite Adam state")

    def mask_gradients(self, sample):
        # Do not advance Adam momentum for the direction on walk-only batches.
        if not sample.actions[:, 1].any():
            self.head.weight.grad = None

    def policy_kl(self, old, new):
        require(torch.equal(old.walk, new.walk) and torch.equal(old.branch, new.branch), "Frozen gate drift")
        return joint_kl(old, new)

    def optimize(self, trial, buf, bases, old_lp, seed):
        params = rp.PARAMS
        x = torch.from_numpy(buf.observations[:, 0])
        a = torch.from_numpy(buf.actions[:, 0]).long()
        ret = torch.from_numpy(buf.returns[:, 0])
        adv = torch.from_numpy(buf.advantages[:, 0])
        require(params["normalize_advantage"] and params["ent_coef"] == 0
                and params["clip_range_vf"] is None, "Unsupported PPO configuration")

        @torch.no_grad()
        def distributions():
            return [trial.distribution(self.head, x, base, training=mode)
                    for mode, base in zip((False, True), bases, strict=True)]

        before = distributions()
        initial = float(((before[1].log_prob(a)-old_lp).exp()-1).abs().max())
        require(initial <= 1e-5, "Off-policy rollout")
        n = len(x)
        size = min(n, params["batch_size"])
        while n % size == 1:
            size -= 1
        rng = torch.Generator().manual_seed(seed+1000)
        batches = 0
        previous = self.head.weight.detach().clone()
        for _ in range(params["n_epochs"]):
            for index in torch.randperm(n, generator=rng).split(size):
                b = bases[1]
                sub = SplitActions(b.branch[index], b.walk[index], b.roll[index])
                sample = DirectionSample(trial.prior, a[index], old_lp[index], x[index], sub)
                z = adv[index]
                z = (z-z.mean())/(z.std()+1e-8)
                actor, ratio = trial.loss(self.head, sample, z, clip=params["clip_range"])
                approx = float((ratio.detach()-1-ratio.detach().log()).mean())
                require(approx <= 1.5*params["target_kl"], "Minibatch KL exceeded")
                vf = (self.value(x[index]).flatten()-ret[index]).square().mean()
                loss = actor + params["vf_coef"]*vf
                self.opt.zero_grad(set_to_none=True)
                loss.backward()
                self.mask_gradients(sample)
                nn.utils.clip_grad_norm_(self.params, params["max_grad_norm"], error_if_nonfinite=True)
                self.opt.step()
                batches += 1
        self.validate()
        after = distributions()
        raw_kl, train_kl = [self.policy_kl(p, q) for p, q in zip(before, after)]
        require(all(math.isfinite(k) and -1e-12 <= k <= rp.EPISODE_KL for k in (raw_kl, train_kl)),
                "Whole-episode KL exceeded")
        self.episodes += 1
        self.steps += n
        with torch.no_grad():
            change = (after[0].joint()-before[0].joint()).abs()
            return dict(initial_ratio_error=initial, raw_kl=raw_kl, train_kl=train_kl,
                        raw_roll_change=float(change[:, :, 1].max()),
                        mode_changes=int((after[0].mode() != before[0].mode()).any(1).sum()),
                        value_change=float((self.value(x).flatten()-torch.from_numpy(buf.values[:, 0])).abs().max()),
                        head_change=float((previous-self.head.weight).abs().max()),
                        batch_size=size, batches=batches,
                        adam_steps=int(self.opt.state.get(self.head.weight, {}).get("step", 0)),
                        value_steps=int(self.opt.state[self.params[-1]]["step"]),
                        total_steps=self.steps, episodes=self.episodes)


class DirectionLoop:
    """Only collect() through run() can produce an update. Replaying a file is read-only."""

    learner_type = Learner

    def __init__(self, prior, *, horizon=180., synthetic=True):
        if not __debug__:
            raise RuntimeError("Assertions required for independent replay")
        require(prior in ("original", "distance") and type(synthetic) is bool, "Invalid experiment")
        check_file(SOURCE, WEIGHTS)
        self.synthetic = synthetic
        if not synthetic:
            check_file(PLUGIN, DLL)
        self.cfg = replace(rp.preset_config("adr148_mix"), horizon=float(horizon),
                           init_from=SOURCE.relative_to(rp.ROOT).as_posix(), init_sha256=WEIGHTS)
        self.trial = DirectionTrial(prior)
        torch.set_num_threads(1)
        self.model = rp.PPO.load(SOURCE, device="cpu")
        policy = self.model.policy
        policy.set_training_mode(False)
        policy.requires_grad_(False)
        self.learner = self.learner_type(policy)
        self.parent = WEIGHTS
        modules = ("roll_loop", "roll_trial", "roll_split", "roll_residual", "directed", "roll_env",
                   "roll_ppo", "mpc", "roll_guide", "roll_prediction", "env", "dodge", "ipc",
                   "outcome", "wrappers", "temporal", "roll_credit_audit")
        self.setup = dict(schema="adr164", synthetic=synthetic, dll=DLL,
                          sources={m: rp.sha256(Path(__file__).with_name(m+".py")) for m in modules},
                          train=self.trial.setup(self.cfg, training=True, weights=WEIGHTS),
                          evaluation=self.trial.setup(self.cfg, training=False, weights=WEIGHTS),
                          optimizer_eps=1e-5, shuffle_offset=1000, torch=str(torch.__version__))
        self.setup = json.loads(json.dumps(self.setup, allow_nan=False))

    @torch.no_grad()
    def base(self, x, locks, training):
        policy = self.model.policy
        with policy.locked(locks), policy.mixed(training and self.cfg.sharpen_moves):
            return SplitActions.from_legacy(policy.get_distribution(x))

    @torch.no_grad()
    def decide(self, obs, lock, mode):
        x = torch.from_numpy(obs[None])
        train = mode == "train"
        dist = self.trial.distribution(self.learner.head, x, self.base(x, [lock], train), training=train)
        action = dist.mode() if mode == "det" else dist.sample()
        value = self.learner.value(x).item()
        lp = dist.log_prob(action).item()
        require(math.isfinite(value) and math.isfinite(lp), "Nonfinite policy output")
        return action[0].tolist(), value, lp

    def _play(self, client, mode, seed, rows, *, replay):
        training = mode == "train"
        if replay:
            env = self.trial.replay_env(client, self.cfg, training=training)
        else:
            env = rp.make_roll_env(client, **rp._env_kwargs(self.cfg, training), **self.trial.versions())
        try:
            with torch.random.fork_rng(devices=[]), rp.bounded_capture():
                torch.manual_seed(seed)
                for i in range(rp.step_cap(self.cfg.horizon)):
                    lock = env.lock
                    if i == 0:
                        obs, info = env.reset()
                        connection = client.sock
                        a = value = lp = None
                        reward, done, trunc = 0., False, False
                    else:
                        a, value, lp = self.decide(obs, lock, mode)
                        env.origin_native = True
                        obs, reward, done, trunc, info = env.step(a)
                        require(info["roll_direction_locked"] == bool(lock), "Lock mismatch")
                    rp.frame_ok(env.last_raw, rp.roster_guids(self.cfg.roster))
                    require(not trunc and client.sock is connection, "Truncated or disconnected")
                    rows.append(dict(obs=obs.tolist(), raw=env.last_raw, info=info, seq=client.seq,
                                     action=a, value=value, logp=lp, lock=lock, reward=reward,
                                     terminated=done, truncated=trunc))
                    if done:
                        return
                raise RuntimeError("Missing episode boundary")
        finally:
            env.close()

    def _metadata(self, mode, seed):
        require(mode in ("train", "det", "sample") and type(seed) is int, "Invalid mode or seed")
        return dict(setup=self.setup, parent=self.parent, mode=mode, seed=seed,
                    episode=self.learner.episodes)

    def _capture(self, folder, mode, seed, client):
        rp.save_new_json(folder/"setup.json", self._metadata(mode, seed))
        rows = []
        trace = rp.TraceClient(client)
        try:
            self._play(trace, mode, seed, rows, replay=False)
        finally:
            trace.save(folder/"episode.wire.jsonl")
            with (folder/"episode.jsonl").open("x", encoding="utf8") as f:
                for row in rows:
                    f.write(json.dumps(row, allow_nan=False)+"\n")

    def verify(self, folder, mode, seed):
        require(not (folder/"failure.json").exists(), "Rejected attempt")
        require(rp.load_json(folder/"setup.json") == self._metadata(mode, seed), "Different setup or parent")
        rows = rp.read_rows(folder/"episode.jsonl")
        rp._require_complete_episode(rows)
        wire = rp.Wire(rp.read_rows(folder/"episode.wire.jsonl"))
        replay = []
        self._play(wire, mode, seed, replay, replay=True)
        wire.finish()
        require(len(rows) == len(replay), "Wrong episode length")
        for i, (old, new) in enumerate(zip(rows, replay)):
            require(old == new, f"Episode mismatch at step {i}")
        np.testing.assert_array_equal(self.trial.reconstruct(rows, self.cfg), [r["obs"] for r in rows])
        train = mode == "train"
        rewards, transfers = rp.training_rewards(rows, self.cfg, train=train, bonus=train,
                                                trace=["native"]*(len(rows)-1))
        locks = [r["lock"] for r in rows[1:]]
        buf, error = rp.build_buffer(self.model, rows, locks, rewards=rewards)
        x = torch.from_numpy(buf.observations[:, 0])
        old_lp = torch.tensor([r["logp"] for r in rows[1:]], dtype=torch.double)
        bases = [self.base(x, locks, t) for t in (False, True)]
        with torch.no_grad():
            dist = self.trial.distribution(self.learner.head, x, bases[int(train)], training=train)
            if self.learner.episodes == 0:
                torch.testing.assert_close(self.learner.value(x), self.model.policy.predict_values(x),
                                           atol=1e-6, rtol=0)
            actions = torch.from_numpy(buf.actions[:, 0]).long()
            require(float((dist.log_prob(actions)-old_lp).abs().max()) <= 1e-5, "Batch logp mismatch")
            require(float((self.learner.value(x).flatten()-torch.from_numpy(buf.values[:, 0])).abs().max())
                    <= 1e-5, "Batch value mismatch")
        stats = summarize(rows, transfers, train)
        stats.update(gae_error=error, locks=sum(bool(v) for v in locks))
        return stats, buf, bases, old_lp

    def _checkpoint(self, folder, candidate):
        path = folder/"checkpoint.pt"
        with path.open("xb") as file:
            torch.save(dict(setup=self.setup, parent=self.parent, learner=candidate.state()), file)
        payload = torch.load(path, map_location="cpu", weights_only=True)
        require(state_equal(payload["learner"], candidate.state()), "Checkpoint mismatch")
        return rp.sha256(path)

    def restore(self, folder, *, expected):
        require(not (folder/"failure.json").exists(), "Rejected attempt")
        record = rp.load_json(folder/"accepted.json")
        require(record["mode"] == "train" and record["checkpoint"] == expected, "Wrong checkpoint")
        for name in ("setup.json", "episode.jsonl", "episode.wire.jsonl"):
            check_file(folder/name, record["files"][name])
        path = folder/"checkpoint.pt"
        check_file(path, expected)
        payload = torch.load(path, map_location="cpu", weights_only=True)
        require(payload["setup"] == self.setup and payload["parent"] == record["parent"],
                "Different experiment or predecessor")
        if self.learner.episodes:
            require(payload["parent"] == self.parent, "Different checkpoint lineage")
        fresh = self.learner_type(self.model.policy)
        fresh.load(payload["learner"])
        require(fresh.episodes > self.learner.episodes and fresh.episodes == record["update"]["episodes"]
                and fresh.steps == record["update"]["total_steps"],
                "Stale checkpoint")
        self.learner, self.parent = fresh, expected

    def run(self, folder, mode, seed, *, client=None):
        """Fresh capture, independent verification, optional update, then a commit marker."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=False)
        phase = "preflight"
        try:
            if self.synthetic:
                require(client is not None and not isinstance(client, rp.Wire), "Expected interactive test client")
            else:
                from .ipc import EtgClient
                require(client is None, "Live capture requires the game client")
                check_file(PLUGIN, DLL)
                require(rp.wait_ready(rp.PERF_LOG, 90), "Game not ready")
                client = EtgClient()
            phase = "capture"
            self._capture(folder, mode, seed, client)
            phase = "replay"
            stats, buf, bases, old_lp = self.verify(folder, mode, seed)
            update = checkpoint = None
            if mode == "train":
                phase = "update"
                candidate = deepcopy(self.learner)
                update = candidate.optimize(self.trial, buf, bases, old_lp, seed)
                phase = "checkpoint"
                checkpoint = self._checkpoint(folder, candidate)
            files = {name: rp.sha256(folder/name) for name in
                     ("setup.json", "episode.jsonl", "episode.wire.jsonl")}
            result = dict(mode=mode, seed=seed, parent=self.parent, stats=stats,
                          files=files, update=update, checkpoint=checkpoint)
            rp.write_atomic(folder/"accepted.json", result)
            if mode == "train":
                self.learner, self.parent = candidate, checkpoint
            return result
        except Exception as exc:
            rp.save_new_json(folder/"failure.json", dict(phase=phase, error=repr(exc), parent=self.parent,
                                                        episodes=self.learner.episodes))
            raise


def roll_outcomes(rows):
    """Per-roll observations, timed relative to the decision ACK, not exact collision time."""
    events = []
    for i, row in enumerate(rows[1:], 1):
        ev = row["raw"]["events"]["roll"]
        if row["info"]["roll_started"]:
            events.append(dict(step=i, roll_id=ev["id"], direction=row["action"][0],
                               idle=ev["vulnerable"] and not ev["threats"],
                               hit_acks=[], crossed=False, contact=False))
        if not events:
            continue
        event = events[-1]
        event.update(contact=ev["contact"], crossed=ev["crossed"])
        if row["info"]["damage_taken"]:
            start = event["step"]
            if i == start or row["info"]["roll_direction_locked"]:
                event["hit_acks"].append(round(row["raw"]["time"]-rows[start-1]["raw"]["time"], 6))
    return events


def summarize(rows, transfers, train):
    windows = audit_windows(rows)
    steps = rows[1:]
    effective = sum(w["clean"] for w in windows)
    require(len(transfers) == (effective if train else 0), "Incorrect launch attribution")
    survival = math.fsum(r["info"]["survival_reward"] for r in steps)
    score = math.fsum(r["reward"] for r in steps)
    paid = math.fsum(r["info"]["applied_bonus"] for r in steps)
    fees = math.fsum(r["info"]["wall_pin_penalty"]+r["info"]["idle_roll_penalty"] for r in steps)
    potential = math.fsum(r["info"]["cross_potential_bonus"] for r in steps)
    require(abs(score-survival-paid+fees-potential) < 1e-8, "Reward mismatch")
    require(not (not train and (paid or fees or potential)), "Evaluation shaping enabled")
    rolls = roll_outcomes(rows)
    return dict(steps=len(steps), score=score, survival=survival, fees=fees, potential=potential,
                paid=paid, effective=effective, transfers=transfers, end=steps[-1]["info"]["episode_reason"],
                seconds=math.fsum(r["info"]["credited_dt"] for r in steps),
                starts=len(rolls), crossed=sum(e["crossed"] for e in rolls),
                contacts=sum(e["contact"] for e in rolls), idle=sum(e["idle"] for e in rolls),
                transition_hits=sum(.25 < t <= .40 for e in rolls for t in e["hit_acks"]),
                rolls=rolls,
                damage=math.fsum(r["info"]["damage_taken"] for r in steps))
