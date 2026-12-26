"""Isolated two-arm training on fresh ADR-171 interactions only."""
import argparse
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn

from etg_gym.roll_gate import GateLearner, shift_gate
from etg_gym.roll_loop import SOURCE, WEIGHTS, check_file, require, rp, state_equal
from scripts import adr167_pilot as pilot
from scripts.adr167_pilot import focus, rejection, replay

ARMS = ("joint", "split")
COLS = (65, 66, 67, 69, 70)
DIR_SCALE, GATE_SCALE = 128., 2048.


class TimingHead(nn.Module):
    split = False

    def __init__(self):
        super().__init__()
        self.weight = nn.Parameter(torch.zeros(len(COLS)))
        self.gate = nn.Parameter(torch.zeros(1))

    def distribution(self, obs, base, *, prior=None, explore=None):
        # Use the unaltered policy to compute roll mass. The exploration prior
        # can change conditional direction only, never this gate.
        x = obs[:, 1:].detach().double()
        safety = x[:, :, COLS] @ (self.weight.double()*DIR_SCALE)
        hint = x[:, :, 68]
        gain = self.gate.double()*GATE_SCALE
        if self.split:
            score = safety
            delta = gain*hint.amax(1)
        else:
            score = safety+gain*hint
            delta = (base.roll+safety).log_softmax(1).add(gain*hint).logsumexp(1)
        anchor = base.roll
        if prior is not None:
            require(explore is not None and explore.dtype == torch.bool and
                    explore.shape == delta.shape, "Invalid direction exploration mask")
            anchor = torch.where(explore[:, None], prior.roll, anchor)
        return shift_gate(base.replace_roll(anchor+score), delta)


class SplitHead(TimingHead):
    split = True


class TimingLearner(GateLearner):
    head_type = TimingHead

    def mask_gradients(self, sample):
        free = sample.base.branch[:, 1].isfinite()
        active = free & (sample.obs[:, 1:, 68].amax(1) > 0)
        if not active.any():
            self.head.gate.grad = None
        # In the joint arm the roll mass also depends on the safety logits.
        if not sample.actions[:, 1].any() and (self.head.split or not active.any()):
            self.head.weight.grad = None

    def optimize(self, trial, buf, bases, old_lp, seed):
        result = super().optimize(trial, buf, bases, old_lp, seed)
        result.update(timing=float(self.head.gate.detach()[0])*GATE_SCALE,
                      safety=(self.head.weight.detach()*DIR_SCALE).tolist())
        return result


class SplitLearner(TimingLearner):
    head_type = SplitHead


class Pilot(pilot.Pilot):
    def __init__(self, arm, experiment):
        require(arm in ARMS, "Unknown timing arm")
        super().__init__("gate", experiment)
        self.learner_type = SplitLearner if arm == "split" else TimingLearner
        self.learner = self.learner_type(self.model.policy)
        self.setup.update(schema="adr171", arm=arm, cols=list(COLS), gate_scale=GATE_SCALE,
                          direction_scale=DIR_SCALE, timing=arm, driver=rp.sha256(Path(__file__)))

    @torch.no_grad()
    def verify(self, folder, mode, seed):
        s, buf, bases, lp = super().verify(folder, mode, seed)
        x = torch.from_numpy(buf.observations[:, 0])
        a = torch.from_numpy(buf.actions[:, 0]).long()
        free = bases[0].branch[:, 1].isfinite()
        hint = free & (x[:, 1:, 68].amax(1) > 0)
        launch = a[:, 1].bool()
        selected = x[torch.arange(len(x)), a[:, 0]]
        s.update(hint=int(hint.sum()), hint_roll=int((hint & launch).sum()),
                 close=int((launch & (selected[:, 67] <= .1)).sum()),
                 late=int((launch & (selected[:, 69] > 0)).sum()))
        return s, buf, bases, lp


def schedule():
    for i in range(12):
        mode = "train" if i < 8 else ("det" if i % 2 == 0 else "sample")
        name = f"train{i+1:02d}" if i < 8 else f"{mode}{1+(i-8)//2}"
        for arm in (ARMS if (i < 8 and i % 2 == 0) or i in (8, 9) else ARMS[::-1]):
            yield arm, name, mode, 17101+i


def run(root, action):
    live = action != "verify"
    if action == "live":
        root.mkdir(parents=True, exist_ok=False)
    identity = root.resolve().as_posix()
    loops = {arm: Pilot(arm, identity) for arm in ARMS}
    plan = dict(schedule=[list(item) for item in schedule()], setups={k: v.setup for k, v in loops.items()})
    if action == "live":
        rp.save_new_json(root/"plan.json", plan)
    require(rp.load_json(root/"plan.json") == plan, "Pilot manifest mismatch")
    if action == "resume":
        require(not (root/"final.json").exists(), "Already complete")
    summary = {}
    activate = live
    for arm, name, mode, seed in schedule():
        loop = loops[arm]
        key = arm+"/"+name
        rejected = []
        for attempt in range(3):
            folder = root/key/str(attempt)
            if (folder/"failure.json").exists():
                rejected.append(rejection(loop, folder, mode, seed))
                continue
            if folder.exists():
                record = replay(loop, folder, mode, seed)
            else:
                require(live, "Missing episode: "+key)
                check_file(SOURCE, WEIGHTS)
                if activate:
                    focus()
                    activate = False
                print("Collecting", key, attempt, seed, flush=True)
                before = deepcopy(loop.learner.state())
                try:
                    record = loop.run(folder, mode, seed)
                except Exception:
                    require(state_equal(before, loop.learner.state()), "State drift after failure")
                    if not (folder/"failure.json").is_file():
                        raise
                    rejected.append(rejection(loop, folder, mode, seed))
                    print("Rejected", key, attempt, rejected[-1], flush=True)
                    activate = True
                    continue
                if mode != "train":
                    require(state_equal(before, loop.learner.state()), "Evaluation drift")
            break
        else:
            raise RuntimeError("Attempt limit: "+key)
        stats = {k: v for k, v in record["stats"].items() if k not in ("rolls", "transfers")}
        summary[key] = dict(attempt=attempt, rejected=rejected, stats=stats, update=record["update"],
                            checkpoint=record["checkpoint"], digest=rp.sha256(folder/"accepted.json"))
        print("Accepted", key, stats["steps"], stats["starts"], stats["effective"], stats["damage"], stats["contacts"], stats["stop_hits"],
              record["update"] and record["update"]["raw_kl"], flush=True)
    if live:
        rp.save_new_json(root/"final.json", summary)
    require(rp.load_json(root/"final.json") == summary, "Summary mismatch")
    print("Verified", len(summary), "episodes", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    for flag in ("live", "resume", "verify"):
        group.add_argument("--"+flag, action="store_const", dest="action", const=flag)
    args = parser.parse_args()
    if not __debug__ or not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr171_split").resolve()):
        parser.error("Require assertions and an ADR-171 output folder")
    run(args.output.resolve(), args.action)
