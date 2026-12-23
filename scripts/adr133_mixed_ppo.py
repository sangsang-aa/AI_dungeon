"""One fresh eight-episode PPO batch with ADR-132 sampling and ordinary evaluation."""
import argparse
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path

import numpy as np
import torch
from stable_baselines3.common.utils import FloatSchedule

if __package__:
    from . import adr132_coverage as c
    from .adr131_behavior import heldout
else:
    import adr132_coverage as c
    from adr131_behavior import heldout

p, t = c.p, c.t
LR = 2.5e-5


def plan():
    for i in range(8):
        yield f"train{i+1:02d}", p.SEED+6000+i, False, True
    for prefix, offset, pairs in (("short", 6100, 1), ("formal", 6200, 10)):
        for i in range(pairs):
            for j, mode in enumerate(("det", "sampled")):
                yield f"{prefix}_{mode}{i+1:02d}", p.SEED+offset+2*i+j, j == 0, False


def gradient_check():
    x = torch.linspace(-2., 2., 45, dtype=torch.float64).reshape(5, 9).requires_grad_()
    u = x.softmax(-1)
    sharp = u**6
    direct = (.25*u+.75*sharp/sharp.sum(-1, keepdim=True)).log()
    for logq in (direct, c.mixture(x)):
        entropy = -(logq.exp()*logq).sum(-1)
        grad, = torch.autograd.grad(logq.diagonal().sum()+entropy.mean(), x)
        if logq is direct:
            expected = grad
        else:
            torch.testing.assert_close(grad, expected, rtol=1e-9, atol=1e-12)


def configure(model):
    model.learning_rate = LR
    model.lr_schedule = FloatSchedule(LR)
    for group in model.policy.optimizer.param_groups:
        group["lr"] = LR


@torch.no_grad()
def base(policy, x):
    return policy.get_distribution(x).distribution


def optimize(model, buf, dest, ref, events):
    policy = model.policy
    x = torch.from_numpy(buf.observations[:, 0].copy())
    adv = buf.advantages[:, 0].copy()
    before = base(policy, x)
    with ExitStack() as stack:
        def restore(policy):
            stack.enter_context(c.sampling(policy, "mix"))
        restore(policy)
        update = p.update(model, buf, dest, preserve_shuffle=True, restore_distribution=restore)
    del update["update_ms"]
    after = base(policy, x)
    logs = model.logger.name_to_value
    update.update(base_kl=float(torch.distributions.kl_divergence(before, after).mean()),
                  lr=float(logs["train/learning_rate"]), clip_fraction=float(logs["train/clip_fraction"]),
                  approx_kl=float(logs["train/approx_kl"]), value_loss=float(logs["train/value_loss"]),
                  optimizer_steps=int(policy.optimizer.state[policy.action_net.weight]["step"]),
                  reference=p.drift(model, ref))
    assert update["lr"] == LR
    for e in events:
        i = e["step"]-1
        e.update(advantage=float(adv[i]), stop_before=float(before.probs[i, 0]),
                 stop_after=float(after.probs[i, 0]), top_before=int(before.probs[i].argmax()),
                 top_after=int(after.probs[i].argmax()))
    return update


def check_update(u):
    t.check_update(u)
    if not np.isfinite(u["base_kl"]) or u["base_kl"] > p.EPISODE_KL:
        raise RuntimeError("Excessive original policy drift")


def human_ok(h):
    return h["maintain"]["stop"] <= 375 and h["risk_starts"]["feasible"] >= 19


def check_game(stats, train):
    wall = stats["wall"]
    t.check_wall_training(stats, wall)
    if stats["long_hits"] >= 2 or wall["peak"] > 20:
        raise RuntimeError("Wall or long stop limit exceeded")
    if not train:
        p.check_stats(stats, True)


def run(root, live):
    gradient_check()
    model, ref, setup = t.initialize()
    configure(model)
    result = dict(setup=dict(setup, params=dict(p.PARAMS, learning_rate=LR)), games={},
                  rejected=[], passed=False, short_pass=False, formal_started=False)
    final = root / "train08.zip"
    if live:
        root.mkdir(parents=True, exist_ok=False)
        if not t.wait_ready(t.PERF_LOG, 120):
            raise TimeoutError("Waiting for foreground plugin pause")
    expected = None if live else p.load(root / "summary.json")
    try:
        for name, seed, det, train in plan():
            if name == "short_det01":
                model.env.close()
                result["frozen"] = p.sha(final)
                model = p.PPO.load(final, device="cpu")
                model.policy.requires_grad_(False)
                model.policy.set_training_mode(False)
                assert p.drift(model, ref) == result["games"]["train08"]["update"]["reference"]
                human = heldout(p.FrozenBC().bc, model)
                result["human"] = {k: human[k] for k in ("initial", "final")}
                result["human_pass"] = human_ok(human["final"])
                print("Heldout", result["human"], flush=True)
            if name == "formal_det01":
                if not result["human_pass"]:
                    result["error"] = "Human comparison failed"
                    break
                result["formal_started"] = True
            mode = "mix" if train else "base"
            path = root / (name+".zip")
            try:
                g, buf = c.episode(root, name, model, seed, mode, live, result["rejected"],
                                   train=train, det=det)
                result["games"][name] = g
                check_game(g, train)
                if train:
                    u = optimize(model, buf, path if live else BytesIO(), ref, g["events"])
                    g["update"] = u
                    t.verify_checkpoint(model, path)
                    g["sha256"] = p.sha(path)
                    check_update(u)
                else:
                    assert p.sha(final) == result["frozen"]
                    if name == "short_sampled01":
                        result["short_pass"] = True
                print(name, g["seconds"], g["damage"], g["groups"]["near"],
                      (u["kl"], u["base_kl"]) if train else g["wall"], flush=True)
            except RuntimeError as exc:
                result.update(error=repr(exc), stopped_at=name)
                break
            if expected:
                assert g == expected["games"][name]
        else:
            result["passed"] = True
        result["training"] = t.training_summary(result["games"])
        if live:
            p.save_json(root / "summary.json", result)
        else:
            assert expected == result
        print("Result", result["training"], result.get("error"), result["passed"])
    finally:
        if model.env is not None:
            model.env.close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run(args.root, args.live)
