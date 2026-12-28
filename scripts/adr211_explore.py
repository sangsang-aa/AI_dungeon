"""ADR-211. Compare temperature and state potential. Only --live opens the game."""
import argparse
from pathlib import Path

import torch

from scripts import adr210_init as s
from scripts.adr190_train import gae
from scripts.adr210_init import check, confirm, read, sha, same, t

BASE = Path("artifacts/adr210_init/run01")
ORDER = ("BC", "CB", "BC")
TEMP = 2.
WEIGHT = .2


class Explore(s.Net):
    temperature = 1.

    def forward(self, x):
        scores, v = super().forward(x)
        return (scores if self.temperature == 1. else scores / self.temperature), v


def initial():
    model = Explore(s.AttackPPO(s.Survival()))
    model.load_state_dict(s.initial("A").state_dict())
    return model.eval().requires_grad_(False)


def potential(x):
    """Only the stationary candidate, all quantities from the decision snapshot."""
    check(x.shape[1:] == (17, 132), "input version")
    body = x[:, 0, 75:].reshape(-1, 3, 19)
    gap = (2 * body[:, :, 7]).masked_fill(body[:, :, 6] == 0, torch.inf).amin(1)
    bullet = x[:, 0, 4].clamp(0, 1)
    exits = body[:, 0, 18]
    known = gap.isfinite()
    phi = (bullet + exits + torch.where(known, gap.clamp(0, 1), 0.)) / (2. + known.float())
    check(bool(((phi >= 0) & (phi <= 1)).all()), "invalid potential")
    return phi.tolist()


def shape(rows):
    phi = potential(torch.stack([r["x"] for r in rows])) + [0.]
    extra = [WEIGHT * (b-a) for a, b in zip(phi, phi[1:])]
    check(abs(sum(extra) + WEIGHT * phi[0]) < 1e-8, "incomplete episode shaping")
    out = [dict(r, reward=r["reward"]+v) for r, v in zip(rows, extra, strict=True)]
    before, after = gae(rows), gae(out)
    change = [b[0]-a[0] for a, b in zip(before, after)]
    check(max(abs(b[1]-a[1]+WEIGHT*v) for a,b,v in zip(before,after,phi)) < 1e-7,
          "potential return identity")
    return out, dict(phi=phi, extra=extra, delta_adv=change, base=[r["reward"] for r in rows])


def control(fast):
    items = s.setup(BASE, False)
    net = initial()
    home = BASE/"A"
    model = home/"start.pt"
    check(same(net.state_dict(), torch.load(model, weights_only=True)), "initial drift")
    opt = s.optimizer(net)
    with s.evaluation_clock():
        for b in range(3):
            episodes, rows = [], []
            for i in range(4*b, 4*b+4):
                row, choices = s.accepted(net, model, home/"train"/f"{i:02}", items[i], False, fast)
                rows.append(row)
                episodes.append(choices)
            stats = s.optimize(net, opt, episodes, s.SEED+1+b)
            stats.update(arm="A", batch=b+1, episodes=rows, source=sha(model))
            model = home/f"update{b+1}.pt"
            s.checkpoint(model, net, opt, stats, False)
            print("verified A", b+1, flush=True)
        for i in range(3):
            s.accepted(net, model, home/"eval"/str(i), items[12+i], False, fast)
    return items


def run(root, live=False, fast=False):
    torch.set_num_threads(1)
    items = control(fast or live)
    setup = read(BASE/"setup.json")
    if live:
        check(sha(t.d.DLL) == t.PLUGIN and sha(t.d.CONFIG) == setup["cfg"], "deployment")
    info = dict(control=sha(BASE/"setup.json"), code=sha(Path(__file__)), items=items,
                temperature=TEMP, weight=WEIGHT, order=list(ORDER), seed=s.SEED)
    confirm(root/"setup.json", info, live)
    nets = {g:initial() for g in "BC"}
    opts = {g:s.optimizer(net) for g,net in nets.items()}
    models = {g:BASE/"A/start.pt" for g in "BC"}
    with s.evaluation_clock():
        for b, order in enumerate(ORDER):
            for g in order:
                home = root/g
                net = nets[g]
                net.temperature = TEMP
                rows, episodes = [], []
                for i in range(4*b, 4*b+4):
                    folder = home/"train"/f"{i:02}"
                    row, choices = s.accepted(net, models[g], folder, items[i], live, fast)
                    if g == "C":
                        choices, trace = shape(choices)
                        confirm(folder/"shaping.json", trace, live)
                    rows.append(row)
                    episodes.append(choices)
                stats = s.optimize(net, opts[g], episodes, s.SEED+1+b)
                stats.update(arm=g, batch=b+1, source=sha(models[g]), episodes=rows,
                             temperature=TEMP, weight=WEIGHT if g=="C" else 0.)
                model = home/f"update{b+1}.pt"
                s.checkpoint(model, net, opts[g], stats, live)
                confirm(model.with_suffix(".json"), dict(hash=sha(model), stats=stats), live)
                models[g] = model
                print("verified", g, b+1, stats["decisions"], stats["kl"], flush=True)
        for net in nets.values():
            net.temperature = 1.
        for i, order in enumerate(ORDER):
            for g in reversed(order):
                s.accepted(nets[g], models[g], root/g/"eval"/str(i), items[12+i], live, fast)
        seq = t.restore(nets["B"], root/"restore", live)
    groups = {}
    for g in "ABC":
        home = (BASE if g=="A" else root)/g
        groups[g] = dict(hash=sha(home/"update3.pt"))
        for phase, count in (("train", 12), ("eval", 3)):
            paths = sorted((home/phase).glob("*/accepted.json"))
            check(len(paths)==count, "missing evidence")
            groups[g][phase] = t.summarize([read(p)["row"] for p in paths])
    confirm(root/"report.json", dict(groups=groups, restored=seq), live)
    print("restored", seq, flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--rebuild", action="store_true")
    mode.add_argument("--control", action="store_true")
    args = p.parse_args()
    if args.control:
        torch.set_num_threads(1)
        control(False)
    else:
        run(args.root, args.live, args.rebuild)
