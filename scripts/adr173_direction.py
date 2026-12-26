"""ADR-173. Paired fresh roll-direction PPO with the same frozen walk and initial gate."""
import argparse
from copy import deepcopy
from pathlib import Path

import torch
from torch import nn

from etg_gym.roll_gate import shift_gate
from etg_gym.roll_loop import SOURCE, WEIGHTS, check_file, require, rp, state_equal
from scripts import adr171_split as timing
from scripts.adr167_pilot import rejection, replay

ARMS = ("inherit", "independent")
COLS = tuple(range(65, 71))
DIR_SCALE, GATE_SCALE = timing.DIR_SCALE, timing.GATE_SCALE


class DirectionHead(nn.Module):
    split = True

    def __init__(self):
        super().__init__()
        self.weight = nn.Parameter(torch.zeros(len(COLS)))
        self.gate = nn.Parameter(torch.zeros(1))

    def distribution(self, obs, base, *, prior=None, explore=None):
        x = obs[:, 1:, 65:71].detach().double()
        score = x @ (self.weight.double()*DIR_SCALE)
        delta = self.gate.double()*GATE_SCALE*x[:, :, 3].amax(1)
        anchor = base.roll
        if prior is not None:
            require(explore is not None and explore.dtype == torch.bool and
                    explore.shape == delta.shape, "Invalid direction exploration mask")
            anchor = torch.where(explore[:, None], prior.roll, anchor)
        return shift_gate(base.replace_roll(anchor+score), delta)


class DirectionLearner(timing.TimingLearner):
    head_type = DirectionHead


class Pilot(timing.Pilot):
    def __init__(self, arm, experiment):
        require(arm in ARMS, "Invalid direction arm")
        super().__init__("split", experiment)
        self.learner_type = DirectionLearner
        self.learner = DirectionLearner(self.model.policy)
        self.independent = arm == "independent"
        self.setup.update(schema="adr173", arm=arm, cols=list(COLS),
                          direction_anchor="uniform" if self.independent else "legacy",
                          timing_driver=self.setup["driver"], driver=rp.sha256(Path(__file__)))

    @torch.no_grad()
    def base(self, x, locks, training):
        # This boundary precedes distance exploration, sampling, logp replay and KL.
        # Replacing only the head's inference logits would leak the old direction at training.
        base = super().base(x, locks, training)
        if self.independent:
            return base.replace_roll(torch.zeros_like(base.roll))
        return base


# Keep ADR-171's validated collection and retry protocol independent of its hash-pinned driver.
def schedule():
    for i in range(12):
        mode = "train" if i < 8 else ("det" if i % 2 == 0 else "sample")
        name = f"train{i+1:02d}" if i < 8 else f"{mode}{1+(i-8)//2}"
        for arm in (ARMS if (i < 8 and i % 2 == 0) or i in (8, 9) else ARMS[::-1]):
            yield arm, name, mode, 17301+i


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
    if not __debug__ or not args.output.resolve().is_relative_to((rp.ROOT/"artifacts/adr173_direction").resolve()):
        parser.error("Require assertions and an ADR-173 output folder")
    run(args.output.resolve(), args.action)
