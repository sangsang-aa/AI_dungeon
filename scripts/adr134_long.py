"""Fresh 512-episode mixed PPO. Commit one verified episode at a time."""
import argparse
from contextlib import contextmanager
from io import BytesIO
import json
from pathlib import Path
import traceback

import numpy as np
import torch

if __package__:
    from . import adr133_mixed_ppo as m
else:
    import adr133_mixed_ppo as m

p, c, t = m.p, m.c, m.t
TRAIN = 512


def plan():
    for n in range(1, TRAIN+1):
        yield f"train{n:03d}", p.SEED+6999+n, False, True
        if n % 64 == 0:
            for j, mode in enumerate(("det", "sampled")):
                yield f"stage{n:03d}_{mode}", p.SEED+8000+2*(n//64-1)+j, j == 0, False
    for i in range(100):
        mode = "sampled" if i % 2 else "det"
        yield f"final{i//2+1:02d}_{mode}", p.SEED+9000+i, i % 2 == 0, False


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, allow_nan=False)+"\n", encoding="utf8")
    tmp.replace(path)


def shuffle():
    name, values, idx, flag, cached = np.random.get_state()
    return [name, values.tolist(), idx, flag, cached]


def restore(model, path, state):
    saved = p.PPO.load(path, device="cpu")
    model.policy.load_state_dict(saved.policy.state_dict())
    model.policy.optimizer.load_state_dict(saved.policy.optimizer.state_dict())
    model.num_timesteps = saved.num_timesteps
    model._n_updates = saved._n_updates
    model.policy.set_training_mode(False)
    np.random.set_state((state[0], np.asarray(state[1], dtype=np.uint32), *state[2:]))
    assert shuffle() == state
    t.verify_checkpoint(model, path)


def flags(g):
    w = g["wall"]
    reasons = list(g["behavior_flags"])
    if g["long_hits"] >= 2:
        reasons.append("long_hits")
    if w["peak"] > 20:
        reasons.append("wall_peak")
    if not w["moves"] or w["blocked"]*10 > w["moves"]:
        reasons.append("blocked")
    return reasons


def severe(g):
    w = g["wall"]
    return not g["changes"] or g["dominant"] > .95 or not w["moves"] or 2*w["blocked"] > w["moves"]


def stop_reason(train):
    if len(train) >= 3 and all(severe(g) for g in train[-3:]):
        return "Three severe action failures"
    def bad(g):
        return g["reason"] == "death" or g["long_hits"] >= 2 or g["peak_stop_hits"] >= 2
    if len(train) >= 32 and len(train) % 16 == 0:
        if all(sum(map(bad, batch)) >= 8 for batch in (train[-32:-16], train[-16:])):
            return "Persistent deaths or repeated stop damage"
    return None


def summarize(group):
    games = list(group)
    if not games:
        return dict(episodes=0)
    return dict(episodes=len(games), full=sum(g["reason"] == "timeout" for g in games),
                steps=sum(g["steps"] for g in games), damage=sum(g["damage"] for g in games),
                long_hits=sum(g["long_hits"] for g in games), max_dt=max(g["max_dt_ms"] for g in games),
                flagged=sum(bool(g["flags"]) for g in games),
                near={k: sum(g["groups"]["near"][k] for g in games)
                      for k in ("steps", "runs", "moved", "held")})


def progress(games):
    train = [g for g in games.values() if g["training"]]
    out = dict(training=summarize(train), completed=len(games),
               next=next((k for k, *_ in plan() if k not in games), None),
               retries=sum(len(g["rejected"]) for g in games.values()))
    for prefix in ("stage", "final"):
        for mode in ("det", "sampled"):
            out[prefix+"_"+mode] = summarize(g for k, g in games.items()
                                             if k.startswith(prefix) and k.endswith(mode))
    if train:
        out["last_checkpoint"] = f"train{len(train):03d}.zip"
        out["adam_steps"] = train[-1]["update"]["optimizer_steps"]
    out["passed"] = out["next"] is None and all(out["final_"+mode]["flagged"] == 0
                                               for mode in ("det", "sampled"))
    return out


def validate(g, entry):
    name, seed, det, train = entry
    assert (g["seed"], g["deterministic"], g["training"]) == (seed, det, train)
    assert g["reason"] in ("death", "timeout") and g["max_dt_ms"] <= 200
    assert g["flags"] == flags(g)
    if train:
        m.check_update(g["update"])
        assert g["update"]["lr"] == m.LR
    else:
        assert "update" not in g


def committed(root):
    games = {}
    for entry in plan():
        name = entry[0]
        path = root / (name+".json")
        if not path.exists():
            break
        g = p.load(path)
        validate(g, entry)
        if entry[3]:
            assert p.sha(root / (name+".zip")) == g["sha256"]
        games[name] = g
    assert len(games) == sum((root/(k+".json")).exists() for k, *_ in plan())
    return games


def human(model):
    rng = np.random.get_state()
    try:
        h = m.heldout(p.FrozenBC().bc, model)
        return h["final"]
    finally:
        np.random.set_state(rng)


def run(root, live=False, resume=False):
    m.gradient_check()
    model, ref, setup = t.initialize()
    m.configure(model)
    setup.update(params=dict(p.PARAMS, learning_rate=m.LR), schedule=list(map(list, plan())))
    first = True

    def ready(attempt):
        nonlocal first
        if first or attempt:
            print("Waiting for foreground and stable plugin pause", flush=True)
            if not t.wait_ready(t.PERF_LOG, 300):
                raise TimeoutError("Foreground plugin pause required")
            first = False

    try:
        if live and not resume:
            assert not (root / "setup.json").exists()
            write(root / "setup.json", setup)
        assert setup == p.load(root / "setup.json")
        prior = committed(root)
        games = prior.copy() if live else {}
        train = [g for g in games.values() if g["training"]]
        if train:
            path = root / f"train{len(train):03d}.zip"
            restore(model, path, train[-1]["shuffle"])
            assert p.drift(model, ref) == train[-1]["update"]["reference"]
        if live and stop_reason(train):
            raise RuntimeError(stop_reason(train))
        for entry in plan():
            name, seed, det, training = entry
            if name in games:
                continue
            if not live and name not in prior:
                break
            mode = "mix" if training else "base"
            rejected = []
            print("Starting", name, flush=True)
            g, buf = c.episode(root, name, model, seed, mode, live, rejected, train=training,
                               det=det, monitor_damage=False, ready=ready)
            g.update(flags=flags(g), rejected=rejected)
            if training:
                path = root / (name+".zip")
                temp = root / (name+".pending.zip")
                dest = temp if live and not path.exists() else BytesIO()
                g["update"] = m.optimize(model, buf, dest, ref, g["events"])
                m.check_update(g["update"])
                if dest == temp:
                    t.verify_checkpoint(model, temp)
                    temp.rename(path)
                else:
                    t.verify_checkpoint(model, path)
                g.update(sha256=p.sha(path), shuffle=shuffle())
                train.append(g)
                if len(train) % 64 == 0:
                    g["heldout"] = human(model)
            else:
                g["frozen"] = train[-1]["sha256"]
                assert g["frozen"] == p.sha(root / f"train{len(train):03d}.zip")
                assert model.num_timesteps == train[-1]["update"]["total_steps"]
            validate(g, entry)
            games[name] = g
            if live:
                write(root / (name+".json"), g)
                if training and len(train) % 16 == 0:
                    write(root / f"batch{len(train):03d}.json",
                          dict(batch=summarize(train[-16:]), checkpoint=path.name,
                               sha256=g["sha256"], heldout=g.get("heldout")))
                write(root / "progress.json", progress(games))
            else:
                assert prior[name] == g, name
            print(name, g["seconds"], g["damage"], g["groups"]["near"], g["flags"], flush=True)
            if training and stop_reason(train):
                raise RuntimeError(stop_reason(train))
        status = progress(games)
        if live:
            write(root / "progress.json", status)
        print(status)
    finally:
        model.env.close()


@contextmanager
def exclusive(root):
    import msvcrt
    with (root / "run.lock").open("a+b") as f:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.live:
        args.root.mkdir(exist_ok=args.resume, parents=True)
        with exclusive(args.root):
            try:
                run(args.root, True, args.resume)
            except Exception:
                write(args.root / "interruption.json", dict(error=traceback.format_exc()))
                raise
    else:
        run(args.root)
