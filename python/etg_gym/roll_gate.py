"""ADR-165. Independent PPO residual for the probability of starting a roll."""
from pathlib import Path

import torch
from torch import nn

from .roll_loop import DirectionLoop, Learner, joint_kl, require, rp
from .roll_residual import ResidualRollHead, SplitActions


def shift_gate(dist, delta):
    """Add a log-odds residual only where rolling is legal."""
    require(delta.shape == dist.branch[:, 1].shape and torch.isfinite(delta).all(),
            "Invalid gate residual")
    walk, roll = dist.branch.unbind(1)
    logits = torch.stack((walk, roll + delta.to(roll)), 1)
    branch = torch.where(roll.isfinite()[:, None], logits.log_softmax(1), dist.branch)
    return SplitActions(branch, dist.walk, dist.roll)


class GatedRollHead(ResidualRollHead):
    def __init__(self):
        super().__init__()
        self.gate = nn.Parameter(torch.zeros(3*71+1))

    def distribution(self, obs, base, **kwargs):
        dist = super().distribution(obs, base, **kwargs)
        x = obs.detach()
        directions = x[:, 1:]
        features = torch.cat((x[:, 0], directions.mean(1), directions.amax(1)), 1)
        return shift_gate(dist, features @ self.gate[:-1] + self.gate[-1])


@torch.no_grad()
def kl_parts(old, new):
    """Chain rule, checked against the joint table including forced actions."""
    require(torch.equal(old.walk, new.walk), "Conditional walk drift")

    def kl(p, q):
        valid = p.isfinite()
        require(torch.equal(valid, q.isfinite()) and (valid | p.isneginf()).all()
                and (valid | q.isneginf()).all(), "Invalid probability support")
        return float((p.exp()*(p.masked_fill(~valid, 0.)-q.masked_fill(~valid, 0.))).sum(1).mean())

    gate = kl(old.branch, new.branch)
    direction = joint_kl(old, new)
    flat = kl(old.log_joint().flatten(1), new.log_joint().flatten(1))
    require(abs(flat-gate-direction) <= 1e-10, "Joint KL mismatch")
    return dict(gate=gate, direction=direction, flat=flat)


@torch.no_grad()
def behavior(dist):
    free = dist.branch[:, 1].isfinite()
    actions = dist.mode()[free]
    joint = dist.joint()[free]
    return dict(free=len(actions), rolls=int(actions[:, 1].sum()), stops=int((actions[:, 0] == 0).sum()),
                roll_prob=float(joint[:, :, 1].sum()/max(1, len(actions))),
                stop_prob=float(joint[:, 0, 0].sum()/max(1, len(actions))))


class GateLearner(Learner):
    head_type = GatedRollHead

    def mask_gradients(self, sample):
        super().mask_gradients(sample)
        if not sample.base.branch[:, 1].isfinite().any():
            self.head.gate.grad = None

    def policy_kl(self, old, new):
        parts = kl_parts(old, new)
        return parts["gate"] + parts["direction"]

    def optimize(self, trial, buf, bases, old_lp, seed):
        x = torch.from_numpy(buf.observations[:, 0])

        @torch.no_grad()
        def raw():
            return trial.distribution(self.head, x, bases[0], training=False)

        gate = self.head.gate
        previous = gate.detach().clone()
        before = raw()
        result = super().optimize(trial, buf, bases, old_lp, seed)
        after = raw()
        result.update(gate_steps=int(self.opt.state.get(gate, {}).get("step", 0)),
                      gate_change=float((previous-gate.detach()).abs().max()),
                      raw_kl_parts=kl_parts(before, after),
                      before=behavior(before), after=behavior(after))
        return result


class GateLoop(DirectionLoop):
    learner_type = GateLearner

    def __init__(self, prior, *, horizon=180.):
        super().__init__(prior, horizon=horizon, synthetic=True)
        self.setup.update(schema="adr165", gate="stop_mean_max_bias_v1")
        self.setup["sources"]["roll_gate"] = rp.sha256(Path(__file__))
