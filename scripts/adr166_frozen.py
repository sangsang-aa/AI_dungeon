"""Four fresh, frozen double-red episodes. No optimization or checkpoint import."""
import argparse
from copy import deepcopy
from pathlib import Path

import torch

from etg_gym import roll_gate
from etg_gym.ipc import EtgClient
from etg_gym.roll_credit_audit import audit_windows
from etg_gym.roll_loop import (DLL, PLUGIN, SOURCE, WEIGHTS, DirectionLoop, check_file,
                               require, rp, state_equal)

PLAN = {"original": ("original", "train", 16601), "distance": ("distance", "train", 16601),
        "det": ("distance", "det", 16602), "sample": ("distance", "sample", 16603)}
FILES = ("setup.json", "episode.jsonl", "episode.wire.jsonl", "ready.json")


class FrozenLoop(DirectionLoop):
    learner_type = roll_gate.GateLearner

    def __init__(self, name):
        prior, self.mode, self.seed = PLAN[name]
        super().__init__(prior, horizon=30., synthetic=False)
        self.setup.update(schema="adr166", frozen=True, name=name, game_seed=20261108,
                          gate="stop_mean_max_bias_v1", script=rp.sha256(Path(__file__)))
        self.setup["sources"]["roll_gate"] = rp.sha256(Path(roll_gate.__file__))
        self.learner.head.requires_grad_(False)
        self.learner.value.requires_grad_(False)
        self.initial = deepcopy(self.snapshot())

    def snapshot(self):
        return self.model.policy.state_dict(), self.model.policy.optimizer.state_dict(), self.learner.state()

    def restore(self, *args, **kwargs):
        raise ValueError("Frozen probe does not import checkpoints")

    def run(self, folder):
        folder.mkdir(parents=True, exist_ok=False)
        phase = "preflight"
        try:
            check_file(PLUGIN, DLL)
            check_file(SOURCE, WEIGHTS)
            require(state_equal(self.initial, self.snapshot()), "Preflight state drift")
            ready = rp.wait_ready(rp.PERF_LOG, 90)
            require(ready, "Game not ready")
            rp.save_new_json(folder/"ready.json", ready)
            phase = "capture"
            self._capture(folder, self.mode, self.seed, EtgClient())
            phase = "verification"
            result = self.audit(folder)
            rp.save_new_json(folder/"accepted.json", result)
            return result
        except Exception as exc:
            rp.save_new_json(folder/"failure.json", dict(phase=phase, error=repr(exc), updates=0))
            raise

    @torch.no_grad()
    def audit(self, folder):
        require(not (folder/"checkpoint.pt").exists(), "Unexpected checkpoint")
        stats, buf, bases, lp = self.verify(folder, self.mode, self.seed)
        rows = rp.read_rows(folder/"episode.jsonl")
        steps = rows[1:]
        x = torch.from_numpy(buf.observations[:, 0])
        a = torch.from_numpy(buf.actions[:, 0]).long()
        free = torch.tensor([r["lock"] == 0 for r in steps])
        train = self.mode == "train"
        base = bases[int(train)]
        dist = self.trial.distribution(self.learner.head, x, base, training=train)
        joint = dist.joint()
        # Independent probability-space implementation of the exploration transfer.
        direction = base.roll.exp()
        if train and self.trial.prior == "distance":
            hint = x[:, 1:, 68] > 0
            weights = hint * (10*x[:, 1:, 67].double()-1).clamp(0, 1)
            removed = direction * (~hint) * (.75*weights.amax(1, keepdim=True))
            direction = direction-removed + removed.sum(1, keepdim=True)*(
                weights/weights.sum(1, keepdim=True).clamp_min(1e-15))
        expected = base.joint()
        expected[:, 1:, 1] = base.branch[:, 1:].exp()*direction
        error = float((expected-joint).abs().max())
        require(error <= 1e-12 and not joint[:, 0, 1].any(), "Unexpected joint distribution")
        raw = self.trial.distribution(self.learner.head, x, bases[0], training=False)
        require(float((raw.joint()-bases[0].joint()).abs().max()) <= 1e-12, "Evaluation drift")
        if self.mode == "det":
            require(torch.equal(a, raw.mode()), "Deterministic action mismatch")
        changed = free & ((dist.roll.exp()-base.roll.exp()).abs().amax(1) > 1e-10)
        logp_error = float((lp-expected[torch.arange(len(a)), a[:, 0], a[:, 1]].log()).abs().max())
        value_error = float((self.learner.value(x).flatten().double() -
                             torch.tensor([r["value"] for r in steps], dtype=torch.double)).abs().max())
        require(max(logp_error, value_error) <= 1e-5, "Batched probability or value drift")
        require(all(0 < r["info"]["dt"] <= .2 for r in steps), "Bad clock")
        starts = [r for r in steps if r["info"]["roll_started"]]
        stops = [r for r in steps if r["action"] == [0, 0]]
        require(len(starts) == int(a[:, 1].sum()) == stats["starts"], "Launch count mismatch")
        require(state_equal(self.initial, self.snapshot()), "Frozen state drift")
        stats.update(free=int(free.sum()), modified=int(changed.sum()), joint_error=error,
                     logp_error=logp_error, value_error=value_error,
                     max_dt=max(r["info"]["dt"] for r in steps),
                     stops=len(stops), stop_hits=sum(r["info"]["damage_taken"] > 0 for r in stops),
                     threatened=sum(r["raw"]["events"]["roll"]["threats"] > 0 for r in starts),
                     matched=len(audit_windows(rows)))
        return dict(stats=stats, updates=0, files={k: rp.sha256(folder/k) for k in FILES})


def run(root, live):
    results = {}
    if live:
        root.mkdir(parents=True, exist_ok=False)
    for name in PLAN:
        folder = root/name
        loop = FrozenLoop(name)
        if live:
            print("Preparing", name, flush=True)
            record = loop.run(folder)
        else:
            record = rp.load_json(folder/"accepted.json")
            require(record == loop.audit(folder), "Result mismatch")
        stats = record["stats"]
        results[name] = {k: v for k, v in stats.items() if k not in ("rolls", "transfers")}
        print(name, results[name], flush=True)
    covered = (results["distance"]["modified"] > 0
               and all(sum(results[k][field] for k in ("original", "distance")) > 0
                       for field in ("starts", "locks")))
    summary = dict(covered=covered, updates=0, results=results)
    if live:
        rp.save_new_json(root/"final.json", summary)
    else:
        require(summary == rp.load_json(root/"final.json"), "Summary mismatch")
    require(covered, "Incomplete behavioral coverage")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--live", action="store_true")
    action.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if not __debug__ or not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr166_frozen").resolve()):
        parser.error("Require assertions and an ADR-166 output folder")
    run(args.output.resolve(), args.live)
